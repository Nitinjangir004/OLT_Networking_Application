"""Production direct-HTTP Syrotech OLT service wrapping olt_onu_optical_lookup_v6.py.

Constraints preserved:
  - No browser automation (Playwright/Selenium/Chrome)
  - No CSV exports
  - Strict 10-second per-OLT connection budget with HTTPS/HTTP fallback
  - Automatic single re-login retry if an OLT session expires or returns malformed HTML
  - Strict allow-list validation for state-changing ONU actions (reboot, deactivate, activate, delete)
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
_RX_FETCH_WORKERS = 6
_RX_FETCH_TIMEOUT = 5.0
_DEFAULT_SCAN_CONCURRENCY = 4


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


def _parse_onu_rows_with_actions(html: str) -> list[dict[str, Any]]:
    """Parse ONU AuthList table rows including safe + state-changing action hrefs."""
    soup = BeautifulSoup(html, "html.parser")
    required = {"ONU ID", "Status", "Descriptions", "Model", "Profile", "Mode", "Info", "Action"}
    for table in soup.find_all("table"):
        header = table.find("tr")
        if not header:
            continue
        headings = [
            olt_v6.clean_text(cell.get_text(" ", strip=True))
            for cell in header.find_all(["td", "th"], recursive=False)
        ]
        if not required.issubset(set(headings)):
            continue
        results: list[dict[str, Any]] = []
        for row in table.find_all("tr")[1:]:
            cells = row.find_all("td", recursive=False)
            if len(cells) < len(headings):
                continue
            record: dict[str, Any] = {
                headings[i]: olt_v6.clean_text(cells[i].get_text(" ", strip=True))
                for i in range(min(len(headings), len(cells)))
            }
            for link in cells[-1].find_all("a", href=True):
                link_text = olt_v6.clean_text(link.get_text(" ", strip=True)).casefold()
                href = str(link["href"]).strip()
                if link_text == "optical info":
                    record["_optical_href"] = href
                elif link_text == "config":
                    record["_config_href"] = href
                elif link_text == "detail info":
                    record["_detail_href"] = href
                elif link_text == "reboot":
                    record["_reboot_href"] = href
                elif link_text == "deactivate":
                    record["_deactivate_href"] = href
                elif link_text == "activate":
                    record["_activate_href"] = href
                elif link_text == "delete":
                    record["_delete_href"] = href
            if record.get("_optical_href") or record.get("_config_href"):
                results.append(record)
        return results
    return []


def _extract_onu_count_from_page(html: str) -> str | None:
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
        return "5G"
    if "WIFI1" in upper or "2.4G" in upper or "24G" in upper or "4G" in upper:
        return "4G"
    return None


def _select_and_label_wifi_ssids(raw_entries: list[dict[str, str]]) -> list[dict[str, str]]:
    """Per user rule:
    - Only keep SSIDs where BOTH Name and Shared Key are non-empty.
    - If only 1 configured SSID is present -> always 5G / SSID1(WIFI0).
    - If 2 entries have duplicate SSID1(WIFI0) labels -> 1st is SSID1(WIFI0) (5G), 2nd is SSID1(WIFI1) (4G).
    - Band badges use '5G' (WIFI0) and '4G' (WIFI1).
    """
    if not raw_entries:
        return []

    non_empty = [
        e
        for e in raw_entries
        if str(e.get("Name") or "").strip() and str(e.get("Shared Key") or "").strip()
    ]
    if not non_empty:
        return []

    has_band_tags = any(_infer_wifi_band(e.get("SSID", "")) is not None for e in non_empty)
    if not has_band_tags:
        first = non_empty[0]
        return [
            {
                "ssid": str(first.get("SSID") or "SSID1(WIFI0)"),
                "ssid_value": str(first.get("_ssid_value") or ""),
                "band": "5G",
                "name": str(first.get("Name") or "").strip(),
                "shared_key": str(first.get("Shared Key") or "").strip(),
            }
        ]

    # Single configured SSID -> always 5G
    if len(non_empty) == 1:
        only = non_empty[0]
        label = str(only.get("SSID") or "SSID1(WIFI0)").strip()
        if "WIFI1" not in label.upper() and "WIFI0" not in label.upper():
            label = "SSID1(WIFI0)"
        return [
            {
                "ssid": label,
                "ssid_value": str(only.get("_ssid_value") or ""),
                "band": "5G",
                "name": str(only.get("Name") or "").strip(),
                "shared_key": str(only.get("Shared Key") or "").strip(),
            }
        ]

    # Fix duplicate SSID1(WIFI0) labels produced when OLT HTML keeps stale selected option
    labels_upper = [str(e.get("SSID") or "").strip().upper() for e in non_empty]
    all_same_wifi0 = len(non_empty) == 2 and labels_upper[0] == labels_upper[1] and "WIFI0" in labels_upper[0]

    result: list[dict[str, str]] = []
    for idx, e in enumerate(non_empty):
        label = str(e.get("SSID") or "").strip()
        band = _infer_wifi_band(label) or ("5G" if idx == 0 else "4G")
        if all_same_wifi0:
            label = "SSID1(WIFI0)" if idx == 0 else "SSID1(WIFI1)"
            band = "5G" if idx == 0 else "4G"
        result.append(
            {
                "ssid": label,
                "ssid_value": str(e.get("_ssid_value") or ""),
                "band": band,
                "name": str(e.get("Name") or "").strip(),
                "shared_key": str(e.get("Shared Key") or "").strip(),
            }
        )
    return result


def _extract_js_wifi_candidates(html: str, options: list[dict[str, str]]) -> list[dict[str, str]]:
    """Broader read-only JS parser for Syrotech multi-SSID pages."""
    js_ssids = olt_v6.extract_js_wifi_ssids(html, options)
    if js_ssids:
        return js_ssids

    soup = BeautifulSoup(html, "html.parser")
    scripts = "\n".join(s.get_text() for s in soup.find_all("script") if s.get_text())
    if not scripts:
        return []

    # Pattern 1: JS object literal array [{name: "...", key: "..."}, ...]
    obj_matches = re.findall(
        r"""\{[^{}]*?(?:ssid|name)['"]?\s*:\s*['"]([^'"]*)['"][^{}]*?(?:shared_?key|key|psk|pwd|pass)['"]?\s*:\s*['"]([^'"]*)['"][^{}]*?\}""",
        scripts,
        re.I | re.S,
    )
    if len(obj_matches) >= 2:
        return [
            {
                "SSID": opt["label"],
                "_ssid_value": opt["value"],
                "Name": obj_matches[idx][0],
                "Shared Key": obj_matches[idx][1],
            }
            for idx, opt in enumerate(options)
            if idx < len(obj_matches)
        ]

    # Pattern 2: Per-index JS assignments (e.g. ssid_name[0] = "Foo"; psk[0] = "Bar";)
    name_by_idx: dict[str, str] = {}
    key_by_idx: dict[str, str] = {}
    for m in re.finditer(
        r"""\b(?:ssid_?name|wlan_?name|essid|name)\w*\s*\[\s*(\d+)\s*\]\s*=\s*['"]([^'"]*)['"]""",
        scripts,
        re.I,
    ):
        name_by_idx[m.group(1)] = m.group(2)
    for m in re.finditer(
        r"""\b(?:shared_?key|wpa_?key|wifi_?key|psk|key|pwd)\w*\s*\[\s*(\d+)\s*\]\s*=\s*['"]([^'"]*)['"]""",
        scripts,
        re.I,
    ):
        key_by_idx[m.group(1)] = m.group(2)
    if len(name_by_idx) >= 2:
        results = []
        for idx, opt in enumerate(options):
            val_key = opt["value"] if opt["value"] in name_by_idx else str(idx)
            if val_key in name_by_idx:
                results.append(
                    {
                        "SSID": opt["label"],
                        "_ssid_value": opt["value"],
                        "Name": name_by_idx.get(val_key, ""),
                        "Shared Key": key_by_idx.get(val_key, ""),
                    }
                )
        if len(results) >= 2:
            return results

    # Pattern 3: Parse inline summary table if firmware lists all SSIDs in a read-only table
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        headers = [olt_v6.clean_text(c.get_text(" ", strip=True)).casefold() for c in rows[0].find_all(["td", "th"], recursive=False)]
        if any("ssid" in h for h in headers) and any("name" in h or "essid" in h for h in headers):
            ssid_col = next(i for i, h in enumerate(headers) if "ssid" in h)
            name_col = next(i for i, h in enumerate(headers) if "name" in h or "essid" in h)
            key_col = next((i for i, h in enumerate(headers) if "key" in h or "pwd" in h or "pass" in h), None)
            extracted = []
            for row in rows[1:]:
                cells = row.find_all(["td", "th"], recursive=False)
                if len(cells) <= max(ssid_col, name_col):
                    continue
                s_label = olt_v6.clean_text(cells[ssid_col].get_text(" ", strip=True))
                if not re.search(r"ssid\s*\d+", s_label, re.I):
                    continue
                extracted.append(
                    {
                        "SSID": s_label,
                        "_ssid_value": s_label,
                        "Name": olt_v6.clean_text(cells[name_col].get_text(" ", strip=True)),
                        "Shared Key": olt_v6.clean_text(cells[key_col].get_text(" ", strip=True))
                        if key_col is not None and key_col < len(cells)
                        else "",
                    }
                )
            if len(extracted) >= 2:
                return extracted

    return []


def _fetch_all_wifi_ssids_readonly(
    session: requests.Session, wifi_url: str, initial_html: str
) -> tuple[list[dict[str, str]], str | None]:
    """Fetch first WIFI0 (5GHz) & first WIFI1 (2.4GHz) safely via read-only GET/JS parsing."""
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

    # 1) Try inline JS / summary table extraction
    js_ssids = _extract_js_wifi_candidates(initial_html, options)
    if js_ssids:
        if first_ssid:
            for item in js_ssids:
                if item["_ssid_value"] == first_ssid["_ssid_value"]:
                    for k, v in first_ssid.items():
                        if v and not item.get(k):
                            item[k] = v
        return js_ssids, None

    # 2) Check if labels are band-tagged (WIFI0/WIFI1) or plain (SSID1, SSID2...)
    first_val = first_ssid["_ssid_value"] if first_ssid else options[0]["value"]
    results_by_val: dict[str, dict[str, str]] = {}
    if first_ssid:
        results_by_val[first_val] = first_ssid

    has_band_tags = any(_infer_wifi_band(o["label"]) is not None for o in options)
    if not has_band_tags:
        # User only wants the first SSID when labels are plain (e.g. SSID1 without WIFI0/WIFI1)
        return ([first_ssid] if first_ssid else []), None

    target_opts = [o for o in options if o["value"] != first_val]

    # Build candidate GET query parameter names (including from onchange scripts)
    candidate_params = list(olt_v6.detect_ssid_query_param(initial_html, ssid_select))
    scripts_text = str(ssid_select.get("onchange") or "") + "\n" + "\n".join(
        s.get_text() for s in soup.find_all("script") if s.get_text()
    )
    for m in re.finditer(r"[?&]([a-zA-Z0-9_]+)\s*=", scripts_text):
        p = m.group(1)
        if p.lower() not in {"ponid", "onuid", "who"} and p not in candidate_params:
            candidate_params.append(p)
    for extra in ("wlanid", "wifi_id", "wlan", "ssididx", "idx", "id", "index", "sel"):
        if extra not in candidate_params:
            candidate_params.append(extra)

    # Also detect if onchange loads a separate read-only HTML endpoint URL
    probe_urls = [wifi_url]
    for m in re.finditer(r"""['"]([a-zA-Z0-9_/-]+\.(?:html|asp|cgi)(?:\?[^'"]*)?)['"]""", scripts_text, re.I):
        u = m.group(1)
        if "wifi" in u.lower() or "wlan" in u.lower() or "ssid" in u.lower():
            resolved = urljoin(wifi_url, u)
            if resolved not in probe_urls:
                probe_urls.append(resolved)

    working_url: str | None = None
    working_param: str | None = None
    probe_opt = target_opts[0] if target_opts else None

    if probe_opt:
        for base_url in probe_urls:
            for param in candidate_params:
                test_url = olt_v6.with_query_param(base_url, param, probe_opt["value"])
                try:
                    resp = olt_v6.request_page(
                        session, "GET", test_url, headers={"Referer": wifi_url}, timeout=5.0
                    )
                    if _is_session_lost_html(resp.text):
                        continue
                    parsed = olt_v6.parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
                    if parsed and (
                        parsed["_ssid_value"] == probe_opt["value"]
                        or (first_ssid and parsed["Name"] != first_ssid["Name"])
                    ):
                        working_url = base_url
                        working_param = param
                        # Always trust the requested dropdown option label/value over stale selected attr
                        parsed["SSID"] = probe_opt["label"]
                        parsed["_ssid_value"] = probe_opt["value"]
                        results_by_val[probe_opt["value"]] = parsed
                        break
                except RequestException:
                    continue
            if working_param:
                break

    if working_url and working_param:
        for opt in target_opts:
            if opt["value"] in results_by_val:
                continue
            url = olt_v6.with_query_param(working_url, working_param, opt["value"])
            try:
                resp = olt_v6.request_page(
                    session, "GET", url, headers={"Referer": wifi_url}, timeout=5.0
                )
                if _is_session_lost_html(resp.text):
                    continue
                parsed = olt_v6.parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
                if parsed:
                    parsed["SSID"] = opt["label"]
                    parsed["_ssid_value"] = opt["value"]
                    results_by_val[opt["value"]] = parsed
            except RequestException:
                continue
        ordered = [results_by_val[opt["value"]] for opt in options if opt["value"] in results_by_val]
        return ordered, None

    # Check if we got a different band missing
    other_labels = [opt["label"] for opt in target_opts if opt["value"] not in results_by_val]
    note = (
        f"Other SSID(s) detected ({', '.join(other_labels[:4])}) could not be read automatically over GET "
        "because this ONU firmware switches SSIDs via a POST/JS handler."
        if other_labels
        else None
    )
    return ([first_ssid] if first_ssid else []), note


def validate_safe_relative_href(href: str, allowed_filenames: set[str]) -> str:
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
    allowed_paths = (
        {f.lower() for f in allowed_filenames}
        | {f"/action/{f.lower()}" for f in allowed_filenames}
        | {f"action/{f.lower()}" for f in allowed_filenames}
    )
    if parsed.path.lower() not in allowed_paths:
        raise ValueError(f"Unsupported OLT path: {parsed.path}")
    return cleaned


def validate_onu_action_href(action: str, action_href: str) -> str:
    """Strictly validate exact Syrotech ONU action URLs per action type."""
    cleaned = validate_safe_relative_href(action_href, {olt_v6.ONU_LIST_FILENAME})
    parsed = urlsplit(cleaned)
    params = parse_qs(parsed.query, keep_blank_values=False)

    pon_vals = params.get("ponid", [])
    onu_vals = params.get("onuid", [])
    who_vals = params.get("who", [])

    if len(pon_vals) != 1 or not pon_vals[0].isdigit():
        raise ValueError("Invalid ponid in action link.")
    if len(onu_vals) != 1 or not onu_vals[0].isdigit():
        raise ValueError("Invalid onuid in action link.")

    ponid, onuid = pon_vals[0], onu_vals[0]
    act = action.strip().lower()

    if act == "reboot":
        if who_vals != ["1"]:
            raise ValueError("Invalid reboot action parameters (expected who=1).")
        if set(params.keys()) - {"who", "ponid", "onuid"}:
            raise ValueError("Unexpected parameters in reboot link.")
        return f"{olt_v6.ONU_LIST_FILENAME}?who=1&ponid={ponid}&onuid={onuid}"

    if act == "deactivate":
        if not who_vals or who_vals[0] in {"0", "1"} or not who_vals[0].isdigit():
            raise ValueError(f"Invalid deactivate action parameters (who={who_vals}).")
        if "authmode" in params and params["authmode"] != ["0"]:
            raise ValueError("Invalid authmode for deactivate (expected 0).")
        # Preserve exact validated query string from the OLT row
        return cleaned

    if act == "activate":
        if not who_vals or who_vals[0] in {"0", "1"} or not who_vals[0].isdigit():
            raise ValueError(f"Invalid activate action parameters (who={who_vals}).")
        if "authmode" in params and params["authmode"] != ["1"]:
            raise ValueError("Invalid authmode for activate (expected 1).")
        # Preserve exact validated query string from the OLT row (supports firmware variations like who=20/21/22)
        return cleaned

    if act == "delete":
        if who_vals != ["0"]:
            raise ValueError("Invalid delete action parameters (expected who=0).")
        select_vals = params.get("select", ["2"])
        if len(select_vals) != 1 or not select_vals[0].isdigit():
            raise ValueError("Invalid select parameter for delete.")
        return f"{olt_v6.ONU_LIST_FILENAME}?who=0&ponid={ponid}&onuid={onuid}&select={select_vals[0]}"

    raise ValueError(f"Unsupported ONU action: {action}")


def validate_reboot_href(reboot_href: str) -> str:
    return validate_onu_action_href("reboot", reboot_href)


def _clone_session(base_session: requests.Session) -> requests.Session:
    cloned = requests.Session()
    cloned.headers.update(dict(base_session.headers))
    cloned.verify = base_session.verify
    for cookie in base_session.cookies:
        cloned.cookies.set_cookie(cookie)
    return cloned


class UpstreamOltError(RuntimeError):
    pass


class SessionExpiredError(RuntimeError):
    pass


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
        self.scan_concurrency: int = _DEFAULT_SCAN_CONCURRENCY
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
            self.scan_concurrency = max(
                1, min(int(os.getenv("SCAN_CONCURRENCY", str(_DEFAULT_SCAN_CONCURRENCY))), 8)
            )
        except ValueError:
            self.scan_concurrency = _DEFAULT_SCAN_CONCURRENCY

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
        # Connect OLTs in parallel so startup/reconnect takes max(t1, t2) instead of t1 + t2
        with ThreadPoolExecutor(max_workers=max(1, len(self._order))) as pool:
            futs = [pool.submit(self._connect_entry, self._entries[key]) for key in self._order]
            for fut in as_completed(futs):
                fut.result()
        return self.get_statuses()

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
            logger.warning("OLT %s AuthList missing Port ID dropdown; treating as stale session", entry.short_name)
            raise SessionExpiredError(str(exc)) from exc

        entry.port_count = len(ports)
        return client, resp, ports

    def fetch_rx_batch(
        self, olt_short: str, items: list[dict[str, str]]
    ) -> dict[str, dict[str, Any]]:
        """On-demand batch fetch of RX optical levels for a list of {key, optical_href}."""
        entry = self._get_entry_or_raise(olt_short)
        client = self._ensure_client(entry)

        valid_items: list[tuple[str, str]] = []
        for item in items[:150]:
            key = str(item.get("key") or "").strip()
            href = str(item.get("optical_href") or "").strip()
            if not key or not href:
                continue
            try:
                safe_href = validate_safe_relative_href(href, {"onuoptical.html"})
            except ValueError:
                continue
            valid_items.append((key, safe_href))

        if not valid_items:
            return {}

        base_session = _clone_session(client.session)
        results: dict[str, dict[str, Any]] = {}

        def fetch_one(key: str, safe_href: str) -> tuple[str, str, float | None]:
            sess = _clone_session(base_session)
            try:
                url = urljoin(client.list_url, safe_href)
                resp = olt_v6.request_page(
                    sess, "GET", url, headers={"Referer": client.list_url}, timeout=_RX_FETCH_TIMEOUT
                )
                if _is_session_lost_html(resp.text):
                    return key, "Not reported", None
                optical_map = olt_v6.parse_optical_table(resp.text)
                rx_text = (
                    olt_v6.get_value_case_insensitive(optical_map, "Rx optical level")
                    or "Not reported"
                )
                return key, rx_text, parse_rx_dbm(rx_text)
            except Exception:
                return key, "Not reported", None
            finally:
                sess.close()

        try:
            with ThreadPoolExecutor(max_workers=_RX_FETCH_WORKERS) as pool:
                futs = [pool.submit(fetch_one, k, h) for k, h in valid_items]
                for fut in as_completed(futs):
                    key, rx_text, rx_dbm = fut.result()
                    results[key] = {"rx_optical_level": rx_text, "rx_dbm": rx_dbm}
        finally:
            base_session.close()

        return results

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
        detail_href = row.get("_detail_href")
        reboot_href = row.get("_reboot_href")
        deactivate_href = row.get("_deactivate_href")
        activate_href = row.get("_activate_href")
        delete_href = row.get("_delete_href")

        pon_from_id, onu_from_id = _extract_pon_and_onu_from_onu_id(onu_id_str)
        pon_from_href, onu_from_href = _parse_pon_and_onu_from_href(
            optical_href or config_href or reboot_href
        )
        ponid = pon_from_id or pon_from_href
        onuid = onu_from_id or onu_from_href
        pon_port = f"PON{ponid}" if ponid else fallback_pon_label
        short_id = f"{ponid}:{onuid}" if (ponid and onuid) else onu_id_str.replace("GPON0/", "")
        if not detail_href and ponid and onuid:
            detail_href = f"onudetail.html?ponid={ponid}&onuid={onuid}"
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
            "short_id": short_id,
            "status": str(row.get("Status", "")),
            "rx_optical_level": "Not reported",
            "rx_dbm": None,
            "optical_href": optical_href,
            "config_href": config_href,
            "detail_href": detail_href,
            "reboot_href": reboot_href,
            "deactivate_href": deactivate_href,
            "activate_href": activate_href,
            "delete_href": delete_href,
            "can_reboot": bool(reboot_href),
            "can_deactivate": bool(deactivate_href),
            "can_activate": bool(activate_href),
            "can_delete": bool(delete_href),
        }

    def _try_all_ports_single_search(
        self, client: Any, initial: requests.Response, query: str
    ) -> list[dict[str, Any]] | None:
        """Fast path: if the AuthList form has a Port ID 'All' option, search once instead of N times."""
        soup = BeautifulSoup(initial.text, "html.parser")
        port_select = olt_v6.labeled_control(soup, "Port ID", ("select",))
        search_input = olt_v6.labeled_control(soup, "Search Info", ("input", "textarea"))
        if not isinstance(port_select, Tag) or not isinstance(search_input, Tag):
            return None
        all_opt = next(
            (
                o
                for o in port_select.find_all("option")
                if olt_v6.clean_text(o.get_text(" ", strip=True)).casefold() == "all"
            ),
            None,
        )
        if not isinstance(all_opt, Tag):
            return None
        all_port = {"value": str(all_opt.get("value", "0")), "label": "All"}
        try:
            resp = olt_v6.fetch_port_page(client.session, client.list_url, initial, query, all_port)
            if _is_session_lost_html(resp.text):
                raise SessionExpiredError("Session expired during search.")
            rows = _parse_onu_rows_with_actions(resp.text)
            if not rows:
                return None
            # Only trust fast-path if results actually span multiple PON ports
            pon_ids = {_extract_pon_and_onu_from_onu_id(str(r.get("ONU ID", "")))[0] for r in rows}
            pon_ids.discard(None)
            if len(pon_ids) >= 2:
                return rows
            return None
        except SessionExpiredError:
            raise
        except Exception:
            return None

    def _scan_entry(
        self, entry: ManagedOlt, query: str, include_rx: bool = False
    ) -> tuple[list[dict[str, Any]], list[str]]:
        with entry.lock:
            client, initial, ports = self._load_authlist_page(entry)
            fast_rows = self._try_all_ports_single_search(client, initial, query)
            base_session_snapshot = (
                _clone_session(client.session) if (fast_rows is None and self.scan_concurrency > 1) else None
            )

        warnings_list: list[str] = []
        term = query.strip().casefold()
        raw_matches: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        failed_ports: list[str] = []

        def collect_rows(fallback_label: str, rows: list[dict[str, Any]]) -> None:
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
                raw_matches.append(self._row_to_item(entry, client, row, fallback_label))

        if fast_rows is not None:
            collect_rows("", fast_rows)
        else:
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
                    return port, _parse_onu_rows_with_actions(resp.text)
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
                            collect_rows(port["label"], rows)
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
                        collect_rows(port["label"], rows)

        if include_rx and raw_matches:
            batch_in = [{"key": it["onu_id"], "optical_href": it["optical_href"]} for it in raw_matches if it.get("optical_href")]
            rx_map = self.fetch_rx_batch(entry.short_name, batch_in)
            for it in raw_matches:
                hit = rx_map.get(it["onu_id"])
                if hit:
                    it["rx_optical_level"] = hit["rx_optical_level"]
                    it["rx_dbm"] = hit["rx_dbm"]

        if failed_ports:
            warnings_list.append("Failed ports: " + ", ".join(failed_ports))
        return raw_matches, warnings_list

    def search_onus(
        self,
        query: str,
        *,
        olt_filter: str | None = None,
        include_rx: bool = False,
    ) -> dict[str, Any]:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("Search query cannot be empty.")

        target_keys = list(self._order)
        if olt_filter and olt_filter.strip() and olt_filter.strip().lower() != "all":
            wanted = olt_filter.strip()
            target_keys = [k for k in self._order if k == wanted]
            if not target_keys:
                raise KeyError(f"Unknown OLT '{wanted}'.")

        def search_one_olt(key: str) -> tuple[str, list[dict[str, Any]], list[str], bool]:
            entry = self._entries[key]
            if not entry.connected or entry.client is None:
                self._connect_entry(entry)
            if not entry.connected or entry.client is None:
                return key, [], [f"OLT {entry.short_name} is offline ({entry.error or 'unreachable'})."], False
            try:
                matches, warns = self._scan_entry(entry, cleaned_query, include_rx=include_rx)
                return key, matches, warns, True
            except SessionExpiredError:
                try:
                    self._ensure_client(entry, force_reconnect=True)
                    matches, warns = self._scan_entry(entry, cleaned_query, include_rx=include_rx)
                    return key, matches, warns, True
                except Exception as exc:
                    return key, [], [f"OLT {entry.short_name} failed after re-login: {exc}"], True
            except Exception as exc:
                return key, [], [f"OLT {entry.short_name} scan error: {exc}"], True

        # Search both OLTs in parallel, then output strictly ordered 200 -> 201
        results_by_key: dict[str, tuple[list[dict[str, Any]], list[str], bool]] = {}
        with ThreadPoolExecutor(max_workers=max(1, len(target_keys))) as pool:
            futs = [pool.submit(search_one_olt, k) for k in target_keys]
            for fut in as_completed(futs):
                k, matches, warns, was_connected = fut.result()
                results_by_key[k] = (matches, warns, was_connected)

        ordered_groups: list[dict[str, Any]] = []
        all_matches: list[dict[str, Any]] = []
        warnings_list: list[str] = []
        connected_olts: list[str] = []

        for key in target_keys:
            matches, warns, was_connected = results_by_key[key]
            warnings_list.extend(warns)
            if was_connected:
                connected_olts.append(key)
                ordered_groups.append({"olt_short": key, "matches": matches, "count": len(matches)})
                all_matches.extend(matches)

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
        self, olt_short: str, ponid: int, *, include_rx: bool = False
    ) -> dict[str, Any]:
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

                raw_rows = _parse_onu_rows_with_actions(resp.text)
                onu_count_text = _extract_onu_count_from_page(resp.text)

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
                batch_in = [{"key": it["onu_id"], "optical_href": it["optical_href"]} for it in items if it.get("optical_href")]
                rx_map = self.fetch_rx_batch(entry.short_name, batch_in)
                for it in items:
                    hit = rx_map.get(it["onu_id"])
                    if hit:
                        it["rx_optical_level"] = hit["rx_optical_level"]
                        it["rx_dbm"] = hit["rx_dbm"]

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
            self._ensure_client(entry, force_reconnect=True)
            return fetch_once()

    def get_onu_details(
        self,
        olt_short: str,
        *,
        optical_href: str | None = None,
        config_href: str | None = None,
        detail_href: str | None = None,
        reboot_href: str | None = None,
        deactivate_href: str | None = None,
        activate_href: str | None = None,
        delete_href: str | None = None,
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
        def _safe_action_href(act: str, raw: str | None) -> str | None:
            if not raw:
                return None
            try:
                return validate_onu_action_href(act, raw)
            except ValueError as exc:
                logger.warning("Skipping unrecognized %s href on OLT %s: %s", act, olt_short, exc)
                return None

        safe_reboot = _safe_action_href("reboot", reboot_href)
        safe_deactivate = _safe_action_href("deactivate", deactivate_href)
        safe_activate = _safe_action_href("activate", activate_href)
        safe_delete = _safe_action_href("delete", delete_href)

        pon_from_id, onu_from_id = _extract_pon_and_onu_from_onu_id(onu_id or "")
        safe_detail = (
            validate_safe_relative_href(detail_href, {"onudetail.html"})
            if detail_href
            else (
                f"onudetail.html?ponid={pon_from_id}&onuid={onu_from_id}"
                if pon_from_id and onu_from_id
                else None
            )
        )

        def fetch_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            notes: list[str] = []
            optical_map: dict[str, str] = {}
            wan_entries: list[dict[str, str]] = []
            wifi_entries_raw: list[dict[str, str]] = []

            try:
                with entry.lock:
                    # Fetch Optical Info & Config page in parallel
                    opt_session = _clone_session(client.session)
                    cfg_session = _clone_session(client.session)
                    try:
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            opt_fut = (
                                pool.submit(
                                    olt_v6.request_page,
                                    opt_session,
                                    "GET",
                                    urljoin(client.list_url, safe_optical),
                                    headers={"Referer": client.list_url},
                                )
                                if safe_optical
                                else None
                            )
                            cfg_fut = (
                                pool.submit(
                                    olt_v6.request_page,
                                    cfg_session,
                                    "GET",
                                    urljoin(client.list_url, safe_config),
                                    headers={"Referer": client.list_url},
                                )
                                if safe_config
                                else None
                            )

                            if opt_fut:
                                opt_resp = opt_fut.result()
                                if _is_session_lost_html(opt_resp.text):
                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                optical_map = olt_v6.parse_optical_table(opt_resp.text)
                            else:
                                notes.append("Optical Info link was not provided.")

                            if cfg_fut:
                                cfg_resp = cfg_fut.result()
                                if _is_session_lost_html(cfg_resp.text):
                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                wan_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WAN")
                                wifi_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WIFI")

                                wan_sess = _clone_session(client.session)
                                wifi_sess = _clone_session(client.session)
                                try:
                                    with ThreadPoolExecutor(max_workers=2) as subpool:
                                        w_fut = (
                                            subpool.submit(
                                                olt_v6.request_page,
                                                wan_sess,
                                                "GET",
                                                wan_url,
                                                headers={"Referer": cfg_resp.url},
                                            )
                                            if wan_url
                                            else None
                                        )
                                        wf_fut = (
                                            subpool.submit(
                                                olt_v6.request_page,
                                                wifi_sess,
                                                "GET",
                                                wifi_url,
                                                headers={"Referer": cfg_resp.url},
                                            )
                                            if wifi_url
                                            else None
                                        )

                                        if w_fut:
                                            try:
                                                wan_resp = w_fut.result()
                                                if _is_session_lost_html(wan_resp.text):
                                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                                wan_entries = olt_v6.parse_wan_table(wan_resp.text)
                                            except RequestException:
                                                notes.append("Could not read WAN tab.")
                                        else:
                                            notes.append("WAN tab link not found.")

                                        if wf_fut:
                                            try:
                                                wifi_resp = wf_fut.result()
                                                if _is_session_lost_html(wifi_resp.text):
                                                    raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                                                wifi_entries_raw, wifi_note = _fetch_all_wifi_ssids_readonly(
                                                    wifi_sess, wifi_resp.url, wifi_resp.text
                                                )
                                                if wifi_note:
                                                    notes.append(wifi_note)
                                            except RequestException:
                                                notes.append("Could not read Wi-Fi tab.")
                                        else:
                                            notes.append("Wi-Fi tab link not found.")
                                finally:
                                    wan_sess.close()
                                    wifi_sess.close()
                            else:
                                notes.append("Config link was not provided.")
                    finally:
                        opt_session.close()
                        cfg_session.close()
            except RequestException as exc:
                raise UpstreamOltError(f"Failed communicating with OLT {entry.short_name}: {exc}") from exc

            rx_text = (
                olt_v6.get_value_case_insensitive(optical_map, "Rx optical level") or "Not reported"
            )
            rx_dbm = parse_rx_dbm(rx_text)
            clean_desc = (description or onu_id or "ONU").strip()
            wifi_clean = _select_and_label_wifi_ssids(wifi_entries_raw)

            pon_from_id, onu_from_id = _extract_pon_and_onu_from_onu_id(onu_id or "")
            resolved_pon = f"PON{pon_from_id}" if pon_from_id else (pon_port or "")
            short_id = f"{pon_from_id}:{onu_from_id}" if (pon_from_id and onu_from_id) else (onu_id or "").replace("GPON0/", "")

            return {
                "display_name": clean_desc,
                "description": clean_desc,
                "olt_origin": client.origin,
                "olt_short": entry.short_name,
                "pon_port": resolved_pon,
                "onu_id": onu_id or "",
                "short_id": short_id,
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
                "can_deactivate": bool(safe_deactivate),
                "can_activate": bool(safe_activate),
                "can_delete": bool(safe_delete),
                "reboot_href": safe_reboot,
                "deactivate_href": safe_deactivate,
                "activate_href": safe_activate,
                "delete_href": safe_delete,
                "config_href": safe_config,
                "detail_href": safe_detail,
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
        deactivate_href: str | None = None
        activate_href: str | None = None
        delete_href: str | None = None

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
                    rows = _parse_onu_rows_with_actions(resp.text)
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
                            deactivate_href = row.get("_deactivate_href")
                            activate_href = row.get("_activate_href")
                            delete_href = row.get("_delete_href")
                            break
        except RequestException as exc:
            logger.warning("Could not enrich ONU row %s/%s/%s: %s", olt_short, ponid, onuid, exc)

        return self.get_onu_details(
            olt_short,
            optical_href=optical_href,
            config_href=config_href,
            reboot_href=reboot_href,
            deactivate_href=deactivate_href,
            activate_href=activate_href,
            delete_href=delete_href,
            description=description,
            pon_port=pon_label,
            onu_id=onu_id_label,
            status=status_val,
        )

    def execute_onu_action(self, olt_short: str, action: str, action_href: str) -> dict[str, Any]:
        entry = self._get_entry_or_raise(olt_short)
        safe_href = validate_onu_action_href(action, action_href)
        act_label = action.strip().capitalize()

        def execute_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            target_url = urljoin(client.list_url, safe_href)
            try:
                with entry.lock:
                    resp = olt_v6.request_page(
                        client.session, "GET", target_url, headers={"Referer": client.list_url}
                    )
                    if _is_session_lost_html(resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                    alert_match = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", resp.text, re.I)
                    alert_text = alert_match.group(1) if alert_match else None
            except RequestException as exc:
                raise UpstreamOltError(
                    f"Failed sending {act_label} command to OLT {entry.short_name}: {exc}"
                ) from exc

            msg = f"{act_label} command sent to OLT {entry.short_name}."
            if alert_text:
                msg = f"{msg} OLT Response: {alert_text}"
            return {
                "success": True,
                "action": action.strip().lower(),
                "olt_short": entry.short_name,
                "message": msg,
                "alert_text": alert_text,
            }

        try:
            return execute_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return execute_once()

    def update_onu_name(
        self,
        olt_short: str,
        *,
        detail_href: str,
        new_name: str,
    ) -> dict[str, Any]:
        """Edit ONU Description on the 'Detail Info' page (onudetail.html) and hit Submit."""
        entry = self._get_entry_or_raise(olt_short)
        safe_detail = validate_safe_relative_href(detail_href, {"onudetail.html"})
        cleaned_name = new_name.strip()
        if not cleaned_name or len(cleaned_name) > 64:
            raise ValueError("ONU Name must be between 1 and 64 characters.")

        def find_submit(form: Tag) -> Tag | None:
            for ctrl in form.find_all(["input", "button"]):
                if ctrl.name == "input":
                    kind = str(ctrl.get("type", "text")).lower()
                    val = olt_v6.clean_text(str(ctrl.get("value", ""))).casefold()
                    if kind in {"submit", "button"} and val in {"submit", "save", "commit", "apply", "ok"}:
                        return ctrl
                else:
                    val = olt_v6.clean_text(ctrl.get_text(" ", strip=True)).casefold()
                    if val in {"submit", "save", "commit", "apply", "ok"}:
                        return ctrl
            return None

        def execute_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            detail_url = urljoin(client.list_url, safe_detail)
            base_origin = urlsplit(client.origin)
            try:
                with entry.lock:
                    resp = olt_v6.request_page(
                        client.session, "GET", detail_url, headers={"Referer": client.list_url}
                    )
                    if _is_session_lost_html(resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    soup = BeautifulSoup(resp.text, "html.parser")
                    desc_input = olt_v6.labeled_control(soup, "Description", ("input",))
                    if not isinstance(desc_input, Tag):
                        desc_input = soup.find(
                            "input", attrs={"name": re.compile(r"desc|name|alias", re.I)}
                        )
                    if not isinstance(desc_input, Tag) or not desc_input.get("name"):
                        raise UpstreamOltError("Could not find Description input on Detail Info page.")

                    form = desc_input.find_parent("form")
                    if not isinstance(form, Tag):
                        raise UpstreamOltError("Description input is not inside an editable form.")

                    submit_ctrl = find_submit(form)
                    overrides: dict[str, str] = {str(desc_input.get("name")): cleaned_name}
                    who_val = olt_v6.extract_whichfun_value(submit_ctrl)
                    if who_val is not None:
                        overrides["who"] = who_val

                    payload = olt_v6.form_payload(form, overrides, submit_ctrl)
                    action_url = urljoin(resp.url, str(form.get("action") or resp.url))
                    target_origin = urlsplit(action_url)
                    if (target_origin.scheme, target_origin.netloc) != (base_origin.scheme, base_origin.netloc):
                        raise ValueError("Refused cross-origin Detail Info form action.")

                    method = str(form.get("method", "post")).lower()
                    headers = {"Referer": resp.url}
                    submit_resp = (
                        olt_v6.request_page(client.session, "GET", action_url, params=payload, headers=headers)
                        if method == "get"
                        else olt_v6.request_page(client.session, "POST", action_url, data=payload, headers=headers)
                    )
                    if _is_session_lost_html(submit_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    alert_match = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", submit_resp.text, re.I)
                    alert_text = alert_match.group(1) if alert_match else None
            except RequestException as exc:
                raise UpstreamOltError(
                    f"Failed updating ONU name on OLT {entry.short_name}: {exc}"
                ) from exc

            msg = f"ONU name updated to '{cleaned_name}'."
            if alert_text:
                msg = f"{msg} OLT Response: {alert_text}"
            return {
                "success": True,
                "olt_short": entry.short_name,
                "description": cleaned_name,
                "message": msg,
                "alert_text": alert_text,
            }

        try:
            return execute_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return execute_once()

    def update_wan_pppoe(
        self,
        olt_short: str,
        *,
        config_href: str,
        old_index: str | None,
        new_username: str,
        new_password: str,
    ) -> dict[str, Any]:
        """Full automated WAN PPPoE update matching the Syrotech OLT workflow:
        1. Open Config -> WAN tab & snapshot existing running-config rows.
        2. Fill 'WAN Connect Parameter Configuration':
             WAN Index = NEW, Mode = route, Connect Mode = PPPOE,
             Username & Password = new values (preserving existing VLAN/MTU/Service/Bind).
        3. Hit Submit under the Port Binding / SSID checkboxes.
        4. Confirm a NEW row appears in 'WAN Connect running-config'.
        5. Delete the OLD index row (ONLY after the new row is confirmed!).
        6. Hit Submit for 'WAN Connect running-config' to commit changes to the ONU.
        """
        entry = self._get_entry_or_raise(olt_short)
        safe_config = validate_safe_relative_href(config_href, {"onuconfigsrv.html"})
        cleaned_user = new_username.strip()
        if not cleaned_user or len(cleaned_user) > 64:
            raise ValueError("PPPoE Username must be between 1 and 64 characters.")
        if not new_password or len(new_password) > 64:
            raise ValueError("PPPoE Password must be between 1 and 64 characters.")

        def select_option_value(select: Tag, *preferred_labels: str) -> str | None:
            for wanted in preferred_labels:
                w = wanted.strip().casefold()
                for opt in select.find_all("option"):
                    label = olt_v6.clean_text(opt.get_text(" ", strip=True)).casefold()
                    val = str(opt.get("value", "")).strip()
                    if label == w or val.casefold() == w:
                        return str(opt.get("value", opt.get_text(strip=True)))
            return None

        def find_submit_btn(root: Tag) -> Tag | None:
            for ctrl in root.find_all(["input", "button"]):
                if ctrl.name == "input":
                    kind = str(ctrl.get("type", "text")).lower()
                    val = olt_v6.clean_text(str(ctrl.get("value", ""))).casefold()
                    if kind in {"submit", "button"} and val in {"submit", "commit", "save", "apply"}:
                        return ctrl
                else:
                    val = olt_v6.clean_text(ctrl.get_text(" ", strip=True)).casefold()
                    if val in {"submit", "commit", "save", "apply"}:
                        return ctrl
            return None

        def _strip_js_comments(js: str) -> str:
            # Remove /* ... */ and // ... comments without mangling URLs like https://
            out: list[str] = []
            i = 0
            n = len(js)
            in_str: str | None = None
            while i < n:
                ch = js[i]
                if in_str:
                    out.append(ch)
                    if ch == "\\" and i + 1 < n:
                        out.append(js[i + 1])
                        i += 2
                        continue
                    if ch == in_str:
                        in_str = None
                    i += 1
                    continue
                if ch in ("'", '"'):
                    in_str = ch
                    out.append(ch)
                    i += 1
                    continue
                if ch == "/" and i + 1 < n and js[i + 1] == "*":
                    end = js.find("*/", i + 2)
                    i = n if end == -1 else end + 2
                    continue
                if ch == "/" and i + 1 < n and js[i + 1] == "/":
                    end = js.find("\n", i + 2)
                    i = n if end == -1 else end
                    continue
                out.append(ch)
                i += 1
            return "".join(out)

        def _extract_js_function_body(scripts: str, fn_name: str) -> tuple[list[str], str] | None:
            """Extract (params, body) for a JS function using balanced brace matching."""
            pat = re.compile(
                rf"(?:function\s+{re.escape(fn_name)}\s*\(([^)]*)\)|(?:var|let|const)?\s*{re.escape(fn_name)}\s*=\s*function\s*\(([^)]*)\))\s*\{{",
                re.I,
            )
            m = pat.search(scripts)
            if not m:
                return None
            raw_params = m.group(1) if m.group(1) is not None else (m.group(2) or "")
            params_list = [p.strip() for p in raw_params.split(",") if p.strip()]
            start = m.end()
            depth = 1
            i = start
            n = len(scripts)
            in_str: str | None = None
            while i < n and depth > 0:
                ch = scripts[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == in_str:
                        in_str = None
                else:
                    if ch in ("'", '"'):
                        in_str = ch
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                i += 1
            if depth != 0:
                return None
            return params_list, scripts[start : i - 1]

        def _eval_js_expr(expr: str, arg_map: dict[str, str], var_map: dict[str, str], default_val: str | None) -> str:
            """Evaluate simple JS string/value concatenation expressions like \"foo.html?idx=\" + idx."""
            cleaned = expr.strip().rstrip(";").strip()
            parts_out: list[str] = []
            # Split on + outside quotes
            tokens: list[str] = []
            cur: list[str] = []
            in_str: str | None = None
            i = 0
            while i < len(cleaned):
                ch = cleaned[i]
                if in_str:
                    cur.append(ch)
                    if ch == "\\" and i + 1 < len(cleaned):
                        cur.append(cleaned[i + 1])
                        i += 2
                        continue
                    if ch == in_str:
                        in_str = None
                elif ch in ("'", '"'):
                    in_str = ch
                    cur.append(ch)
                elif ch == "+":
                    tokens.append("".join(cur).strip())
                    cur = []
                    i += 1
                    continue
                else:
                    cur.append(ch)
                i += 1
            if cur:
                tokens.append("".join(cur).strip())

            for tok in tokens:
                if not tok:
                    continue
                wrap_m = re.match(r"^(?:encodeURIComponent|escape|String|Number|parseInt)\s*\((.+)\)$", tok)
                if wrap_m:
                    tok = wrap_m.group(1).strip()
                if (tok.startswith("'") and tok.endswith("'")) or (tok.startswith('"') and tok.endswith('"')):
                    parts_out.append(tok[1:-1])
                elif tok in arg_map:
                    parts_out.append(arg_map[tok])
                elif tok in var_map:
                    parts_out.append(var_map[tok])
                elif tok.isdigit() or re.match(r"^-?\d+(\.\d+)?$", tok):
                    parts_out.append(tok)
                elif default_val is not None:
                    parts_out.append(default_val)
            return "".join(parts_out).strip()

        def _parse_js_snippet(
            snippet: str,
            soup: BeautifulSoup,
            arg_map: dict[str, str],
            default_val: str | None,
        ) -> dict[str, Any]:
            """Extract target URL, form override, action URL, form ref, and field overrides from JS code."""
            result: dict[str, Any] = {
                "url": None,
                "action": None,
                "overrides": {},
                "form_ref": None,  # ("index", int) | ("name", str) | ("id", str)
                "submits": False,
            }
            if not snippet:
                return result

            body = _strip_js_comments(snippet)

            # Resolve simple local variables: var url = "foo.html?idx=" + idx;
            var_map: dict[str, str] = {}
            for vm in re.finditer(r"\b(?:var|let|const)\s+([A-Za-z_]\w*)\s*=\s*([^;\n]+);", body):
                vname, vexpr = vm.group(1), vm.group(2).strip()
                if re.search(r"['\"]|\b(?:%s)\b" % "|".join(re.escape(k) for k in arg_map), vexpr) if arg_map else re.search(r"['\"]|^\d+$", vexpr):
                    val = _eval_js_expr(vexpr, arg_map, var_map, default_val)
                    if val:
                        var_map[vname] = val

            # Map element id -> name so getElementById("who").value = ... maps to actual form field name
            id_to_name = {
                str(el.get("id")): str(el.get("name"))
                for el in soup.find_all(["input", "select", "textarea"])
                if el.get("id") and el.get("name")
            }

            # Direct whichfun(N)
            who_m = re.search(r"\bwhichfun\d*\(\s*(['\"]?[^'\"\)]+['\"]?)\s*\)", body, re.I)
            if who_m:
                who_val = _eval_js_expr(who_m.group(1), arg_map, var_map, default_val)
                if who_val:
                    result["overrides"]["who"] = who_val
                    result["submits"] = True

            # Direct URL navigation: location.href = ..., window.location = ..., document.location = ..., location.replace(...)
            url_m = re.search(
                r"""(?:(?:window|document|self|parent|top)\.)?location(?:\.href)?\s*=\s*([^;\n}]+)""",
                body,
                re.I,
            )
            if not url_m:
                url_m = re.search(
                    r"""(?:location\.(?:replace|assign)|window\.open)\s*\(\s*([^,\)\n;]+)""",
                    body,
                    re.I,
                )
            if url_m:
                built = _eval_js_expr(url_m.group(1), arg_map, var_map, default_val)
                if built and (".html" in built.lower() or ".cgi" in built.lower() or ".asp" in built.lower() or ".php" in built.lower() or "?" in built):
                    result["url"] = built

            # Form reference (e.g. document.forms[0], document.wanform, document.getElementById("wanform"))
            fidx_m = re.search(r"document\.forms\[\s*(\d+)\s*\]", body, re.I)
            if fidx_m:
                result["form_ref"] = ("index", int(fidx_m.group(1)))
            else:
                fname_m = re.search(r"document\.forms\[\s*['\"]([^'\"]+)['\"]\s*\]", body, re.I)
                if fname_m:
                    result["form_ref"] = ("name", fname_m.group(1))
                else:
                    fid_m = re.search(r"document\.getElementById\(\s*['\"]([^'\"]+)['\"]\s*\)\s*\.\s*(?:submit|action)", body, re.I)
                    if fid_m:
                        result["form_ref"] = ("id", fid_m.group(1))
                    else:
                        fdot_m = re.search(r"document\.([A-Za-z_]\w*)\s*\.\s*(?:submit|action|[A-Za-z_]\w*\.value)", body, re.I)
                        if fdot_m and fdot_m.group(1).lower() not in {"getelementbyid", "getelementsbyname", "location", "forms", "body", "all"}:
                            result["form_ref"] = ("name", fdot_m.group(1))

            # Form action override: form.action = "..."
            act_m = re.search(r"\.action\s*=\s*([^;\n}]+)", body, re.I)
            if act_m:
                built_act = _eval_js_expr(act_m.group(1), arg_map, var_map, default_val)
                if built_act:
                    result["action"] = built_act

            if re.search(r"\.submit\s*\(", body, re.I):
                result["submits"] = True

            # Field assignments:
            # 1) document.getElementById("id").value = rhs
            for m in re.finditer(
                r"""getElementById\(\s*['"]([^'"]+)['"]\s*\)\s*\.value\s*=\s*([^;\n}]+)""",
                body,
                re.I,
            ):
                el_id = m.group(1)
                field_name = id_to_name.get(el_id, el_id)
                val = _eval_js_expr(m.group(2), arg_map, var_map, default_val)
                if field_name:
                    result["overrides"][field_name] = val

            # 2) document.getElementsByName("name")[0].value = rhs
            for m in re.finditer(
                r"""getElementsByName\(\s*['"]([^'"]+)['"]\s*\)\s*\[\s*\d+\s*\]\s*\.value\s*=\s*([^;\n}]+)""",
                body,
                re.I,
            ):
                field_name = m.group(1)
                val = _eval_js_expr(m.group(2), arg_map, var_map, default_val)
                if field_name:
                    result["overrides"][field_name] = val

            # 3) form["name"].value = rhs or form.elements["name"].value = rhs
            for m in re.finditer(
                r"""(?:\.elements)?\[\s*['"]([^'"]+)['"]\s*\]\s*\.value\s*=\s*([^;\n}]+)""",
                body,
                re.I,
            ):
                field_name = m.group(1)
                val = _eval_js_expr(m.group(2), arg_map, var_map, default_val)
                if field_name:
                    result["overrides"][field_name] = val

            # 4) form.field.value = rhs (classic Syrotech JS)
            for m in re.finditer(
                r"""\.([A-Za-z_]\w*)\.value\s*=\s*([^;\n}]+)""",
                body,
                re.I,
            ):
                field_name = m.group(1)
                if field_name.lower() in {"style", "location"}:
                    continue
                rhs_raw = m.group(2).strip()
                # Skip unrelated expressions like obj.value = other.value
                val = _eval_js_expr(rhs_raw, arg_map, var_map, default_val)
                if field_name and (val != "" or rhs_raw in ("''", '""')):
                    result["overrides"][field_name] = val

            # Fallback regex for any quoted .html/.cgi URL inside snippet when no assignment matched
            if not result["url"] and not result["overrides"] and not result["action"]:
                fallback_url = olt_v6.extract_url_from_js(body)
                if fallback_url:
                    result["url"] = fallback_url

            return result

        _JS_SKIP_FUNCS = {
            "if", "else", "for", "while", "switch", "return", "confirm", "alert", "prompt",
            "void", "typeof", "parseint", "parsefloat", "number", "string", "boolean",
            "encodeuricomponent", "decodeuricomponent", "escape", "unescape",
            "stoppropagation", "preventdefault", "settimeout", "setinterval",
            "getelementbyid", "getelementsbyname", "function", "event",
        }

        def _extract_js_action_from_scripts(
            soup: BeautifulSoup,
            onclick: str,
            row_index: str | None,
            scripts_text: str,
            _depth: int = 0,
        ) -> dict[str, Any]:
            """Resolve inline onclick/javascript: expressions and referenced JS functions (skipping confirm/alert!)."""
            merged = _parse_js_snippet(onclick, soup, {}, row_index)
            if merged["url"] or (merged["overrides"] and (merged["submits"] or merged["action"])):
                return merged
            if _depth >= 2:
                return merged

            # Scan ALL function calls (NOT just the first, so `if(confirm(...)) delWan(1)` reaches `delWan`!)
            for fn_m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(([^()]*)\)", onclick):
                fn_name = fn_m.group(1)
                if fn_name.lower() in _JS_SKIP_FUNCS:
                    continue
                if fn_name.lower().startswith("whichfun"):
                    continue
                raw_args = [a.strip().strip("'\"") for a in fn_m.group(2).split(",") if a.strip()]
                extracted = _extract_js_function_body(scripts_text, fn_name)
                if not extracted:
                    continue
                params_list, fn_body = extracted
                arg_map = {
                    params_list[i]: (raw_args[i] if i < len(raw_args) else (row_index or ""))
                    for i in range(len(params_list))
                }
                sub = _parse_js_snippet(fn_body, soup, arg_map, row_index)
                if sub["url"] and not merged["url"]:
                    merged["url"] = sub["url"]
                if sub["action"] and not merged["action"]:
                    merged["action"] = sub["action"]
                if sub["form_ref"] and not merged["form_ref"]:
                    merged["form_ref"] = sub["form_ref"]
                if sub["submits"]:
                    merged["submits"] = True
                for k, v in sub["overrides"].items():
                    merged["overrides"].setdefault(k, v)

                # Follow one level of helper calls inside the JS function body (e.g., delWan -> doDelete)
                if not merged["url"] and not (merged["overrides"] and merged["submits"]):
                    nested = _extract_js_action_from_scripts(soup, fn_body, row_index, scripts_text, _depth + 1)
                    if nested["url"] and not merged["url"]:
                        merged["url"] = nested["url"]
                    if nested["action"] and not merged["action"]:
                        merged["action"] = nested["action"]
                    if nested["form_ref"] and not merged["form_ref"]:
                        merged["form_ref"] = nested["form_ref"]
                    if nested["submits"]:
                        merged["submits"] = True
                    for k, v in nested["overrides"].items():
                        merged["overrides"].setdefault(k, v)

                if merged["url"] or (merged["overrides"] and merged["submits"]) or merged["action"]:
                    break

            return merged

        def _resolve_form_from_js(
            soup: BeautifulSoup,
            js_action: dict[str, Any],
            ctrl: Tag | None,
            param_form: Tag | None,
        ) -> Tag | None:
            forms = soup.find_all("form")
            form_ref = js_action.get("form_ref")
            if form_ref:
                kind, val = form_ref
                if kind == "index" and isinstance(val, int) and 0 <= val < len(forms):
                    return forms[val]
                if kind == "name":
                    f = soup.find("form", attrs={"name": str(val)})
                    if isinstance(f, Tag):
                        return f
                if kind == "id":
                    f = soup.find("form", attrs={"id": str(val)})
                    if isinstance(f, Tag):
                        return f
            if isinstance(ctrl, Tag):
                parent_form = ctrl.find_parent("form")
                if isinstance(parent_form, Tag):
                    return parent_form
            overrides = js_action.get("overrides") or {}
            if overrides:
                override_keys = set(overrides.keys())
                for f in forms:
                    names = {str(el.get("name")) for el in f.find_all(["input", "select", "textarea"]) if el.get("name")}
                    if override_keys.issubset(names):
                        return f
            if isinstance(param_form, Tag):
                return param_form
            return forms[0] if forms else None

        def _collect_scripts_text(soup: BeautifulSoup, base_url: str, session_obj: Any, origin: str, ext_cache: dict[str, str]) -> str:
            parts = [s.get_text() for s in soup.find_all("script") if not s.get("src") and s.get_text()]
            for s in soup.find_all("script", src=True):
                src = str(s.get("src") or "").strip()
                if not src:
                    continue
                script_url = urljoin(base_url, src)
                b = urlsplit(origin)
                t = urlsplit(script_url)
                if (b.scheme, b.netloc) != (t.scheme, t.netloc):
                    continue
                if script_url not in ext_cache:
                    try:
                        sr = olt_v6.request_page(session_obj, "GET", script_url, headers={"Referer": base_url})
                        ext_cache[script_url] = sr.text if sr.ok else ""
                    except RequestException:
                        ext_cache[script_url] = ""
                if ext_cache[script_url]:
                    parts.append(ext_cache[script_url])
            return "\n".join(parts)

        def parse_running_config_rows(soup: BeautifulSoup, scripts_text: str) -> list[dict[str, Any]]:
            for table in soup.find_all("table"):
                rows = table.find_all("tr")
                if len(rows) < 2:
                    continue
                headings = [
                    olt_v6.clean_text(c.get_text(" ", strip=True)).casefold()
                    for c in rows[0].find_all(["td", "th"], recursive=False)
                ]
                if not any("running-config" in h for h in headings):
                    continue
                idx_col = next((i for i, h in enumerate(headings) if h == "index"), 0)
                cfg_col = next((i for i, h in enumerate(headings) if "running-config" in h), 1)
                del_col = next((i for i, h in enumerate(headings) if "delete" in h), len(headings) - 1)
                parsed: list[dict[str, Any]] = []
                for row in rows[1:]:
                    cells = row.find_all(["td", "th"], recursive=False)
                    if len(cells) <= max(idx_col, cfg_col):
                        continue
                    idx_val = olt_v6.clean_text(cells[idx_col].get_text(" ", strip=True))
                    cfg_blob = olt_v6.clean_text(cells[cfg_col].get_text(" ", strip=True))
                    if not idx_val:
                        continue
                    del_cell = cells[del_col] if del_col < len(cells) else cells[-1]
                    del_href: str | None = None
                    del_control: Tag | None = None
                    del_js_action: dict[str, Any] = {"url": None, "action": None, "overrides": {}, "form_ref": None, "submits": False}

                    # Check cell itself AND all clickable descendants
                    candidates = [del_cell] + list(del_cell.find_all(["a", "img", "input", "button", "span", "div", "i"]))
                    for el in candidates:
                        if not isinstance(el, Tag):
                            continue
                        href = str(el.get("href") or "").strip() if el.name == "a" else ""
                        if href and not href.lower().startswith(("javascript:", "#")):
                            del_href = href
                            del_control = el
                            break
                        js_parts = []
                        for attr in ("onclick", "onmouseup", "onmousedown"):
                            val = str(el.get(attr) or "").strip()
                            if val:
                                js_parts.append(val)
                        if href.lower().startswith("javascript:"):
                            js_parts.append(href[len("javascript:"):].strip())
                        if js_parts:
                            js_str = " ; ".join(js_parts)
                            action = _extract_js_action_from_scripts(soup, js_str, idx_val, scripts_text)
                            if action["url"]:
                                del_href = action["url"]
                                del_js_action = action
                                del_control = el
                                break
                            if action["overrides"] or action["action"] or action["submits"]:
                                del_js_action = action
                                del_control = el
                                break
                            if del_control is None:
                                del_control = el
                        elif el.name == "input" and str(el.get("type", "")).lower() in {"submit", "image", "button"}:
                            if del_control is None:
                                del_control = el

                    parsed.append(
                        {
                            "index": idx_val,
                            "blob": cfg_blob,
                            "kv": olt_v6.parse_kv_config_blob(cfg_blob),
                            "delete_href": del_href,
                            "delete_control": del_control,
                            "delete_js_overrides": dict(del_js_action.get("overrides") or {}),
                            "delete_js_action": del_js_action,
                            "delete_cell_html": str(del_cell)[:600],
                        }
                    )
                return parsed
            return []

        def find_running_config_commit(
            soup: BeautifulSoup, param_submit: Tag | None
        ) -> tuple[Tag | None, Tag | None]:
            """Find the EXACT Submit button belonging to 'WAN Connect running-config' (NEVER the Parameter form's Submit!)."""
            param_who = olt_v6.extract_whichfun_value(param_submit)
            for table in soup.find_all("table"):
                first_row = table.find("tr")
                headings = [
                    olt_v6.clean_text(c.get_text(" ", strip=True)).casefold()
                    for c in (first_row.find_all(["td", "th"], recursive=False) if first_row else [])
                ]
                if not any("running-config" in h for h in headings):
                    continue

                # 1) Look for the Submit button strictly UNDER the 'WAN Connect running-config' heading (right above the table)
                heading_el = table.find_previous(
                    string=re.compile(r"WAN\s+Connect\s+running-config", re.I)
                )
                if heading_el is not None:
                    next_btn = heading_el.find_next(["input", "button"])
                    for _ in range(4):
                        if not isinstance(next_btn, Tag):
                            break
                        if next_btn is param_submit:
                            break
                        label = olt_v6.clean_text(
                            str(next_btn.get("value", "")) if next_btn.name == "input" else next_btn.get_text(" ", strip=True)
                        ).casefold()
                        kind = str(next_btn.get("type", "submit")).lower() if next_btn.name == "input" else "button"
                        if kind in {"submit", "button"} and label in {"submit", "commit", "save", "apply"}:
                            btn_who = olt_v6.extract_whichfun_value(next_btn)
                            if btn_who is None or btn_who != param_who:
                                form = next_btn.find_parent("form") or table.find_parent("form")
                                return form, next_btn
                        next_btn = next_btn.find_next(["input", "button"])

                # 2) Fallback: search immediately before the table
                prev_btn = table.find_previous(["input", "button"])
                for _ in range(6):
                    if not isinstance(prev_btn, Tag):
                        break
                    if prev_btn is param_submit:
                        prev_btn = None
                        break
                    label = olt_v6.clean_text(
                        str(prev_btn.get("value", "")) if prev_btn.name == "input" else prev_btn.get_text(" ", strip=True)
                    ).casefold()
                    kind = str(prev_btn.get("type", "submit")).lower() if prev_btn.name == "input" else "button"
                    if kind in {"submit", "button"} and label in {"submit", "commit", "save", "apply"}:
                        btn_who = olt_v6.extract_whichfun_value(prev_btn)
                        # Only accept if it's genuinely a distinct button from the parameter Submit
                        if btn_who is None or btn_who != param_who:
                            form = prev_btn.find_parent("form") or table.find_parent("form")
                            return form, prev_btn
                    prev_btn = prev_btn.find_previous(["input", "button"])

                # 2) Check inside a separate sibling/parent form that is NOT the parameter form
                parent_form = table.find_parent("form")
                if isinstance(parent_form, Tag):
                    for btn in parent_form.find_all(["input", "button"]):
                        if btn is param_submit:
                            continue
                        label = olt_v6.clean_text(
                            str(btn.get("value", "")) if btn.name == "input" else btn.get_text(" ", strip=True)
                        ).casefold()
                        kind = str(btn.get("type", "submit")).lower() if btn.name == "input" else "button"
                        if kind in {"submit", "button"} and label in {"submit", "commit", "save", "apply"}:
                            btn_who = olt_v6.extract_whichfun_value(btn)
                            if btn_who != param_who:
                                return parent_form, btn
            return None, None

        def check_same_origin(base_url: str, target_url: str) -> None:
            b = urlsplit(base_url)
            t = urlsplit(target_url)
            if (b.scheme, b.netloc) != (t.scheme, t.netloc):
                raise ValueError("Refused cross-origin WAN request.")

        def execute_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            config_url = urljoin(client.list_url, safe_config)
            alerts: list[str] = []
            ext_script_cache: dict[str, str] = {}

            def capture_alert(html: str) -> None:
                m = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", html, re.I)
                if m and m.group(1):
                    alerts.append(m.group(1))

            try:
                with entry.lock:
                    cfg_resp = olt_v6.request_page(
                        client.session, "GET", config_url, headers={"Referer": client.list_url}
                    )
                    if _is_session_lost_html(cfg_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    wan_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WAN")
                    if not wan_url:
                        raise UpstreamOltError("Could not find WAN tab on ONU Config page.")

                    wan_resp = olt_v6.request_page(
                        client.session, "GET", wan_url, headers={"Referer": cfg_resp.url}
                    )
                    if _is_session_lost_html(wan_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    soup = BeautifulSoup(wan_resp.text, "html.parser")
                    before_scripts = _collect_scripts_text(
                        soup, wan_resp.url, client.session, client.origin, ext_script_cache
                    )
                    before_rows = parse_running_config_rows(soup, before_scripts)
                    before_indices = {r["index"] for r in before_rows}

                    target_old_row = None
                    if old_index:
                        target_old_row = next((r for r in before_rows if r["index"] == str(old_index)), None)
                    if target_old_row is None and before_rows:
                        target_old_row = before_rows[0]
                    old_kv = target_old_row["kv"] if target_old_row else {}

                    # Locate the WAN Connect Parameter Configuration form
                    user_input = olt_v6.labeled_control(soup, "Username", ("input",))
                    if not isinstance(user_input, Tag):
                        user_input = olt_v6.labeled_control(soup, "UserName", ("input",))
                    pwd_input = olt_v6.labeled_control(soup, "Password", ("input",))
                    if not isinstance(user_input, Tag) or not isinstance(pwd_input, Tag):
                        raise UpstreamOltError("Could not find WAN Username/Password inputs.")

                    param_form = user_input.find_parent("form")
                    if not isinstance(param_form, Tag):
                        raise UpstreamOltError("WAN parameter inputs are not inside a form.")

                    overrides: dict[str, str] = {}
                    # WAN Index -> NEW
                    wan_idx_sel = olt_v6.labeled_control(param_form, "WAN Index", ("select",))
                    if isinstance(wan_idx_sel, Tag) and wan_idx_sel.get("name"):
                        new_opt = select_option_value(wan_idx_sel, "NEW", "new", "0")
                        if new_opt is not None:
                            overrides[str(wan_idx_sel.get("name"))] = new_opt

                    # Mode -> route
                    mode_sel = olt_v6.labeled_control(param_form, "Mode", ("select",))
                    if isinstance(mode_sel, Tag) and mode_sel.get("name"):
                        route_opt = select_option_value(mode_sel, "route", "Route")
                        if route_opt is not None:
                            overrides[str(mode_sel.get("name"))] = route_opt

                    # Connect Mode -> PPPOE
                    conn_sel = olt_v6.labeled_control(param_form, "Connect Mode", ("select",))
                    if isinstance(conn_sel, Tag) and conn_sel.get("name"):
                        pppoe_opt = select_option_value(conn_sel, "PPPOE", "pppoe")
                        if pppoe_opt is not None:
                            overrides[str(conn_sel.get("name"))] = pppoe_opt

                    # Preserve VLAN Mode / VLAN ID / Service Mode / QoS / PPPoE settings (video 00:16-00:20)
                    for label, kv_keys, fallback_opts in (
                        ("VLAN Mode", ("VLAN Mode",), ()),
                        ("Service Mode", ("Service Mode",), ("Internet", "internet")),
                        ("QOS Enable", ("QoS Enable", "QOS Enable"), ("Disable", "disable")),
                        ("PPPoE Proxy", ("PPPOE Proxy", "PPPoE Proxy"), ("Disable", "disable")),
                        ("PPPoE Mode", ("mode", "PPPoE Mode"), ("Auto Connect", "auto")),
                        ("Nat Enable", ("Nat", "Nat Enable"), ("Enable", "enable")),
                    ):
                        old_val = olt_v6.get_ci(old_kv, *kv_keys)
                        sel = olt_v6.labeled_control(param_form, label, ("select",))
                        if isinstance(sel, Tag) and sel.get("name"):
                            candidates = ([old_val] if old_val else []) + list(fallback_opts)
                            matched = select_option_value(sel, *candidates) if candidates else None
                            if matched is not None:
                                overrides[str(sel.get("name"))] = matched

                    # Only preserve VLAN ID if present (do NOT override MTU — leave OLT default untouched!)
                    old_vlan_id = olt_v6.get_ci(old_kv, "VLAN ID")
                    vlan_inp = olt_v6.labeled_control(param_form, "VLAN ID", ("input",))
                    if old_vlan_id and isinstance(vlan_inp, Tag) and vlan_inp.get("name"):
                        overrides[str(vlan_inp.get("name"))] = old_vlan_id

                    # Set new Username & Password
                    if user_input.get("name"):
                        overrides[str(user_input.get("name"))] = cleaned_user
                    if pwd_input.get("name"):
                        overrides[str(pwd_input.get("name"))] = new_password

                    # Submit parameter form (the Submit button under the SSID checkboxes)
                    param_submit = find_submit_btn(param_form)
                    who_val = olt_v6.extract_whichfun_value(param_submit)
                    if who_val is not None:
                        overrides["who"] = who_val

                    payload = olt_v6.form_payload(param_form, overrides, param_submit)
                    param_action_url = urljoin(wan_resp.url, str(param_form.get("action") or wan_resp.url))
                    check_same_origin(client.origin, param_action_url)

                    param_method = str(param_form.get("method", "post")).lower()
                    step1_resp = (
                        olt_v6.request_page(
                            client.session, "GET", param_action_url, params=payload, headers={"Referer": wan_resp.url}
                        )
                        if param_method == "get"
                        else olt_v6.request_page(
                            client.session, "POST", param_action_url, data=payload, headers={"Referer": wan_resp.url}
                        )
                    )
                    if _is_session_lost_html(step1_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                    capture_alert(step1_resp.text)

                    # Re-fetch WAN page to inspect updated running-config table
                    after_resp = olt_v6.request_page(
                        client.session, "GET", wan_url, headers={"Referer": step1_resp.url}
                    )
                    if _is_session_lost_html(after_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                    after_soup = BeautifulSoup(after_resp.text, "html.parser")
                    after_scripts = _collect_scripts_text(
                        after_soup, after_resp.url, client.session, client.origin, ext_script_cache
                    )
                    after_rows = parse_running_config_rows(after_soup, after_scripts)

                    # Verify a NEW entry exists BEFORE deleting the old one!
                    new_rows = [r for r in after_rows if r["index"] not in before_indices]
                    if not new_rows:
                        # Maybe firmware overwrote in-place instead of creating 2 indexes
                        in_place = next(
                            (
                                r
                                for r in after_rows
                                if olt_v6.get_ci(r["kv"], "UserName", "Username").casefold()
                                == cleaned_user.casefold()
                            ),
                            None,
                        )
                        if not in_place:
                            raise UpstreamOltError(
                                "New WAN entry did not appear in running-config; aborted without deleting old entry."
                            )

                    # Step 5: Delete ALL old rows until ONLY the single newest entry (matching new_username, highest index) remains.
                    # Re-fetch after EVERY delete because Syrotech renumbers remaining indexes (2 -> 1, 3 -> 2, etc.)!
                    deleted_old_indices: list[str] = []
                    commit_soup = after_soup
                    commit_scripts = after_scripts
                    commit_url = after_resp.url
                    current_rows = list(after_rows)

                    for _attempt in range(10):
                        if len(current_rows) <= 1:
                            break

                        # Always identify the single newest matching entry to KEEP (highest numeric index)
                        matching_new = [
                            r
                            for r in current_rows
                            if olt_v6.get_ci(r["kv"], "UserName", "Username").casefold()
                            == cleaned_user.casefold()
                            and olt_v6.get_ci(r["kv"], "Connect Mode").casefold() == "pppoe"
                        ]
                        if not matching_new:
                            matching_new = [
                                r
                                for r in current_rows
                                if olt_v6.get_ci(r["kv"], "UserName", "Username").casefold()
                                == cleaned_user.casefold()
                            ]
                        if not matching_new:
                            raise UpstreamOltError(
                                "Could not verify the new PPPoE entry in running-config; stopped deleting to protect existing WAN."
                            )

                        def _idx_num(r: dict[str, Any]) -> int:
                            return int(r["index"]) if str(r["index"]).isdigit() else -1

                        keep_row = max(matching_new, key=_idx_num)
                        to_delete = [r for r in current_rows if r["index"] != keep_row["index"]]
                        if not to_delete:
                            break

                        # Delete the first old row (lowest index) — handles both old PPPoE rows and stray bridge rows
                        victim = min(to_delete, key=_idx_num)
                        victim_idx = victim["index"]
                        prev_count = len(current_rows)
                        del_js = victim.get("delete_js_action") or {}

                        cur_param_user = olt_v6.labeled_control(commit_soup, "Username", ("input",))
                        cur_param_form = cur_param_user.find_parent("form") if isinstance(cur_param_user, Tag) else None

                        del_resp = None
                        if victim["delete_href"]:
                            del_url = urljoin(commit_url, victim["delete_href"])
                            check_same_origin(client.origin, del_url)
                            logger.info("WAN delete GET on OLT %s (index #%s) -> %s", entry.short_name, victim_idx, del_url)
                            del_resp = olt_v6.request_page(
                                client.session, "GET", del_url, headers={"Referer": commit_url}
                            )
                        elif victim["delete_js_overrides"] or del_js.get("action") or (
                            isinstance(victim["delete_control"], Tag)
                            and victim["delete_control"].name == "input"
                        ):
                            del_ctrl = victim["delete_control"]
                            del_form = _resolve_form_from_js(
                                commit_soup, del_js, del_ctrl if isinstance(del_ctrl, Tag) else None, cur_param_form
                            )
                            if isinstance(del_form, Tag):
                                del_overrides = dict(victim["delete_js_overrides"])
                                if del_form is cur_param_form and del_overrides:
                                    # Shared form: send ONLY hidden inputs + delete overrides (NEVER Mode=bridge!)
                                    del_fields: list[tuple[str, str]] = []
                                    for ctrl in del_form.find_all("input"):
                                        kind = str(ctrl.get("type", "text")).lower()
                                        name = ctrl.get("name")
                                        if kind == "hidden" and name and not ctrl.has_attr("disabled"):
                                            del_fields.append((str(name), str(ctrl.get("value", ""))))
                                    if isinstance(del_ctrl, Tag) and del_ctrl.name == "input" and del_ctrl.get("name"):
                                        del_fields.append((str(del_ctrl.get("name")), str(del_ctrl.get("value", ""))))
                                    for k, v in del_overrides.items():
                                        del_fields = [(ck, cv) for ck, cv in del_fields if ck != k]
                                        del_fields.append((k, v))
                                    del_payload = del_fields
                                else:
                                    del_payload = olt_v6.form_payload(
                                        del_form,
                                        del_overrides,
                                        del_ctrl if isinstance(del_ctrl, Tag) else None,
                                    )
                                action_target = del_js.get("action") or str(del_form.get("action") or commit_url)
                                del_action = urljoin(commit_url, action_target)
                                check_same_origin(client.origin, del_action)
                                del_method = str(del_form.get("method", "post")).lower()
                                logger.info(
                                    "WAN delete %s on OLT %s (index #%s) -> %s overrides=%s",
                                    del_method.upper(),
                                    entry.short_name,
                                    victim_idx,
                                    del_action,
                                    del_overrides,
                                )
                                del_resp = (
                                    olt_v6.request_page(
                                        client.session, "GET", del_action, params=del_payload, headers={"Referer": commit_url}
                                    )
                                    if del_method == "get"
                                    else olt_v6.request_page(
                                        client.session, "POST", del_action, data=del_payload, headers={"Referer": commit_url}
                                    )
                                )

                        if del_resp is None:
                            logger.error(
                                "WAN delete control unrecognized on OLT %s (index #%s). js=%s Cell HTML: %s",
                                entry.short_name,
                                victim_idx,
                                del_js,
                                victim["delete_cell_html"],
                            )
                            raise UpstreamOltError(
                                f"New WAN entry was created, but old index #{victim_idx} could not be auto-deleted "
                                "(check backend.log for Delete button HTML)."
                            )

                        if _is_session_lost_html(del_resp.text):
                            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                        capture_alert(del_resp.text)

                        ref_resp = olt_v6.request_page(
                            client.session, "GET", wan_url, headers={"Referer": del_resp.url}
                        )
                        if _is_session_lost_html(ref_resp.text):
                            raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                        commit_soup = BeautifulSoup(ref_resp.text, "html.parser")
                        commit_scripts = _collect_scripts_text(
                            commit_soup, ref_resp.url, client.session, client.origin, ext_script_cache
                        )
                        commit_url = ref_resp.url
                        current_rows = parse_running_config_rows(commit_soup, commit_scripts)
                        if len(current_rows) >= prev_count:
                            logger.error(
                                "WAN delete did not drop row count (before=%d, after=%d, victim=#%s) on OLT %s. "
                                "href=%s js=%s Cell HTML: %s",
                                prev_count,
                                len(current_rows),
                                victim_idx,
                                entry.short_name,
                                victim["delete_href"],
                                del_js,
                                victim["delete_cell_html"],
                            )
                            raise UpstreamOltError(
                                f"Old WAN entry (#{victim_idx}) was not removed after delete attempt. "
                                "Stopped before commit so no extra entry is created."
                            )
                        deleted_old_indices.append(victim_idx)

                    deleted_old_idx: str | None = (
                        ",".join(deleted_old_indices) if deleted_old_indices else None
                    )

                    # Step 6: Hit ONLY the 'WAN Connect running-config' Submit button (NEVER Mode=bridge param form!)
                    committed = False
                    commit_param_user = olt_v6.labeled_control(commit_soup, "Username", ("input",))
                    commit_param_form = commit_param_user.find_parent("form") if isinstance(commit_param_user, Tag) else None
                    commit_param_submit = find_submit_btn(commit_param_form) if isinstance(commit_param_form, Tag) else None
                    run_form, run_submit = find_running_config_commit(commit_soup, commit_param_submit)

                    if not isinstance(run_submit, Tag):
                        logger.error(
                            "WAN running-config Submit button not uniquely identified on OLT %s. Aborting commit.",
                            entry.short_name,
                        )
                        raise UpstreamOltError(
                            "Created new WAN entry and deleted old index, but could not safely locate the "
                            "'WAN Connect running-config' Submit button. Please click Submit in OLT UI."
                        )

                    run_js_str = " ; ".join(
                        str(run_submit.get(a) or "").strip()
                        for a in ("onclick", "onmouseup", "onmousedown")
                        if run_submit.get(a)
                    )
                    run_js = (
                        _extract_js_action_from_scripts(commit_soup, run_js_str, None, commit_scripts)
                        if run_js_str
                        else {"url": None, "action": None, "overrides": {}, "form_ref": None, "submits": False}
                    )

                    if run_js.get("url"):
                        run_get_url = urljoin(commit_url, run_js["url"])
                        check_same_origin(client.origin, run_get_url)
                        logger.info("WAN commit GET on OLT %s -> %s", entry.short_name, run_get_url)
                        run_resp = olt_v6.request_page(
                            client.session, "GET", run_get_url, headers={"Referer": commit_url}
                        )
                    else:
                        resolved_run_form = _resolve_form_from_js(
                            commit_soup, run_js, run_submit, run_form if isinstance(run_form, Tag) else commit_param_form
                        )
                        if not isinstance(resolved_run_form, Tag):
                            logger.error(
                                "WAN running-config Submit form not found on OLT %s. btn=%s js=%s",
                                entry.short_name,
                                str(run_submit)[:300],
                                run_js,
                            )
                            raise UpstreamOltError(
                                "Created new WAN entry and deleted old index, but could not safely locate the "
                                "'WAN Connect running-config' Submit form. Please click Submit in OLT UI."
                            )

                        run_overrides: dict[str, str] = dict(run_js.get("overrides") or {})
                        run_who = olt_v6.extract_whichfun_value(run_submit)
                        if run_who is not None:
                            run_overrides["who"] = run_who

                        # If commit button shares a form with Mode/Username, send ONLY hidden inputs + commit button/overrides
                        # so we NEVER re-add a Mode=bridge WAN entry!
                        if resolved_run_form is commit_param_form:
                            run_fields: list[tuple[str, str]] = []
                            for ctrl in resolved_run_form.find_all("input"):
                                kind = str(ctrl.get("type", "text")).lower()
                                name = ctrl.get("name")
                                if kind == "hidden" and name and not ctrl.has_attr("disabled"):
                                    run_fields.append((str(name), str(ctrl.get("value", ""))))
                            if run_submit.get("name"):
                                run_fields.append((str(run_submit.get("name")), str(run_submit.get("value", "Submit"))))
                            for k, v in run_overrides.items():
                                run_fields = [(ck, cv) for ck, cv in run_fields if ck != k]
                                run_fields.append((k, v))
                            run_payload = run_fields
                        else:
                            run_payload = olt_v6.form_payload(resolved_run_form, run_overrides, run_submit)

                        run_action_target = run_js.get("action") or str(resolved_run_form.get("action") or commit_url)
                        run_action = urljoin(commit_url, run_action_target)
                        check_same_origin(client.origin, run_action)
                        run_method = str(resolved_run_form.get("method", "post")).lower()
                        logger.info(
                            "WAN commit %s on OLT %s -> %s overrides=%s",
                            run_method.upper(),
                            entry.short_name,
                            run_action,
                            run_overrides,
                        )
                        run_resp = (
                            olt_v6.request_page(
                                client.session, "GET", run_action, params=run_payload, headers={"Referer": commit_url}
                            )
                            if run_method == "get"
                            else olt_v6.request_page(
                                client.session, "POST", run_action, data=run_payload, headers={"Referer": commit_url}
                            )
                        )
                    if _is_session_lost_html(run_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")
                    capture_alert(run_resp.text)
                    committed = True

                    # Video 01:24-01:36: OLT alerts "Please wait and refresh..." before WAN Connect Table updates
                    time.sleep(2.5)
                    try:
                        olt_v6.request_page(
                            client.session, "GET", wan_url, headers={"Referer": run_resp.url}
                        )
                    except RequestException:
                        pass
            except RequestException as exc:
                raise UpstreamOltError(
                    f"Failed updating WAN PPPoE on OLT {entry.short_name}: {exc}"
                ) from exc

            parts = [f"WAN PPPoE updated to '{cleaned_user}'"]
            if deleted_old_idx:
                parts.append(f"deleted old index #{deleted_old_idx}")
            if committed:
                parts.append("committed running-config")
            msg = ", ".join(parts) + "."
            alert_joined = " | ".join(alerts) if alerts else None
            return {
                "success": True,
                "olt_short": entry.short_name,
                "username": cleaned_user,
                "deleted_old_index": deleted_old_idx,
                "committed": committed,
                "message": msg,
                "alert_text": alert_joined,
            }

        try:
            return execute_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return execute_once()

    def update_wifi_ssid(
        self,
        olt_short: str,
        *,
        config_href: str,
        ssid_label: str,
        ssid_value: str | None,
        new_name: str,
        new_shared_key: str,
    ) -> dict[str, Any]:
        """Update Wi-Fi SSID Name and Shared Key on the Syrotech OLT (explicit user action)."""
        entry = self._get_entry_or_raise(olt_short)
        safe_config = validate_safe_relative_href(config_href, {"onuconfigsrv.html"})

        cleaned_name = new_name.strip()
        if not cleaned_name or len(cleaned_name) > 32:
            raise ValueError("Wi-Fi Name must be between 1 and 32 characters.")
        if new_shared_key and (len(new_shared_key) < 8 or len(new_shared_key) > 63):
            raise ValueError("Wi-Fi Shared Key must be 8–63 characters (or empty for open).")

        def find_wifi_submit(form: Tag) -> Tag | None:
            for ctrl in form.find_all(["input", "button"]):
                if ctrl.name == "input":
                    kind = str(ctrl.get("type", "text")).lower()
                    val = olt_v6.clean_text(str(ctrl.get("value", ""))).casefold()
                    if kind in {"submit", "button"} and val in {"commit", "submit", "apply", "save", "ok", "set"}:
                        return ctrl
                else:
                    val = olt_v6.clean_text(ctrl.get_text(" ", strip=True)).casefold()
                    if val in {"commit", "submit", "apply", "save", "ok", "set"}:
                        return ctrl
            return None

        def execute_once() -> dict[str, Any]:
            client = self._ensure_client(entry)
            config_url = urljoin(client.list_url, safe_config)
            try:
                with entry.lock:
                    cfg_resp = olt_v6.request_page(
                        client.session, "GET", config_url, headers={"Referer": client.list_url}
                    )
                    if _is_session_lost_html(cfg_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    wifi_url = olt_v6.find_tab_url(cfg_resp.text, cfg_resp.url, "WIFI")
                    if not wifi_url:
                        raise UpstreamOltError("Could not find Wi-Fi tab on ONU Config page.")

                    wifi_resp = olt_v6.request_page(
                        client.session, "GET", wifi_url, headers={"Referer": cfg_resp.url}
                    )
                    if _is_session_lost_html(wifi_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    soup = BeautifulSoup(wifi_resp.text, "html.parser")
                    ssid_select, container = olt_v6.find_wifi_ssid_container(soup)
                    if not isinstance(ssid_select, Tag) or container is None:
                        raise UpstreamOltError("Could not locate Wi-Fi SSID form on this ONU.")

                    # Optionally fetch target SSID page first if firmware switches by GET
                    target_val = (ssid_value or "").strip()
                    matched_opt = None
                    for opt in ssid_select.find_all("option"):
                        opt_label = olt_v6.clean_text(opt.get_text(" ", strip=True))
                        opt_val = str(opt.get("value", opt_label))
                        if (target_val and opt_val == target_val) or (
                            ssid_label and opt_label.casefold() == ssid_label.strip().casefold()
                        ):
                            matched_opt = (opt_val, opt_label)
                            break
                    if matched_opt is None:
                        raise ValueError(f"SSID '{ssid_label or ssid_value}' not found on this ONU.")

                    form = container if isinstance(container, Tag) and container.name == "form" else ssid_select.find_parent("form")
                    if not isinstance(form, Tag):
                        raise UpstreamOltError("Wi-Fi SSID controls are not inside an editable form.")

                    name_input = olt_v6.labeled_control(form, "Name", ("input",))
                    key_input = olt_v6.labeled_control(form, "Shared Key", ("input",))
                    if not isinstance(key_input, Tag):
                        key_input = form.find("input", attrs={"type": re.compile(r"^password$", re.I)})

                    overrides: dict[str, str] = {}
                    if ssid_select.get("name"):
                        overrides[str(ssid_select.get("name"))] = matched_opt[0]
                    if isinstance(name_input, Tag) and name_input.get("name"):
                        overrides[str(name_input.get("name"))] = cleaned_name
                    else:
                        raise UpstreamOltError("Could not find Wi-Fi Name input field name.")
                    if isinstance(key_input, Tag) and key_input.get("name"):
                        overrides[str(key_input.get("name"))] = new_shared_key

                    submit_ctrl = find_wifi_submit(form)
                    who_val = olt_v6.extract_whichfun_value(submit_ctrl)
                    if who_val is not None:
                        overrides["who"] = who_val

                    payload = olt_v6.form_payload(form, overrides, submit_ctrl)
                    action_url = urljoin(wifi_resp.url, str(form.get("action") or wifi_resp.url))

                    # Enforce same-origin target before submitting
                    base_origin = urlsplit(client.origin)
                    target_origin = urlsplit(action_url)
                    if (target_origin.scheme, target_origin.netloc) != (base_origin.scheme, base_origin.netloc):
                        raise ValueError("Refused cross-origin Wi-Fi form action.")

                    method = str(form.get("method", "post")).lower()
                    headers = {"Referer": wifi_resp.url}
                    if method == "get":
                        submit_resp = olt_v6.request_page(
                            client.session, "GET", action_url, params=payload, headers=headers
                        )
                    else:
                        submit_resp = olt_v6.request_page(
                            client.session, "POST", action_url, data=payload, headers=headers
                        )

                    if _is_session_lost_html(submit_resp.text):
                        raise SessionExpiredError(f"Session expired on OLT {entry.short_name}.")

                    alert_match = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", submit_resp.text, re.I)
                    alert_text = alert_match.group(1) if alert_match else None
            except RequestException as exc:
                raise UpstreamOltError(
                    f"Failed updating Wi-Fi on OLT {entry.short_name}: {exc}"
                ) from exc

            msg = f"Wi-Fi '{matched_opt[1]}' updated on OLT {entry.short_name}."
            if alert_text:
                msg = f"{msg} OLT Response: {alert_text}"
            return {
                "success": True,
                "olt_short": entry.short_name,
                "ssid": matched_opt[1],
                "name": cleaned_name,
                "message": msg,
                "alert_text": alert_text,
            }

        try:
            return execute_once()
        except SessionExpiredError:
            self._ensure_client(entry, force_reconnect=True)
            return execute_once()

    def reboot_onu(self, olt_short: str, reboot_href: str) -> dict[str, Any]:
        return self.execute_onu_action(olt_short, "reboot", reboot_href)
