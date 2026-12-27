"""Production direct-HTTP Syrotech OLT service wrapping olt_onu_optical_lookup_v6.py.

Constraints preserved:
  - No browser automation (Playwright/Selenium/Chrome)
  - No CSV exports
  - Strict 10-second per-OLT connection budget with HTTPS/HTTP fallback
  - Automatic single re-login retry if an OLT session expires or returns malformed HTML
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
from bs4 import BeautifulSoup, Tag
from requests.exceptions import RequestException
from urllib3.exceptions import InsecureRequestWarning

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLI_SCRIPT_PATH = PROJECT_ROOT / "olt_onu_optical_lookup_v6.py"
_PLACEHOLDER_PREFIXES = ("CHANGE_ME", "YOUR_", "REPLACE_")

# Confirmed hardware PON port counts
EXPECTED_PON_PORTS_BY_OLT: dict[str, int] = {
    "200": 8,
    "201": 16,
}
_RX_FETCH_WORKERS = 4
_RX_FETCH_TIMEOUT = 6.0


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


def _olt_sort_key(short_name: str) -> tuple[int, str]:
    """Always order OLT 200 first, then OLT 201, then any other OLT."""
    if short_name == "200":
        return (0, short_name)
    if short_name == "201":
        return (1, short_name)
    return (2, short_name)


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


def _is_session_lost_html(html: str) -> bool:
    """Detect login pages, JS/meta redirects to login, or empty auth-dropped responses."""
    if not html or len(html.strip()) < 20:
        return True
    if olt_v6.is_login_page(html):
        return True
    lowered = html.lower()
    if "location" in lowered and ("login.html" in lowered or "/action/login" in lowered):
        if "onuauthinfo" not in lowered and "port id" not in lowered:
            return True
    if 'http-equiv="refresh"' in lowered and "login" in lowered:
        return True
    soup = BeautifulSoup(html, "html.parser")
    for form in soup.find_all("form"):
        if form.find("input", attrs={"type": re.compile(r"^password$", re.I)}) and (
            form.find("input", attrs={"name": re.compile(r"^user", re.I)})
        ):
            return True
    return False


def _extract_pon_and_onu_from_onu_id(onu_id: str) -> tuple[str | None, str | None]:
    """Parse 'GPON0/6:25' -> ('6', '25')."""
    match = re.search(r"/\s*(\d+)\s*:\s*(\d+)", onu_id or "")
    if match:
        return match.group(1), match.group(2)
    return None, None


def _parse_pon_and_onu_from_href(href: str | None) -> tuple[str | None, str | None]:
    if not href:
        return None, None
    params = parse_qs(urlsplit(href).query)
    pon = params.get("ponid", [None])[0]
    onu = params.get("onuid", [None])[0]
    return pon, onu


def _extract_onu_count_from_page(html: str) -> str | None:
    """Read the OLT UI's 'ONU Count' input box (e.g. '25/30')."""
    soup = BeautifulSoup(html, "html.parser")
    ctrl = olt_v6.labeled_control(soup, "ONU Count", ("input",))
    if isinstance(ctrl, Tag):
        val = str(ctrl.get("value") or "").strip()
        if val:
            return val
    match = re.search(r"ONU\s*Count\s*:?\s*(\d+\s*/\s*\d+)", soup.get_text(" ", strip=True), re.I)
    return match.group(1).replace(" ", "") if match else None


def _infer_wifi_band(label: str) -> str | None:
    upper = (label or "").upper()
    if "WIFI0" in upper or "5G" in upper:
        return "5GHz"
    if "WIFI1" in upper or "2.4G" in upper or "24G" in upper:
        return "2.4GHz"
    return None


def _select_and_label_wifi_ssids(raw_entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """Per spec: show only the first WIFI0 (5GHz) and first WIFI1 (2.4GHz) SSIDs.

    If firmware exposes plain SSID labels (SSID1, SSID2...) without WIFI0/WIFI1 tags,
    keep all fetched entries cleanly without dropping them.
    """
    if not raw_entries:
        return []

    has_band_tags = any(_infer_wifi_band(e.get("SSID", "")) is not None for e in raw_entries)
    if not has_band_tags:
        return [
            {
                "ssid": str(e.get("SSID") or ""),
                "band": "",
                "name": str(e.get("Name") or ""),
                "shared_key": str(e.get("Shared Key") or ""),
            }
            for e in raw_entries
        ]

    picked_5g: dict[str, str] | None = None
    picked_24g: dict[str, str] | None = None
    extras: list[dict[str, str]] = []

    for e in raw_entries:
        label = str(e.get("SSID") or "")
        band = _infer_wifi_band(label)
        item = {
            "ssid": label,
            "band": band or "",
            "name": str(e.get("Name") or ""),
            "shared_key": str(e.get("Shared Key") or ""),
        }
        if band == "5GHz":
            if picked_5g is None:
                picked_5g = item
        elif band == "2.4GHz":
            if picked_24g is None:
                picked_24g = item
        else:
            extras.append(item)

    ordered: list[dict[str, str]] = []
    if picked_5g:
        ordered.append(picked_5g)
    if picked_24g:
        ordered.append(picked_24g)
    ordered.extend(extras)
    return ordered


def _fetch_all_wifi_ssids_readonly(
    session: requests.Session, wifi_url: str, initial_html: str
) -> tuple[list[dict[str, str]], str | None]:
    """Read-only multi-SSID extraction (never submits/commits Wi-Fi edit forms)."""
    soup = BeautifulSoup(initial_html, "html.parser")
    ssid_select, _ = olt_v6.find_wifi_ssid_container(soup)
    if not isinstance(ssid_select, Tag):
        return [], None

    options = [
        {
            "value": str(opt.get("value", olt_v6.clean_text(opt.get_text(" ", strip=True)))),
            "label": olt_v6.clean_text(opt.get_text(" ", strip=True)),
        }
        for opt in ssid_select.find_all("option")
        if not opt.has_attr("disabled") and olt_v6.clean_text(opt.get_text(" ", strip=True))
    ]

    first_ssid = olt_v6.parse_current_wifi_ssid(soup)
    if not options or len(options) == 1:
        return ([first_ssid] if first_ssid else []), None

    # 1) Try existing CLI JS array & switch/case extractor
    js_ssids = olt_v6.extract_js_wifi_ssids(initial_html, options)
    if js_ssids:
        if first_ssid:
            for item in js_ssids:
                if item["_ssid_value"] == first_ssid["_ssid_value"]:
                    for k, v in first_ssid.items():
                        if v and not item.get(k):
                            item[k] = v
        return js_ssids, None

    # 2) Try JSON/object-literal JS definitions often used by newer Syrotech firmwares
    scripts = "\n".join(s.get_text() for s in soup.find_all("script") if s.get_text())
    if scripts:
        obj_matches = re.findall(
            r"""\{[^{}]*?(?:ssid|name)['"]?\s*:\s*['"]([^'"]*)['"][^{}]*?(?:shared_?key|key|psk|pwd)['"]?\s*:\s*['"]([^'"]*)['"][^{}]*?\}""",
            scripts,
            re.I | re.S,
        )
        if len(obj_matches) >= 2:
            results = []
            for idx, opt in enumerate(options):
                if idx >= len(obj_matches):
                    break
                results.append(
                    {
                        "SSID": opt["label"],
                        "_ssid_value": opt["value"],
                        "Name": obj_matches[idx][0],
                        "Shared Key": obj_matches[idx][1],
                    }
                )
            return results, None

    # 3) Try safe read-only GET query parameter switching (prioritize WIFI0 + WIFI1 first!)
    first_val = first_ssid["_ssid_value"] if first_ssid else options[0]["value"]
    results_by_val: dict[str, dict[str, str]] = {}
    if first_ssid:
        results_by_val[first_val] = first_ssid

    # Only probe SSIDs we actually care about (first WIFI0, first WIFI1, or next SSID)
    candidate_params = list(olt_v6.detect_ssid_query_param(initial_html, ssid_select))
    for extra in ("wlanid", "wifi_id", "idx", "id"):
        if extra not in candidate_params:
            candidate_params.append(extra)

    second_opt = next((opt for opt in options if opt["value"] != first_val), None)
    working_param: str | None = None
    if second_opt:
        for param in candidate_params:
            test_url = olt_v6.with_query_param(wifi_url, param, second_opt["value"])
            try:
                resp = olt_v6.request_page(session, "GET", test_url, headers={"Referer": wifi_url})
                if _is_session_lost_html(resp.text):
                    raise SessionExpiredError("Session expired while reading Wi-Fi SSIDs.")
                parsed = olt_v6.parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
                if parsed and parsed["_ssid_value"] == second_opt["value"]:
                    working_param = param
                    results_by_val[second_opt["value"]] = parsed
                    break
            except RequestException:
                continue

    if working_param:
        for opt in options:
            if opt["value"] in results_by_val:
                continue
            url = olt_v6.with_query_param(wifi_url, working_param, opt["value"])
            try:
                resp = olt_v6.request_page(session, "GET", url, headers={"Referer": wifi_url})
                if _is_session_lost_html(resp.text):
                    continue
                parsed = olt_v6.parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
                if parsed:
                    results_by_val[opt["value"]] = parsed
            except RequestException:
                continue
        ordered = [results_by_val[opt["value"]] for opt in options if opt["value"] in results_by_val]
        return ordered, None

    # Clean end-user note (no developer --debug instructions!)
    other_labels = [opt["label"] for opt in options if opt["value"] != first_val]
    note = (
        f"Showing primary SSID only; additional SSIDs ({', '.join(other_labels[:4])}) "
        "require firmware-side selection and are not readable over GET."
    )
    return ([first_ssid] if first_ssid else []), note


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
    cloned = requests.Session()
    cloned.headers.update(dict(base_session.headers))
    cloned.verify = base_session.verify
    for cookie in base_session.cookies:
        cloned.cookies.set_cookie(cookie)
    return cloned


class UpstreamOltError(RuntimeError):
    """Raised when a connected OLT returns an unexpected HTTP/network error."""


class SessionExpiredError(RuntimeError):
    """Raised internally when an OLT returns login/redirect HTML mid-request."""


@dataclass
class ManagedOlt:
    configured_origin: str
    short_name: str
    connected: bool = False
    active_origin: str | None = None
    response_time_ms: int | None = None
    error: str | None = None
    port_count: int = 0
    client: Any | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)

    def to_status_dict(self) -> dict[str, Any]:
        expected = EXPECTED_PON_PORTS_BY_OLT.get(self.short_name)
        return {
            "olt_short": self.short_name,
            "configured_origin": self.configured_origin,
            "active_origin": self.active_origin,
            "connected": self.connected,
            "response_time_ms": self.response_time_ms,
            "port_count": self.port_count or expected or 0,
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
            self._entries[key] = ManagedOlt(
                configured_origin=origin,
                short_name=key,
                port_count=EXPECTED_PON_PORTS_BY_OLT.get(key, 0),
            )
            self._order.append(key)

        # Always show OLT 200 first, then OLT 201
        self._order.sort(key=_olt_sort_key)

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
            session.verify = False

            start = time.monotonic()
            deadline = start + olt_v6.CONNECT_BUDGET_SECONDS
            try:
                active_origin, list_url = olt_v6.authenticate(
                    session, entry.configured_origin, self.username, self.password, deadline
                )
                verify_page = olt_v6.request_page(session, "GET", list_url, deadline=deadline)
                if _is_session_lost_html(verify_page.text):
                    raise RuntimeError("OLT returned login page instead of ONU AuthList.")
                _, ports = olt_v6.get_port_options(BeautifulSoup(verify_page.text, "html.parser"))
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
                entry.port_count = len(ports)
                entry.error = None
                logger.info(
                    "Connected to OLT %s (%s) in %dms (%d PON ports)",
                    entry.short_name,
                    active_origin,
                    elapsed_ms,
                    len(ports),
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

    def _load_authlist_page(self, entry: ManagedOlt) -> tuple[Any, requests.Response, list[dict[str, str]]]:
        """Fetch ONU AuthList HTML and extract PON port options; detects dropped sessions."""
        client = self._ensure_client(entry)
        try:
            resp = olt_v6.request_page(client.session, "GET", client.list_url)
        except RequestException as exc:
            raise UpstreamOltError(f"OLT {entry.short_name} AuthList request failed: {exc}") from exc

        if _is_session_lost_html(resp.text):
            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

        soup = BeautifulSoup(resp.text, "html.parser")
        try:
            _, ports = olt_v6.get_port_options(soup)
        except RuntimeError as exc:
            # Often happens when an OLT returns a session-timeout stub or frame wrapper
            logger.warning("OLT %s AuthList missing Port ID dropdown; treating as stale session", entry.short_name)
            raise SessionExpiredError(str(exc)) from exc

        entry.port_count = len(ports)
        return client, resp, ports

    def _fetch_rx_for_items(
        self, client: Any, items: list[dict[str, Any]], max_items: int = 80
    ) -> None:
        """Populate rx_optical_level and rx_dbm in-place using safe read-only GETs."""
        targets = [it for it in items if it.get("optical_href")][:max_items]
        if not targets:
            return

        base_session = _clone_session(client.session)

        def fetch_one(item: dict[str, Any]) -> tuple[dict[str, Any], str, float | None]:
            sess = _clone_session(base_session)
            try:
                url = urljoin(client.list_url, str(item["optical_href"]))
                resp = olt_v6.request_page(
                    sess,
                    "GET",
                    url,
                    headers={"Referer": client.list_url},
                    timeout=_RX_FETCH_TIMEOUT,
                )
                if _is_session_lost_html(resp.text):
                    return item, "Not reported", None
                optical_map = olt_v6.parse_optical_table(resp.text)
                rx_text = (
                    olt_v6.get_value_case_insensitive(optical_map, "Rx optical level")
                    or "Not reported"
                )
                return item, rx_text, parse_rx_dbm(rx_text)
            except Exception:
                return item, "Not reported", None
            finally:
                sess.close()

        try:
            with ThreadPoolExecutor(max_workers=_RX_FETCH_WORKERS) as pool:
                futures = [pool.submit(fetch_one, it) for it in targets]
                for fut in as_completed(futures):
                    item, rx_text, rx_dbm = fut.result()
                    item["rx_optical_level"] = rx_text
                    item["rx_dbm"] = rx_dbm
        finally:
            base_session.close()

    @staticmethod
    def _row_to_item(
        entry: ManagedOlt,
        client: Any,
        row: dict[str, Any],
        fallback_pon_label: str = "",
    ) -> dict[str, Any]:
        onu_id_str = str(row.get("ONU ID", ""))
        optical_href = row.get("_optical_href")
        config_href = row.get("_config_href")
        reboot_href = row.get("_reboot_href")

        # Always prefer the real PON ID parsed from ONU ID (e.g. GPON0/6:25 -> PON6)
        pon_from_id, onu_from_id = _extract_pon_and_onu_from_onu_id(onu_id_str)
        pon_from_href, onu_from_href = _parse_pon_and_onu_from_href(
            optical_href or config_href or reboot_href
        )
        ponid = pon_from_id or pon_from_href
        onuid = onu_from_id or onu_from_href
        pon_port = f"PON{ponid}" if ponid else fallback_pon_label
        desc = str(row.get("Descriptions", "") or onu_id_str)

        return {
            "olt_short": entry.short_name,
            "olt_origin": client.origin,
            "display_name": f"{desc} ({entry.short_name})",
            "description": desc,
            "pon_port": pon_port,
            "ponid": ponid,
            "onuid": onuid,
            "onu_id": onu_id_str,
            "status": str(row.get("Status", "")),
            "rx_optical_level": "Not reported",
            "rx_dbm": None,
            "optical_href": optical_href,
            "config_href": config_href,
            "reboot_href": reboot_href,
            "can_reboot": bool(reboot_href),
        }

    def _scan_entry(
        self, entry: ManagedOlt, query: str, include_rx: bool = True
    ) -> tuple[list[dict[str, Any]], list[str]]:
        with entry.lock:
            client, initial, ports = self._load_authlist_page(entry)
            base_session_snapshot = (
                _clone_session(client.session) if self.scan_concurrency > 1 else None
            )

        warnings_list: list[str] = []
        expected_ports = EXPECTED_PON_PORTS_BY_OLT.get(entry.short_name)
        if expected_ports and len(ports) != expected_ports:
            warnings_list.append(
                f"OLT {entry.short_name} exposed {len(ports)} port(s) (expected {expected_ports})."
            )

        term = query.strip().casefold()
        raw_matches: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        failed_ports: list[str] = []

        def collect_rows(port: dict[str, str], rows: list[dict[str, Any]]) -> None:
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
                raw_matches.append(self._row_to_item(entry, client, row, port["label"]))

        def fetch_one(port: dict[str, str]) -> tuple[dict[str, str], list[dict[str, Any]]]:
            sess = (
                _clone_session(base_session_snapshot)
                if base_session_snapshot is not None
                else client.session
            )
            try:
                resp = olt_v6.fetch_port_page(sess, client.list_url, initial, query, port)
                if _is_session_lost_html(resp.text):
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
                        collect_rows(port, rows)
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
                    collect_rows(port, rows)

        if include_rx and raw_matches:
            self._fetch_rx_for_items(client, raw_matches)

        if failed_ports:
            warnings_list.append("Failed ports: " + ", ".join(failed_ports))
        return raw_matches, warnings_list

    def search_onus(
        self,
        query: str,
        *,
        olt_filter: str | None = None,
        include_rx: bool = True,
    ) -> dict[str, Any]:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("Search query cannot be empty.")

        ordered_groups: list[dict[str, Any]] = []
        all_matches: list[dict[str, Any]] = []
        warnings_list: list[str] = []
        connected_olts: list[str] = []

        target_keys = list(self._order)
        if olt_filter and olt_filter.strip() and olt_filter.strip().lower() != "all":
            wanted = olt_filter.strip()
            target_keys = [k for k in self._order if k == wanted]
            if not target_keys:
                raise KeyError(f"Unknown OLT '{wanted}'.")

        for key in target_keys:
            entry = self._entries[key]
            # Try reconnecting once if previously marked offline
            if not entry.connected or entry.client is None:
                self._connect_entry(entry)
            if not entry.connected or entry.client is None:
                warnings_list.append(
                    f"OLT {entry.short_name} is offline — skipped ({entry.error or 'not connected'})."
                )
                continue

            connected_olts.append(entry.short_name)
            try:
                matches, olt_warnings = self._scan_entry(entry, cleaned_query, include_rx=include_rx)
            except SessionExpiredError:
                try:
                    logger.info("Re-authenticating OLT %s and retrying search...", entry.short_name)
                    self._ensure_client(entry, force_reconnect=True)
                    matches, olt_warnings = self._scan_entry(entry, cleaned_query, include_rx=include_rx)
                except Exception as exc:
                    warnings_list.append(f"OLT {entry.short_name} failed after re-login: {exc}")
                    continue
            except Exception as exc:
                warnings_list.append(f"OLT {entry.short_name} scan error: {exc}")
                continue

            ordered_groups.append(
                {
                    "olt_short": entry.short_name,
                    "matches": matches,
                    "count": len(matches),
                }
            )
            all_matches.extend(matches)
            warnings_list.extend(olt_warnings)

        if not connected_olts:
            raise ConnectionError("Selected OLT(s) are offline. Tap Reconnect and try again.")

        return {
            "query": cleaned_query.lower(),
            "connected_olts": connected_olts,
            "groups": ordered_groups,
            "matches": all_matches,
            "warnings": warnings_list,
        }

    def get_port_onus(
        self, olt_short: str, ponid: int, *, include_rx: bool = True
    ) -> dict[str, Any]:
        """Browse ALL ONUs on a single OLT + PON port (Home page view without search)."""
        entry = self._get_entry_or_raise(olt_short)

        def fetch_once() -> dict[str, Any]:
            with entry.lock:
                client, initial, ports = self._load_authlist_page(entry)
                selected_port = next(
                    (
                        p
                        for p in ports
                        if str(p["value"]) == str(ponid)
                        or re.search(rf"\bpon\s*{ponid}\b", p["label"], re.I)
                    ),
                    {"value": str(ponid), "label": f"PON{ponid}"},
                )
                try:
                    resp = olt_v6.fetch_port_page(
                        client.session, client.list_url, initial, "", selected_port
                    )
                except RequestException as exc:
                    raise UpstreamOltError(
                        f"OLT {entry.short_name} {selected_port['label']} request failed: {exc}"
                    ) from exc

                if _is_session_lost_html(resp.text):
                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                raw_rows = olt_v6.parse_onu_rows(resp.text)
                onu_count_text = _extract_onu_count_from_page(resp.text)

            # Filter strictly to selected PON port in case OLT returned unfiltered rows
            items: list[dict[str, Any]] = []
            seen: set[tuple[str, str]] = set()
            for row in raw_rows:
                item = self._row_to_item(entry, client, row, selected_port["label"])
                if item["ponid"] and str(item["ponid"]) != str(ponid):
                    continue
                dedupe_key = (item["onu_id"], str(item["optical_href"] or ""))
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                items.append(item)

            if include_rx and items:
                self._fetch_rx_for_items(client, items, max_items=128)

            online_count = sum(1 for it in items if it["status"].strip().lower() == "online")
            total_count = len(items)
            if not onu_count_text:
                onu_count_text = f"{online_count}/{total_count}"

            return {
                "olt_short": entry.short_name,
                "olt_origin": client.origin,
                "ponid": ponid,
                "pon_port": selected_port["label"],
                "total_ports": len(ports),
                "ports": [
                    {
                        "value": int(re.search(r"(\d+)", p["label"]).group(1))
                        if re.search(r"(\d+)", p["label"])
                        else idx + 1,
                        "label": p["label"],
                    }
                    for idx, p in enumerate(ports)
                ],
                "onu_count": onu_count_text,
                "online_count": online_count,
                "total_count": total_count,
                "onus": items,
            }

        try:
            return fetch_once()
        except SessionExpiredError:
            logger.info("Re-authenticating OLT %s and retrying port %d...", entry.short_name, ponid)
            self._ensure_client(entry, force_reconnect=True)
            return fetch_once()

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
            wan_entries: list[dict[str, str]] = []
            wifi_entries_raw: list[dict[str, str]] = []

            try:
                with entry.lock:
                    if safe_optical:
                        optical_url = urljoin(client.list_url, safe_optical)
                        opt_resp = olt_v6.request_page(
                            client.session, "GET", optical_url, headers={"Referer": client.list_url}
                        )
                        if _is_session_lost_html(opt_resp.text):
                            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                        optical_map = olt_v6.parse_optical_table(opt_resp.text)
                        if not optical_map:
                            notes.append("Optical Info page returned no label/value table.")
                    else:
                        notes.append("Optical Info link was not provided.")

                    if safe_config:
                        config_url = urljoin(client.list_url, safe_config)
                        cfg_resp = olt_v6.request_page(
                            client.session, "GET", config_url, headers={"Referer": client.list_url}
                        )
                        if _is_session_lost_html(cfg_resp.text):
                            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                        # --- WAN ---
                        wan_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WAN")
                        if wan_url:
                            try:
                                wan_resp = olt_v6.request_page(
                                    client.session, "GET", wan_url, headers={"Referer": cfg_resp.url}
                                )
                                if _is_session_lost_html(wan_resp.text):
                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                wan_entries = olt_v6.parse_wan_table(wan_resp.text)
                                if not wan_entries:
                                    notes.append("No WAN Connect entries found.")
                            except RequestException:
                                notes.append("Could not read WAN tab.")
                        else:
                            notes.append("WAN tab link not found.")

                        # --- WIFI (read-only, clean 5GHz / 2.4GHz band selection) ---
                        wifi_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WIFI")
                        if wifi_url:
                            try:
                                wifi_resp = olt_v6.request_page(
                                    client.session, "GET", wifi_url, headers={"Referer": cfg_resp.url}
                                )
                                if _is_session_lost_html(wifi_resp.text):
                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                wifi_entries_raw, wifi_note = _fetch_all_wifi_ssids_readonly(
                                    client.session, wifi_resp.url, wifi_resp.text
                                )
                                if wifi_note:
                                    notes.append(wifi_note)
                            except RequestException:
                                notes.append("Could not read Wi-Fi tab.")
                        else:
                            notes.append("Wi-Fi tab link not found.")
                    else:
                        notes.append("Config link was not provided.")
            except RequestException as exc:
                raise UpstreamOltError(f"Failed communicating with OLT {entry.short_name}: {exc}") from exc

            rx_text = (
                olt_v6.get_value_case_insensitive(optical_map, "Rx optical level") or "Not reported"
            )
            rx_dbm = parse_rx_dbm(rx_text)
            clean_desc = (description or onu_id or "ONU").strip()
            wifi_clean = _select_and_label_wifi_ssids(wifi_entries_raw)

            # Fix PON label from ONU ID if needed
            pon_from_id, _ = _extract_pon_and_onu_from_onu_id(onu_id or "")
            resolved_pon = f"PON{pon_from_id}" if pon_from_id else (pon_port or "")

            return {
                "display_name": f"{clean_desc} ({entry.short_name})",
                "description": clean_desc,
                "olt_origin": client.origin,
                "olt_short": entry.short_name,
                "pon_port": resolved_pon,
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
                "wifi": wifi_clean,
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
                if not _is_session_lost_html(resp.text):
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
                    if _is_session_lost_html(resp.text):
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
