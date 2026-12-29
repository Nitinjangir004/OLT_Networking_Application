"""Production FastAPI server exposing the Syrotech Multi-OLT manager API over LAN/ngrok."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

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
from notes_db import NotesStore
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
notes_store = NotesStore()


def _attach_ngrok_if_enabled(fastapi_app: FastAPI) -> None:
    if not NGROK_ENABLED:
        return

    token = os.getenv("NGROK_AUTHTOKEN", "").strip()
    if not token or token.upper().startswith(("CHANGE_ME", "YOUR_", "REPLACE_")):
        raise RuntimeError(
            "NGROK_ENABLED=true requires a valid NGROK_AUTHTOKEN in backend/.env."
        )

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
    validate_auth_config()
    olt_manager.configure_from_env()
    notes_store.init_db()
    logger.info(
        "Starting Syrotech OLT Manager API (env=%s, docs=%s, notes_db=%s)",
        APP_ENV,
        ENABLE_DOCS,
        notes_store.db_path,
    )
    statuses = olt_manager.connect_all()
    up = sum(1 for s in statuses if s["connected"])
    logger.info("Initial OLT connection check: %d/%d connected", up, len(statuses))
    yield
    olt_manager.close_all()
    logger.info("Syrotech OLT Manager API shut down cleanly")


app = FastAPI(
    title="Syrotech OLT Manager API",
    version="1.2.0",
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
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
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
    if peer in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("x-forwarded-for", "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip()
    return peer


def _attach_note_counts(items: list[dict[str, Any]], olt_short: str | None = None) -> None:
    cache: dict[str, dict[str, int]] = {}
    for item in items:
        short = str(olt_short or item.get("olt_short") or "")
        if not short:
            item["note_count"] = 0
            continue
        if short not in cache:
            cache[short] = notes_store.get_note_counts_by_olt(short)
        key = str(item.get("description") or item.get("onu_id") or "").strip().lower()
        item["note_count"] = cache[short].get(key, 0)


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
    detail_href: str | None = Field(default=None, max_length=256)
    reboot_href: str | None = Field(default=None, max_length=256)
    deactivate_href: str | None = Field(default=None, max_length=256)
    activate_href: str | None = Field(default=None, max_length=256)
    delete_href: str | None = Field(default=None, max_length=256)
    description: str | None = Field(default=None, max_length=128)
    pon_port: str | None = Field(default=None, max_length=32)
    onu_id: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, max_length=32)


class RxBatchItem(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    optical_href: str = Field(..., min_length=1, max_length=256)


class RxBatchRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    items: list[RxBatchItem] = Field(..., max_length=150)


class RebootRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    reboot_href: str = Field(..., min_length=1, max_length=256)
    confirm: bool = False


class OnuActionRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    action: Literal["reboot", "deactivate", "activate", "delete"]
    action_href: str = Field(..., min_length=1, max_length=256)
    confirm: bool = False


class WifiUpdateRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    config_href: str = Field(..., min_length=1, max_length=256)
    ssid: str = Field(..., min_length=1, max_length=64)
    ssid_value: str | None = Field(default=None, max_length=64)
    name: str = Field(..., min_length=1, max_length=32)
    shared_key: str = Field(default="", max_length=63)
    confirm: bool = False


class OnuNameUpdateRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    detail_href: str = Field(..., min_length=1, max_length=256)
    name: str = Field(..., min_length=1, max_length=64)
    confirm: bool = False


class WanUpdateRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    config_href: str = Field(..., min_length=1, max_length=256)
    old_index: str | None = Field(default=None, max_length=16)
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=64)
    confirm: bool = False


class NoteCreateRequest(BaseModel):
    olt_short: str = Field(..., min_length=1, max_length=64)
    onu_name: str = Field(..., min_length=1, max_length=128)
    onu_id: str = Field(default="", max_length=64)
    pon_port: str = Field(default="", max_length=32)
    note: str = Field(..., min_length=1, max_length=1000)


class NoteUpdateRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=1000)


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
# 2. OLT Status, Reconnect & Browse By Port ID (fast default: include_rx=false)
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


@app.get("/api/olts/{olt_short}/ports/{ponid}/onus")
def list_port_onus(
    olt_short: str = ApiPath(..., min_length=1, max_length=64),
    ponid: int = ApiPath(..., ge=1, le=64),
    include_rx: bool = Query(default=False),
    _user: str = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        data = olt_manager.get_port_onus(olt_short, ponid, include_rx=include_rx)
        _attach_note_counts(data["onus"], olt_short=olt_short)
        return data
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 3. ONU Search (Fast Default: include_rx=false, Separated 200 -> 201) + On-Demand RX Batch
# ---------------------------------------------------------------------------
@app.get("/api/onus/search")
def search_onus(
    request: Request,
    q: str = Query(..., min_length=1, max_length=100, description="Customer name, ONU ID, or serial/Info"),
    olt: str = Query(default="all", max_length=16, description="Optional OLT filter: all, 200, or 201"),
    include_rx: bool = Query(default=False),
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    logger.info("Search q='%s' olt='%s' by user='%s' (%s)", q.strip().lower(), olt, user, _client_ip(request))
    try:
        result = olt_manager.search_onus(q, olt_filter=olt, include_rx=include_rx)
        for group in result.get("groups", []):
            _attach_note_counts(group["matches"], olt_short=group["olt_short"])
        _attach_note_counts(result.get("matches", []))
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post("/api/onus/rx")
def fetch_onus_rx_batch(
    payload: RxBatchRequest,
    _user: str = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        readings = olt_manager.fetch_rx_batch(
            payload.olt_short,
            [{"key": i.key, "optical_href": i.optical_href} for i in payload.items],
        )
        return {"olt_short": payload.olt_short, "readings": readings}
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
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
        details = olt_manager.get_onu_details(
            payload.olt_short,
            optical_href=payload.optical_href,
            config_href=payload.config_href,
            detail_href=payload.detail_href,
            reboot_href=payload.reboot_href,
            deactivate_href=payload.deactivate_href,
            activate_href=payload.activate_href,
            delete_href=payload.delete_href,
            description=payload.description,
            pon_port=payload.pon_port,
            onu_id=payload.onu_id,
            status=payload.status,
        )
        details["note_count"] = len(
            notes_store.list_notes(olt_short=details["olt_short"], onu_name=details["description"])
        )
        return details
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
        details = olt_manager.get_onu_details_by_ids(olt_short, ponid, onuid)
        details["note_count"] = len(
            notes_store.list_notes(olt_short=details["olt_short"], onu_name=details["description"])
        )
        return details
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 5. ONU Actions (Reboot / Deactivate / Activate / Delete — Confirmed + Audited)
# ---------------------------------------------------------------------------
@app.post("/api/onus/action")
def onu_action(
    payload: OnuActionRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if payload.confirm is not True:
        logger.warning(
            "Rejected unconfirmed %s request by user='%s' (%s)", payload.action, user, ip
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Explicit confirmation (confirm=true) is required to {payload.action} an ONU.",
        )
    try:
        result = olt_manager.execute_onu_action(
            payload.olt_short, payload.action, payload.action_href
        )
        logger.info(
            "AUDIT %s user='%s' ip=%s olt=%s target=%s alert='%s'",
            payload.action.upper(),
            user,
            ip,
            payload.olt_short,
            payload.action_href,
            result.get("alert_text") or "",
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        logger.warning(
            "Blocked invalid %s link by user='%s' ip=%s error='%s'",
            payload.action,
            user,
            ip,
            exc,
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        logger.error("Upstream %s error on olt=%s: %s", payload.action, payload.olt_short, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post("/api/onus/reboot")
def reboot_onu(
    payload: RebootRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    return onu_action(
        OnuActionRequest(
            olt_short=payload.olt_short,
            action="reboot",
            action_href=payload.reboot_href,
            confirm=payload.confirm,
        ),
        request,
        user,
    )


@app.post("/api/onus/wifi/update")
def update_onu_wifi(
    payload: WifiUpdateRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if payload.confirm is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to update Wi-Fi settings.",
        )
    try:
        result = olt_manager.update_wifi_ssid(
            payload.olt_short,
            config_href=payload.config_href,
            ssid_label=payload.ssid,
            ssid_value=payload.ssid_value,
            new_name=payload.name,
            new_shared_key=payload.shared_key,
        )
        # Never log shared_key!
        logger.info(
            "AUDIT WIFI_UPDATE user='%s' ip=%s olt=%s ssid='%s' name='%s' alert='%s'",
            user,
            ip,
            payload.olt_short,
            payload.ssid,
            payload.name,
            result.get("alert_text") or "",
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        logger.error("Upstream Wi-Fi update error on olt=%s: %s", payload.olt_short, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post("/api/onus/name/update")
def update_onu_name(
    payload: OnuNameUpdateRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if payload.confirm is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to edit ONU name.",
        )
    try:
        result = olt_manager.update_onu_name(
            payload.olt_short,
            detail_href=payload.detail_href,
            new_name=payload.name,
        )
        logger.info(
            "AUDIT ONU_NAME_UPDATE user='%s' ip=%s olt=%s target=%s name='%s' alert='%s'",
            user,
            ip,
            payload.olt_short,
            payload.detail_href,
            result.get("description"),
            result.get("alert_text") or "",
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        logger.error("Upstream ONU name update error on olt=%s: %s", payload.olt_short, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@app.post("/api/onus/wan/update")
def update_onu_wan(
    payload: WanUpdateRequest,
    request: Request,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    ip = _client_ip(request)
    if payload.confirm is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to edit WAN settings.",
        )
    try:
        result = olt_manager.update_wan_pppoe(
            payload.olt_short,
            config_href=payload.config_href,
            old_index=payload.old_index,
            new_username=payload.username,
            new_password=payload.password,
        )
        # Never log PPPoE password!
        logger.info(
            "AUDIT WAN_UPDATE user='%s' ip=%s olt=%s username='%s' deleted_old=%s committed=%s alert='%s'",
            user,
            ip,
            payload.olt_short,
            result.get("username"),
            result.get("deleted_old_index"),
            result.get("committed"),
            result.get("alert_text") or "",
        )
        return result
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except UpstreamOltError as exc:
        logger.error("Upstream WAN update error on olt=%s: %s", payload.olt_short, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# 6. Notes / Remarks CRUD (SQLite)
# ---------------------------------------------------------------------------
@app.get("/api/notes")
def list_notes(
    olt_short: str | None = Query(default=None, max_length=16),
    onu_name: str | None = Query(default=None, max_length=128),
    q: str | None = Query(default=None, max_length=100),
    _user: str = Depends(get_current_user),
) -> dict[str, Any]:
    notes = notes_store.list_notes(olt_short=olt_short, onu_name=onu_name, q=q)
    return {"notes": notes, "count": len(notes)}


@app.post("/api/notes", status_code=status.HTTP_201_CREATED)
def create_note(
    payload: NoteCreateRequest,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    if not payload.note.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Note cannot be empty.")
    created = notes_store.create_note(
        olt_short=payload.olt_short,
        onu_name=payload.onu_name,
        onu_id=payload.onu_id,
        pon_port=payload.pon_port,
        note=payload.note,
        created_by=user,
    )
    logger.info(
        "Note #%d created by user='%s' for %s (%s)",
        created["id"],
        user,
        created["onu_name"],
        created["olt_short"],
    )
    return created


@app.put("/api/notes/{note_id}")
def update_note(
    note_id: int = ApiPath(..., ge=1),
    payload: NoteUpdateRequest = ...,
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    if not payload.note.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Note cannot be empty.")
    updated = notes_store.update_note(note_id, note=payload.note)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found.")
    logger.info("Note #%d updated by user='%s'", note_id, user)
    return updated


@app.delete("/api/notes/{note_id}")
def delete_note(
    note_id: int = ApiPath(..., ge=1),
    user: str = Depends(get_current_user),
) -> dict[str, Any]:
    deleted = notes_store.delete_note(note_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found.")
    logger.info("Note #%d deleted by user='%s'", note_id, user)
    return {"success": True, "deleted_id": note_id}


if __name__ == "__main__":
    import uvicorn

    listen_host = os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0"
    uvicorn.run(app, host=listen_host, port=PORT, server_header=False)
