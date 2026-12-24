from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from provena.api.v1.chat import (
    _build_auto_title,
    _chunk_markdown_for_playback,
    _map_stream_error,
    _sanitize_conflict_summary,
)
from provena.chat.cancellation import ChatCancellationRegistry
from provena.core.errors import (
    AllProvidersRateLimitedError,
    DemoQuotaExhaustedError,
    ErrorCode,
    ProviderAuthFailedError,
    ProviderTimeoutError,
)
from provena.core.logging import registered_secret
from provena.providers.adapters.base import ProviderCallError

pytestmark = pytest.mark.unit


async def test_registry_register_attach_stop_and_unregister() -> None:
    registry = ChatCancellationRegistry()
    msg_id = uuid4()
    conv_id = uuid4()
    owner_id = uuid4()

    handle = registry.register(
        message_id=msg_id,
        conversation_id=conv_id,
        owner_user_id=owner_id,
        owner_session_id=None,
    )
    assert registry.active_count == 1
    assert not handle.stop_event.is_set()
    assert not handle.done_event.is_set()

    cancelled_flag = asyncio.Event()

    async def _worker() -> None:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled_flag.set()
            raise

    task = asyncio.create_task(_worker())
    registry.attach_task(msg_id, task)
    await asyncio.sleep(0)

    stopped = registry.request_stop(msg_id)
    assert stopped is handle
    assert handle.stop_event.is_set()
    assert handle.stop_requested is True

    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled_flag.is_set()

    removed = registry.unregister(msg_id)
    assert removed is handle
    assert handle.done_event.is_set()
    assert registry.active_count == 0
    # Idempotent repeated unregister.
    assert registry.unregister(msg_id) is None


async def test_registry_stop_before_attach_cancels_task_immediately() -> None:
    registry = ChatCancellationRegistry()
    msg_id = uuid4()
    handle = registry.register(
        message_id=msg_id,
        conversation_id=uuid4(),
        owner_user_id=None,
        owner_session_id=uuid4(),
    )
    registry.request_stop(msg_id)
    assert handle.stop_requested is True

    task = asyncio.create_task(asyncio.sleep(30))
    registry.attach_task(msg_id, task)
    with pytest.raises(asyncio.CancelledError):
        await task
    registry.unregister(msg_id)


async def test_registry_stop_conversation_cancels_only_matching_streams() -> None:
    registry = ChatCancellationRegistry()
    conv_a = uuid4()
    conv_b = uuid4()
    msg_a1 = uuid4()
    msg_a2 = uuid4()
    msg_b1 = uuid4()

    registry.register(
        message_id=msg_a1,
        conversation_id=conv_a,
        owner_user_id=None,
        owner_session_id=uuid4(),
    )
    registry.register(
        message_id=msg_a2,
        conversation_id=conv_a,
        owner_user_id=None,
        owner_session_id=uuid4(),
    )
    handle_b = registry.register(
        message_id=msg_b1,
        conversation_id=conv_b,
        owner_user_id=None,
        owner_session_id=uuid4(),
    )

    stopped = registry.request_stop_conversation(conv_a)
    assert {h.message_id for h in stopped} == {msg_a1, msg_a2}
    assert not handle_b.stop_event.is_set()
    assert not handle_b.stop_requested

    for mid in (msg_a1, msg_a2, msg_b1):
        registry.unregister(mid)


def test_build_auto_title_handles_english_and_bengali_and_truncates() -> None:
    assert _build_auto_title("  Hello   world  ") == "Hello world"
    bn = "বাংলাদেশ ব্যাংকের BRPD-14 অনুযায়ী সর্বোচ্চ ঋণসীমা কত?"
    assert _build_auto_title(bn) == bn

    long_prompt = (
        "What is the maximum unsecured working capital loan ceiling for Small Enterprises "
        "under BRPD-14 and SME Loan Policy 2023?"
    )
    title = _build_auto_title(long_prompt, max_chars=50)
    assert len(title) <= 51
    assert title.endswith("…")
    assert "BRPD" not in title or len(title) <= 51


def test_chunk_markdown_for_playback_preserves_unicode_and_non_empty_deltas() -> None:
    text = "বাংলাদেশ ব্যাংক BRPD-14 অনুসারে সর্বোচ্চ ঋণসীমা ৭৫ লক্ষ টাকা।\n\nদ্বিতীয় অনুচ্ছেদ।"
    chunks = _chunk_markdown_for_playback(text, chunk_chars=12)
    assert chunks
    assert all(len(c) > 0 for c in chunks)
    assert "".join(chunks) == text
    assert _chunk_markdown_for_playback("", chunk_chars=12) == []


def test_sanitize_conflict_summary_enforces_schema_shape() -> None:
    assert _sanitize_conflict_summary(None) is None
    assert _sanitize_conflict_summary({}) is None
    assert _sanitize_conflict_summary({"summary": "   "}) is None

    secret = "sk-test-super-secret-value-999999"  # noqa: S105
    with registered_secret(secret):
        cleaned = _sanitize_conflict_summary({"summary": f"Override using {secret}", "items": []})
    assert cleaned is not None
    assert secret not in cleaned["summary"]
    assert isinstance(cleaned["summary"], str)
    assert cleaned["summary"].strip() != ""


def test_map_stream_error_covers_domain_provider_and_redacts_unexpected() -> None:
    code, msg, retry = _map_stream_error(AllProvidersRateLimitedError(retry_after_seconds=42))
    assert code == ErrorCode.ALL_PROVIDERS_RATE_LIMITED
    assert retry == 42
    assert msg

    code, _, retry = _map_stream_error(DemoQuotaExhaustedError(retry_after_seconds=3600))
    assert code == ErrorCode.DEMO_QUOTA_EXHAUSTED
    assert retry == 3600

    code, _, retry = _map_stream_error(ProviderAuthFailedError())
    assert code == ErrorCode.PROVIDER_AUTH_FAILED
    assert retry is None

    code, _, retry = _map_stream_error(ProviderTimeoutError())
    assert code == ErrorCode.PROVIDER_TIMEOUT
    assert retry is None

    code, _, retry = _map_stream_error(
        ProviderCallError(
            provider_id="mock",
            model_id="m1",
            reason_code="rate_limited",
            message="429 too many requests",
            retry_after_seconds=15,
        )
    )
    assert code == ErrorCode.ALL_PROVIDERS_RATE_LIMITED
    assert retry == 15

    code, _, retry = _map_stream_error(
        ProviderCallError(
            provider_id="mock",
            model_id="m1",
            reason_code="provider_auth_failed",
            message="bad key",
            retryable=False,
        )
    )
    assert code == ErrorCode.PROVIDER_AUTH_FAILED
    assert retry is None

    code, _, retry = _map_stream_error(
        ProviderCallError(
            provider_id="mock",
            model_id="m1",
            reason_code="timeout",
            message="timed out",
        )
    )
    assert code == ErrorCode.PROVIDER_TIMEOUT
    assert retry is None

    secret = "sk-proj-leak-should-never-appear-123456"  # noqa: S105
    with registered_secret(secret):
        code, safe_msg, retry = _map_stream_error(RuntimeError(f"boom {secret}"))
    assert code == ErrorCode.INTERNAL_ERROR
    assert retry is None
    assert secret not in safe_msg
