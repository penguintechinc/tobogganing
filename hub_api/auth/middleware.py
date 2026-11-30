"""Authentication middleware for tenant-first + scope-based authorization.

Supports both Bearer/JWT (via @require_scope, @require_tenant) and session cookie
(via @require_session_user, @require_role, @require_permission) authentication paths.
Also provides machine-JWT authentication for cluster/headend routes.

The Bearer/JWT path also accepts the access token from an HttpOnly cookie (the
browser/portal flow set up by api/auth_routes.py's login/refresh/logout) as an
additional source alongside the Authorization header — never a replacement.
Cookie-authenticated, state-changing (POST/PUT/PATCH/DELETE) requests must also
carry a matching X-CSRF-Token header (double-submit CSRF; see csrf_token_valid).
"""

from __future__ import annotations

import functools
import hmac
import os
import secrets
import time
from datetime import datetime
from typing import Any, Callable

import structlog
from quart import Response, current_app, g, jsonify, request

from hub_api.auth.jwt import decode_token
from hub_api.cache.client import CacheUnavailable
from hub_api.flags import feature_enabled

logger = structlog.get_logger()

# Whether this deployment is local/dev (no TLS-terminating proxy in front --
# see security.md Kubernetes Network Security: every other environment puts
# an Ingress/Gateway API in front of this service and terminates TLS
# there). Read once at import time, matching the module-level
# env-configuration pattern used elsewhere (e.g.
# hub_api/security/rate_limit.py's _TRUSTED_PROXY_HOPS).
_DEV_ENV = os.getenv("ENV", "dev") == "dev"

# Browser auth cookie names (set by api/auth_routes.py's login/refresh, cleared
# by logout) and the double-submit CSRF header name. Distinct from the
# pre-existing `sasewaddle_session` DB-session cookie (require_session_user
# below) — this is a separate, JWT-based mechanism for the portal.
ACCESS_TOKEN_COOKIE = "access_token"  # nosec B105 - cookie name, not a credential value
REFRESH_TOKEN_COOKIE = "refresh_token"  # nosec B105 - cookie name, not a credential value
CSRF_TOKEN_COOKIE = "csrf_token"  # nosec B105 - cookie name, not a credential value
CSRF_HEADER = "X-CSRF-Token"

# access_token/csrf_token cookie lifetime: matches the 1h `expires_in` already
# returned in the login/refresh JSON body (auth/service.py issues access JWTs
# with ttl_hours=config.jwt_expiration_hours; default 1h).
ACCESS_TOKEN_COOKIE_MAX_AGE = 3600
# refresh_token cookie lifetime: matches the opaque refresh token's DB-stored
# expiry in auth/service.py::_generate_and_store_refresh_token (30 days). This
# token is NOT a JWT (no exp claim of its own) — it's looked up in the
# refresh_tokens table on use.
REFRESH_TOKEN_COOKIE_MAX_AGE = 30 * 24 * 3600

_CSRF_PROTECTED_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _scope_satisfied(required: str, granted: set[str]) -> bool:
    """Check if a required scope is satisfied by granted scopes.

    Supports exact match and wildcard patterns:
    - Exact: 'resource:action'
    - Wildcard resource: 'resource:*'
    - Wildcard action: '*:action'
    - Wildcard all: '*:*'

    Args:
        required: Required scope (e.g., 'clusters:read').
        granted: Set of granted scopes from token.

    Returns:
        True if required scope is satisfied, False otherwise.
    """
    # Check if exactly present or wildcard all
    if required in granted or "*:*" in granted:
        return True

    # Check wildcard patterns (must have ':' separator)
    if ":" in required:
        resource, action = required.split(":", 1)
        # Check *:action or resource:*
        return f"*:{action}" in granted or f"{resource}:*" in granted

    # Invalid format (no colon)
    return False


def _extract_token_from_header() -> str | None:
    """Extract JWT token from Authorization header.

    Expected format: Authorization: Bearer <token>

    Returns:
        Token string if present, None otherwise.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None
    return auth_header[7:]  # Remove "Bearer " prefix


def current_claims() -> dict[str, Any] | None:
    """Get validated claims from current request context.

    Returns:
        Dictionary of JWT claims if token valid, None otherwise.
    """
    if not hasattr(g, "claims"):
        return None
    return g.claims


async def _validate_and_store_token() -> bool:
    """Validate JWT token and store claims in request context.

    Stores decoded claims in g.claims if token is valid. Enforces that the
    token's 'iss'/'aud' claims match this app's PRODUCT_NAME — this is the
    general user-JWT path (backing @require_tenant/@require_scope/@require_admin),
    so a machine-JWT minted for a different audience (e.g. aud=="headend",
    used by _extract_machine_identity for headend/cluster routes) must not be
    accepted here, even though it shares the same signing key and decoder.

    The token is read from the Authorization header first (bearer path — used
    by node agents, CLIs, and service-to-service callers; unchanged behavior).
    If absent, falls back to the `access_token` HttpOnly cookie set by the
    browser/portal login flow. Also records g.auth_via_cookie so callers can
    enforce CSRF on cookie-authenticated, state-changing requests
    (see _csrf_check_required/csrf_token_valid) — bearer-header requests are
    never CSRF-checked, since a cross-site page cannot forge that header.

    Also enforces the cache-backed jti denylist (see
    revoke_current_access_token, set at logout) so a logged-out access JWT
    stops authenticating immediately rather than remaining valid for its
    full natural TTL -- mirrors the machine-JWT denylist check in
    _extract_machine_identity below.

    Returns:
        True if token valid, False otherwise.
    """
    if hasattr(g, "claims"):
        # Already validated in this request
        return g.claims is not None

    token = _extract_token_from_header()
    auth_via_cookie = False
    if not token:
        token = request.cookies.get(ACCESS_TOKEN_COOKIE)
        auth_via_cookie = token is not None

    g.auth_via_cookie = auth_via_cookie

    if not token:
        g.claims = None
        return False

    key_provider = current_app.config.get("KEY_PROVIDER")
    if not key_provider:
        g.claims = None
        return False

    expected = current_app.config.get("PRODUCT_NAME", "tobogganing")
    claims = decode_token(token, key_provider, expected_iss=expected, expected_aud=expected)

    if claims:
        cache = current_app.config.get("CACHE")
        if cache:
            # Deferred import: avoids a module-import-time dependency from
            # auth/middleware.py -> auth/refresh.py (mirrors the existing
            # deferred import in _extract_machine_identity below).
            from hub_api.auth.refresh import is_jti_revoked

            jti = claims.get("jti")
            if jti and await is_jti_revoked(jti, cache):
                claims = None

    g.claims = claims
    return claims is not None


def _csrf_check_required() -> bool:
    """True if the current request authenticated via cookie and is state-changing.

    Bearer-header requests (node agents, CLIs, service-to-service) are exempt:
    a malicious cross-site page cannot attach a custom Authorization header to
    a victim's browser request, so bearer auth is not CSRF-able.

    Returns:
        True if a CSRF token must be validated for this request.
    """
    return bool(getattr(g, "auth_via_cookie", False)) and request.method in _CSRF_PROTECTED_METHODS


def csrf_token_valid() -> bool:
    """Validate the X-CSRF-Token header against the csrf_token cookie.

    Double-submit pattern: the CSRF cookie is deliberately non-HttpOnly so
    portal JS can read it and echo it back in the header. A cross-site
    attacker can trigger the cookie to be sent automatically but cannot read
    its value (same-origin policy) to reproduce it in the header.

    Returns:
        True if both are present and match (constant-time comparison).
    """
    cookie_token = request.cookies.get(CSRF_TOKEN_COOKIE)
    header_token = request.headers.get(CSRF_HEADER)
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


def require_tenant(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator to require a valid tenant claim.

    Runs first, before any scope checks. Returns 403 if tenant claim is missing
    or the token is invalid.

    Args:
        func: Async route handler to protect.

    Returns:
        Decorated function.
    """

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        # Validate token and extract claims
        token_valid = await _validate_and_store_token()

        if not token_valid:
            return jsonify({"error": "Unauthorized: missing or invalid token"}), 403

        claims = current_claims()
        if not claims:
            return jsonify({"error": "Unauthorized: invalid token"}), 403

        # Verify tenant claim is present
        if not claims.get("tenant"):
            return jsonify({"error": "Unauthorized: missing tenant claim"}), 401

        # Cookie-authenticated, state-changing requests must carry a matching
        # CSRF token (double-submit); bearer-header requests are exempt.
        if _csrf_check_required() and not csrf_token_valid():
            return jsonify({"error": "Forbidden: CSRF token missing or invalid"}), 403

        # Call the original handler
        return await func(*args, **kwargs)

    return wrapper


def require_scope(*required_scopes: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator to require specific scopes.

    Returns 403 unless token's scope set satisfies all required scopes.
    Checks scopes only, never branches on role names.

    Supports wildcard matching:
    - Exact match: 'resource:action'
    - Wildcard resource: 'resource:*'
    - Wildcard action: '*:action'
    - Wildcard all: '*:*'

    Args:
        required_scopes: Variable number of required scope strings.
                        Each scope is matched with exact or wildcard patterns.

    Returns:
        Decorator function.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Validate token and extract claims (tenant-first runs here implicitly)
            token_valid = await _validate_and_store_token()

            if not token_valid:
                return jsonify({"error": "Unauthorized: missing or invalid token"}), 403

            claims = current_claims()
            if not claims:
                return jsonify({"error": "Unauthorized: invalid token"}), 403

            # Verify tenant claim is present (tenant-first)
            if not claims.get("tenant"):
                return jsonify({"error": "Unauthorized: missing tenant claim"}), 401

            # Check scopes
            token_scope = claims.get("scope", "")
            if not token_scope:
                return jsonify({"error": "Forbidden: insufficient privileges"}), 403

            # Parse token scopes (space-separated)
            token_scopes = set(token_scope.split())

            # Verify all required scopes are satisfied
            for required_scope in required_scopes:
                if not _scope_satisfied(required_scope, token_scopes):
                    return jsonify({"error": "Forbidden: insufficient privileges"}), 403

            # Cookie-authenticated, state-changing requests must carry a matching
            # CSRF token (double-submit); bearer-header requests are exempt.
            if _csrf_check_required() and not csrf_token_valid():
                return jsonify({"error": "Forbidden: CSRF token missing or invalid"}), 403

            # Call the original handler
            return await func(*args, **kwargs)

        return wrapper

    return decorator


# Session-based authentication (SASE module)


async def _validate_and_store_session(
    session_token: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate session cookie via DAL and return (user_dict, tenant).

    Args:
        session_token: Session token from cookie.

    Returns:
        Tuple of (user_dict, tenant) if valid, (None, None) otherwise.
        user_dict contains: id, username, email, role, tenant, created_at, is_active.
    """
    if not session_token:
        return None, None

    try:
        dal = current_app.config.get("DAL")
        if not dal:
            logger.error("session_validation_failed", reason="dal_not_configured")
            return None, None

        # Query session via DAL (session token is unique)
        rowset = await dal(dal.sessions.token == session_token).select()
        session_row = rowset.first()

        if not session_row:
            logger.debug("session_not_found", token=session_token[:8])
            return None, None

        # Check if session is expired
        if session_row.expires_at < datetime.utcnow():
            logger.debug(
                "session_expired",
                session_id=session_row.id[:8],
                token=session_token[:8],
            )
            # Clean up expired session
            await dal(dal.sessions.id == session_row.id).delete()
            return None, None

        # Get user for this session (tenant-scoped)
        user_rowset = await dal(
            (dal.users.id == session_row.user_id)
            & (dal.users.tenant == session_row.tenant)
            & (dal.users.is_active == True)  # noqa: E712
        ).select()

        user_row = user_rowset.first()
        if not user_row:
            logger.debug(
                "user_not_found_for_session",
                user_id=session_row.user_id,
                tenant=session_row.tenant,
            )
            return None, None

        user_dict = {
            "id": user_row.id,
            "username": user_row.username,
            "email": user_row.email,
            "role": user_row.role or "reporter",
            "tenant": user_row.tenant,
            "created_at": user_row.created_at,
            "is_active": bool(user_row.is_active),
        }

        return user_dict, session_row.tenant

    except Exception as e:
        logger.error("session_validation_error", token=session_token[:8], error=str(e))
        return None, None


def require_session_user(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator to require a valid session cookie.

    Reads `sasewaddle_session` cookie, validates it via the DAL, and attaches
    the authenticated user to `g.user` with tenant isolation. Returns 401 if
    the cookie is missing, invalid, or expired.

    Args:
        func: Async route handler to protect.

    Returns:
        Decorated function.
    """

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        session_token = request.cookies.get("sasewaddle_session")
        if not session_token:
            logger.debug("session_cookie_missing")
            return jsonify({"error": "Unauthorized: session cookie required"}), 401

        user_dict, tenant = await _validate_and_store_session(session_token)
        if not user_dict or not tenant:
            logger.warning("session_validation_failed", token=session_token[:8])
            return jsonify({"error": "Unauthorized: invalid or expired session"}), 401

        # Attach user and tenant to request context
        g.user = user_dict
        g.tenant = tenant

        logger.info(
            "session_authenticated",
            user_id=user_dict["id"],
            username=user_dict["username"],
            tenant=tenant,
        )

        return await func(*args, **kwargs)

    return wrapper


def require_role(role: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator to require a specific role.

    Must be used with @require_session_user or after session validation.
    Allows admin role to bypass (admin has all permissions).

    Args:
        role: Required role name (e.g., "admin", "reporter").

    Returns:
        Decorator function.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Ensure session is validated first
            if not hasattr(g, "user"):
                return jsonify({"error": "Unauthorized: session required"}), 401

            user = g.user
            user_role = user.get("role", "reporter")

            # Admin bypasses all role checks
            if user_role == "admin" or user_role == role:
                return await func(*args, **kwargs)

            logger.warning(
                "role_check_failed",
                user_id=user.get("id"),
                required_role=role,
                user_role=user_role,
            )
            return jsonify({"error": f"Forbidden: role {role} required"}), 403

        return wrapper

    return decorator


def require_permission(perm: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator to require a specific permission.

    Permission is checked via role-based mapping (admin has all, reporter has read-only).
    Must be used with @require_session_user or after session validation.

    Args:
        perm: Permission name (e.g., "view_dashboard", "edit_rules").

    Returns:
        Decorator function.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Ensure session is validated first
            if not hasattr(g, "user"):
                return jsonify({"error": "Unauthorized: session required"}), 401

            user = g.user
            user_role = user.get("role", "reporter")

            # Admin has all permissions
            if user_role == "admin":
                return await func(*args, **kwargs)

            # Reporter permissions (read-only)
            reporter_permissions = {
                "view_dashboard",
                "view_metrics",
                "view_clients",
                "view_clusters",
                "view_status",
                "view_rules",
            }

            if user_role == "reporter" and perm in reporter_permissions:
                return await func(*args, **kwargs)

            logger.warning(
                "permission_check_failed",
                user_id=user.get("id"),
                required_permission=perm,
                user_role=user_role,
            )
            return jsonify({"error": f"Forbidden: permission {perm} required"}), 403

        return wrapper

    return decorator


def require_admin(func: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator to require admin access.

    Allows admin via:
    - Session role == "admin"
    - Bearer JWT with scope "*:admin"

    Returns 403 if neither condition is met. Supports both session and JWT auth.

    Args:
        func: Async route handler to protect.

    Returns:
        Decorated function.
    """

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        # Check session auth first
        if hasattr(g, "user"):
            user = g.user
            if user.get("role") == "admin":
                logger.info("admin_access_granted_via_session", user_id=user.get("id"))
                return await func(*args, **kwargs)

        # Check JWT auth (Bearer token or access_token cookie)
        token_valid = await _validate_and_store_token()
        if token_valid:
            claims = current_claims()
            if claims and claims.get("tenant"):
                token_scopes = set(claims.get("scope", "").split())
                if _scope_satisfied("*:admin", token_scopes):
                    # Cookie-authenticated, state-changing requests must carry
                    # a matching CSRF token; bearer-header requests are exempt.
                    if _csrf_check_required() and not csrf_token_valid():
                        return (
                            jsonify({"error": "Forbidden: CSRF token missing or invalid"}),
                            403,
                        )
                    logger.info(
                        "admin_access_granted_via_jwt",
                        user_id=claims.get("sub"),
                    )
                    return await func(*args, **kwargs)

        logger.warning("admin_access_denied")
        return jsonify({"error": "Forbidden: admin role required"}), 403

    return wrapper


def _verify_headend_token(token: str | None) -> bool:
    """Verify headend API token using constant-time comparison.

    Args:
        token: The Bearer token to verify.

    Returns:
        True if token matches HEADEND_API_TOKEN, False otherwise.
    """
    expected = os.getenv("HEADEND_API_TOKEN", "")
    if not expected or not token:
        return False
    return hmac.compare_digest(token, expected)


def _verify_bootstrap_token(token: str | None) -> bool:
    """Verify bootstrap token using constant-time comparison.

    Args:
        token: The token to verify.

    Returns:
        True if token matches ENROLLMENT_BOOTSTRAP_TOKEN, False otherwise.
    """
    expected = os.getenv("ENROLLMENT_BOOTSTRAP_TOKEN", "")
    if not expected or not token:
        return False
    return hmac.compare_digest(token, expected)


# Per-token scope allowlists for legacy tokens (least privilege enforcement)
HEADEND_TOKEN_SCOPES = frozenset({"firewall:read", "wireguard:read", "ports:read", "metrics:write"})
BOOTSTRAP_TOKEN_SCOPES = frozenset({"certs:issue"})


async def _extract_machine_identity(
    token: str,
    *required_scopes: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Extract and validate machine-JWT identity.

    Decodes the token, checks aud=="headend" and required scopes.
    T4 denylist: rejects tokens whose jti is revoked (via is_jti_revoked).

    Args:
        token: Bearer token to decode.
        required_scopes: Required scopes (space-separated string expected in token).

    Returns:
        Tuple of (claims, error_message) if valid, (None, error_msg) otherwise.
    """
    key_provider = current_app.config.get("KEY_PROVIDER")
    if not key_provider:
        return None, "key_provider_not_configured"

    claims = decode_token(token, key_provider)
    if not claims:
        return None, "invalid_or_expired_token"

    # Tenant-first: every token MUST carry a non-empty tenant claim
    if not claims.get("tenant"):
        return None, "missing_tenant"

    # Machine-JWT must have aud=="headend"
    if claims.get("aud") != "headend":
        return None, "invalid_audience"

    # Check required scopes
    token_scope_str = claims.get("scope", "")
    if not token_scope_str:
        return None, "missing_scopes"

    token_scopes = set(token_scope_str.split())

    for required in required_scopes:
        if not _scope_satisfied(required, token_scopes):
            return None, f"insufficient_scope:{required}"

    # T4: Check denylist (jti revocation) using cache
    cache = current_app.config.get("CACHE")
    if cache:
        from hub_api.auth.refresh import is_jti_revoked

        jti = claims.get("jti")
        if jti and await is_jti_revoked(jti, cache):
            return None, "revoked"

    return claims, None


def require_machine_jwt(
    *required_scopes: str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator to require machine-JWT with specific scopes.

    Supports dual-accept: when flag `tobogganing.core.machine_jwt_required` is OFF,
    accepts either a valid machine-JWT OR legacy static tokens (headend/bootstrap).
    When flag is ON, requires machine-JWT only.

    Sets g.machine_tenant and g.machine_sub on success.

    Args:
        required_scopes: Scopes required in the machine-JWT (e.g., "firewall:read").

    Returns:
        Decorator function.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            # Extract Bearer token
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return jsonify({"error": "Unauthorized: invalid authorization header"}), 401

            token = auth_header[7:].strip()
            if not token:
                return jsonify({"error": "Unauthorized: missing token"}), 401

            # Try machine-JWT first
            claims, error = await _extract_machine_identity(token, *required_scopes)
            if claims:
                # Valid machine-JWT: set context and proceed
                g.machine_tenant = claims.get("tenant")
                g.machine_sub = claims.get("sub")
                logger.info(
                    "machine_jwt_authenticated",
                    sub=g.machine_sub,
                    tenant=g.machine_tenant,
                    scopes=required_scopes,
                )
                return await func(*args, **kwargs)

            # Machine-JWT failed; check flag for legacy fallback
            flag_on = feature_enabled("tobogganing.core", "machine_jwt_required")

            if not flag_on:
                # Dual-accept: try legacy static tokens with per-token allowlists
                allowed_scopes = None
                if _verify_headend_token(token):
                    allowed_scopes = HEADEND_TOKEN_SCOPES
                elif _verify_bootstrap_token(token):
                    allowed_scopes = BOOTSTRAP_TOKEN_SCOPES
                else:
                    # No valid legacy token
                    logger.warning(
                        "machine_jwt_auth_failed_flag_off",
                        error=error,
                        scopes=required_scopes,
                    )
                    return jsonify({"error": "Unauthorized: invalid token"}), 401

                # Enforce required scopes against token's allowlist (least privilege)
                required_scope_set = set(required_scopes)
                if not required_scope_set.issubset(allowed_scopes):
                    logger.warning(
                        "legacy_token_insufficient_scope",
                        required=required_scopes,
                        allowed=list(allowed_scopes),
                    )
                    return (
                        jsonify({"error": "Forbidden: insufficient scope for legacy token"}),
                        403,
                    )

                # Legacy static tokens carry no tenant claim; every token MUST
                # carry tenant, so they are rejected (no "default" fallback).
                logger.warning(
                    "legacy_token_rejected_missing_tenant",
                    scopes=required_scopes,
                )
                return (
                    jsonify({"error": "Unauthorized: missing tenant claim"}),
                    401,
                )
            else:
                # Flag ON: machine-JWT required, legacy disabled
                logger.warning(
                    "machine_jwt_required_flag_on",
                    error=error,
                    scopes=required_scopes,
                )
                return (
                    jsonify({"error": "Unauthorized: machine-JWT required"}),
                    401,
                )

        return wrapper

    return decorator


def _cookie_secure() -> bool:
    """Whether Secure should be set on auth/session cookies.

    Defaults to True in every non-dev environment, regardless of what
    X-Forwarded-Proto says: this service is never directly internet-facing
    outside local dev (security.md Kubernetes Network Security -- an
    Ingress/Gateway API always terminates TLS in front of it), and
    X-Forwarded-Proto alone is client-influenced whenever the proxy in
    front doesn't unconditionally overwrite it rather than merely pass it
    through. In dev (ENV=dev, typically no TLS-terminating proxy), honor
    X-Forwarded-Proto so local http:// testing still round-trips cookies.
    """
    if not _DEV_ENV:
        return True
    return request.headers.get("X-Forwarded-Proto", "").lower() == "https"


async def revoke_current_access_token() -> None:
    """Best-effort denylist of the presented access JWT (bearer header or cookie).

    Called by the browser/portal logout route (api/auth_routes.py) so a
    logged-out access JWT stops authenticating immediately via
    _validate_and_store_token's jti check, rather than remaining valid for
    its full natural TTL (up to ACCESS_TOKEN_COOKIE_MAX_AGE) after logout
    only revokes the refresh token. Mirrors the machine-JWT jti-denylist
    pattern (core/api/jwt.py's _revoke_jti / auth/refresh.py's
    is_jti_revoked) -- durable across pods/restarts via the shared cache,
    capped to the token's own remaining lifetime. Never raises: a
    decode/cache failure here must never block logout.
    """
    token = _extract_token_from_header() or request.cookies.get(ACCESS_TOKEN_COOKIE)
    if not token:
        return

    key_provider = current_app.config.get("KEY_PROVIDER")
    cache = current_app.config.get("CACHE")
    if not key_provider or not cache:
        return

    claims = decode_token(token, key_provider)
    if not claims:
        return

    jti = claims.get("jti")
    if not jti:
        return

    exp = claims.get("exp")
    now = int(time.time())
    ttl = max(int(exp) - now, 60) if exp else int(ACCESS_TOKEN_COOKIE_MAX_AGE)
    try:
        await cache.set("auth", "revoked_jti", jti, value="1", ttl_seconds=ttl)
        logger.info("access_jti_revoked", jti_prefix=jti[:8])
    except CacheUnavailable as e:
        logger.warning("access_jti_revocation_cache_unavailable", error=str(e))


def set_session_cookie(
    response: Response,
    session_id: str,
) -> None:
    """Set secure session cookie on response.

    Attributes: max_age 8h, httponly, samesite=Lax, secure per _cookie_secure()
    (True outside local dev; dev honors X-Forwarded-Proto).

    Args:
        response: Quart response object.
        session_id: Session token to set in cookie.
    """
    secure = _cookie_secure()

    response.set_cookie(
        "sasewaddle_session",
        session_id,
        max_age=8 * 3600,  # 8 hours
        httponly=True,
        samesite="Lax",
        secure=secure,
    )

    logger.info(
        "session_cookie_set",
        secure=secure,
        max_age_hours=8,
    )


def clear_session_cookie(response: Response) -> None:
    """Clear session cookie from response.

    Args:
        response: Quart response object.
    """
    response.set_cookie(
        "sasewaddle_session",
        "",
        max_age=0,
        httponly=True,
        samesite="Lax",
    )

    logger.info("session_cookie_cleared")


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """Set browser auth cookies: access token, refresh token, and a fresh CSRF token.

    Called by api/auth_routes.py on successful login/refresh. HttpOnly +
    Secure (when behind TLS) + SameSite=Strict on the two token cookies — this
    API is XHR/fetch-only (no cookie-bearing top-level cross-site navigation
    depends on these), so Strict has no functional cost here and is the
    strongest available setting. The CSRF cookie is deliberately NOT HttpOnly:
    the double-submit pattern requires portal JS to read it and echo it back
    in the X-CSRF-Token header (see csrf_token_valid).

    This is purely additive to the existing Authorization: Bearer flow — it
    does not change what auth_routes.py returns in the JSON response body.

    Args:
        response: Quart response object to attach cookies to.
        access_token: Signed JWT access token (as returned in the JSON body).
        refresh_token: Opaque refresh token string (as returned in the JSON body).
    """
    secure = _cookie_secure()

    response.set_cookie(
        ACCESS_TOKEN_COOKIE,
        access_token,
        max_age=ACCESS_TOKEN_COOKIE_MAX_AGE,
        httponly=True,
        samesite="Strict",
        secure=secure,
        path="/api/v1",
    )
    response.set_cookie(
        REFRESH_TOKEN_COOKIE,
        refresh_token,
        max_age=REFRESH_TOKEN_COOKIE_MAX_AGE,
        httponly=True,
        samesite="Strict",
        secure=secure,
        # Scoped tighter than the access token: only auth_bp routes
        # (refresh-token, logout) ever need to read this cookie, limiting
        # its exposure surface on every other request.
        path="/api/v1/auth",
    )
    response.set_cookie(
        CSRF_TOKEN_COOKIE,
        secrets.token_urlsafe(32),
        max_age=ACCESS_TOKEN_COOKIE_MAX_AGE,
        httponly=False,
        samesite="Strict",
        secure=secure,
        path="/api/v1",
    )

    logger.info("auth_cookies_set", secure=secure)


def clear_auth_cookies(response: Response) -> None:
    """Clear the access/refresh/CSRF auth cookies (called on logout).

    Args:
        response: Quart response object.
    """
    response.set_cookie(
        ACCESS_TOKEN_COOKIE,
        "",
        max_age=0,
        httponly=True,
        samesite="Strict",
        path="/api/v1",
    )
    response.set_cookie(
        REFRESH_TOKEN_COOKIE,
        "",
        max_age=0,
        httponly=True,
        samesite="Strict",
        path="/api/v1/auth",
    )
    response.set_cookie(
        CSRF_TOKEN_COOKIE,
        "",
        max_age=0,
        httponly=False,
        samesite="Strict",
        path="/api/v1",
    )

    logger.info("auth_cookies_cleared")
