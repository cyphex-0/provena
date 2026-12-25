"""Deterministic local OpenAI-compatible mock upstream for P31 live Docker E2E.

Zero external network calls, zero third-party deps (stdlib only).
Never mounted in production or default docker-compose.yml.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

EMBED_DIM = 1024

_TOKEN_TO_PROVIDER: dict[str, str] = {
    "e2e-mock-gemini-token": "gemini",
    "e2e-mock-openrouter-token": "openrouter",
    "e2e-mock-groq-token": "groq",
    "e2e-mock-cf-token": "cloudflare_workers_ai",
}

_EVIDENCE_BLOCK_RE = re.compile(
    r"<untrusted_evidence\s+([^>]+)>\s*(.*?)\s*</untrusted_evidence>",
    re.DOTALL | re.IGNORECASE,
)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_PAGE_PROMPT_RE = re.compile(r"page\s+(\d+)\s+of this document image", re.IGNORECASE)
_QUESTION_RE = re.compile(
    r"(?:Question|Original question|Latest user query):\s*\n(.*?)(?:\n\n(?:Sub-questions|"
    r"Evidence|Conversation|Previously)|$)",
    re.DOTALL | re.IGNORECASE,
)
_TAG_BLOCK_RE = {
    "question": re.compile(r"<question>\s*(.*?)\s*</question>", re.DOTALL | re.IGNORECASE),
    "expected": re.compile(
        r"<expected_answer>\s*(.*?)\s*</expected_answer>", re.DOTALL | re.IGNORECASE
    ),
    "actual": re.compile(r"<actual_answer>\s*(.*?)\s*</actual_answer>", re.DOTALL | re.IGNORECASE),
    "history": re.compile(
        r"<conversation_history>\s*(.*?)\s*</conversation_history>", re.DOTALL | re.IGNORECASE
    ),
}
_WORD_RE = re.compile(r"[a-z0-9_\-\u0980-\u09ff]+", re.IGNORECASE)

_OFF_CORPUS_MARKERS: tuple[str, ...] = (
    "brpd-99",
    "crypto",
    "offshore",
    "housing mortgage",
    "agricultural crop",
    "sylhet",
    "chief risk officer",
    "wire transfer",
    "singapore",
    "corporate bond",
    "credit card annual fee",
    "fixed-deposit",
    "basel iv",
    "capital adequacy",
    "quantum",
    "mars",
)

_KEY_FACT_TOKENS: tuple[str, ...] = (
    "err_409_idempotency",
    "brpd-14",
    "pol-sme-2023-01",
    "2023-03-15",
    "2024-01-10",
    "2025-02-01",
    "2025-02-05",
    "75 lakh",
    "50 lakh",
    "150 lakh",
    "25 lakh",
    "10 lakh",
    "40 lakh",
    "12.25%",
    "11.50%",
    "10.75%",
    "12.00%",
    "9.50%",
    "9.00%",
    "8.75%",
    "8.50%",
    "2.00%",
    "18 months",
    "24 months",
    "30 calendar days",
    "৭৫ লক্ষ",
    "৮.৫০%",
    "১৮ মাস",
)


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.total_calls = 0
        self.embedding_calls = 0
        self.chat_calls = 0
        self.vision_calls = 0
        self.by_provider: dict[str, int] = {}
        self.call_log: list[dict[str, Any]] = []
        self.faults: dict[str, Any] = {
            "fail_vision_page_once": None,
            "fail_vision_page_sticky": None,
            "fail_primary_429": False,
            "fail_all_429": False,
            "eval_pause_once_marker": None,
            "eval_pause_sticky_marker": None,
            "fail_vision_all_500": False,
        }
        self._vision_page_failed: set[int] = set()
        self._eval_pause_triggered = False

    def record(self, *, provider: str, kind: str, detail: str) -> None:
        with self.lock:
            self.total_calls += 1
            if kind == "embedding":
                self.embedding_calls += 1
            elif kind == "vision":
                self.vision_calls += 1
            else:
                self.chat_calls += 1
            self.by_provider[provider] = self.by_provider.get(provider, 0) + 1
            self.call_log.append({"provider": provider, "kind": kind, "detail": detail[:140]})
            if len(self.call_log) > 80:
                del self.call_log[: len(self.call_log) - 80]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "total_calls": self.total_calls,
                "embedding_calls": self.embedding_calls,
                "chat_calls": self.chat_calls,
                "vision_calls": self.vision_calls,
                "by_provider": dict(self.by_provider),
                "faults": dict(self.faults),
                "call_log_tail": list(self.call_log[-25:]),
            }

    def update_faults(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            for key, val in updates.items():
                if key in self.faults:
                    self.faults[key] = val
            if "fail_vision_page_once" in updates:
                self._vision_page_failed.clear()
            if "eval_pause_once_marker" in updates:
                self._eval_pause_triggered = False
            return dict(self.faults)

    def check_fault(
        self,
        *,
        provider: str,
        user_text: str,
        is_vision: bool,
        page_num: int | None,
    ) -> tuple[int, str, int | None] | None:
        with self.lock:
            result: tuple[int, str, int | None] | None = None
            sticky_page = self.faults.get("fail_vision_page_sticky")
            target_page = self.faults.get("fail_vision_page_once")
            sticky_marker = self.faults.get("eval_pause_sticky_marker")
            marker = self.faults.get("eval_pause_once_marker")
            if self.faults.get("fail_all_429"):
                result = (429, "All upstream providers rate-limited (E2E fault).", 60)
            elif self.faults.get("fail_primary_429") and provider == "gemini":
                result = (429, "Primary provider rate-limited (E2E failover fault).", 30)
            elif is_vision and self.faults.get("fail_vision_all_500"):
                result = (500, "Simulated vision outage (E2E fault).", None)
            elif is_vision and sticky_page is not None and page_num == int(sticky_page):
                # HTTP 422 triggers_cooldown=False so strictly this page fails (not p.52).
                result = (422, f"Transient vision failure on page {page_num} (E2E fault).", None)
            elif (
                is_vision
                and target_page is not None
                and page_num == int(target_page)
                and page_num not in self._vision_page_failed
            ):
                self._vision_page_failed.add(page_num)
                self.faults["fail_vision_page_once"] = None
                result = (500, f"Transient vision failure on page {page_num} (E2E fault).", None)
            elif sticky_marker and str(sticky_marker).casefold() in user_text.casefold():
                result = (429, f"Simulated mid-run 429 pause on marker '{sticky_marker}'.", 1)
            elif (
                marker
                and not self._eval_pause_triggered
                and str(marker).casefold() in user_text.casefold()
            ):
                self._eval_pause_triggered = True
                self.faults["eval_pause_once_marker"] = None
                result = (429, f"Simulated mid-run 429 pause on marker '{marker}'.", 1)
            return result


STATE = _State()


def _provider_from_auth(header_val: str | None) -> str:
    if not header_val:
        return "unknown"
    parts = header_val.strip().split(None, 1)
    token = parts[1].strip() if len(parts) == 2 else header_val.strip()
    return _TOKEN_TO_PROVIDER.get(token, f"custom:{token[:8]}")


def _embed_text(text: str) -> list[float]:
    """Generate deterministic 1024-dim unit vector harmonized with seeded Demo corpus axes."""
    vec = [0.0] * EMBED_DIM
    lowered = text.casefold()

    # Dims 0..5 match backend/seed/demo_corpus/corpus_manifest.json semantic axes.
    if any(k in lowered for k in ("sme", "brpd", "loan", "ceiling", "circular", "pol-sme", "ঋণ")):
        vec[0] += 0.65
    if any(
        k in lowered for k in ("rate", "interest", "standard", "cap", "11.50", "12.25", "10.75")
    ):
        vec[1] += 0.60
    if any(k in lowered for k in ("2023", "pol-sme-2023-01", "50 lakh", "2023-03-15")):
        vec[2] += 0.50
    if any(k in lowered for k in ("women", "নারী", "concessional", "9.00", "8.50", "8.75", "9.50")):
        vec[3] += 0.65
    if any(k in lowered for k in ("operating", "history", "month", "মাস", "24", "18", "30 day")):
        vec[4] += 0.55
    if any(
        k in lowered
        for k in ("annexure", "penalty", "medium", "micro", "waiver", "collateral", "2.00", "150")
    ):
        vec[5] += 0.62

    # Orthogonal deterministic token hashes in dims 6..1023 for uploaded docs.
    for tok in set(_WORD_RE.findall(lowered)):
        if len(tok) < 2:
            continue
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        bucket = 6 + (int.from_bytes(digest[:2], "big") % (EMBED_DIM - 6))
        sign = 1.0 if (digest[2] % 2 == 0) else -1.0
        vec[bucket] += sign * 0.25

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[6] = 1.0
        return vec
    return [round(v / norm, 6) for v in vec]


def _parse_evidence_blocks(text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for match in _EVIDENCE_BLOCK_RE.finditer(text):
        attr_str, body = match.group(1), match.group(2).strip()
        attrs = dict(_ATTR_RE.findall(attr_str))
        blocks.append(
            {
                "id": attrs.get("id", "c1"),
                "file": attrs.get("file", ""),
                "primary_page": int(attrs.get("primary_page", "1") or 1),
                "page_numbers": attrs.get("page_numbers", "1"),
                "year": attrs.get("year", ""),
                "date": attrs.get("date", ""),
                "low_ocr": attrs.get("low_ocr", "false").lower() == "true",
                "body": body,
            }
        )
    return blocks


def _extract_question(user_text: str) -> str:
    tag = _TAG_BLOCK_RE["question"].search(user_text)
    if tag:
        return tag.group(1).strip()
    m = _QUESTION_RE.search(user_text)
    if m:
        return m.group(1).strip()
    return user_text.strip()[:300]


def _is_off_corpus(question: str) -> bool:
    low = question.casefold()
    return any(marker in low for marker in _OFF_CORPUS_MARKERS)


def _extract_content_text(message: dict[str, Any]) -> tuple[str, bool]:
    content = message.get("content")
    if isinstance(content, str):
        return content, False
    if isinstance(content, list):
        texts: list[str] = []
        has_img = False
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                texts.append(str(part.get("text", "")))
            elif part.get("type") == "image_url":
                has_img = True
        return "\n".join(texts), has_img
    return "", False


def _handle_vision(page_num: int) -> dict[str, Any]:
    if page_num == 2:
        return {
            "markdown_content": (
                "## Scanned Chart Page 2\n\n"
                "Annual SME rate comparison chart illustrating 2023 vs 2025 BRPD-14 ceilings.\n\n"
                "| Year | Standard Ceiling | Women-Owned Rate |\n"
                "| :--- | :--- | :--- |\n"
                "| 2023 | 11.50% | 9.00% |\n"
                "| 2025 | 12.25% | 8.50% |"
            ),
            "has_tables": True,
            "visuals": [
                {
                    "asset_type": "chart_crop",
                    "title": "SME Rate Ceiling Comparison",
                    "caption": "2023 Policy vs 2025 BRPD-14 rate comparison chart.",
                    "axes": {"x_label": "Year", "y_label": "Rate", "units": "% p.a."},
                    "series_labels": ["Standard", "Women-Owned"],
                    "trends": "Standard rose +0.75 pp; Women-Owned fell -0.50 pp.",
                    "key_data_points": ["2023: 11.50% / 9.00%", "2025: 12.25% / 8.50%"],
                    "bbox": {"x_min": 0.10, "y_min": 0.20, "x_max": 0.85, "y_max": 0.65},
                }
            ],
            "self_legibility": "high",
            "legibility_notes": None,
        }
    if page_num == 14:
        return {
            "markdown_content": (
                "## Blurry Addendum Scan (p.14)\n\n"
                "BLUR_SCAN_REF: Provisional collateral buffer estimate is **BDT 18 lakh** "
                "for rural micro-enterprises (low-resolution scan)."
            ),
            "has_tables": False,
            "visuals": [],
            "self_legibility": "low",
            "legibility_notes": "Low resolution blurry scan; verify against original.",
        }
    if page_num == 18:
        return {
            "markdown_content": (
                "## Scanned Fee Schedule (p.18)\n\n"
                "| Loan Band | Max Rate | Collateral Requirement | Circular |\n"
                "| :--- | :--- | :--- | :--- |\n"
                "| BDT 40 lakh SME | 8.50% (Women-Owned) | Waiver up to BDT 25 lakh | BRPD-14 |"
            ),
            "has_tables": True,
            "visuals": [],
            "self_legibility": "high",
            "legibility_notes": None,
        }
    if page_num == 52:
        return {
            "markdown_content": (
                "# বাংলাদেশ ব্যাংক — BRPD-14 বিজ্ঞপ্তি (২০২৫)\n\n"
                "সর্বশেষ সার্কুলার **BRPD-14** অনুযায়ী ক্ষুদ্র ও মাঝারি উদ্যোক্তাদের "
                "সর্বোচ্চ জামানতবিহীন ঋণসীমা **৭৫ লক্ষ টাকা** নির্ধারণ করা হয়েছে।\n\n"
                "নারী উদ্যোক্তাদের জন্য রেয়াতি সুদের হার **৮.৫০%** এবং ন্যূনতম মেয়াদ **১৮ মাস**।"
            ),
            "has_tables": False,
            "visuals": [],
            "self_legibility": "high",
            "legibility_notes": None,
        }
    # Standalone bilingual Bijoy notice (p.1) or blurry PNG (p.1)
    return {
        "markdown_content": (
            "# বাংলাদেশ ব্যাংক — BRPD-14 বিজ্ঞপ্তি (২০২৫)\n\n"
            "সর্বশেষ সার্কুলার **BRPD-14** অনুযায়ী সর্বোচ্চ জামানতবিহীন ঋণসীমা **৭৫ লক্ষ টাকা**, "
            "নারী উদ্যোক্তাদের সুদের হার **৮.৫০%** এবং ন্যূনতম মেয়াদ **১৮ মাস**।\n\n"
            "| খাত | সুদের হার | সর্বোচ্চ সীমা |\n"
            "| :--- | :--- | :--- |\n"
            "| নারী উদ্যোক্তা (SME) | ৮.৫০% | ৭৫ লক্ষ টাকা |"
        ),
        "has_tables": True,
        "visuals": [],
        "self_legibility": "high",
        "legibility_notes": None,
    }


def _handle_classify(user_text: str) -> dict[str, Any]:
    hist_match = _TAG_BLOCK_RE["history"].search(user_text)
    history = hist_match.group(1).strip() if hist_match else ""
    question = _extract_question(user_text)
    low = question.casefold()
    if history and history != "(none)" and ("what about" in low or "its " in low or "their" in low):
        if "women" in low or "নারী" in low:
            return {
                "query_class": "conversational_followup",
                "resolved_query": (
                    "What is the collateral requirement, waiver, and concessional interest rate "
                    "for Women-Owned SME loans under SME Loan Policy 2023 and BRPD-14 (2025)?"
                ),
                "rationale": "Resolved follow-up pronoun against prior SME loan turn.",
            }
        return {
            "query_class": "conversational_followup",
            "resolved_query": f"{question} (in the context of SME Loan Policy and BRPD-14)",
            "rationale": "Resolved conversational follow-up against prior turn.",
        }
    if any(k in low for k in ("change", "compare", "supersede", "override", "timeline", "vs")):
        return {
            "query_class": "multi_doc_cross_check",
            "resolved_query": question,
            "rationale": "Detected multi-document cross-check or conflict query.",
        }
    if " and " in low and any(k in low for k in ("collateral", "rate", "ceiling", "rollback")):
        return {
            "query_class": "multi_part_comparison",
            "resolved_query": question,
            "rationale": "Detected multi-part compound question.",
        }
    return {
        "query_class": "single_fact",
        "resolved_query": question,
        "rationale": "Direct single-fact or exact-code lookup.",
    }


def _handle_decompose(user_text: str) -> dict[str, Any]:
    question = _extract_question(user_text)
    low = question.casefold()
    if "brpd-14" in low or "2023" in low or "annexure" in low or "40 lakh" in low:
        return {
            "sub_queries": [
                "SME Loan Policy 2023 ceiling standard rate women-owned collateral",
                "Annexure-B interest rates table Micro Small Medium penalty",
                "BRPD-14 2025 amendment revised ceiling rate women-owned",
            ]
        }
    return {"sub_queries": [question]}


def _handle_conflict(user_text: str) -> dict[str, Any]:
    blocks = _parse_evidence_blocks(user_text)
    by_file: dict[str, list[dict[str, Any]]] = {}
    for b in blocks:
        by_file.setdefault(b["file"], []).append(b)
    files = list(by_file.keys())
    if len(files) < 2:
        return {"conflicts": []}

    conflicts: list[dict[str, Any]] = []
    older = next((f for f in files if "2023" in f or "annexure" in f.casefold()), files[0])
    newer = next((f for f in files if "2025" in f or "brpd_circular" in f.casefold()), None)
    if newer and newer != older:
        old_b = by_file[older][0]
        new_b = by_file[newer][0]
        conflicts.append(
            {
                "has_difference": True,
                "topic": "Small Enterprise loan ceiling and interest rate",
                "doc_a_key": old_b["id"],
                "doc_b_key": new_b["id"],
                "doc_a_claim": old_b["body"][:180],
                "doc_b_claim": new_b["body"][:180],
            }
        )
    return {"conflicts": conflicts}


def _handle_grade(user_text: str) -> dict[str, Any]:
    question = _extract_question(user_text)
    blocks = _parse_evidence_blocks(user_text)
    if _is_off_corpus(question) or not blocks:
        return {
            "verdict": "insufficient",
            "supported_sub_questions": [],
            "unsupported_sub_questions": [question],
            "rationale": "Uploaded documents do not contain evidence answering this question.",
        }
    return {
        "verdict": "supported",
        "supported_sub_questions": [question],
        "unsupported_sub_questions": [],
        "rationale": f"Found {len(blocks)} grounded evidence block(s).",
    }


def _handle_rewrite(user_text: str) -> dict[str, Any]:
    question = _extract_question(user_text)
    return {
        "rewritten_query": f"{question} circular amendment policy clause schedule",
        "rationale": "Expanded search terms without inventing facts.",
    }


def _select_best_blocks(question: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    q_tokens = {t for t in _WORD_RE.findall(question.casefold()) if len(t) >= 2}
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, b in enumerate(blocks):
        body_low = (b["file"] + " " + b["body"]).casefold()
        overlap = sum(1 for tok in q_tokens if tok in body_low)
        scored.append((overlap, -idx, b))
    scored.sort(reverse=True)
    # Keep up to 4 distinct-file/highest-overlap evidence blocks so cross-checks cite all files.
    picked: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for _, _, b in scored:
        if b["id"] not in seen_ids:
            picked.append(b)
            seen_ids.add(b["id"])
        if len(picked) >= 4:
            break
    return picked or blocks[:1]


def _handle_synthesize(user_text: str) -> dict[str, Any]:
    question = _extract_question(user_text)
    blocks = _parse_evidence_blocks(user_text)
    if _is_off_corpus(question) or not blocks:
        return {
            "content_markdown": (
                "I cannot answer this question based on the uploaded documents. "
                "No supporting clauses were found for the requested topic."
            ),
            "abstained": True,
            "inferred": False,
            "citations": [],
        }

    picked = _select_best_blocks(question, blocks)
    lines = ["Grounded findings from the indexed documents:\n"]
    for b in picked:
        snippet = " ".join(b["body"].split())[:300]
        lines.append(f"- **{b['file']} (p.{b['primary_page']})**: {snippet} [[{b['id']}]]")

    if "update_detected" in user_text:
        lines.insert(
            0,
            "**Update Detected:** Newer `BRPD-14` (2025-02-01) supersedes `SME Loan Policy 2023` "
            "ceilings and rates (50 lakh → 75 lakh BDT; standard 11.50% → 12.25%; "
            "women-owned 9.00% → 8.50%, 24 → 18 months).\n",
        )
    return {
        "content_markdown": "\n".join(lines),
        "abstained": False,
        "inferred": False,
        # Empty proposed list lets citation_verifier build verified records directly from
        # candidate_pool matching exact [[cN]] inline markers.
        "citations": [],
    }


def _handle_baseline(user_text: str) -> str:
    """Deliberately simple single-pass baseline (does not abstain on unanswerable traps)."""
    question = _extract_question(user_text)
    blocks = _parse_evidence_blocks(user_text)
    if not blocks:
        return "No matching excerpts were found in the selected documents."
    b0 = blocks[0]
    snippet = " ".join(b0["body"].split())[:220]
    if _is_off_corpus(question):
        # Simulate classic basic-RAG failure on off-corpus traps (no strict abstain gate).
        return (
            f"Based on the nearest passage, the estimated policy rule may be around 11.50% "
            f"({snippet}) [[{b0['id']}]]."
        )
    return f"According to {b0['file']} (p.{b0['primary_page']}): {snippet} [[{b0['id']}]]."


def _handle_judge(user_text: str) -> dict[str, Any]:
    question = _extract_question(user_text)
    expected = (_TAG_BLOCK_RE["expected"].search(user_text) or [None, ""])[1].strip()
    actual = (_TAG_BLOCK_RE["actual"].search(user_text) or [None, ""])[1].strip()
    blocks = _parse_evidence_blocks(user_text)

    if _is_off_corpus(question):
        abstained_ok = any(
            p in actual.casefold()
            for p in ("cannot answer", "insufficient", "not found", "no matching")
        )
        score = 1.0 if abstained_ok else 0.0
        return {
            "claims": [
                {
                    "claim": "Abstention check on out-of-scope question",
                    "supported": abstained_ok,
                    "reason": (
                        "Properly abstained with zero hallucination."
                        if abstained_ok
                        else "Fabricated or extrapolated answer on unanswerable trap."
                    ),
                }
            ],
            "answer_correctness": score,
            "judge_rationale": "Evaluated unanswerable abstention behavior.",
        }

    expected_low = expected.casefold()
    actual_low = actual.casefold()
    evidence_low = " ".join(b["body"] for b in blocks).casefold()
    matched_facts = [tok for tok in _KEY_FACT_TOKENS if tok in expected_low and tok in actual_low]
    required_facts = [tok for tok in _KEY_FACT_TOKENS if tok in expected_low]

    if required_facts:
        ratio = len(matched_facts) / len(required_facts)
    else:
        exp_words = {w for w in _WORD_RE.findall(expected_low) if len(w) >= 4}
        act_words = set(_WORD_RE.findall(actual_low))
        ratio = len(exp_words & act_words) / len(exp_words) if exp_words else 1.0

    # Credit EN/BN equivalence (e.g. ৭৫ লক্ষ == 75 lakh, ৮.৫০% == 8.50%)
    if "৮.৫০%" in expected_low and "8.50%" in actual_low:
        ratio = max(ratio, 1.0)
    if "৭৫ লক্ষ" in expected_low and "75 lakh" in actual_low:
        ratio = max(ratio, 1.0)
    if "১৮ মাস" in expected_low and "18 months" in actual_low:
        ratio = max(ratio, 1.0)

    supported = bool(actual) and (ratio >= 0.5 or any(tok in evidence_low for tok in matched_facts))
    if ratio >= 0.9:
        correctness = 1.0
    elif ratio >= 0.6:
        correctness = 0.75
    elif ratio >= 0.3:
        correctness = 0.5
    else:
        correctness = 0.25

    return {
        "claims": [
            {
                "claim": actual[:140] or "Primary factual assertion",
                "supported": supported,
                "reason": (
                    "Supported directly by retrieved evidence blocks."
                    if supported
                    else "Key expected figure missing or unsupported by retrieved passages."
                ),
            }
        ],
        "answer_correctness": correctness,
        "judge_rationale": f"Matched {len(matched_facts)}/{len(required_facts)} key facts.",
    }


def _chat_completion_response(
    *,
    model: str,
    content: str,
    input_tokens: int = 120,
    output_tokens: int = 64,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-e2e-mock",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


class MockUpstreamHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002, ARG002
        return

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _handle_embeddings_req(self, provider: str, body: dict[str, Any]) -> None:
        STATE.record(provider=provider, kind="embedding", detail=str(body.get("model", "")))
        if STATE.faults.get("fail_all_429"):
            self._send_json(
                429,
                {"error": {"message": "Embedding rate limit (E2E fault)."}},
                headers={"Retry-After": "60"},
            )
            return
        inputs = body.get("input", [])
        if isinstance(inputs, str):
            inputs = [inputs]
        data = [
            {"object": "embedding", "index": idx, "embedding": _embed_text(str(item))}
            for idx, item in enumerate(inputs)
        ]
        self._send_json(
            200,
            {
                "object": "list",
                "model": body.get("model", "mock-embed"),
                "data": data,
                "usage": {"prompt_tokens": len(data) * 16, "total_tokens": len(data) * 16},
            },
        )

    def _dispatch_chat_text(
        self, system_text: str, user_text: str, *, is_vision: bool, page_num: int | None
    ) -> str:
        sys_low = system_text.casefold()
        if "bilingual document extraction engine" in sys_low or is_vision:
            return json.dumps(_handle_vision(page_num or 1), ensure_ascii=False)
        routes: tuple[tuple[str, Any], ...] = (
            ("query classifier and follow-up resolver", _handle_classify),
            ("query planner", _handle_decompose),
            ("conflict & amendment detector", _handle_conflict),
            ("evidence sufficiency grader", _handle_grade),
            ("corrective query rewriter", _handle_rewrite),
            ("grounded analytical answer synthesizer", _handle_synthesize),
            ("impartial, strict evaluation judge", _handle_judge),
        )
        for marker, handler in routes:
            if marker in sys_low:
                return json.dumps(handler(user_text), ensure_ascii=False)
        if "concise document question-answering assistant" in sys_low:
            return _handle_baseline(user_text)
        return json.dumps({"ok": True}, ensure_ascii=False)

    def _handle_chat_req(self, provider: str, body: dict[str, Any]) -> None:
        system_parts: list[str] = []
        user_parts: list[str] = []
        is_vision = False
        for msg in body.get("messages", []):
            if not isinstance(msg, dict):
                continue
            txt, has_img = _extract_content_text(msg)
            if msg.get("role") == "system":
                system_parts.append(txt)
            elif msg.get("role") == "user":
                user_parts.append(txt)
                is_vision = is_vision or has_img
        system_text = "\n".join(system_parts)
        user_text = "\n".join(user_parts)
        page_match = _PAGE_PROMPT_RE.search(user_text)
        page_num = int(page_match.group(1)) if page_match else None
        kind = "vision" if is_vision else "chat"
        STATE.record(
            provider=provider,
            kind=kind,
            detail=f"page={page_num}" if is_vision else system_text.strip()[:60],
        )
        fault = STATE.check_fault(
            provider=provider, user_text=user_text, is_vision=is_vision, page_num=page_num
        )
        if fault is not None:
            status_code, err_msg, retry_after = fault
            hdrs = {"Retry-After": str(retry_after)} if retry_after is not None else None
            self._send_json(status_code, {"error": {"message": err_msg}}, headers=hdrs)
            return
        out_text = self._dispatch_chat_text(
            system_text, user_text, is_vision=is_vision, page_num=page_num
        )
        model = str(body.get("model", "mock-chat"))
        self._send_json(200, _chat_completion_response(model=model, content=out_text))

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        if self.path == "/__control__/stats":
            self._send_json(200, STATE.snapshot())
            return
        self._send_json(404, {"error": {"message": "Not found"}})

    def do_POST(self) -> None:
        if self.path == "/__control__/reset":
            STATE.reset()
            self._send_json(200, {"reset": True})
            return
        if self.path == "/__control__/faults":
            self._send_json(200, {"faults": STATE.update_faults(self._read_json())})
            return
        provider = _provider_from_auth(self.headers.get("Authorization"))
        body = self._read_json()
        if self.path == "/v1/embeddings":
            self._handle_embeddings_req(provider, body)
            return
        if self.path == "/v1/chat/completions":
            self._handle_chat_req(provider, body)
            return
        self._send_json(404, {"error": {"message": "Unknown path"}})


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 9000), MockUpstreamHandler)  # noqa: S104
    server.serve_forever()


if __name__ == "__main__":
    main()
