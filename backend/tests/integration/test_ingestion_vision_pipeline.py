from __future__ import annotations

import asyncio
import base64
import io
import json
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from PIL import Image, ImageDraw
from sqlalchemy import delete, select

from provena.auth.service import Principal
from provena.core.config import Settings
from provena.core.security import ByokKeyring
from provena.db.models.document import Document, DocumentAsset, DocumentPage
from provena.db.models.identity import User, UserSession
from provena.db.models.provider import (
    FallbackPriority,
    ProviderCooldown,
    ProviderCredential,
    ProviderUsageEvent,
    RoutingConfig,
)
from provena.db.models.workspace import Workspace
from provena.db.session import create_session_factory
from provena.ingestion.vision_parser import (
    VisionPageInput,
    has_active_byok_vision_credential,
    parse_vision_pages,
)
from provena.providers.catalog import load_catalog_service
from provena.providers.credentials import CredentialOwner, upsert_credential
from provena.providers.router import ModelRouter
from provena.storage.local import LocalObjectStorage
from tests.unit._pdf_factory import ImageSpec, PageSpec, build_synthetic_pdf

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

    from provena.providers.adapters.base import FailoverEvent

pytestmark = pytest.mark.integration


def _make_settings(  # noqa: PLR0913
    *,
    db_url: str,
    storage_dir: Path,
    max_vision_pages: int = 40,
    pacing_ms: int = 50,
    gemini_key: str | None = "fake-sys-gemini-key-1234",
    openrouter_key: str | None = "fake-sys-openrouter-key-1234",
) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL=db_url,
        DATABASE_URL_DIRECT=db_url,
        DB_POOL_MODE="pgbouncer",
        DB_SSL_MODE="disable",
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH=str(storage_dir),
        ASSET_URL_SIGNING_KEY="a" * 32,
        BYOK_KEK_KEYS=json.dumps({"v1": base64.b64encode(secrets.token_bytes(32)).decode("ascii")}),
        BYOK_ACTIVE_KEK_VERSION="v1",
        BYOK_FINGERPRINT_KEY="f" * 32,
        MAX_VISION_PAGES_PER_JOB=max_vision_pages,
        VISION_MAX_IMAGE_DIM_PX=1600,
        VISION_RPM_PACING_MS=pacing_ms,
        SYSTEM_GEMINI_API_KEY=gemini_key,
        SYSTEM_OPENROUTER_API_KEY=openrouter_key,
        SYSTEM_GROQ_API_KEY=None,
    )


def _make_sharp_png(width: int = 320, height: int = 240) -> bytes:
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(20, height - 20, 24):
        draw.line((20, y, width - 20, y), fill=(0, 0, 0), width=2)
    draw.rectangle((40, 50, 280, 190), outline=(0, 0, 0), fill=(210, 40, 40))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _cleanup(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    async with factory() as session, session.begin():
        await session.execute(delete(ProviderUsageEvent))
        await session.execute(delete(ProviderCooldown))
        await session.execute(delete(FallbackPriority))
        await session.execute(delete(RoutingConfig))
        await session.execute(delete(ProviderCredential))
        await session.execute(delete(DocumentAsset))
        await session.execute(delete(DocumentPage))
        await session.execute(delete(Document))
        await session.execute(delete(Workspace))
        await session.execute(delete(UserSession))
        await session.execute(delete(User))


async def _seed_doc(engine: AsyncEngine) -> tuple[UUID, UUID, UUID]:
    factory = create_session_factory(engine)
    user_id = uuid4()
    ws_id = uuid4()
    doc_id = uuid4()
    async with factory() as session, session.begin():
        session.add(
            User(
                id=user_id,
                email=f"vision-{user_id}@example.test",
                password_hash="not-used",  # noqa: S106
            )
        )
        await session.flush()
        session.add(Workspace(id=ws_id, owner_user_id=user_id, name="Vision Test WS"))
        await session.flush()
        session.add(
            Document(
                id=doc_id,
                workspace_id=ws_id,
                filename="scan.pdf",
                sanitized_filename="scan.pdf",
                content_sha256="a" * 64,
                mime_type="application/pdf",
                doc_type="scanned",
                size_bytes=1234,
                page_count=1,
                status="processing",
                original_storage_key=f"workspaces/{ws_id}/documents/{doc_id}/scan.pdf",
            )
        )
    return user_id, ws_id, doc_id


def _vision_json(
    *,
    markdown: str = "| Circular | Limit |\n| --- | --- |\n| BRPD-14 | BDT 75 lakh |",
    visuals: list[dict[str, Any]] | None = None,
) -> str:
    return json.dumps(
        {
            "markdown_content": markdown,
            "has_tables": True,
            "visuals": visuals or [],
            "self_legibility": "high",
            "legibility_notes": None,
        },
        ensure_ascii=False,
    )


def _gemini_ok(payload_text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"parts": [{"text": payload_text}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {"promptTokenCount": 80, "candidatesTokenCount": 60},
        },
    )


def _openai_ok(payload_text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": payload_text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 70},
        },
    )


async def test_pdf_render_crop_storage_db_and_429_failover_with_semaphore_check(  # noqa: PLR0915
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    user_id, ws_id, doc_id = await _seed_doc(db_engine)
    settings = _make_settings(db_url=str(db_engine.url), storage_dir=tmp_path / "storage")
    storage = LocalObjectStorage(tmp_path / "storage")
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    factory = create_session_factory(db_engine)
    router = ModelRouter(
        session_factory=factory,
        settings=settings,
        catalog=catalog,
        keyring=keyring,
        clock=lambda: datetime(2026, 12, 24, 12, 0, 0, tzinfo=UTC),
    )

    # Build a 1-page synthetic scanned PDF rendered via real pdf_worker subprocess.
    scan_png = _make_sharp_png(300, 220)
    pdf_path = tmp_path / "scan.pdf"
    pdf_path.write_bytes(
        build_synthetic_pdf([PageSpec(images=(ImageSpec(x=20, y=40, width=560, height=700),))])
    )
    assert scan_png.startswith(b"\x89PNG")

    sem = asyncio.Semaphore(1)
    http_sem_locked: list[bool] = []
    failovers: list[FailoverEvent] = []
    extraction = _vision_json(
        markdown=(
            "বাংলাদেশ ব্যাংক **BRPD-14**\n\n| Sector | Limit |\n| --- | --- |\n| SME | BDT 75 lakh |"
        ),
        visuals=[
            {
                "asset_type": "chart_crop",
                "title": "Rate Trend",
                "caption": "2023 vs 2025",
                "axes": {"x_label": "Year", "y_label": "Rate", "units": "%"},
                "series_labels": ["Standard"],
                "trends": "Upward trend",
                "key_data_points": ["11.50%", "12.25%"],
                "bbox": {"x_min": 0.1, "y_min": 0.2, "x_max": 0.9, "y_max": 0.8},
            },
            {
                "asset_type": "diagram_crop",
                "title": "Invalid BBox",
                "caption": "Skip",
                "axes": None,
                "series_labels": [],
                "trends": "",
                "key_data_points": [],
                "bbox": {"x_min": -0.2, "y_min": 0.2, "x_max": 0.8, "y_max": 0.8},
            },
        ],
    )

    with respx.mock(assert_all_called=True) as mock:
        gemini_route = mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(side_effect=lambda _req: http_sem_locked.append(sem.locked()) or httpx.Response(429))
        backup_route = mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            side_effect=lambda _req: http_sem_locked.append(sem.locked()) or _openai_ok(extraction)
        )

        principal = Principal(
            session_id=uuid4(),
            user_id=user_id,
            email=f"vision-{user_id}@example.test",
            is_anonymous=False,
            expires_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
        )
        batch = await parse_vision_pages(
            [VisionPageInput(page_number=1, triage_reason="scanned_image", pdf_path=pdf_path)],
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
            principal=principal,
            on_failover=failovers.append,
        )

    assert gemini_route.call_count == 1
    assert backup_route.call_count == 1
    assert http_sem_locked == [False, False]
    assert len(failovers) == 1
    assert failovers[0].from_provider == "gemini"
    assert failovers[0].to_provider == "openrouter"
    assert failovers[0].reason_code == "rate_limited"
    assert batch.ready_count == 1
    assert batch.total_crops_saved == 1
    assert batch.skipped_bbox_count == 1

    async with factory() as session:
        page_row = (
            await session.execute(
                select(DocumentPage).where(
                    DocumentPage.document_id == doc_id, DocumentPage.page_number == 1
                )
            )
        ).scalar_one()
        assert page_row.status == "ready"
        assert page_row.extraction_mode == "vision"
        assert page_row.triage_reason == "scanned_image"
        assert page_row.has_tables is True
        assert page_row.has_charts is True
        assert page_row.render_storage_key is not None
        assert await storage.head(page_row.render_storage_key) is not None
        assert page_row.attempt_count == 1

        assets = (
            (
                await session.execute(
                    select(DocumentAsset).where(DocumentAsset.document_id == doc_id)
                )
            )
            .scalars()
            .all()
        )
        crop_assets = [a for a in assets if a.asset_type == "chart_crop"]
        render_assets = [a for a in assets if a.asset_type == "page_render"]
        assert len(crop_assets) == 1
        assert len(render_assets) == 1
        assert crop_assets[0].mime_type == "image/png"
        assert f"provena-asset:{crop_assets[0].id}" in page_row.markdown_content
        assert crop_assets[0].crop_bbox_json is not None
        assert crop_assets[0].crop_bbox_json["coord_space"] == "normalized_0_1"
        assert await storage.head(crop_assets[0].storage_key) is not None
        assert render_assets[0].storage_key == page_row.render_storage_key

        cooldowns = (await session.execute(select(ProviderCooldown))).scalars().all()
        assert len(cooldowns) == 1
        assert cooldowns[0].provider_id == "gemini"


async def test_retry_replaces_stale_crops_post_commit_and_keeps_page_render(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    _user_id, ws_id, doc_id = await _seed_doc(db_engine)
    settings = _make_settings(
        db_url=str(db_engine.url), storage_dir=tmp_path / "storage", openrouter_key=None
    )
    storage = LocalObjectStorage(tmp_path / "storage")
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    factory = create_session_factory(db_engine)
    router = ModelRouter(
        session_factory=factory, settings=settings, catalog=catalog, keyring=keyring
    )
    img_bytes = _make_sharp_png()
    sem = asyncio.Semaphore(1)

    extraction_v1 = _vision_json(
        markdown="Run 1",
        visuals=[
            {
                "asset_type": "chart_crop",
                "title": "Chart V1",
                "caption": "V1",
                "axes": None,
                "series_labels": [],
                "trends": "",
                "key_data_points": [],
                "bbox": {"x_min": 0.1, "y_min": 0.1, "x_max": 0.5, "y_max": 0.5},
            }
        ],
    )
    extraction_v2 = _vision_json(
        markdown="Run 2",
        visuals=[
            {
                "asset_type": "diagram_crop",
                "title": "Diagram V2",
                "caption": "V2",
                "axes": None,
                "series_labels": [],
                "trends": "",
                "key_data_points": [],
                "bbox": {"x_min": 0.4, "y_min": 0.4, "x_max": 0.9, "y_max": 0.9},
            }
        ],
    )

    with respx.mock(assert_all_called=True) as mock:
        mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(side_effect=[_gemini_ok(extraction_v1), _gemini_ok(extraction_v2)])

        b1 = await parse_vision_pages(
            [VisionPageInput(page_number=1, image_bytes=img_bytes)],
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
        )
        old_crop = b1.pages[0].assets[0]
        render_key_v1 = b1.pages[0].render_storage_key
        assert render_key_v1 is not None

        b2 = await parse_vision_pages(
            [VisionPageInput(page_number=1, image_bytes=img_bytes)],
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
        )

    assert b2.pages[0].status == "ready"
    new_crop = b2.pages[0].assets[0]
    assert new_crop.id != old_crop.id
    assert b2.pages[0].render_storage_key == render_key_v1
    # Old crop file deleted post-commit; page_render untouched; new crop exists.
    assert await storage.head(old_crop.storage_key) is None
    assert await storage.head(new_crop.storage_key) is not None
    assert await storage.head(render_key_v1) is not None

    async with factory() as session:
        assets = (
            (
                await session.execute(
                    select(DocumentAsset).where(DocumentAsset.document_id == doc_id)
                )
            )
            .scalars()
            .all()
        )
        assert {a.asset_type for a in assets} == {"page_render", "diagram_crop"}
        assert len(assets) == 2
        page_row = (
            await session.execute(
                select(DocumentPage).where(
                    DocumentPage.document_id == doc_id, DocumentPage.page_number == 1
                )
            )
        ).scalar_one()
        assert page_row.attempt_count == 2
        assert page_row.render_storage_key == render_key_v1


async def test_30_page_partial_failure_quota_cap_and_byok_bypass_db(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    user_id, ws_id, doc_id = await _seed_doc(db_engine)
    settings = _make_settings(
        db_url=str(db_engine.url),
        storage_dir=tmp_path / "storage",
        max_vision_pages=3,
        pacing_ms=20,
        openrouter_key=None,
    )
    storage = LocalObjectStorage(tmp_path / "storage")
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    factory = create_session_factory(db_engine)
    router = ModelRouter(
        session_factory=factory, settings=settings, catalog=catalog, keyring=keyring
    )
    principal = Principal(
        session_id=uuid4(),
        user_id=user_id,
        email=f"vision-{user_id}@example.test",
        is_anonymous=False,
        expires_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
    )
    img_bytes = _make_sharp_png(100, 100)
    sem = asyncio.Semaphore(1)
    sleep_sem_locked: list[bool] = []

    async def _sleep_spy(_sec: float) -> None:
        sleep_sem_locked.append(sem.locked())

    # Without BYOK credential, bypass_vision_limit=True MUST NOT bypass cap!
    assert await has_active_byok_vision_credential(factory, principal, catalog) is False
    pages_5 = [VisionPageInput(page_number=n, image_bytes=img_bytes) for n in range(1, 6)]
    with respx.mock(assert_all_called=True) as mock:
        mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(return_value=_gemini_ok(_vision_json()))
        capped = await parse_vision_pages(
            pages_5,
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
            principal=principal,
            bypass_vision_limit=True,
            sleep_fn=_sleep_spy,
        )

    assert capped.ready_count == 3
    assert capped.pending_vision_limit_count == 2
    assert sleep_sem_locked == [False, False]
    async with factory() as session:
        pending_rows = (
            (
                await session.execute(
                    select(DocumentPage)
                    .where(
                        DocumentPage.document_id == doc_id,
                        DocumentPage.status == "pending_vision_limit",
                    )
                    .order_by(DocumentPage.page_number.asc())
                )
            )
            .scalars()
            .all()
        )
        assert [r.page_number for r in pending_rows] == [4, 5]
        assert all(r.attempt_count == 0 for r in pending_rows)

    # Save an active BYOK Vision credential -> bypass is now authorized!
    async with factory() as session:
        await upsert_credential(
            session,
            keyring=keyring,
            catalog=catalog,
            settings=settings,
            owner=CredentialOwner(owner_type="user", owner_id=user_id),
            provider_id="gemini",
            api_key="AIzaSyFakeByokVisionKey1234567890",
            custom_base_url=None,
            is_active=True,
            data_collection_deny=False,
        )
    assert await has_active_byok_vision_credential(factory, principal, catalog) is True

    with respx.mock(assert_all_called=True) as mock:
        mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(return_value=_gemini_ok(_vision_json()))
        unlimited = await parse_vision_pages(
            pages_5,
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
            principal=principal,
            bypass_vision_limit=True,
            sleep_fn=AsyncMock(),
        )
    assert unlimited.ready_count == 5
    assert unlimited.pending_vision_limit_count == 0


async def test_30_page_db_partial_failure_on_page_18_and_post_commit_delete_resilience(
    db_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await _cleanup(db_engine)
    _user_id, ws_id, doc_id = await _seed_doc(db_engine)
    settings = _make_settings(
        db_url=str(db_engine.url),
        storage_dir=tmp_path / "storage",
        max_vision_pages=40,
        pacing_ms=0,
        openrouter_key=None,
    )
    storage = LocalObjectStorage(tmp_path / "storage")
    catalog = load_catalog_service(settings)
    keyring = ByokKeyring.from_settings(settings)
    factory = create_session_factory(db_engine)
    router = ModelRouter(
        session_factory=factory, settings=settings, catalog=catalog, keyring=keyring
    )
    img_bytes = _make_sharp_png(100, 100)
    sem = asyncio.Semaphore(1)
    pages_30 = [VisionPageInput(page_number=n, image_bytes=img_bytes) for n in range(1, 31)]
    call_idx = 0

    def _route_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 18:
            # HTTP 400 triggers non-retryable ProviderCallError on p.18 without poisoning p.19-30.
            return httpx.Response(400)
        return _gemini_ok(_vision_json(markdown=f"Page {call_idx} BRPD-14"))

    with respx.mock(assert_all_called=True) as mock:
        mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(side_effect=_route_handler)
        batch = await parse_vision_pages(
            pages_30,
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
            persist_page_render=False,
        )

    assert batch.ready_count == 29
    assert batch.failed_count == 1
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(DocumentPage)
                    .where(DocumentPage.document_id == doc_id)
                    .order_by(DocumentPage.page_number.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 30
        failed = [r for r in rows if r.status == "failed"]
        assert [r.page_number for r in failed] == [18]
        assert failed[0].attempt_count == 1
        assert failed[0].last_error is not None
        assert all(r.status == "ready" for r in rows if r.page_number != 18)

    # Verify stale storage delete failure AFTER DB commit does NOT flip ready page to failed.
    class _FailingDeleteStorage(LocalObjectStorage):
        async def delete(self, key: str) -> None:  # noqa: ARG002
            msg = "simulated transient storage delete error"
            raise OSError(msg)

    resilient_storage = _FailingDeleteStorage(tmp_path / "storage")
    crop_v1 = _vision_json(
        markdown="With crop",
        visuals=[
            {
                "asset_type": "chart_crop",
                "title": "Old",
                "caption": "Old",
                "axes": None,
                "series_labels": [],
                "trends": "",
                "key_data_points": [],
                "bbox": {"x_min": 0.1, "y_min": 0.1, "x_max": 0.8, "y_max": 0.8},
            }
        ],
    )
    with respx.mock(assert_all_called=True) as mock:
        mock.post(
            url__regex=r"^https://generativelanguage\.googleapis\.com/v1beta/models/.*:generateContent$"
        ).mock(side_effect=[_gemini_ok(crop_v1), _gemini_ok(_vision_json(markdown="No crop"))])
        await parse_vision_pages(
            [VisionPageInput(page_number=1, image_bytes=img_bytes)],
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=storage,
            session_factory=factory,
            persist_page_render=False,
        )
        res = await parse_vision_pages(
            [VisionPageInput(page_number=1, image_bytes=img_bytes)],
            workspace_id=ws_id,
            document_id=doc_id,
            model_router=router,
            settings=settings,
            heavy_task_semaphore=sem,
            storage=resilient_storage,
            session_factory=factory,
            persist_page_render=False,
        )
    assert res.ready_count == 1
    assert res.pages[0].status == "ready"
