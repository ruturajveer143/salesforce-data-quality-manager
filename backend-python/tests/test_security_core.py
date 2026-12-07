import time
import pytest
import httpx
from app.main import app
from app.core.config import settings
from app.core.security import (
    bootstrap_manager,
    is_allowed_origin,
    is_strict_extension_origin,
    session_manager,
)


@pytest.mark.anyio
async def test_allowed_origin_validation():
    assert is_allowed_origin(settings.ALLOWED_ORIGIN) is True
    assert is_allowed_origin(settings.ALLOWED_ORIGIN + "/") is True
    assert is_allowed_origin("chrome-extension://attacker_extension_id") is False
    assert is_allowed_origin("http://localhost:3000") is False
    assert is_allowed_origin("http://127.0.0.1:8080") is False
    assert is_strict_extension_origin(None) is False
    assert is_strict_extension_origin("chrome-extension://attacker_extension_id") is False
    assert is_strict_extension_origin(settings.ALLOWED_ORIGIN) is True


@pytest.mark.anyio
async def test_system_health_endpoint():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        res = await client.get("/api/system/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "HEALTHY"
        assert data["service"] == "salesforce-data-quality-manager"
        assert data["port"] == 8080
        assert data["paired"] is True
        assert data["authMode"] == "NATIVE_MESSAGING_AUTO"
        assert data["nativeMessagingHost"] == settings.NATIVE_HOST_NAME
        assert data["allowedExtensionId"] == settings.ALLOWED_EXTENSION_ID
        assert "uptimeSeconds" in data


@pytest.mark.anyio
async def test_otp_pairing_endpoint_removed():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        res = await client.post(
            "/api/security/pair",
            json={"pairingCode": "PAIR-1234-5678"},
            headers={"Origin": settings.ALLOWED_ORIGIN},
        )
        assert res.status_code == 410
        assert res.json()["status"] == "OTP_PAIRING_REMOVED"
        assert not settings.otp_file_path.exists()


@pytest.mark.anyio
async def test_native_messaging_bootstrap_handshake_and_replay_protection():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        assertion = bootstrap_manager.create_bootstrap_assertion(settings.ALLOWED_EXTENSION_ID)

        # 1. Missing Origin rejected even with valid assertion
        res_no_origin = await client.post("/api/security/handshake", json={"bootstrapAssertion": assertion})
        assert res_no_origin.status_code == 403
        assert res_no_origin.json()["status"] == "UNAUTHORIZED_ORIGIN"

        # 2. Rogue extension Origin rejected
        res_bad_origin = await client.post(
            "/api/security/handshake",
            json={"bootstrapAssertion": assertion},
            headers={"Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
        )
        assert res_bad_origin.status_code == 403

        # 3. Spoofed local process without valid signature rejected even with valid Origin
        bad_assertion = dict(assertion)
        bad_assertion["signature"] = "0" * 64
        res_bad_sig = await client.post(
            "/api/security/handshake",
            json={"bootstrapAssertion": bad_assertion},
            headers={"Origin": settings.ALLOWED_ORIGIN},
        )
        assert res_bad_sig.status_code == 403
        assert res_bad_sig.json()["status"] == "BOOTSTRAP_REJECTED"

        # 4. Valid Native Messaging assertion with exact Origin succeeds
        res_ok = await client.post(
            "/api/security/handshake",
            json={"bootstrapAssertion": assertion},
            headers={"Origin": settings.ALLOWED_ORIGIN},
        )
        assert res_ok.status_code == 200
        data = res_ok.json()
        assert data["status"] == "CONNECTED"
        assert data["authMode"] == "NATIVE_MESSAGING_BOOTSTRAP"
        assert data["tokenType"] == "256-bit-hex"
        assert data["expiresInSeconds"] == session_manager.default_ttl_seconds
        assert len(data["sessionToken"]) == 64

        # 5. Replay attack with the same single-use nonce rejected
        res_replay = await client.post(
            "/api/security/handshake",
            json={"bootstrapAssertion": assertion},
            headers={"Origin": settings.ALLOWED_ORIGIN},
        )
        assert res_replay.status_code == 403
        assert res_replay.json()["reason"] == "NONCE_REPLAY"


@pytest.mark.anyio
async def test_session_token_validation_expiry_and_rotation():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        old_token = session_manager.active_token

        # Rotate token
        res_rot = await client.post(
            "/api/security/rotate",
            headers={
                "Origin": settings.ALLOWED_ORIGIN,
                "X-Extension-Session-Token": old_token,
            },
        )
        assert res_rot.status_code == 200
        data = res_rot.json()
        assert data["status"] == "ROTATED"
        new_token = data["sessionToken"]
        assert new_token != old_token
        assert session_manager.validate_token(new_token) is True
        assert session_manager.validate_token(old_token) is True  # 60s grace

        # Simulate token expiration
        saved_exp = session_manager.token_expires_at
        saved_prev_exp = session_manager.previous_token_expiry
        try:
            session_manager.token_expires_at = time.time() - 5
            session_manager.previous_token_expiry = time.time() - 5
            res_exp = await client.get(
                "/api/oauth/status",
                headers={"Origin": settings.ALLOWED_ORIGIN, "X-Extension-Session-Token": new_token},
            )
            assert res_exp.status_code == 401
        finally:
            session_manager.token_expires_at = saved_exp
            session_manager.previous_token_expiry = saved_prev_exp


@pytest.mark.anyio
async def test_python_native_host_binary_protocol_and_handshake():
    import io
    import json
    import struct
    import sys
    from unittest.mock import patch
    from app import native_host

    req_bytes = json.dumps({"action": "BOOTSTRAP_HANDSHAKE"}).encode("utf-8")
    framed_in = struct.pack("<I", len(req_bytes)) + req_bytes

    class FakeIO:
        def __init__(self, data=b""):
            self.buffer = io.BytesIO(data)
        def fileno(self):
            raise io.UnsupportedOperation("in-memory")

    # 1. Unauthorized caller rejected
    out_bad = FakeIO()
    with patch.object(sys, "argv", ["native_host", "chrome-extension://invalid000000000000000000000000/"]), \
         patch.object(sys, "stdin", FakeIO(framed_in)), \
         patch.object(sys, "stdout", out_bad):
        rc_bad = native_host.main()
    assert rc_bad == 1
    raw_bad = out_bad.buffer.getvalue()
    resp_bad = json.loads(raw_bad[4:4 + struct.unpack("<I", raw_bad[:4])[0]].decode("utf-8"))
    assert resp_bad["ok"] is False
    assert resp_bad["error"] == "UNAUTHORIZED_CALLER_ORIGIN"

    # 2. Authorized caller produces valid assertion accepted by /api/security/handshake
    out_ok = FakeIO()
    with patch.object(sys, "argv", ["native_host", f"chrome-extension://{settings.ALLOWED_EXTENSION_ID}/"]), \
         patch.object(sys, "stdin", FakeIO(framed_in)), \
         patch.object(sys, "stdout", out_ok):
        rc_ok = native_host.main()
    assert rc_ok == 0
    raw_ok = out_ok.buffer.getvalue()
    resp_ok = json.loads(raw_ok[4:4 + struct.unpack("<I", raw_ok[:4])[0]].decode("utf-8"))
    assert resp_ok["ok"] is True

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
        res_hs = await client.post(
            "/api/security/handshake",
            json={"bootstrapAssertion": resp_ok},
            headers={"Origin": settings.ALLOWED_ORIGIN},
        )
        assert res_hs.status_code == 200
        assert res_hs.json()["authMode"] == "NATIVE_MESSAGING_BOOTSTRAP"

