from __future__ import annotations

import asyncio
import contextlib
import os
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import nh3
import structlog
from jinja2 import Environment, PackageLoader
from markdown_it import MarkdownIt
from markupsafe import Markup

from provena.core.errors import ExportPdfFallbackRequiredError
from provena.core.logging import redact_text
from provena.export.markdown_exporter import (
    ExportConversationData,
    ExportMessageData,
    build_bibliography_entries,
    build_message_export_data,
    extract_conflict_lines,
    format_inline_citations,
    format_message_badges,
    format_transparency_line,
    scrub_export_conversation,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

logger = structlog.get_logger("provena.export.pdf")

MAX_STDERR_BYTES = 8192
_STDERR_READ_CHUNK = 4096
_PDF_MAGIC = b"%PDF-"

_ALLOWED_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "LD_LIBRARY_PATH",
    "FONTCONFIG_PATH",
    "FONTCONFIG_FILE",
    "XDG_CACHE_HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
)

_ALLOWED_HTML_TAGS: frozenset[str] = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "br",
        "hr",
        "ul",
        "ol",
        "li",
        "blockquote",
        "pre",
        "code",
        "strong",
        "em",
        "del",
        "a",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "div",
        "span",
    }
)

_ALLOWED_HTML_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "th": {"colspan", "rowspan", "align"},
    "td": {"colspan", "rowspan", "align"},
    "ol": {"start"},
}

_ALLOWED_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto"})

_CLEAN_CONTENT_TAGS: frozenset[str] = frozenset(
    {"script", "style", "iframe", "object", "embed", "svg", "noscript"}
)

_JINJA_ENV = Environment(
    loader=PackageLoader("provena.export", "templates"),
    # Literal True: never rely on select_autoescape(['html', 'xml']) because '.j2' skips it!
    autoescape=True,
    trim_blocks=True,
    lstrip_blocks=True,
)


def _src_root_dir() -> str:
    # .../backend/src/provena/export/pdf_exporter.py -> .../backend/src
    return str(Path(__file__).resolve().parents[2])


def build_weasyprint_env(*, cache_dir: Path | None = None) -> dict[str, str]:
    """Build a minimal, secret-free environment for the isolated WeasyPrint subprocess."""
    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if cache_dir is not None:
        env["XDG_CACHE_HOME"] = str(cache_dir)

    src_dir = _src_root_dir()
    existing_pp = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else src_dir
    return env


def render_markdown_to_safe_html(markdown_text: str) -> str:
    """Convert Markdown to strictly sanitized HTML (zero raw HTML, img, svg, style, or scripts)."""
    if not markdown_text:
        return ""
    md = MarkdownIt("commonmark", {"html": False, "typographer": False}).enable(
        ["table", "strikethrough"]
    )
    raw_html = md.render(markdown_text)
    cleaned: str = nh3.clean(
        raw_html,
        tags=_ALLOWED_HTML_TAGS,
        clean_content_tags=_CLEAN_CONTENT_TAGS,
        attributes=_ALLOWED_HTML_ATTRIBUTES,
        strip_comments=True,
        link_rel="noopener noreferrer",
        url_schemes=_ALLOWED_URL_SCHEMES,
    )
    return cleaned


def render_export_html(conversation: ExportConversationData) -> str:
    """Render a full conversation or single-answer export into autoescaped printable HTML."""
    safe = scrub_export_conversation(conversation)
    exported_iso = safe.exported_at.strftime("%Y-%m-%d %H:%M UTC")
    message_views: list[dict[str, Any]] = []
    for msg in safe.messages:
        if msg.role == "user":
            message_views.append(
                {
                    "role": "user",
                    "plain_text": msg.content_markdown or "Empty prompt.",
                }
            )
            continue

        body_md = format_inline_citations(msg.content_markdown, msg.citations)
        safe_fragment = render_markdown_to_safe_html(
            body_md if body_md.strip() else "*No answer content recorded.*"
        )
        conflict_headline: str | None = None
        conflict_bullets: list[str] = []
        if msg.conflict_status != "none":
            conflict_headline, conflict_bullets = extract_conflict_lines(msg.conflict_summary)
        message_views.append(
            {
                "role": "assistant",
                "question_prompt": msg.question_prompt,
                "badges": format_message_badges(msg),
                "conflict_headline": conflict_headline,
                "conflict_bullets": conflict_bullets,
                # Strictly nh3-sanitized HTML fragment marked safe under literal autoescape=True.
                "safe_html": Markup(safe_fragment),  # noqa: S704
                "transparency_line": format_transparency_line(msg),
            }
        )

    bibliography = build_bibliography_entries(safe.messages)
    template = _JINJA_ENV.get_template("report.html.j2")
    return template.render(
        title=safe.title,
        workspace_name=safe.workspace_name,
        exported_at=exported_iso,
        messages=message_views,
        bibliography=bibliography,
    )


async def _drain_stderr_tail(
    stream: asyncio.StreamReader | None,
    max_bytes: int = MAX_STDERR_BYTES,
) -> bytes:
    """Drain subprocess stderr while retaining at most the trailing ``max_bytes``."""
    if stream is None:
        return b""
    tail = bytearray()
    while True:
        chunk = await stream.read(_STDERR_READ_CHUNK)
        if not chunk:
            break
        tail.extend(chunk)
        if len(tail) > max_bytes:
            del tail[: len(tail) - max_bytes]
    return bytes(tail)


def _raise_fallback(
    reason: str,
    *,
    log_detail: str | None = None,
) -> ExportPdfFallbackRequiredError:
    if log_detail:
        logger.warning(
            "pdf_export_fallback_triggered",
            reason=reason,
            detail=redact_text(log_detail)[:400],
        )
    else:
        logger.warning("pdf_export_fallback_triggered", reason=reason)
    return ExportPdfFallbackRequiredError(details={"fallback_format": "markdown", "reason": reason})


async def _terminate_subprocess(
    proc: asyncio.subprocess.Process,
    stderr_task: asyncio.Task[bytes],
) -> None:
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
    await proc.wait()
    stderr_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await stderr_task


async def export_html_to_pdf_bytes(
    html: str,
    *,
    semaphore: asyncio.Semaphore,
    timeout_seconds: float,
    python_executable: str | None = None,
    worker_module_args: Sequence[str] = ("-m", "provena.export._weasyprint_worker"),
) -> bytes:
    """Render sanitized HTML to PDF bytes inside an isolated subprocess under ``semaphore``."""
    if timeout_seconds <= 0:
        fallback_exc = _raise_fallback("invalid_timeout")
        raise fallback_exc

    exe = python_executable or sys.executable
    async with semaphore:
        with tempfile.TemporaryDirectory(prefix="provena-pdfexp-") as tmp_dir:
            tmp_root = Path(tmp_dir)
            input_path = tmp_root / "input.html"
            output_path = tmp_root / "output.pdf"
            cache_dir = tmp_root / "cache"
            await asyncio.to_thread(cache_dir.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(input_path.write_text, html, encoding="utf-8")

            try:
                proc = await asyncio.create_subprocess_exec(
                    exe,
                    *worker_module_args,
                    str(input_path),
                    str(output_path),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    env=build_weasyprint_env(cache_dir=cache_dir),
                )
            except OSError as exc:
                fallback_exc = _raise_fallback("unavailable", log_detail=str(exc))
                raise fallback_exc from exc

            stderr_task = asyncio.create_task(_drain_stderr_tail(proc.stderr))
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout_seconds)
                stderr_tail = await stderr_task
            except TimeoutError as exc:
                await _terminate_subprocess(proc, stderr_task)
                fallback_exc = _raise_fallback("timeout")
                raise fallback_exc from exc
            except BaseException:
                await _terminate_subprocess(proc, stderr_task)
                raise

            if proc.returncode != 0:
                err_text = stderr_tail.decode("utf-8", errors="replace").strip()
                fallback_exc = _raise_fallback(
                    "subprocess_failed",
                    log_detail=f"exit={proc.returncode} stderr={err_text}",
                )
                raise fallback_exc

            if not await asyncio.to_thread(output_path.is_file):
                fallback_exc = _raise_fallback("invalid_output", log_detail="output file missing")
                raise fallback_exc

            pdf_bytes = await asyncio.to_thread(output_path.read_bytes)
            if not pdf_bytes or not pdf_bytes.startswith(_PDF_MAGIC):
                fallback_exc = _raise_fallback(
                    "invalid_output", log_detail="missing %PDF- signature"
                )
                raise fallback_exc
            return pdf_bytes


async def export_conversation_pdf(
    conversation: ExportConversationData,
    *,
    semaphore: asyncio.Semaphore,
    timeout_seconds: float,
) -> bytes:
    """Render a conversation export to PDF bytes via sanitized HTML + WeasyPrint subprocess."""
    html = await asyncio.to_thread(render_export_html, conversation)
    return await export_html_to_pdf_bytes(
        html,
        semaphore=semaphore,
        timeout_seconds=timeout_seconds,
    )


async def export_message_pdf(  # noqa: PLR0913
    message: ExportMessageData,
    *,
    workspace_name: str,
    conversation_title: str,
    semaphore: asyncio.Semaphore,
    timeout_seconds: float,
    exported_at: datetime | None = None,
) -> bytes:
    """Render a single answer export to PDF bytes via sanitized HTML + WeasyPrint subprocess."""
    data = build_message_export_data(
        message,
        workspace_name=workspace_name,
        conversation_title=conversation_title,
        exported_at=exported_at,
    )
    return await export_conversation_pdf(
        data,
        semaphore=semaphore,
        timeout_seconds=timeout_seconds,
    )
