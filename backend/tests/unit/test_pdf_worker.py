from __future__ import annotations

import asyncio
import ctypes
import gc
import sys
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from PIL import Image

from provena.core.errors import EncryptedOrCorruptedFileError, ProvenaValidationError
from provena.ingestion import pdf_worker
from provena.ingestion.pdf_worker import (
    MAX_STDERR_BYTES,
    build_worker_env,
    extract_tables_async,
    inspect_pdf_async,
    inspect_pdf_batched,
    probe_pdf_async,
    render_pdf_pages_async,
    run_pdf_command,
)
from tests.unit._pdf_factory import (
    FormFontSpec,
    ImageSpec,
    PageSpec,
    TableSpec,
    build_synthetic_pdf,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _get_rss_bytes() -> int:
    """Measure current process resident set size using pure stdlib (no psutil)."""
    if sys.platform == "win32":

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        handle = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        assert ok != 0
        return int(counters.WorkingSetSize)

    import resource  # noqa: PLC0415

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(usage * (1 if sys.platform == "darwin" else 1024))


class TestProbeAndInspect:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", ["subprocess", "locked"])
    async def test_probe_reads_page_count_and_metadata(self, tmp_path: Path, mode: str) -> None:
        pdf_path = tmp_path / "meta.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf(
                [PageSpec()],
                creation_date="D:20250115120000+06'00'",
                title="BRPD Circular 14",
            )
        )
        sem = asyncio.Semaphore(1)
        result = await probe_pdf_async(pdf_path, semaphore=sem, isolation_mode=mode)  # type: ignore[arg-type]
        assert result.page_count == 1
        assert result.metadata["creation_date"] == "D:20250115120000+06'00'"
        assert result.metadata["title"] == "BRPD Circular 14"
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_probe_rejects_corrupt_and_exceeds_max_total_pages(self, tmp_path: Path) -> None:
        sem = asyncio.Semaphore(1)
        bad = tmp_path / "bad.pdf"
        bad.write_bytes(b"%PDF-1.4\nnot valid")
        with pytest.raises(EncryptedOrCorruptedFileError):
            await probe_pdf_async(bad, semaphore=sem, isolation_mode="subprocess")
        assert not sem.locked()

        multi = tmp_path / "five.pdf"
        multi.write_bytes(build_synthetic_pdf([PageSpec() for _ in range(5)]))
        with pytest.raises(ProvenaValidationError) as exc_info:
            await probe_pdf_async(
                multi, semaphore=sem, isolation_mode="subprocess", max_total_pages=3
            )
        assert exc_info.value.details == {"page_count": 5, "max_total_pages": 3}
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_inspect_extracts_fonts_including_form_xobjects_and_image_coverage(
        self, tmp_path: Path
    ) -> None:
        pdf_path = tmp_path / "rich.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf(
                [
                    PageSpec(
                        form_fonts=(
                            FormFontSpec(x=40, y=500, text="evsjv", base_font="SutonnyMJ"),
                        ),
                        images=(ImageSpec(x=0, y=0, width=612, height=792),),
                        path_count=5,
                    ),
                    PageSpec(),  # Blank page
                ]
            )
        )
        sem = asyncio.Semaphore(1)
        inspections = await inspect_pdf_async(pdf_path, semaphore=sem, isolation_mode="subprocess")
        assert len(inspections) == 2

        p1, p2 = inspections
        assert p1.page_number == 1
        assert any("SutonnyMJ" in fn for fn in p1.font_names)
        assert p1.image_count == 1
        assert p1.image_coverage_ratio >= 0.95
        assert p1.path_count >= 5
        assert p1.ink_variance > 50.0

        assert p2.page_number == 2
        assert p2.non_ws_char_count == 0
        assert p2.image_coverage_ratio == 0.0
        assert p2.ink_variance < 1.0
        assert p2.ink_non_white_ratio < 0.001

    @pytest.mark.asyncio
    async def test_inspect_validates_out_of_range_page_numbers(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "two.pdf"
        pdf_path.write_bytes(build_synthetic_pdf([PageSpec(), PageSpec()]))
        sem = asyncio.Semaphore(1)
        with pytest.raises(ProvenaValidationError):
            await inspect_pdf_async(pdf_path, pages=[1, 3], semaphore=sem)
        with pytest.raises(ProvenaValidationError):
            await inspect_pdf_async(pdf_path, pages=[0], semaphore=sem)


class TestExtractTablesAndRender:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", ["subprocess", "locked"])
    async def test_extract_tables_returns_rows_and_flushes_cache(
        self, tmp_path: Path, mode: str
    ) -> None:
        pdf_path = tmp_path / "table.pdf"
        pdf_path.write_bytes(
            build_synthetic_pdf(
                [
                    PageSpec(
                        tables=(
                            TableSpec(
                                x=50,
                                top_y=700,
                                col_widths=(150, 120, 120),
                                row_height=24,
                                rows=(
                                    ("Segment", "Min Rate", "Max Rate"),
                                    ("SME Manufacturing", "9.0%", "11.5%"),
                                    ("Women Owned", "5.0%", "7.0%"),
                                ),
                            ),
                        )
                    )
                ]
            )
        )
        sem = asyncio.Semaphore(1)
        flush_calls = 0
        orig_flush = pdf_worker._flush_pdfplumber_page  # noqa: SLF001

        def _counting_flush(page: object) -> None:
            nonlocal flush_calls
            flush_calls += 1
            orig_flush(page)

        with patch.object(pdf_worker, "_flush_pdfplumber_page", side_effect=_counting_flush):
            pages = await extract_tables_async(
                pdf_path,
                pages=[1],
                semaphore=sem,
                isolation_mode=mode,  # type: ignore[arg-type]
            )

        assert len(pages) == 1
        assert len(pages[0].tables) == 1
        tbl = pages[0].tables[0]
        assert tbl.column_count == 3
        assert tbl.header_row == ("Segment", "Min Rate", "Max Rate")
        assert tbl.rows[1] == ("SME Manufacturing", "9.0%", "11.5%")
        if mode == "locked":
            assert flush_calls == 1

    @pytest.mark.asyncio
    async def test_render_scales_within_max_dim_px(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "render.pdf"
        pdf_path.write_bytes(build_synthetic_pdf([PageSpec(width=612, height=792)]))
        out_dir = tmp_path / "renders"
        out_dir.mkdir()
        sem = asyncio.Semaphore(1)

        png_pages = await render_pdf_pages_async(
            pdf_path,
            pages=[1],
            output_dir=out_dir,
            max_dim_px=600,
            image_format="png",
            semaphore=sem,
        )
        assert len(png_pages) == 1
        assert png_pages[0].mime_type == "image/png"
        assert max(png_pages[0].width, png_pages[0].height) <= 600
        with Image.open(png_pages[0].path) as img:
            assert img.size == (png_pages[0].width, png_pages[0].height)

        webp_pages = await render_pdf_pages_async(
            pdf_path,
            pages=[1],
            output_dir=out_dir,
            max_dim_px=512,
            image_format="webp",
            semaphore=sem,
        )
        assert webp_pages[0].mime_type == "image/webp"
        assert max(webp_pages[0].width, webp_pages[0].height) <= 512


class TestIsolationSecurityAndFlatMemory:
    def test_build_worker_env_excludes_backend_secrets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://secret")
        monkeypatch.setenv("BYOK_KEK_KEYS", '{"v1":"secret"}')
        monkeypatch.setenv("ASSET_URL_SIGNING_KEY", "secret-signing-key")
        monkeypatch.setenv("SYSTEM_GEMINI_API_KEY", "AIza-secret")
        monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "s3-secret")
        monkeypatch.setenv("REDIS_URL", "redis://secret")
        monkeypatch.setenv("TURNSTILE_SECRET_KEY", "turnstile-secret")
        monkeypatch.setenv("INTERNAL_WAKEUP_TOKEN", "wakeup-secret")

        env = build_worker_env()
        for key in (
            "DATABASE_URL",
            "BYOK_KEK_KEYS",
            "ASSET_URL_SIGNING_KEY",
            "SYSTEM_GEMINI_API_KEY",
            "S3_SECRET_ACCESS_KEY",
            "REDIS_URL",
            "TURNSTILE_SECRET_KEY",
            "INTERNAL_WAKEUP_TOKEN",
        ):
            assert key not in env
        assert env["PYTHONUTF8"] == "1"
        assert MAX_STDERR_BYTES == 8192

    @pytest.mark.asyncio
    async def test_concurrent_subprocess_calls_serialize_on_semaphore(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "concurrent.pdf"
        pdf_path.write_bytes(build_synthetic_pdf([PageSpec(tables=())]))
        sem = asyncio.Semaphore(1)
        active = 0
        max_active = 0

        async def _guarded_probe() -> int:
            nonlocal active, max_active
            orig_exec = asyncio.create_subprocess_exec

            async def _spy(*args: object, **kwargs: object) -> asyncio.subprocess.Process:
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                try:
                    return await orig_exec(*args, **kwargs)  # type: ignore[arg-type]
                finally:
                    await asyncio.sleep(0)

            res = await probe_pdf_async(pdf_path, semaphore=sem, isolation_mode="subprocess")
            active_now = sem._value  # noqa: SLF001
            assert active_now in {0, 1}
            _ = _spy
            return res.page_count

        # Spy at run_pdf_command level to verify strict mutual exclusion.
        in_flight = 0
        peak = 0
        orig_sub = pdf_worker._run_in_subprocess  # noqa: SLF001

        async def _spy_sub(
            payload: dict[str, object], *, timeout_seconds: float
        ) -> dict[str, object]:
            nonlocal in_flight, peak
            in_flight += 1
            peak = max(peak, in_flight)
            try:
                return await orig_sub(payload, timeout_seconds=timeout_seconds)
            finally:
                in_flight -= 1

        with patch.object(pdf_worker, "_run_in_subprocess", side_effect=_spy_sub):
            results = await asyncio.gather(*(_guarded_probe() for _ in range(6)))

        assert results == [1] * 6
        assert peak == 1
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_timeout_kills_child_and_releases_semaphore(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "ok.pdf"
        pdf_path.write_bytes(build_synthetic_pdf([PageSpec()]))
        sem = asyncio.Semaphore(1)

        with (
            patch.object(
                pdf_worker,
                "_subprocess_module_args",
                return_value=(
                    "-c",
                    "import time; time.sleep(10)",
                ),
            ),
            pytest.raises(TimeoutError),
        ):
            await run_pdf_command(
                {"protocol_version": 1, "command": "probe", "pdf_path": str(pdf_path)},
                semaphore=sem,
                isolation_mode="subprocess",
                timeout_seconds=0.3,
            )
        assert not sem.locked()

    @pytest.mark.asyncio
    async def test_60_page_digital_pdf_keeps_parent_memory_flat(self, tmp_path: Path) -> None:
        pages: list[PageSpec] = [
            PageSpec(
                tables=(
                    TableSpec(
                        x=50,
                        top_y=700,
                        col_widths=(160, 120, 120),
                        row_height=22,
                        rows=(
                            ("Account", "Opening", "Closing"),
                            (f"ACC-{i:03d}", "1000.00", "1250.50"),
                            (f"BRPD-{i:03d}", "2000.00", "2100.00"),
                        ),
                    ),
                )
            )
            for i in range(1, 61)
        ]
        pdf_path = tmp_path / "sixty_pages.pdf"
        pdf_path.write_bytes(build_synthetic_pdf(pages))
        sem = asyncio.Semaphore(1)

        # Warm up imports once before baseline RSS snapshot.
        await probe_pdf_async(pdf_path, semaphore=sem, isolation_mode="subprocess")
        gc.collect()
        rss_before = _get_rss_bytes()

        inspected = await inspect_pdf_batched(
            pdf_path,
            semaphore=sem,
            batch_size=10,
            isolation_mode="subprocess",
            max_total_pages=100,
        )
        assert len(inspected) == 60
        for start in range(1, 61, 10):
            batch = list(range(start, start + 10))
            extracted = await extract_tables_async(
                pdf_path, pages=batch, semaphore=sem, isolation_mode="subprocess"
            )
            assert len(extracted) == 10
            assert all(len(p.tables) == 1 for p in extracted)

        gc.collect()
        rss_after = _get_rss_bytes()
        growth_mb = (rss_after - rss_before) / (1024 * 1024)
        assert growth_mb < 35.0, f"Parent RSS grew by {growth_mb:.1f} MB across 60 pages"
