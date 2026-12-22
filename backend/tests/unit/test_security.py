from __future__ import annotations

import asyncio
import threading
import time
from uuid import uuid4

import pytest
from argon2 import PasswordHasher, Type

from provena.core.errors import ForbiddenError, UnauthorizedError
from provena.core.security import (
    build_signed_resource_url,
    generate_session_token,
    hash_client_ip,
    hash_password,
    hash_session_token,
    sign_resource_url_params,
    verify_password,
    verify_resource_url_signature,
)


def _fast_hasher() -> PasswordHasher:
    return PasswordHasher(
        time_cost=1,
        memory_cost=8192,
        parallelism=1,
        type=Type.ID,
    )


@pytest.mark.unit
async def test_argon2id_hash_and_verify_roundtrip_and_invalid_inputs() -> None:
    hasher = _fast_hasher()
    sem = asyncio.Semaphore(1)

    digest = await hash_password("correct-horse-battery", hasher=hasher, argon2_semaphore=sem)
    assert digest.startswith("$argon2id$")

    assert await verify_password(
        "correct-horse-battery", digest, hasher=hasher, argon2_semaphore=sem
    )
    assert not await verify_password("wrong-password", digest, hasher=hasher, argon2_semaphore=sem)
    assert not await verify_password("", digest, hasher=hasher, argon2_semaphore=sem)
    assert not await verify_password("anything", "", hasher=hasher, argon2_semaphore=sem)
    assert not await verify_password(
        "anything", "not-a-valid-hash", hasher=hasher, argon2_semaphore=sem
    )

    with pytest.raises(ValueError, match="empty"):
        await hash_password("", hasher=hasher, argon2_semaphore=sem)
    with pytest.raises(ValueError, match="maximum length"):
        await hash_password("x" * 1025, hasher=hasher, argon2_semaphore=sem)


@pytest.mark.unit
async def test_argon2id_runs_behind_semaphore_and_off_event_loop() -> None:
    event_loop_thread = threading.get_ident()
    lock = threading.Lock()
    active = 0
    max_active = 0
    worker_threads: set[int] = set()

    class _SpyHasher:
        def hash(self, password: str) -> str:
            nonlocal active, max_active
            with lock:
                worker_threads.add(threading.get_ident())
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.03)
                return f"$argon2id$spy${password}"
            finally:
                with lock:
                    active -= 1

        def verify(self, password_hash: str, password: str) -> bool:
            nonlocal active, max_active
            with lock:
                worker_threads.add(threading.get_ident())
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.03)
                return password_hash == f"$argon2id$spy${password}"
            finally:
                with lock:
                    active -= 1

    sem = asyncio.Semaphore(1)
    spy = _SpyHasher()
    results = await asyncio.gather(
        hash_password("pw-1", hasher=spy, argon2_semaphore=sem),  # type: ignore[arg-type]
        hash_password("pw-2", hasher=spy, argon2_semaphore=sem),  # type: ignore[arg-type]
        verify_password("pw-1", "$argon2id$spy$pw-1", hasher=spy, argon2_semaphore=sem),  # type: ignore[arg-type]
    )
    assert results == ["$argon2id$spy$pw-1", "$argon2id$spy$pw-2", True]
    assert max_active == 1
    assert event_loop_thread not in worker_threads


@pytest.mark.unit
def test_session_tokens_are_csprng_and_sha256_hashed() -> None:
    tok1 = generate_session_token()
    tok2 = generate_session_token()
    assert tok1 != tok2
    assert len(tok1) >= 40

    h1 = hash_session_token(tok1)
    assert len(h1) == 64
    assert h1 == hash_session_token(tok1)
    assert h1 != hash_session_token(tok2)

    with pytest.raises(ValueError, match="empty"):
        hash_session_token("")

    ip_hash = hash_client_ip("203.0.113.10", key="k" * 32)
    assert ip_hash is not None
    assert len(ip_hash) == 64
    assert hash_client_ip(None, key="k" * 32) is None


@pytest.mark.unit
def test_hmac_url_signer_and_verifier_block_replay_tamper_and_expiry() -> None:
    key = "s" * 32
    doc_id = uuid4()
    other_id = uuid4()
    base_now = 1_800_000_000

    url = build_signed_resource_url(
        "original",
        doc_id,
        backend_origin="http://localhost:8000/",
        signing_key=key,
        expires_in=900,
        now=base_now,
    )
    assert url.startswith(f"http://localhost:8000/api/v1/documents/{doc_id}/original?exp=")

    asset_url = build_signed_resource_url(
        "asset",
        doc_id,
        backend_origin="http://localhost:8000",
        signing_key=key,
        expires_in=900,
        now=base_now,
    )
    assert asset_url.startswith(f"http://localhost:8000/api/v1/assets/{doc_id}?exp=")

    exp, sig = sign_resource_url_params(
        "original", doc_id, signing_key=key, expires_in=900, now=base_now
    )
    # Valid check
    verify_resource_url_signature(
        "original", doc_id, exp=exp, sig=sig, signing_key=key, now=base_now + 10
    )

    # Cross-resource replay: original sig rejected on asset route
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "asset", doc_id, exp=exp, sig=sig, signing_key=key, now=base_now + 10
        )

    # Cross-ID replay rejected
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "original", other_id, exp=exp, sig=sig, signing_key=key, now=base_now + 10
        )

    # Tampered signature rejected with 403
    tampered = ("0" if sig[0] != "0" else "1") + sig[1:]
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "original", doc_id, exp=exp, sig=tampered, signing_key=key, now=base_now + 10
        )

    # Tampered exp with original sig rejected with 403
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "original", doc_id, exp=exp + 60, sig=sig, signing_key=key, now=base_now + 10
        )

    # Valid sig but expired returns 401
    with pytest.raises(UnauthorizedError):
        verify_resource_url_signature(
            "original", doc_id, exp=exp, sig=sig, signing_key=key, now=exp
        )

    # Invalid sig even if expired returns 403 (does not leak expiry)
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "original", doc_id, exp=exp, sig=tampered, signing_key=key, now=exp + 100
        )

    # Missing params return 401
    with pytest.raises(UnauthorizedError):
        verify_resource_url_signature(
            "original", doc_id, exp=None, sig=sig, signing_key=key, now=base_now
        )
    with pytest.raises(UnauthorizedError):
        verify_resource_url_signature(
            "original", doc_id, exp=exp, sig=None, signing_key=key, now=base_now
        )

    # Non-integer / non-positive exp rejected with 403
    with pytest.raises(ForbiddenError):
        verify_resource_url_signature(
            "original", doc_id, exp="abc", sig=sig, signing_key=key, now=base_now
        )

    # Short key, zero TTL, colon in resource_id rejected loudly
    with pytest.raises(ValueError, match="32"):
        sign_resource_url_params(
            "original", doc_id, signing_key="short", expires_in=900, now=base_now
        )
    with pytest.raises(ValueError, match="expires_in"):
        sign_resource_url_params("original", doc_id, signing_key=key, expires_in=0, now=base_now)
    with pytest.raises(ValueError, match="colon"):
        sign_resource_url_params(
            "original", "bad:id", signing_key=key, expires_in=900, now=base_now
        )
