"""Production direct-HTTP Syrotech OLT service wrapping olt_onu_optical_lookup_v6.py.

Constraints preserved:
  - No browser automation (Playwright/Selenium/Chrome)
  - No CSV exports
  - Strict 10-second per-OLT connection budget with HTTPS/HTTP fallback
  - Automatic single re-login retry if an OLT session expires (returns lgform)
  - Strict allow-list validation: only explicit ONU Reboot (who=1) can change state
  - Zero sensitive values (OLT password, PPPoE creds, Wi-Fi keys) written to logs
"""
from __future__ import annotations

import importlib.util
import logging
import os
import re
import sys
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from requests.exceptions import RequestException
from urllib3.exceptions import InsecureRequestWarning

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_SCRIPT_PATH = PROJECT_ROOT / "olt_onu_optical_lookup_v6.py"
_PLACEHOLDER_PREFIXES = ("CHANGE_ME", "YOUR_", "REPLACE_")


def _load_cli_module() -> Any:
    module_name = "olt_onu_optical_lookup_v6"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(module_name, CLI_SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load OLT client module from {CLI_SCRIPT_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


olt_v6 = _load_cli_module()

warnings.simplefilter("ignore", InsecureRequestWarning)


def _is_placeholder(value: str) -> bool:
    upper = value.strip().upper()
    return any(upper.startswith(p) for p in _PLACEHOLDER_PREFIXES)


def validate_olt_config() -> None:
    """Ensure OLT URLs and credentials are explicitly configured in backend/.env."""
    errors: list[str] = []
    env_urls = os.getenv("OLT_BASE_URLS", "").strip()
    username = os.getenv("OLT_USERNAME", "").strip()
    password = os.getenv("OLT_PASSWORD", "")

    if not env_urls:
        errors.append("OLT_BASE_URLS must be set in backend/.env (comma-separated URLs).")
    else:
        for raw in [u.strip() for u in env_urls.split(",") if u.strip()]:
            try:
                olt_v6.normalize_origin(raw)
            except RuntimeError as exc:
                errors.append(str(exc))

    if not username or _is_placeholder(username):
        errors.append("OLT_USERNAME must be set in backend/.env.")
    if not password or _is_placeholder(password):
        errors.append("OLT_PASSWORD must be set in backend/.env (not a placeholder).")

    if errors:
        raise RuntimeError("Invalid backend OLT configuration:\n  - " + "\n  - ".join(errors))


def parse_rx_dbm(rx_text: str | None) -> float | None:
    """Extract numeric dBm reading from strings like '-20.810(dBm)' or '-24.5 dBm'."""
    if not rx_text:
        return None
    match = re.search(r"(-?\d+(?:\.\d+)?)", rx_text)
    if not match:
        return None
    try:
        return round(float(match.group(1)), 3)
    except ValueError:
        return None


def validate_safe_relative_href(href: str, allowed_filenames: set[str]) -> str:
    """Ensure an href is a relative same-origin OLT page path (prevents SSRF & traversal)."""
    cleaned = (href or "").strip()
    if not cleaned:
        raise ValueError("Empty href.")
    if "\\" in cleaned or ".." in cleaned or cleaned.startswith("//"):
        raise ValueError("Invalid characters in OLT path.")
    parsed = urlsplit(cleaned)
    if parsed.scheme or parsed.netloc:
        raise ValueError("External or absolute URLs are not allowed.")
    filename = Path(parsed.path).name.lower()
    if filename not in {f.lower() for f in allowed_filenames}:
        raise ValueError(f"Unsupported OLT page target: {filename or '(empty)'}")
    allowed_paths = {f.lower() for f in allowed_filenames} | {
        f"/action/{f.lower()}" for f in allowed_filenames
    } | {f"action/{f.lower()}" for f in allowed_filenames}
    if parsed.path.lower() not in allowed_paths:
        raise ValueError(f"Unsupported OLT path: {parsed.path}")
    return cleaned


def validate_reboot_href(reboot_href: str) -> str:
    """Strictly allow-list only Syrotech ONU Reboot links (onuauthinfo.html?who=1&ponid=N&onuid=M)."""
    cleaned = validate_safe_relative_href(reboot_href, {olt_v6.ONU_LIST_FILENAME})
    parsed = urlsplit(cleaned)
    params = parse_qs(parsed.query, keep_blank_values=False)

    who_vals = params.get("who", [])
    pon_vals = params.get("ponid", [])
    onu_vals = params.get("onuid", [])

    if who_vals != ["1"]:
        raise ValueError("Blocked: only ONU Reboot (who=1) actions are permitted.")
    if len(pon_vals) != 1 or not pon_vals[0].isdigit():
        raise ValueError("Invalid ponid in reboot link.")
    if len(onu_vals) != 1 or not onu_vals[0].isdigit():
        raise ValueError("Invalid onuid in reboot link.")

    forbidden_keys = {"authmode", "select", "delete", "deactivate", "modify", "activate"}
    if forbidden_keys.intersection({k.lower() for k in params}):
        raise ValueError("Blocked: unexpected destructive query parameter in reboot link.")

    return f"{olt_v6.ONU_LIST_FILENAME}?who=1&ponid={pon_vals[0]}&onuid={onu_vals[0]}"


def _clone_session(base_session: requests.Session) -> requests.Session:
    """Create a thread-local copy of an authenticated requests.Session."""
    cloned = requests.Session()
    cloned.headers.update(dict(base_session.headers))
    cloned.verify = base_session.verify
    for cookie in base_session.cookies:
        cloned.cookies.set_cookie(cookie)
    return cloned


def _parse_pon_and_onu_from_href(href: str | None) -> tuple[str | None, str | None]:
    if not href:
        return None, None
    params = parse_qs(urlsplit(href).query)
    pon = params.get("ponid", [None])[0]
    onu = params.get("onuid", [None])[0]
    return pon, onu


class UpstreamOltError(RuntimeError):
    """Raised when a connected OLT returns an unexpected HTTP/network error."""


class SessionExpiredError(RuntimeError):
    """Raised internally when an OLT returns lgform mid-request."""


@dataclass
class ManagedOlt:
    configured_origin: str
    short_name: str
    connected: bool = False
    active_origin: str | None = None
    response_time_ms: int | None = None
    error: str | None = None
    client: Any | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)

    def to_status_dict(self) -> dict[str, Any]:
        return {
            "olt_short": self.short_name,
            "configured_origin": self.configured_origin,
            "active_origin": self.active_origin,
            "connected": self.connected,
            "response_time_ms": self.response_time_ms,
            "error": self.error,
        }


class OltSessionManager:
    """Manages persistent authenticated sessions to all configured Syrotech OLTs."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.username: str = ""
        self.password: str = ""
        self.scan_concurrency: int = 1
        self._entries: dict[str, ManagedOlt] = {}
        self._order: list[str] = []

    def configure_from_env(self) -> None:
        """Load and validate OLT connection settings strictly from environment."""
        validate_olt_config()
        self.close_all()

        env_urls = os.getenv("OLT_BASE_URLS", "").strip()
        self.urls = [olt_v6.normalize_origin(u.strip()) for u in env_urls.split(",") if u.strip()]
        self.username = os.getenv("OLT_USERNAME", "").strip()
        self.password = os.getenv("OLT_PASSWORD", "")

        try:
            self.scan_concurrency = max(1, min(int(os.getenv("SCAN_CONCURRENCY", "1")), 8))
        except ValueError:
            self.scan_concurrency = 1

        self._entries.clear()
        self._order.clear()
        for origin in self.urls:
            _, short_name = olt_v6.extract_host_and_short_name(origin)
            key = short_name if short_name not in self._entries else f"{short_name}-{len(self._order) + 1}"
            self._entries[key] = ManagedOlt(configured_origin=origin, short_name=key)
            self._order.append(key)

    def close_all(self) -> None:
        for entry in self._entries.values():
            with entry.lock:
                if entry.client is not None:
                    try:
                        entry.client.session.close()
                    except Exception:
                        pass
                    entry.client = None
                entry.connected = False

    def _connect_entry(self, entry: ManagedOlt) -> ManagedOlt:
        with entry.lock:
            if entry.client is not None:
                try:
                    entry.client.session.close()
                except Exception:
                    pass
                entry.client = None

            session = requests.Session()
            session.headers.update({"User-Agent": olt_v6.USER_AGENT})
            session.verify = False  # Device-local self-signed HTTPS certificate

            start = time.monotonic()
            deadline = start + olt_v6.CONNECT_BUDGET_SECONDS
            try:
                active_origin, list_url = olt_v6.authenticate(
                    session, entry.configured_origin, self.username, self.password, deadline
                )
                verify_page = olt_v6.request_page(session, "GET", list_url, deadline=deadline)
                if olt_v6.is_login_page(verify_page.text):
                    raise RuntimeError("OLT returned the login page instead of ONU AuthList.")
                olt_v6.get_port_options(BeautifulSoup(verify_page.text, "html.parser"))
                active_host, _ = olt_v6.extract_host_and_short_name(active_origin)
                elapsed_ms = int((time.monotonic() - start) * 1000)

                entry.client = olt_v6.OltClient(
                    origin=active_origin,
                    host=active_host,
                    short_name=entry.short_name,
                    list_url=list_url,
                    session=session,
                )
                entry.active_origin = active_origin
                entry.connected = True
                entry.response_time_ms = elapsed_ms
                entry.error = None
                logger.info(
                    "Connected to OLT %s (%s) in %dms", entry.short_name, active_origin, elapsed_ms
                )
            except Exception as exc:
                session.close()
                elapsed_ms = int((time.monotonic() - start) * 1000)
                entry.client = None
                entry.active_origin = None
                entry.connected = False
                entry.response_time_ms = elapsed_ms
                entry.error = str(exc)
                logger.warning(
                    "OLT %s (%s) unavailable after %dms: %s",
                    entry.short_name,
                    entry.configured_origin,
                    elapsed_ms,
                    exc,
                )
            return entry

    def connect_all(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for key in self._order:
            self._connect_entry(self._entries[key])
            results.append(self._entries[key].to_status_dict())
        return results

    def get_statuses(self) -> list[dict[str, Any]]:
        return [self._entries[key].to_status_dict() for key in self._order]

    def _get_entry_or_raise(self, olt_short: str) -> ManagedOlt:
        entry = self._entries.get(str(olt_short))
        if entry is None:
            raise KeyError(f"Unknown OLT '{olt_short}'.")
        return entry

    def _ensure_client(self, entry: ManagedOlt, force_reconnect: bool = False) -> Any:
        with entry.lock:
            if force_reconnect or entry.client is None or not entry.connected:
                self._connect_entry(entry)
            if entry.client is None or not entry.connected:
                raise ConnectionError(entry.error or f"OLT {entry.short_name} is unreachable.")
            return entry.client

    def _scan_entry(self, entry: ManagedOlt, query: str) -> tuple[list[dict[str, Any]], list[str]]:
        client = self._ensure_client(entry)
        try:
            with entry.lock:
                initial = olt_v6.request_page(client.session, "GET", client.list_url)
                if olt_v6.is_login_page(initial.text):
                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                soup = BeautifulSoup(initial.text, "html.parser")
                _, ports = olt_v6.get_port_options(soup)
                base_session_snapshot = (
                    _clone_session(client.session) if self.scan_concurrency > 1 else None
                )
        except RequestException as exc:
            raise UpstreamOltError(f"OLT {entry.short_name} AuthList request failed: {exc}") from exc

        warnings_list: list[str] = []
        if len(ports) != olt_v6.EXPECTED_PON_PORT_COUNT:
            warnings_list.append(
                f"OLT {entry.short_name} exposed {len(ports)} port(s) instead of "
                f"{olt_v6.EXPECTED_PON_PORT_COUNT}."
            )

        term = query.casefold()
        raw_matches: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        failed_ports: list[str] = []

        def fetch_one(port: dict[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
            sess = (
                _clone_session(base_session_snapshot)
                if base_session_snapshot is not None
                else client.session
            )
            try:
                resp = olt_v6.fetch_port_page(sess, client.list_url, initial, query, port)
                if olt_v6.is_login_page(resp.text):
                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name} during search.")
                return port, olt_v6.parse_onu_rows(resp.text)
            finally:
                if base_session_snapshot is not None:
                    sess.close()

        if self.scan_concurrency > 1 and len(ports) > 1:
            try:
                with ThreadPoolExecutor(max_workers=self.scan_concurrency) as pool:
                    futures = [pool.submit(fetch_one, port) for port in ports]
                    for fut in as_completed(futures):
                        try:
                            port, rows = fut.result()
                        except SessionExpiredError:
                            raise
                        except Exception:
                            failed_ports.append(f"OLT {entry.short_name}/port")
                            continue
                        self._collect_matching_rows(entry, client, port, rows, term, seen_keys, raw_matches)
            finally:
                if base_session_snapshot is not None:
                    base_session_snapshot.close()
        else:
            with entry.lock:
                for port in ports:
                    try:
                        _, rows = fetch_one(port)
                    except SessionExpiredError:
                        raise
                    except Exception:
                        failed_ports.append(f"OLT {entry.short_name}/{port['label']}")
                        continue
                    self._collect_matching_rows(entry, client, port, rows, term, seen_keys, raw_matches)

        if failed_ports:
            warnings_list.append("Failed ports: " + ", ".join(failed_ports))
        return raw_matches, warnings_list

    @staticmethod
    def _collect_matching_rows(
        entry: ManagedOlt,
        client: Any,
        port: dict[str, str],
        rows: list[dict[str, Any]],
        term: str,
        seen_keys: set[tuple[str, str]],
        out: list[dict[str, Any]],
    ) -> None:
        for row in rows:
            if not any(
                term in str(row.get(field, "")).casefold()
                for field in ("Descriptions", "ONU ID", "Info")
            ):
                continue
            dedupe_key = (str(row.get("ONU ID", "")), str(row.get("_optical_href", "")))
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)

            optical_href = row.get("_optical_href")
            config_href = row.get("_config_href")
            reboot_href = row.get("_reboot_href")
            ponid, onuid = _parse_pon_and_onu_from_href(optical_href or config_href or reboot_href)
            desc = str(row.get("Descriptions", "") or row.get("ONU ID", ""))

            out.append(
                {
                    "olt_short": entry.short_name,
                    "olt_origin": client.origin,
                    "display_name": f"{desc} ({entry.short_name})",
                    "description": desc,
                    "pon_port": port["label"],
                    "ponid": ponid,
                    "onuid": onuid,
                    "onu_id": str(row.get("ONU ID", "")),
                    "status": str(row.get("Status", "")),
                    "optical_href": optical_href,
                    "config_href": config_href,
                    "reboot_href": reboot_href,
                    "can_reboot": bool(reboot_href),
                }
            )

    def search_onus(self, query: str) -> dict[str, Any]:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("Search query cannot be empty.")

        all_matches: list[dict[str, Any]] = []
        warnings_list: list[str] = []
        connected_olts: list[str] = []

        for key in self._order:
            entry = self._entries[key]
            if not entry.connected or entry.client is None:
                warnings_list.append(
                    f"OLT {entry.short_name} is offline — skipped ({entry.error or 'not connected'})."
                )
                continue

            connected_olts.append(entry.short_name)
            try:
                matches, olt_warnings = self._scan_entry(entry, cleaned_query)
            except SessionExpiredError:
                try:
                    self._ensure_client(entry, force_reconnect=True)
                    matches, olt_warnings = self._scan_entry(entry, cleaned_query)
                except Exception as exc:
                    warnings_list.append(f"OLT {entry.short_name} failed after re-login: {exc}")
                    continue
            except Exception as exc:
                warnings_list.append(f"OLT {entry.short_name} scan error: {exc}")
                continue

            all_matches.extend(matches)
            warnings_list.extend(olt_warnings)

        if not connected_olts:
            raise ConnectionError("All configured OLTs are offline. Tap Retry/Reconnect and try again.")

        return {
            "query": cleaned_query,
            "connected_olts": connected_olts,
            "matches": all_matches,
            "warnings": warnings_list,
        }

    def get_onu_details(
        self,
        olt_short: str,
        *,
        optical_href: str | None = None,
        config_href: str | None = None,
        reboot_href: str | None = None,
        description: str | None = None,
        pon_port: str | None = None,
        onu_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        entry = self._get_entry_or_raise(olt_short)

        safe_optical = (
            validate_safe_relative_href(optical_href, {"onuoptical.html"})
            if optical_href
            else None
        )
        safe_config = (
            validate_safe_relative_href(config_href, {"onuconfigsrv.html"})
            if config_href
            else None
        )
        safe_reboot = validate_reboot_href(reboot_href) if reboot_href else None

        def fetch_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            notes: list[str] = []
            optical_map: dict[str, str] = {}

            try:
                with entry.lock:
                    if safe_optical:
                        optical_url = urljoin(client.list_url, safe_optical)
                        opt_resp = olt_v6.request_page(
                            client.session, "GET", optical_url, headers={"Referer": client.list_url}
                        )
                        if olt_v6.is_login_page(opt_resp.text):
                            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                        optical_map = olt_v6.parse_optical_table(opt_resp.text)
                        if not optical_map:
                            notes.append("Optical Info page returned no label/value table.")
                    else:
                        notes.append("Optical Info link was not provided.")

                    wan_entries: list[dict[str, str]] = []
                    wifi_entries: list[dict[str, str]] = []
                    if safe_config:
                        try:
                            wan_entries, wifi_entries, config_notes = olt_v6.fetch_config_wan_wifi(
                                client, safe_config, debug=False
                            )
                            notes.extend(config_notes)
                        except RuntimeError as exc:
                            if "session expired" in str(exc).lower():
                                raise SessionExpiredError(str(exc)) from exc
                            notes.append(str(exc))
                    else:
                        notes.append("Config link was not provided.")
            except RequestException as exc:
                raise UpstreamOltError(f"Failed communicating with OLT {entry.short_name}: {exc}") from exc

            rx_text = (
                olt_v6.get_value_case_insensitive(optical_map, "Rx optical level") or "Not reported"
            )
            rx_dbm = parse_rx_dbm(rx_text)
            clean_desc = (description or onu_id or "ONU").strip()

            return {
                "display_name": f"{clean_desc} ({entry.short_name})",
                "description": clean_desc,
                "olt_origin": client.origin,
                "olt_short": entry.short_name,
                "pon_port": pon_port or "",
                "onu_id": onu_id or "",
                "status": status or "Unknown",
                "rx_optical_level": rx_text,
                "rx_dbm": rx_dbm,
                "wan": [
                    {
                        "index": str(w.get("Index") or i),
                        "status": str(w.get("Status") or "Not reported"),
                        "username": str(w.get("UserName") or ""),
                        "password": str(w.get("Password") or ""),
                        "service_mode": str(w.get("Service Mode") or ""),
                        "bind": str(w.get("Bind") or ""),
                    }
                    for i, w in enumerate(wan_entries, start=1)
                ],
                "wifi": [
                    {
                        "ssid": str(wifi.get("SSID") or ""),
                        "name": str(wifi.get("Name") or ""),
                        "shared_key": str(wifi.get("Shared Key") or ""),
                    }
                    for wifi in wifi_entries
                ],
                "can_reboot": bool(safe_reboot),
                "reboot_href": safe_reboot,
                "warnings": notes,
            }

        try:
            return fetch_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return fetch_once()

    def get_onu_details_by_ids(self, olt_short: str, ponid: int, onuid: int) -> dict[str, Any]:
        """Convenience lookup using numeric (olt_short, ponid, onuid)."""
        entry = self._get_entry_or_raise(olt_short)
        client = self._ensure_client(entry)

        description: str | None = None
        status_val: str | None = None
        onu_id_label = f"GPON0/{ponid}:{onuid}"
        pon_label = f"PON{ponid}"
        optical_href = f"onuoptical.html?ponid={ponid}&onuid={onuid}"
        config_href = f"onuconfigsrv.html?ponid={ponid}&onuid={onuid}"
        reboot_href: str | None = f"onuauthinfo.html?who=1&ponid={ponid}&onuid={onuid}"

        try:
            with entry.lock:
                resp = olt_v6.request_page(
                    client.session,
                    "GET",
                    client.list_url,
                    params={"ponid": str(ponid)},
                    headers={"Referer": client.list_url},
                )
                if not olt_v6.is_login_page(resp.text):
                    rows = olt_v6.parse_onu_rows(resp.text)
                    for row in rows:
                        row_pon, row_onu = _parse_pon_and_onu_from_href(
                            row.get("_optical_href") or row.get("_config_href")
                        )
                        if row_pon == str(ponid) and row_onu == str(onuid):
                            description = str(row.get("Descriptions") or onu_id_label)
                            status_val = str(row.get("Status") or "Unknown")
                            onu_id_label = str(row.get("ONU ID") or onu_id_label)
                            optical_href = row.get("_optical_href") or optical_href
                            config_href = row.get("_config_href") or config_href
                            reboot_href = row.get("_reboot_href")
                            break
        except RequestException as exc:
            logger.warning("Could not enrich ONU row %s/%s/%s: %s", olt_short, ponid, onuid, exc)

        return self.get_onu_details(
            olt_short,
            optical_href=optical_href,
            config_href=config_href,
            reboot_href=reboot_href,
            description=description,
            pon_port=pon_label,
            onu_id=onu_id_label,
            status=status_val,
        )

    def reboot_onu(self, olt_short: str, reboot_href: str) -> dict[str, Any]:
        entry = self._get_entry_or_raise(olt_short)
        safe_reboot = validate_reboot_href(reboot_href)

        def execute_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            reboot_url = urljoin(client.list_url, safe_reboot)
            try:
                with entry.lock:
                    resp = olt_v6.request_page(
                        client.session, "GET", reboot_url, headers={"Referer": client.list_url}
                    )
                    if olt_v6.is_login_page(resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                    alert_match = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", resp.text, re.I)
                    alert_text = alert_match.group(1) if alert_match else None
            except RequestException as exc:
                raise UpstreamOltError(
                    f"Failed sending reboot command to OLT {entry.short_name}: {exc}"
                ) from exc

            msg = f"Reboot command sent to OLT {entry.short_name}."
            if alert_text:
                msg = f"{msg} OLT Response: {alert_text}"
            return {
                "success": True,
                "olt_short": entry.short_name,
                "message": msg,
                "alert_text": alert_text,
            }

        try:
            return execute_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return execute_once()
