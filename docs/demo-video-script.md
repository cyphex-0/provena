# Provena — 60-Second Portfolio Demo Video Script & Shot Checklist

This script covers the **60-second portfolio demo video** deliverable (PRD §9 Roadmap Phase 4), demonstrating Provena's 3 core pillars — **Reliability, Transparency, and Measurability** — end-to-end against the live app (`https://provena-cyphex.vercel.app`) or local Docker stack (`http://localhost:3000`).

> **Honesty & Disclosure Note:** State clearly in the video description or small on-screen caption which parts use the pre-loaded **cached Demo starter (`$0` / `0` AI calls)** and pre-seeded **36-case benchmark fixture**, vs. live cloud queries/uploads verified during staging (e.g., `49 MiB` presigned S3 PUT, `4/4` capped live Eval at `$0.00`, live verified `[[cN]]` citations).

---

## 1. Pre-Recording Setup Checklist

- [ ] **Pre-warm backend (if recording live cloud):** Hit `https://YOUR-API.onrender.com/api/v1/health` 60 seconds before recording so Render Free responds instantly (`~300–650 ms` warm instead of a `28s` cold start).
- [ ] **Fresh anonymous session:** Open an incognito window (or click **Reset / Clear Session** in the sidebar) so the Demo Workspace starts cleanly with empty chat history.
- [ ] **Display hygiene:** `1920x1080` viewport at `100%` zoom, hide bookmarks bar, close unrelated browser tabs, mute OS/Slack/email notifications, pick one consistent theme (light or dark).
- [ ] **Security check:** Confirm zero real API keys, `.env` files, personal emails, or dashboard tokens appear on screen (`Settings` masks keys as `••••last4`).
- [ ] **Audio / Captions:** Record at 30–60 fps (OBS / Screen Studio / Windows Snipping Tool); enable crisp captioning for silent autoplay on LinkedIn/GitHub.
- [ ] **Optional B-roll queued:** Keep starter prompt `unanswerable_trap` (*"Off-Corpus Offshore Crypto Loan Policy"*) ready if you want a 2-second cut highlighting the gray `Not Found` hallucination refusal.

---

## 2. 60-Second Shot-by-Shot Script

| Timestamp | Screen / Route | On-Screen Action | Voiceover / Caption Script | Key Visual Proof |
| :--- | :--- | :--- | :--- | :--- |
| **`0:00–0:08`** | **Screen 1** (`/`) | Load Landing / Demo Workspace showing the **4 pre-loaded banking documents** (`SME_Loan_Policy_2023.pdf`, `Annexure_B_Interest_Rates_2024.pdf`, `BRPD_Circular_14_2025.pdf`, `BRPD_Notice_Bangla_2025.pdf`). Click **Starter #2: "2023 Policy vs BRPD-14 (2025) Override"**. | *"Most document chatbots guess on scanned tables and miss policy amendments. Meet Provena — instant zero-key demo, grounded in four linked bilingual banking documents."* | Zero-friction `<60s` onboarding, dynamic doc count, `$0` cached starter badge. |
| **`0:08–0:20`** | **Screen 2A** (`/chat`) — Flow 4 | Show streamed response with top badge strip, **Update Detected** banner, and comparison table (`BDT 50 lakh → BDT 75 lakh`, `11.50% → 12.25%`, Women-Owned `9.00% → 8.50%`, Bengali **`৭৫ লক্ষ টাকা`** / **`৮.৫০%`**). Hover footer (`$0.000`). | *"It cross-checks the 2023 policy against 2025 English and Bengali circulars, flags the supersedes update automatically, and compares every changed number inline."* | `Cross-Checked across 3 Docs`, `Update Detected`, `High` confidence badge, `$0.000` cost. |
| **`0:20–0:30`** | **Screen 2B** (`/chat` right pane) | Click inline citation pill `[BRPD_Notice_Bangla_2025.pdf, p.1]` (`[[c4]]`) → **Tab 1 Source Inspector** opens automatically with highlighted Bengali excerpt. Click **Tab 2 Decision Trace** to show step-by-step `classify → search_hop → conflict_check` millisecond timings. | *"Every claim is clickable. One click opens the exact source excerpt; Decision Trace shows every search hop, conflict check, and millisecond timing."* | Highlighted bilingual excerpt + deterministic citation check + live/replayed Trace timeline. |
| **`0:30–0:40`** | **Screen 4** (`/documents/[documentId]`) | Click **Inspect Side-by-Side** on `Annexure_B_Interest_Rates_2024.pdf` (page 1/2). Show original rendered PDF on left, synced extracted Markdown rate table on right, plus `Vision` & **`Low OCR Confidence`** warning badge. | *"Messy scans and bilingual notices stay verifiable side-by-side — original PDF next to stitched Markdown tables, with automatic Low-OCR warnings that cap chat confidence."* | `react-pdf` canvas + synced GFM table + Vision / Low-OCR metadata bar. |
| **`0:40–0:50`** | **Screen 5** (`/evals`) | Navigate to **Eval Dashboard**. Show **5 KPI Scorecard cards**, Recharts **Basic Vector RAG vs Provena** A/B bar chart across **36 Golden Dataset cases**, and briefly click **Failed** filter / open a row Detail Drawer. | *"Quality isn't guesswork. Provena's resumable Eval Harness scores 36 cases comparing basic RAG to Provena across recall, faithfulness, correctness, and abstention."* | 5 KPI cards + grouped A/B comparison chart + trace-backed root-cause drawer. |
| **`0:50–1:00`** | **Screen 6** (`/settings`) | Navigate to **Provider Settings**. Scroll past masked provider cards (`••••last4`), **Task-Based Routing Matrix**, drag-to-reorder **Fallback Priority List**, and free-tier privacy notice. Close on tagline card. | *"Runs at zero dollars on free-tier pools with automatic rate-limit failover, encrypted BYOK keys, and zero secret leaks. Try Provena live now."* | Masked BYOK cards, routing matrix, fallback priority list, privacy notice, `$0` summary. |

### Optional 2-Second Swap / Post-Credits Cut (`0:58–1:00`)
- Briefly flash Starter #3 (`unanswerable_trap`) returning gray **`Not Found`** with zero fabrication if highlighting anti-hallucination over BYOK settings.

---

## 3. Suggested Caption Overlay (Final Frame)
```text
Provena — Grounded Multi-Doc RAG, Cross-Check & Eval Platform
FastAPI · pgvector (halfvec + FTS + pg_trgm) · Next.js 16 · $0 Free-Tier + BYOK
Live Demo: https://provena-cyphex.vercel.app
Source:    https://github.com/cyphex-0/provena
```

---

## 4. Post-Recording Distribution Checklist
- [ ] Trim dead air to **58–62 seconds** (`1080p`, H.264 `.mp4`, `< 25 MB` for smooth autoplay / README embed).
- [ ] Verify Bengali conjuncts (`বাংলাদেশ ব্যাংক`, `৭৫ লক্ষ টাকা`, `৮.৫০%`) and small monospace codes (`BRPD-14`) stay crisp after video compression.
- [ ] Confirm zero secrets, cookies, or `localStorage` tokens are visible in any frame (no DevTools open).
- [ ] Upload to YouTube/Loom/GitHub Release asset and link from [../README.md](../README.md), portfolio site, and resume.
