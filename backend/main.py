"""Production FastAPI server exposing the Syrotech Multi-OLT manager API over LAN."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Path as ApiPath, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parent
load_dotenv(BACKEND_DIR / ".env", override=False)

_log_level = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, _log_level, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("syrotech_api")

from auth import (
    create_access_token,
    get_current_token,
    get_current_user,
    login_rate_limiter,
    revoke_access_token,
    validate_auth_config,
    verify_app_credentials,
)
from olt_service import OltSessionManager, UpstreamOltError

APP_ENV = os.getenv("APP_ENV", "production").strip().lower()
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "false").strip().lower() in {"1", "true", "yes"}
NGROK_ENABLED = os.getenv("NGROK_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
PORT = int(os.getenv("PORT", "8000"))


def _normalize_ngrok_domain(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if "://" in cleaned:
        from urllib.parse import urlsplit

        cleaned = urlsplit(cleaned).netloc
    cleaned = cleaned.split("/", 1)[0].strip()
    return cleaned or None


NGROK_DOMAIN = _normalize_ngrok_domain(os.getenv("NGROK_DOMAIN", ""))

olt_manager = OltSessionManager()


def _attach_ngrok_if_enabled(fastapi_app: FastAPI) -> None:
    if not NGROK_ENABLED:
        return

    token = os.getenv("NGROK_AUTHTOKEN", "").strip()
    if not token or token.upper().startswith(("CHANGE_ME", "YOUR_", "REPLACE_")):
        raise RuntimeError(
            "NGROK_ENABLED=true requires a valid NGROK_AUTHTOKEN in backend/.env."
        )

    # Validate secrets & OLT config BEFORE opening a public tunnel
    validate_auth_config()
    olt_manager.configure_from_env()

    import ngrok_fastapi

    ngrok_fastapi.attach(
        fastapi_app,
        ngrok_fastapi.Config(
            port=PORT,
            url=NGROK_DOMAIN,
        ),
    )
    logger.info(
        "ngrok tunnel attached for localhost:%d%s",
        PORT,
        f" (domain={NGROK_DOMAIN})" if NGROK_DOMAIN else " (default dev domain)",
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on missing/placeholder secrets or OLT config
    validate_auth_config()
    olt_manager.configure_from_env()
    logger.info("Starting Syrotech OLT Manager API (env=%s, docs=%s)", APP_ENV, ENABLE_DOCS)
    # Best-effort OLT connection: server stays up so technicians can tap Retry/Reconnect
    statuses = olt_manager.connect_all()
    up = sum(1 for s in statuses if s["connected"])
    logger.info("Initial OLT connection check: %d/%d connected", up, len(statuses))
    yield
    olt_manager.close_all()
    logger.info("Syrotech OLT Manager API shut down cleanly")


app = FastAPI(
    title="Syrotech OLT Manager API",
    version="1.0.0",
    description="Direct-HTTP local LAN API for Syrotech GPON OLTs (no browser automation, no CSV).",
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url="/redoc" if ENABLE_DOCS else None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
    lifespan=lifespan,
)

_cors_raw = os.getenv("CORS_ORIGINS", "*").strip()
_cors_origins = ["*"] if _cors_raw == "*" else [o.strip() for o in _cors_raw.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_cors_raw != "*",
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
)

_attach_ngrok_if_enabled(app)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/"):
        # Never cache responses containing PPPoE/Wi-Fi secrets or JWTs
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error."},
    )


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    # Trust X-Forwarded-For only from local loopback proxy (e.g., ngrok tunnel)
    if peer in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip()
    return peer


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict[str, str]


class OnuDetailsRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    optical_href: str | None = Field(default=None, max_length=256)
    config_href: str | None = Field(default=None, max_length=256)
    reboot_href: str | None = Field(default=None, max_length=256)
    description: str | None = Field(default=None, max_length=128)
    pon_port: str | None = Field(default=None, max_length=32)
    onu_id: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, max_length=32)


class RebootRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    reboot_href: str = Field(..., min_length=1, max_length=256)
    confirm: bool = False


# ---------------------------------------------------------------------------
# Health (Unauthenticated Liveness Probe)
# ---------------------------------------------------------------------------
@app.get("/api/health")
def health() -> dict[str, Any]:
    statuses = olt_manager.get_statuses()
    return {
        "status": "ok",
        "service": "syrotech-olt-api",
        "olts_connected": sum(1 for s in statuses if s["connected"]),
        "olts_total": len(statuses),
    }


# ---------------------------------------------------------------------------
# 1. Auth Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/auth/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request) -> LoginResponse:
    ip = _client_ip(request)
    login_rate_limiter.check_allowed(ip)

    if not verify_app_credentials(payload.username, payload.password):
        login_rate_limiter.record_failure(ip)
        logger.warning("Failed login attempt for user='%s' from %s", payload.username.strip(), ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    login_rate_limiter.clear(ip)
    username = payload.username.strip()
    token, expires_in = create_access_token(username)
    logger.info("User '%s' signed in from %s", username, ip)
    return LoginResponse(
        access_token=token,
        expires_in=expires_in,
        user={"username": username},
    )


@app.post("/api/auth/logout")
def logout(
    request: Request,
    user: str = Depends(get_current_user),
    token: str = Depends(get_current_token),
) -> dict[str, Any]:
    revoke_access_token(token)
    logger.info("User '%s' signed out from %s (token revoked)", user, _client_ip(request))
    return {"success": True, "message": "Logged out."}


# ---------------------------------------------------------------------------
# 2. OLT Status & Connection Control
# ---------------------------------------------------------------------------
@app.get("/api/olts/status")
def olts_status(_user: str = Depends(get_current_user)) -> dict[str, Any]:
    statuses = olt_manager.get_statuses()
    connected_count = sum(1 for s in statuses if s["connected"])
    return {
        "olts": statuses,
        "connected_count": connected_count,
        "total_count": len(statuses),
        "all_offline": connected_count == 0,
    }


@app.post("/api/olts/reconnect")
def olts_reconnect(request: Request, user: str = Depends(get_current_user)) -> dict[str, Any]:
    logger.info("User '%s' (%s) triggered OLT reconnect", user, _client_ip(request))
    statuses = olt_manager.connect_all()
    connected_count = sum(1 for s in statuses if s["connected"])
    return {
        "olts": statuses,
        "connected_count": connected_count,
        "total_count": len(statuses),
        "all_offline": connected_count == 0,
    }


# ---------------------------------------------------------------------------
# 3. ONU Search
# ---------------------------------------------------------------------------
@app.get("/api/onus/search")
def search_onus(
    request: Request,
    q: str = Query(..., min_length=1, max_length=100, description="Customer name, ONU ID, or serial/Info"),
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    logger.info("Search q='%s' by user='%s' (%s)", q.strip(), user, _client_ip(request))
    try:
        return olt_manager.search_onus(q)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 4. ONU Full Details
# ---------------------------------------------------------------------------
@app.post("/api/onus/details")
def onu_details(
    payload: OnuDetailsRequest,
    _user: str = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return olt_manager.get_onu_details(
            payload.olt_short,
            optical_href=payload.optical_href,
            config_href=payload.config_href,
            reboot_href=payload.reboot_href,
            description=payload.description,
            pon_port=payload.pon_port,
            onu_id=payload.onu_id,
            status=payload.status,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.get("/api/onus/{olt_short}/{ponid}/{onuid}")
def onu_details_by_ids(
    olt_short: str = ApiPath(..., min_length=1, max_length=64),
    ponid: int = ApiPath(..., ge=1, le=64),
    onuid: int = ApiPath(..., ge=1, le=1024),
    _user: str = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return olt_manager.get_onu_details_by_ids(olt_short, ponid, onuid)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 5. ONU Reboot (Explicit Confirmation + Strict who=1 Allow-List + Audit Log)
# ---------------------------------------------------------------------------
@app.post("/api/onus/reboot")
def reboot_onu(
    payload: RebootRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if payload.confirm is not True:
        logger.warning("Rejected unconfirmed reboot request by user='%s' (%s)", user, ip)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to reboot an ONU.",
        )
    try:
        result = olt_manager.reboot_onu(payload.olt_short, payload.reboot_href)
        logger.info(
            "AUDIT REBOOT user='%s' ip=%s olt=%s target=%s alert='%s'",
            user,
            ip,
            payload.olt_short,
            payload.reboot_href,
            result.get("alert_text") or "",
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        logger.warning(
            "Blocked invalid reboot link by user='%s' ip=%s error='%s'", user, ip, exc
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        logger.error("Upstream reboot error on olt=%s: %s", payload.olt_short, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


if __name__ == "__main__":
    import uvicorn

    listen_host = os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0"
    uvicorn.run(app, host=listen_host, port=PORT, server_header=False)
