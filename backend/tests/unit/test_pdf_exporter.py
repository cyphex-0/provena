from __future__ import annotations

import asyncio
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from provena.core.errors import ExportPdfFallbackRequiredError
from provena.core.logging import registered_secret
from provena.export._weasyprint_worker import deny_all_urls
from provena.export.markdown_exporter import (
    ExportCitationData,
    ExportConversationData,
    ExportMessageData,
)
from provena.export.pdf_exporter import (
    build_weasyprint_env,
    export_html_to_pdf_bytes,
    render_export_html,
    render_markdown_to_safe_html,
)


def _sample_conv(
    *,
    title: str = "Report",
    content: str = "Hello **world**",
) -> ExportConversationData:
    return ExportConversationData(
        id=uuid4(),
        title=title,
        workspace_name="Banking WS",
        exported_at=datetime(2026, 12, 25, 14, 0, tzinfo=UTC),
        messages=(
            ExportMessageData(
                id=uuid4(),
                role="assistant",
                content_markdown=content,
                status="complete",
                confidence="high",
                cross_checked_doc_count=2,
                conflict_status="update_detected",
                conflict_summary={"summary": '<script>alert("xss")</script> updated value'},
                abstained=False,
                is_cached_demo=False,
                pipeline_mode="provena",
                provider_id="gemini",
                model_id="test-model",
                latency_ms=350,
                input_tokens=100,
                output_tokens=50,
                estimated_cost_usd=None,
                citations=(
                    ExportCitationData(
                        citation_key="c1",
                        document_id=uuid4(),
                        document_filename="<img src=x onerror=alert(1)>Policy.pdf",
                        primary_page=1,
                        page_numbers=(1,),
                        section_heading="Rates",
                        excerpt="Excerpt",
                        low_ocr_confidence=False,
                        document_year=2025,
                        extraction_modes=("digital",),
                    ),
                ),
                created_at=datetime(2026, 12, 25, 13, 55, tzinfo=UTC),
                question_prompt="<svg onload=alert(1)>বাংলাদেশ ব্যাংক নীতিমালা",
            ),
        ),
    )


@pytest.mark.unit
def test_render_markdown_to_safe_html_sanitizes_dangerous_markup() -> None:
    md = (
        "# বাংলাদেশ ব্যাংক\n\n"
        "| Col A | Col B |\n| :--- | :--- |\n| 1 | 2 |\n\n"
        '<script>alert("boom")</script>\n'
        '<img src="file:///etc/passwd" alt="secret">\n'
        '<img src="http://127.0.0.1:8080/internal.png">\n'
        "<svg onload=alert(1)></svg>\n"
        '<iframe src="https://evil.example"></iframe>\n'
        "<style>body { background: url(file:///etc/hosts); }</style>\n"
        '<a href="javascript:alert(1)" onclick="evil()">bad html</a>\n'
        "[bad md](javascript:alert(1))\n"
        "[good md](https://example.com)\n"
    )
    html = render_markdown_to_safe_html(md)

    assert "বাংলাদেশ ব্যাংক" in html
    assert "<table>" in html
    assert "<script" not in html.lower()
    assert "<img" not in html.lower()
    assert "<svg" not in html.lower()
    assert "<iframe" not in html.lower()
    assert "<style" not in html.lower()
    assert '<a href="javascript:' not in html.lower()
    assert "style=" not in html.lower()
    assert 'href="https://example.com"' in html


@pytest.mark.unit
def test_render_export_html_autoescapes_j2_fields_and_redacts_secrets() -> None:
    secret_val = "sk-proj1234567890abcdefghijklmnop"  # noqa: S105
    runtime_val = "runtime-pdf-secret-00112233"
    conv = _sample_conv(
        title='<script>alert("title")</script> Audit ' + secret_val,
        content=f"Text with {runtime_val} and **বাংলাদেশ ব্যাংক যুক্তাক্ষর** [[c1]]",
    )
    with registered_secret(runtime_val):
        html = render_export_html(conv)

    assert "Noto Sans Bengali" in html
    assert "বাংলাদেশ ব্যাংক যুক্তাক্ষর" in html
    assert "<script>" not in html
    assert "&lt;script&gt;alert" in html
    assert "<img src=x" not in html
    assert "&lt;img src=x" in html
    assert "<svg onload=" not in html
    assert secret_val not in html
    assert runtime_val not in html
    assert "[REDACTED]" in html


@pytest.mark.unit
def test_build_weasyprint_env_strips_secrets() -> None:
    fake_env = {
        "PATH": "/usr/bin",
        "HOME": "/tmp",  # noqa: S108
        "XDG_CACHE_HOME": "/tmp/.cache",  # noqa: S108
        "FONTCONFIG_PATH": "/etc/fonts",
        "DATABASE_URL": "postgresql://secret",
        "BYOK_KEK_KEYS": '{"v1":"secret"}',
        "ASSET_URL_SIGNING_KEY": "secret-key",
        "SYSTEM_GEMINI_API_KEY": "AIzaSecret",
        "S3_SECRET_ACCESS_KEY": "s3secret",
    }
    with patch.dict("os.environ", fake_env, clear=True):
        env = build_weasyprint_env()

    assert env["PATH"] == "/usr/bin"
    assert env["HOME"] == "/tmp"  # noqa: S108
    assert env["XDG_CACHE_HOME"] == "/tmp/.cache"  # noqa: S108
    assert env["FONTCONFIG_PATH"] == "/etc/fonts"
    for forbidden in (
        "DATABASE_URL",
        "BYOK_KEK_KEYS",
        "ASSET_URL_SIGNING_KEY",
        "SYSTEM_GEMINI_API_KEY",
        "S3_SECRET_ACCESS_KEY",
    ):
        assert forbidden not in env


@pytest.mark.unit
def test_deny_all_urls_rejects_every_scheme_fail_closed() -> None:
    for blocked in (
        "file:///etc/passwd",
        "http://127.0.0.1:8000/secret",
        "https://example.com/pixel.png",
        "ftp://example.com/a",
        "data:text/plain;base64,SGVsbG8=",
        "/etc/shadow",
        "../secret.env",
        "",
    ):
        with pytest.raises(ValueError, match="blocked"):
            deny_all_urls(blocked)


@pytest.mark.unit
async def test_export_html_to_pdf_bytes_serializes_under_semaphore() -> None:
    lock = threading.Lock()
    active = 0
    max_active = 0
    captured_cmds: list[tuple[str, ...]] = []

    class _FakeProc:
        def __init__(self, out_path: Path) -> None:
            self.returncode: int | None = 0
            self.stderr = _EmptyStream()
            self._out_path = out_path

        async def wait(self) -> int:
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.05)
                self._out_path.write_bytes(b"%PDF-1.7\n%mock-pdf\n%%EOF\n")
                self.returncode = 0
                return 0
            finally:
                with lock:
                    active -= 1

        def kill(self) -> None:
            self.returncode = -9

    class _EmptyStream:
        async def read(self, _n: int) -> bytes:
            return b""

    async def _fake_exec(*args: str, **_kwargs: object) -> _FakeProc:
        captured_cmds.append(args)
        return _FakeProc(Path(args[-1]))

    sem = asyncio.Semaphore(1)
    with patch("provena.export.pdf_exporter.asyncio.create_subprocess_exec", _fake_exec):
        res1, res2 = await asyncio.gather(
            export_html_to_pdf_bytes(
                "<html><body>A</body></html>", semaphore=sem, timeout_seconds=5
            ),
            export_html_to_pdf_bytes(
                "<html><body>B</body></html>", semaphore=sem, timeout_seconds=5
            ),
        )

    assert res1.startswith(b"%PDF-")
    assert res2.startswith(b"%PDF-")
    assert max_active == 1
    assert captured_cmds[0][0:3] == (sys.executable, "-m", "provena.export._weasyprint_worker")


@pytest.mark.unit
async def test_export_html_to_pdf_bytes_timeout_kills_real_subprocess_and_falls_back() -> None:
    sem = asyncio.Semaphore(1)
    with pytest.raises(ExportPdfFallbackRequiredError) as exc_info:
        await export_html_to_pdf_bytes(
            "<html><body>timeout</body></html>",
            semaphore=sem,
            timeout_seconds=0.25,
            worker_module_args=("-c", "import time; time.sleep(10)"),
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.details == {"fallback_format": "markdown", "reason": "timeout"}
    # Semaphore must be released cleanly after timeout.
    assert not sem.locked()


@pytest.mark.unit
async def test_export_html_to_pdf_bytes_rejects_nonzero_empty_and_invalid_pdf() -> None:
    sem = asyncio.Semaphore(1)

    with pytest.raises(ExportPdfFallbackRequiredError) as fail_exc:
        await export_html_to_pdf_bytes(
            "<html><body>fail</body></html>",
            semaphore=sem,
            timeout_seconds=5.0,
            worker_module_args=("-c", "import sys; sys.stderr.write('oom'); sys.exit(2)"),
        )
    assert fail_exc.value.details == {"fallback_format": "markdown", "reason": "subprocess_failed"}

    with pytest.raises(ExportPdfFallbackRequiredError) as empty_exc:
        await export_html_to_pdf_bytes(
            "<html><body>empty</body></html>",
            semaphore=sem,
            timeout_seconds=5.0,
            worker_module_args=("-c", "pass"),
        )
    assert empty_exc.value.details == {"fallback_format": "markdown", "reason": "invalid_output"}

    with pytest.raises(ExportPdfFallbackRequiredError) as bad_exc:
        await export_html_to_pdf_bytes(
            "<html><body>bad</body></html>",
            semaphore=sem,
            timeout_seconds=5.0,
            worker_module_args=(
                "-c",
                "import sys; from pathlib import Path; Path(sys.argv[-1]).write_bytes(b'NOTPDF')",
            ),
        )
    assert bad_exc.value.details == {"fallback_format": "markdown", "reason": "invalid_output"}
