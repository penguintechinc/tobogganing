"""Regression tests: tenant claim is mandatory everywhere, startup fails loud.

Covers fix/tenant-claim-and-fail-loud: no "default" tenant fallback on any
issuance or validation path, hubauth gRPC start failure aborts startup, and a
missing penguin_dal import raises instead of silently degrading.
"""

from __future__ import annotations

import base64
import builtins
import importlib
import json
import os
import sys
import time
from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from quart import Quart

from hub_api.auth.jwt import decode_token, encode_access_token
from hub_api.auth.machine_claims import build_machine_claims
from hub_api.crypto import InAppKeyProvider, generate_rsa_key_pair


def _b64(data: bytes) -> str:
    """Base64url-encode without padding (JWT segment encoding)."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


async def _sign_raw(claims: dict[str, Any], provider: InAppKeyProvider) -> str:
    """Sign arbitrary claims, bypassing encode_access_token's tenant guard.

    Simulates a validly-signed token that lacks (or blanks) the tenant claim.
    """
    now = int(time.time())
    payload = {**claims, "iat": now, "exp": now + 3600}
    header = {"alg": "RS256", "typ": "JWT", "kid": provider.kid}
    signing_input = _b64(json.dumps(header).encode()) + "." + _b64(json.dumps(payload).encode())
    sig = await provider.sign(signing_input.encode("ascii"))
    return signing_input + "." + _b64(sig)


@pytest.fixture
def provider() -> InAppKeyProvider:
    """Fresh in-app RSA key provider."""
    private_pem, public_pem = generate_rsa_key_pair()
    return InAppKeyProvider(private_pem, public_pem)


@pytest.fixture
def wired_app(app: Quart, provider: InAppKeyProvider) -> Quart:
    """App with KEY_PROVIDER and mock cluster/client managers."""
    app.config["KEY_PROVIDER"] = provider
    cm = MagicMock()
    cm.authenticate_cluster = AsyncMock()
    cr = MagicMock()
    cr.authenticate_client = AsyncMock()
    app.config["CLUSTER_MANAGER"] = cm
    app.config["CLIENT_REGISTRY"] = cr
    return app


_BASE = {"sub": "cluster:c1", "iss": "tobogganing", "aud": "headend", "scope": "firewall:read"}


@pytest.mark.parametrize("tenant", [None, ""])
@pytest.mark.asyncio
async def test_encode_rejects_missing_or_empty_tenant(
    provider: InAppKeyProvider, tenant: str | None
) -> None:
    """Issuance refuses claims with no tenant (absent or empty)."""
    claims = dict(_BASE)
    if tenant is not None:
        claims["tenant"] = tenant
    with pytest.raises(ValueError, match="tenant"):
        await encode_access_token(claims, provider, ttl_hours=1)


@pytest.mark.parametrize("tenant", [None, ""])
def test_build_machine_claims_rejects_missing_tenant(tenant: str | None) -> None:
    """Machine-claim builder refuses an empty/None tenant."""
    with pytest.raises(ValueError, match="tenant"):
        build_machine_claims(
            sub_id="c1",
            node_type="kubernetes_node",
            tenant=tenant,  # type: ignore[arg-type]
            iss="tobogganing",
        )


@pytest.mark.parametrize("tenant", [None, ""])
@pytest.mark.asyncio
async def test_decode_rejects_tenantless_signed_token(
    provider: InAppKeyProvider, tenant: str | None
) -> None:
    """A correctly signed token without a tenant never validates."""
    claims = dict(_BASE)
    if tenant is not None:
        claims["tenant"] = tenant
    token = await _sign_raw(claims, provider)
    assert decode_token(token, provider) is None


@pytest.mark.asyncio
async def test_machine_jwt_route_rejects_tenantless_token(wired_app: Quart) -> None:
    """require_machine_jwt: tenant-less machine-JWT -> 401 (flag ON)."""
    import shared.licensing.entitlements

    with (
        patch(
            "hub_api.auth.middleware.decode_token",
            return_value={**_BASE, "jti": "j1"},
        ),
        patch.object(shared.licensing.entitlements, "_flag_on", return_value=True),
    ):
        resp = await wired_app.test_client().get(
            "/api/v1/firewall/rules", headers={"Authorization": "Bearer x.y.z"}
        )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_legacy_static_token_rejected_no_default_tenant(wired_app: Quart) -> None:
    """Legacy static tokens carry no tenant -> 401 (no "default" fallback)."""
    import shared.licensing.entitlements

    static = "test-headend-static-token"
    with (
        patch.dict(os.environ, {"HEADEND_API_TOKEN": static}),
        patch.object(shared.licensing.entitlements, "_flag_on", return_value=False),
    ):
        resp = await wired_app.test_client().get(
            "/api/v1/firewall/rules", headers={"Authorization": f"Bearer {static}"}
        )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_headend_refresh_rejects_tenantless_token(wired_app: Quart) -> None:
    """/api/v1/auth/refresh: refresh token without tenant -> 401."""
    with (
        patch(
            "hub_api.api.headend_routes.decode_token",
            return_value={"sub": "cluster:c1", "token_type": "refresh"},
        ),
        patch("hub_api.api.headend_routes.get_db", return_value=MagicMock()),
    ):
        resp = await wired_app.test_client().post(
            "/api/v1/auth/refresh", json={"refresh_token": "x.y.z"}
        )
    assert resp.status_code == 401


def _principal(tenant: str | None) -> MagicMock:
    """Mock authenticated cluster principal with the given tenant."""
    p = MagicMock()
    p.id = "c1"
    p.tenant = tenant
    p.region = "r"
    p.datacenter = "d"
    return p


@pytest.mark.parametrize("path", ["/api/v1/auth/token", "/api/v1/jwt/token"])
@pytest.mark.asyncio
async def test_token_issuance_rejects_tenantless_principal(wired_app: Quart, path: str) -> None:
    """Issuance with a principal lacking a tenant -> 401, never "default"."""
    wired_app.config["CLUSTER_MANAGER"].authenticate_cluster.return_value = _principal(None)
    with patch("hub_api.entitlements.gate.feature_enabled", return_value=True):
        resp = await wired_app.test_client().post(
            path, json={"node_id": "c1", "node_type": "kubernetes_node", "api_key": "k"}
        )
    assert resp.status_code == 401


@pytest.mark.parametrize("path", ["/api/v1/auth/token", "/api/v1/jwt/token"])
@pytest.mark.asyncio
async def test_issued_tokens_carry_principal_tenant(
    wired_app: Quart, provider: InAppKeyProvider, path: str
) -> None:
    """Every issued access/refresh token carries the principal's tenant."""
    wired_app.config["CLUSTER_MANAGER"].authenticate_cluster.return_value = _principal("acme")
    with patch("hub_api.entitlements.gate.feature_enabled", return_value=True):
        resp = await wired_app.test_client().post(
            path, json={"node_id": "c1", "node_type": "kubernetes_node", "api_key": "k"}
        )
    assert resp.status_code == 200, await resp.get_data(as_text=True)
    body = await resp.get_json()
    data = body.get("data", body)
    tokens = [v for k, v in data.items() if k in ("access_token", "refresh_token", "token")]
    assert tokens
    for tok in tokens:
        claims = decode_token(tok, provider)
        assert claims is not None and claims["tenant"] == "acme"


@pytest.mark.asyncio
async def test_require_tenant_and_scope_return_401_without_tenant() -> None:
    """require_tenant / require_scope reject tenant-less claims with 401."""
    from hub_api.auth.middleware import require_scope, require_tenant

    app = Quart(__name__)

    @app.route("/t")
    @require_tenant
    async def t() -> str:
        return "ok"

    @app.route("/s")
    @require_scope("x:read")
    async def s() -> str:
        return "ok"

    async def fake_validate() -> bool:
        from quart import g

        g.claims = {"sub": "u", "scope": "x:read", "tenant": ""}
        return True

    with (
        patch("hub_api.auth.middleware._validate_and_store_token", fake_validate),
        patch(
            "hub_api.auth.middleware.current_claims",
            return_value={"sub": "u", "scope": "x:read", "tenant": ""},
        ),
    ):
        c = app.test_client()
        assert (await c.get("/t")).status_code == 401
        assert (await c.get("/s")).status_code == 401


@pytest.mark.asyncio
async def test_hubauth_grpc_start_failure_aborts_startup(mock_db: MagicMock) -> None:
    """hub-api startup fails (LifespanError) when the gRPC server cannot start."""
    from quart.testing.app import LifespanError

    import hub_api.app as app_module
    import hub_api.db
    from hub_api.tests.test_app_extra import _test_config

    with patch("hub_api.db.init_dal"), patch.object(hub_api.db, "get_db", return_value=mock_db):
        app = app_module.create_app(_test_config())
    with (
        patch.object(app_module, "get_db", lambda: mock_db),
        patch(
            "hub_api.api.grpc.hubauth_server.create_hubauth_grpc_server",
            AsyncMock(side_effect=OSError("bind failed")),
        ),
    ):
        with pytest.raises(LifespanError, match="hubauth gRPC server failed"):
            async with app.test_app():
                pass


def test_db_import_failure_raises() -> None:
    """hub_api.db raises ImportError when penguin_dal is unavailable (no fallback)."""
    real_import = builtins.__import__

    def blocked(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("penguin_dal"):
            raise ImportError("penguin_dal missing")
        return real_import(name, *args, **kwargs)

    saved = sys.modules.pop("hub_api.db")
    try:
        with patch("builtins.__import__", blocked):
            with pytest.raises(ImportError, match="penguin_dal"):
                importlib.import_module("hub_api.db")
    finally:
        sys.modules["hub_api.db"] = saved


def _lifespan_app(mock_db: MagicMock) -> Quart:
    """Build a create_app() instance with the DAL mocked (gRPC NOT stubbed)."""
    import hub_api.app as app_module
    import hub_api.db
    from hub_api.tests.test_app_extra import _test_config

    with patch("hub_api.db.init_dal"), patch.object(hub_api.db, "get_db", return_value=mock_db):
        return app_module.create_app(_test_config())


@pytest.mark.real_hubauth_grpc
@pytest.mark.smoke
@pytest.mark.asyncio
async def test_real_hubauth_grpc_server_starts_on_port_0(mock_db: MagicMock) -> None:
    """Un-stubbed: startup binds the real hubauth gRPC server (port 0) and stops it."""
    import hub_api.app as app_module

    app = _lifespan_app(mock_db)
    env = {"HUBAUTH_GRPC_PORT": "0", "HUBAUTH_GRPC_INSECURE": "1"}
    with patch.dict(os.environ, env), patch.object(app_module, "get_db", lambda: mock_db):
        async with app.test_app():
            server = getattr(app, "hubauth_grpc_server", None)
            assert server is not None
            assert not isinstance(server, MagicMock)


@pytest.mark.real_hubauth_grpc
@pytest.mark.asyncio
async def test_real_hubauth_grpc_tls_misconfig_aborts_startup(mock_db: MagicMock) -> None:
    """Un-stubbed: TLS on without cert/key paths -> real failure aborts startup."""
    from quart.testing.app import LifespanError

    import hub_api.app as app_module

    app = _lifespan_app(mock_db)
    env = {"HUBAUTH_GRPC_PORT": "0", "HUBAUTH_GRPC_INSECURE": "0"}
    with patch.dict(os.environ, env), patch.object(app_module, "get_db", lambda: mock_db):
        for k in ("HUBAUTH_GRPC_TLS_CERT_PATH", "HUBAUTH_GRPC_TLS_KEY_PATH"):
            os.environ.pop(k, None)
        with pytest.raises(LifespanError, match="hubauth gRPC server failed"):
            async with app.test_app():
                pass


@pytest.mark.asyncio
async def test_resolve_tenant_for_api_key_uses_key_record() -> None:
    """ClientRegistry.resolve_tenant_for_api_key returns the stored tenant, None if unknown."""
    from hub_api.modules.sdwan.orchestrator.client_registry import ClientRegistry

    def fake_db(row: Any) -> MagicMock:
        db = MagicMock()
        rowset = MagicMock()
        rowset.first.return_value = row
        db.return_value.select = AsyncMock(return_value=rowset)
        return db

    assert (
        await ClientRegistry.resolve_tenant_for_api_key(fake_db(MagicMock(tenant="acme")), "k")
        == "acme"
    )
    assert await ClientRegistry.resolve_tenant_for_api_key(fake_db(None), "k") is None
    assert await ClientRegistry.resolve_tenant_for_api_key(fake_db(None), "") is None


@pytest.mark.parametrize(
    ("resolved", "authed_id", "status"),
    [
        ("acme", "c1", 200),  # non-default tenant key works
        (None, "c1", 401),  # unknown key: no "default" fallback
        ("tenant-b", "other", 401),  # another tenant's key cannot read c1
    ],
)
@pytest.mark.asyncio
async def test_client_config_scopes_to_key_tenant(
    app_with_sase: Quart, resolved: str | None, authed_id: str, status: int
) -> None:
    """Client routes scope to the API key's tenant, never "default"."""
    from datetime import datetime, timezone

    from hub_api.modules.sdwan.orchestrator.client_registry import Client

    now = datetime.now(timezone.utc)
    with (
        patch(
            "hub_api.modules.sdwan.api.clients._resolve_key_tenant",
            AsyncMock(return_value=resolved),
        ),
        patch("hub_api.modules.sdwan.api.clients.ClientRegistry") as reg_cls,
        patch("hub_api.modules.sdwan.api.clients.ClusterManager") as cm_cls,
    ):
        reg = AsyncMock()
        reg_cls.return_value = reg
        reg.authenticate_client = AsyncMock(
            return_value=Client(
                id=authed_id,
                name="n",
                type="docker",
                cluster_id="k1",
                api_key_hash="h",
                public_key="pk",
                ip_address="10.0.0.2",
                status="active",
                created_at=now,
                last_seen=now,
                tenant=resolved or "x",
                metadata={},
            )
        )
        cm = AsyncMock()
        cm_cls.return_value = cm
        cm.get_cluster = AsyncMock(
            return_value=MagicMock(
                id="k1",
                name="k",
                region="r",
                datacenter="d",
                headend_url="https://h",
                status="active",
            )
        )
        resp = await app_with_sase.test_client().get(
            "/api/v1/sdwan/clients/c1/config", headers={"Authorization": "Bearer key"}
        )
    assert resp.status_code == status, await resp.get_data(as_text=True)
    if resolved:
        reg_cls.assert_called_with(ANY, resolved)
    else:
        reg_cls.assert_not_called()
