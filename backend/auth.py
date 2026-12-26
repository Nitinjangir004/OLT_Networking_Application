"""Production JWT authentication, token revocation, and login rate limiting."""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

logger = logging.getLogger(__name__)

JWT_ALGORITHM = "HS256"
MIN_JWT_SECRET_LENGTH = 32
_PLACEHOLDER_PREFIXES = ("CHANGE_ME", "YOUR_", "REPLACE_")

_bearer_scheme = HTTPBearer(auto_error=False)


def _is_placeholder(value: str) -> bool:
    upper = value.strip().upper()
    return any(upper.startswith(p) for p in _PLACEHOLDER_PREFIXES)


def validate_auth_config() -> None:
    """Validate required auth environment variables before serving requests."""
    errors: list[str] = []
    app_user = os.getenv("APP_ADMIN_USER", "").strip()
    app_pass = os.getenv("APP_ADMIN_PASS", "")
    jwt_secret = os.getenv("JWT_SECRET", "").strip()

    if not app_user or _is_placeholder(app_user):
        errors.append("APP_ADMIN_USER must be set to a real value in backend/.env.")
    if not app_pass or _is_placeholder(app_pass) or len(app_pass) < 8:
        errors.append("APP_ADMIN_PASS must be set (minimum 8 characters, not a placeholder).")
    if not jwt_secret or _is_placeholder(jwt_secret) or len(jwt_secret) < MIN_JWT_SECRET_LENGTH:
        errors.append(
            f"JWT_SECRET must be set to a random value of at least {MIN_JWT_SECRET_LENGTH} characters."
        )

    if errors:
        raise RuntimeError("Invalid backend auth configuration:\n  - " + "\n  - ".join(errors))


def get_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "").strip()
    if not secret or _is_placeholder(secret) or len(secret) < MIN_JWT_SECRET_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET is missing or too short (minimum {MIN_JWT_SECRET_LENGTH} characters)."
        )
    return secret


def get_jwt_expire_hours() -> int:
    raw = os.getenv("JWT_EXPIRE_HOURS", "12").strip()
    try:
        hours = int(raw)
        return max(1, min(hours, 24 * 7))
    except ValueError:
        return 12


class TokenRevocationStore:
    """Thread-safe in-memory JTI revocation list with automatic expiry cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revoked: dict[str, int] = {}

    def _prune(self, now_ts: int) -> None:
        expired = [jti for jti, exp in self._revoked.items() if exp <= now_ts]
        for jti in expired:
            del self._revoked[jti]

    def revoke(self, jti: str, exp_ts: int) -> None:
        if not jti:
            return
        now_ts = int(time.time())
        with self._lock:
            self._prune(now_ts)
            if exp_ts > now_ts:
                self._revoked[jti] = exp_ts

    def is_revoked(self, jti: str | None) -> bool:
        if not jti:
            return True
        now_ts = int(time.time())
        with self._lock:
            self._prune(now_ts)
            return jti in self._revoked


class LoginRateLimiter:
    """Simple per-IP sliding-window failed-login limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _limits(self) -> tuple[int, int]:
        try:
            max_attempts = max(3, int(os.getenv("LOGIN_MAX_ATTEMPTS", "5")))
        except ValueError:
            max_attempts = 5
        try:
            window_seconds = max(15, int(os.getenv("LOGIN_WINDOW_SECONDS", "60")))
        except ValueError:
            window_seconds = 60
        return max_attempts, window_seconds

    def check_allowed(self, client_ip: str) -> None:
        max_attempts, window_seconds = self._limits()
        now = time.monotonic()
        with self._lock:
            bucket = self._failures[client_ip]
            while bucket and now - bucket[0] > window_seconds:
                bucket.popleft()
            if len(bucket) >= max_attempts:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed login attempts. Try again in {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )

    def record_failure(self, client_ip: str) -> None:
        _, window_seconds = self._limits()
        now = time.monotonic()
        with self._lock:
            bucket = self._failures[client_ip]
            while bucket and now - bucket[0] > window_seconds:
                bucket.popleft()
            bucket.append(now)

    def clear(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)


revocation_store = TokenRevocationStore()
login_rate_limiter = LoginRateLimiter()


def verify_app_credentials(username: str, password: str) -> bool:
    expected_user = os.getenv("APP_ADMIN_USER", "").strip()
    expected_pass = os.getenv("APP_ADMIN_PASS", "")
    if not expected_user or not expected_pass or _is_placeholder(expected_pass):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication is not properly configured on the server.",
        )
    user_ok = secrets.compare_digest(username.strip(), expected_user)
    pass_ok = secrets.compare_digest(password, expected_pass)
    return user_ok and pass_ok


def create_access_token(username: str) -> tuple[str, int]:
    expire_hours = get_jwt_expire_hours()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=expire_hours)
    payload: dict[str, Any] = {
        "sub": username,
        "jti": secrets.token_urlsafe(16),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, get_jwt_secret(), algorithm=JWT_ALGORITHM)
    return token, expire_hours * 3600


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session token expired. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if revocation_store.is_revoked(payload.get("jti")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been logged out. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


def revoke_access_token(token: str) -> None:
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
        jti = str(payload.get("jti") or "")
        exp = int(payload.get("exp") or 0)
        revocation_store.revoke(jti, exp)
    except jwt.InvalidTokenError:
        pass


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return username


def get_current_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return credentials.credentials
