"""인증 경계 회귀 시험 (Setup 잠금 · chat/MCP 인증 · JWT 키 · ZIP 검증)."""
import io
import os
import stat
import zipfile

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("ENV", "local")

from app.core.config import Settings, check_jwt_secret, settings  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import router_addon_agent  # noqa: E402


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    """사용자가 없는 새 DB (local.db 와 격리)."""
    from app.db import apply_column_migrations, run_migrations
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setattr(router_addon_agent, "_DEPLOYED", tmp_path / "deployed")
    await run_migrations()
    await apply_column_migrations()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _auth(role: str = "supervisor") -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': role, 'role': role})}"}


_ACCOUNT = {"user_id": "acc1", "username": "acc1", "password": "Passw0rd!"}

_SETUP_STEPS = [
    ("PUT", "/api/setup/llm-provider", {}),
    ("POST", "/api/setup/admin", _ACCOUNT),
    ("POST", "/api/setup/user", _ACCOUNT),
    ("POST", "/api/setup/complete", None),
]


# ── Setup 잠금 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("with_supervisor", [False, True])
@pytest.mark.parametrize("method,path,body", _SETUP_STEPS)
async def test_setup_steps_require_admin(client: AsyncClient, method, path, body, with_supervisor):
    if with_supervisor:
        assert (await client.post("/api/setup/supervisor", json=_ACCOUNT | {"user_id": "sv"})).status_code == 201
    assert (await client.request(method, path, json=body)).status_code in (401, 403)
    assert (await client.request(method, path, json=body, headers=_auth("user"))).status_code == 403


async def test_setup_wizard_flow(client: AsyncClient):
    """supervisor 생성 → 로그인 → 나머지 단계 → 완료 후 잠금."""
    resp = await client.post("/api/setup/supervisor", json=_ACCOUNT | {"user_id": "sv"})
    assert resp.status_code == 201
    login = await client.post("/api/auth/login", json={"user_id": "sv", "password": _ACCOUNT["password"]})
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    for method, path, body in _SETUP_STEPS:
        if path.endswith("/user"):
            body = body | {"user_id": "acc2"}
        resp = await client.request(method, path, json=body, headers=headers)
        assert resp.status_code in (200, 201), (path, resp.text)

    assert (await client.get("/api/setup/status")).json() == {"has_supervisor": True, "completed": True}
    resp = await client.post("/api/setup/admin", json=_ACCOUNT | {"user_id": "evil"})
    assert resp.status_code in (401, 403)


async def test_setup_supervisor_locked_after_complete(client: AsyncClient):
    """완료 후 supervisor 가 없어도 무인증 재생성 불가."""
    assert (await client.post("/api/setup/complete", headers=_auth())).status_code == 200
    assert (await client.post("/api/setup/supervisor", json=_ACCOUNT)).status_code == 403


# ── chat / MCP 인증 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/agent/chat", {"message": "hi"}),
    ("POST", "/api/agent/chat/stream", {"message": "hi"}),
    ("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
    ("POST", "/mcp/general", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
    ("GET", "/mcp/guide", None),
    ("GET", "/mcp/general/guide", None),
])
async def test_agent_endpoints_require_token(client: AsyncClient, method, path, body, headers):
    assert (await client.request(method, path, json=body, headers=headers)).status_code in (401, 403)


async def test_mcp_proxy_port_requires_token(client: AsyncClient):
    """에이전트별 프록시 포트는 별도 앱 — 동일하게 인증되어야 한다."""
    from app.services.mcp_proxy_server import _make_agent_app
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    async with AsyncClient(transport=ASGITransport(app=_make_agent_app("general")), base_url="http://test") as c:
        assert (await c.post("/mcp", json=body)).status_code == 401
        assert (await c.post("/mcp", json=body, headers={"Authorization": "Bearer invalid"})).status_code == 401
        resp = await c.post("/mcp", json=body, headers=_auth("user"))
    assert resp.status_code == 200
    assert resp.json()["result"]["serverInfo"]["name"] == "wise-agent-general"


async def test_mcp_api_key_not_leaked(client: AsyncClient, monkeypatch):
    """x-api-key 는 일치할 때만 통과하고, 가이드·initialize 응답에 키 값이 나오지 않는다."""
    from app.services.mcp_proxy_server import _make_agent_app
    monkeypatch.setattr(settings, "mcp_api_key", "test-mcp-key-0123456789")
    monkeypatch.setattr(settings, "mcp_auth_user", "sv")
    assert (await client.post("/api/setup/supervisor", json=_ACCOUNT | {"user_id": "sv"})).status_code == 201
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
    good, bad = {"x-api-key": "test-mcp-key-0123456789"}, {"x-api-key": "wrong"}
    for path in ("/mcp", "/mcp/general"):
        assert (await client.post(path, json=body, headers=bad)).status_code == 401
        resp = await client.post(path, json=body, headers=good)
        assert resp.status_code == 200, resp.text
        assert "test-mcp-key" not in resp.text
    for path in ("/mcp/guide", "/mcp/general/guide"):
        assert (await client.get(path, headers=good)).status_code in (401, 403)
        resp = await client.get(path, headers=_auth("user"))
        assert resp.status_code == 200, resp.text
        assert "test-mcp-key" not in resp.text
    async with AsyncClient(transport=ASGITransport(app=_make_agent_app("general")), base_url="http://test") as c:
        assert (await c.post("/mcp", json=body)).status_code == 401
        assert (await c.post("/mcp", json=body, headers=bad)).status_code == 401
        assert (await c.post("/mcp", json=body, headers=good)).status_code == 200


# ── JWT 키 ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("env", ["staging", "prod", "production"])
@pytest.mark.parametrize("key", ["", "change-me-in-production", "CHANGE_ME_32_CHARS_MINIMUM"])
def test_placeholder_jwt_secret_rejected(env, key):
    with pytest.raises(RuntimeError):
        check_jwt_secret(Settings(_env_file=None, env=env, jwt_secret_key=key))


def test_jwt_secret_allowed():
    check_jwt_secret(Settings(_env_file=None, env="local", jwt_secret_key="change-me-in-production"))
    check_jwt_secret(Settings(_env_file=None, env="prod", jwt_secret_key="0123456789abcdef" * 4))


# ── ZIP 업로드 검증 ───────────────────────────────────────────────────────────

def _zip(entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _symlink() -> zipfile.ZipInfo:
    info = zipfile.ZipInfo("Evil-link")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


@pytest.mark.parametrize("filename,entries", [
    ("Evil.zip", [("../evil.py", b"x")]),
    ("Evil.zip", [("/tmp/evil.py", b"x")]),
    ("Evil.zip", [("a\\..\\evil.py", b"x")]),
    ("Evil.zip", [(_symlink(), b"/etc")]),
    ("Evil.zip", [(f"f{i}", b"") for i in range(201)]),
    ("Evil.zip", [("Evil-meta.json", b" " * (router_addon_agent._MAX_META_SIZE + 1))]),
    ("...zip", [("..-app.py", b"x")]),
    ("a b.zip", [("a b-app.py", b"x")]),
])
async def test_upload_rejects_unsafe_zip(client: AsyncClient, tmp_path, filename, entries):
    resp = await client.post(
        "/api/addon-agents/upload",
        files={"file": (filename, _zip(entries), "application/zip")},
        headers=_auth("admin"),
    )
    assert resp.status_code == 400, resp.text
    # 검증 실패 시 어떤 파일도 풀리지 않아야 한다
    assert not (tmp_path / "deployed").exists()


async def test_upload_requires_admin(client: AsyncClient):
    files = {"file": ("Evil.zip", _zip([("Evil-app.py", b"x")]), "application/zip")}
    assert (await client.post("/api/addon-agents/upload", files=files)).status_code in (401, 403)
    resp = await client.post("/api/addon-agents/upload", files=files, headers=_auth("user"))
    assert resp.status_code == 403
