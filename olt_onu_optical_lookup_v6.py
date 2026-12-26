#!/usr/bin/env python3
"""Syrotech OLT Multi-OLT ONU Lookup v6 (RX Optical + WAN + WIFI + Service/Bind + Reboot).

No Chrome/Playwright window is opened and no CSV files are created. The script:
  1. Connects and authenticates to all configured Syrotech OLTs
     (https://192.168.8.201 and https://192.168.8.200) with a strict 10-second
     maximum wait per OLT IP (including HTTPS/HTTP fallback).
  2. If one OLT is unreachable, skips it after 10 seconds and continues with the
     working OLT(s).
  3. If ALL OLTs fail to connect, displays a clear failure summary and offers
     the option to restart/retry or quit.
  4. Searches all PON ports across connected OLTs and shows matched ONU names
     with the OLT's last IP segment (e.g., 200 / 201).
  5. Displays:
       - Optical Info -> RX optical level
       - Config -> WAN -> WAN Status, PPPoE UserName, PPPoE Password
       - Config -> WIFI -> All SSIDs (SSID, Name, Shared Key)
       - Config -> WAN -> Service Mode & Bind (Port Binding) at the end
  6. Prompts at the end whether to REBOOT that ONU (only reboots if confirmed).
"""
from __future__ import annotations

import argparse
import os
import re
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup, Tag
from requests import Session
from requests.exceptions import ConnectTimeout, ConnectionError as RequestsConnectionError, RequestException
from urllib3.exceptions import InsecureRequestWarning

# ---------------------------------------------------------------------------
# CONFIGURATION — Pre-filled with your two OLT addresses and credentials.
# Optional env overrides: OLT_BASE_URLS (comma-separated), OLT_USERNAME, OLT_PASSWORD
# ---------------------------------------------------------------------------
_DEFAULT_OLT_URLS = [
    "https://192.168.8.201",
    "https://192.168.8.200",
]
_env_urls = os.getenv("OLT_BASE_URLS", "").strip()
OLT_BASE_URLS = (
    [u.strip() for u in _env_urls.split(",") if u.strip()]
    if _env_urls
    else list(_DEFAULT_OLT_URLS)
)
OLT_USERNAME = os.getenv("OLT_USERNAME", "admin")
OLT_PASSWORD = os.getenv("OLT_PASSWORD", "A@9828131006")

EXPECTED_PON_PORT_COUNT = 16
CONNECT_BUDGET_SECONDS = 10.0  # Max total wait per OLT IP before skipping it
TIMEOUT_SECONDS = 10.0         # Per-request timeout after connection
BASE_DIR = Path(__file__).resolve().parent
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) OLT-ONU-Lookup/6.0"

LOGIN_PATH_CANDIDATES = ("/action/login", "/action/login.html", "/login.html", "/")
MAIN_PATH = "/action/main.html"
ONU_LIST_FILENAME = "onuauthinfo.html"


@dataclass
class OltClient:
    origin: str
    host: str
    short_name: str
    list_url: str
    session: Session


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def normalize_origin(raw_url: str) -> str:
    raw = raw_url.strip()
    if not raw or "YOUR_OLT_IP" in raw or "CHANGE_THIS" in raw:
        raise RuntimeError("Configure valid OLT URLs in OLT_BASE_URLS at the top of the script.")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError(f"Invalid OLT URL: {raw_url}")
    if parsed.username or parsed.password:
        raise RuntimeError("Keep username/password in OLT_USERNAME and OLT_PASSWORD, not in URL.")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, "", "", "")).rstrip("/")


def alternate_scheme_origin(origin: str) -> str:
    parsed = urlsplit(origin)
    alt_scheme = "http" if parsed.scheme.lower() == "https" else "https"
    return urlunsplit((alt_scheme, parsed.netloc, "", "", "")).rstrip("/")


def extract_host_and_short_name(origin: str) -> tuple[str, str]:
    parsed = urlsplit(origin)
    host = parsed.hostname or parsed.netloc
    parts = host.split(".")
    short_name = parts[-1] if len(parts) == 4 and all(p.isdigit() for p in parts) else host
    return host, short_name


def remaining_time(deadline: float | None, cap: float | None = None) -> float:
    if deadline is None:
        return cap if cap is not None else TIMEOUT_SECONDS
    rem = deadline - time.monotonic()
    if rem <= 0.05:
        raise TimeoutError(f"Timed out after {CONNECT_BUDGET_SECONDS:.0f}s waiting for OLT.")
    return min(rem, cap) if cap is not None else rem


def request_page(
    session: Session,
    method: str,
    url: str,
    deadline: float | None = None,
    connect_cap: float | None = None,
    **kwargs: Any,
) -> requests.Response:
    if "timeout" not in kwargs:
        if deadline is not None:
            rem = remaining_time(deadline)
            conn_t = min(rem, connect_cap) if connect_cap is not None else rem
            kwargs["timeout"] = (conn_t, rem)
        else:
            kwargs["timeout"] = TIMEOUT_SECONDS
    response = session.request(method, url, **kwargs)
    response.raise_for_status()
    return response


def is_login_page(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    return bool(soup.find("form", attrs={"name": "lgform"}))


def is_dashboard_html(html: str) -> bool:
    lowered = html.lower()
    return "mainframe" in lowered or "onuauthinfo.html" in lowered or "systeminfo.html" in lowered


def extract_whichfun_value(element: Tag | None) -> str | None:
    if not isinstance(element, Tag):
        return None
    onclick = str(element.get("onclick") or "")
    match = re.search(r"whichfun\d*\(\s*['\"]?(\d+)['\"]?\s*\)", onclick, re.I)
    return match.group(1) if match else None


def authenticate(
    session: Session,
    origin: str,
    username: str,
    password: str,
    deadline: float,
) -> tuple[str, str]:
    """Authenticate through lgform within the given monotonic deadline."""
    origins_to_try = [origin, alternate_scheme_origin(origin)]
    last_error: Exception | None = None

    for scheme_idx, candidate_origin in enumerate(origins_to_try):
        rem = remaining_time(deadline)
        # Split connect budget so primary scheme doesn't burn all 10s if fallback scheme is alive
        per_scheme_cap = min(rem, CONNECT_BUDGET_SECONDS / 2.0) if scheme_idx == 0 else rem

        login_response: requests.Response | None = None
        for path in LOGIN_PATH_CANDIDATES:
            try:
                resp = request_page(
                    session,
                    "GET",
                    candidate_origin + path,
                    deadline=deadline,
                    connect_cap=per_scheme_cap,
                )
                if is_login_page(resp.text) or is_dashboard_html(resp.text):
                    login_response = resp
                    break
            except (ConnectTimeout, RequestsConnectionError) as exc:
                # Host/port unreachable on this scheme — don't waste time on other paths
                last_error = exc
                break
            except (RequestException, TimeoutError) as exc:
                last_error = exc
                if time.monotonic() >= deadline:
                    break

        if login_response is None:
            if time.monotonic() >= deadline:
                break
            continue

        if is_dashboard_html(login_response.text) and not is_login_page(login_response.text):
            return candidate_origin, urljoin(login_response.url, ONU_LIST_FILENAME)

        soup = BeautifulSoup(login_response.text, "html.parser")
        login_form = soup.find("form", attrs={"name": "lgform"}) or soup.find("form", id="form")
        if not isinstance(login_form, Tag):
            continue

        fields: dict[str, str] = {}
        for control in login_form.select("input[name]"):
            kind = str(control.get("type", "text")).lower()
            if kind in {"submit", "button", "reset", "image", "file"}:
                continue
            fields[str(control.get("name"))] = str(control.get("value", ""))

        fields["user"] = username
        fields["pass"] = password
        fields["who"] = fields.get("who", "100")
        fields["button"] = "Submit"

        action = urljoin(login_response.url, str(login_form.get("action") or MAIN_PATH))
        method = str(login_form.get("method", "post")).lower()
        parsed_origin = urlsplit(candidate_origin)
        session.headers.update(
            {
                "Referer": login_response.url,
                "Origin": f"{parsed_origin.scheme}://{parsed_origin.netloc}",
            }
        )

        if method == "get":
            result = request_page(session, "GET", action, deadline=deadline, params=fields)
        else:
            result = request_page(session, "POST", action, deadline=deadline, data=fields)

        if is_login_page(result.text):
            raise RuntimeError(
                "OLT rejected the login (returned lgform). Verify OLT_USERNAME and OLT_PASSWORD."
            )

        if is_dashboard_html(result.text):
            return candidate_origin, urljoin(result.url, ONU_LIST_FILENAME)

        main_url = urljoin(login_response.url, "main.html")
        main = request_page(session, "GET", main_url, deadline=deadline)
        if is_login_page(main.text):
            raise RuntimeError(
                "OLT login did not establish a valid session. Check username/password."
            )
        return candidate_origin, urljoin(main.url, ONU_LIST_FILENAME)

    raise TimeoutError(
        f"Not reachable within {CONNECT_BUDGET_SECONDS:.0f}s ({last_error or 'connection timed out'})"
    )


def connect_olts(
    urls: list[str], username: str, password: str
) -> tuple[list[OltClient], list[str]]:
    """Try each configured OLT (max 10s each). Returns (connected_clients, failure_messages)."""
    clients: list[OltClient] = []
    failures: list[str] = []

    for raw_url in urls:
        origin = normalize_origin(raw_url)
        host, short_name = extract_host_and_short_name(origin)
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        session.verify = False  # Device-local self-signed HTTPS certificate

        print(
            f"Connecting to OLT {short_name} ({origin}) "
            f"[max {CONNECT_BUDGET_SECONDS:.0f}s wait] ...",
            flush=True,
        )
        start = time.monotonic()
        deadline = start + CONNECT_BUDGET_SECONDS
        try:
            active_origin, list_url = authenticate(session, origin, username, password, deadline)
            verify_page = request_page(session, "GET", list_url, deadline=deadline)
            if is_login_page(verify_page.text):
                raise RuntimeError("OLT returned the login page instead of ONU AuthList.")
            get_port_options(BeautifulSoup(verify_page.text, "html.parser"))
            active_host, active_short = extract_host_and_short_name(active_origin)
            elapsed = time.monotonic() - start
            clients.append(
                OltClient(
                    origin=active_origin,
                    host=active_host,
                    short_name=active_short,
                    list_url=list_url,
                    session=session,
                )
            )
            print(f"  [OK] OLT {active_short} ready ({active_origin}) in {elapsed:.1f}s")
        except Exception as exc:
            session.close()
            elapsed = time.monotonic() - start
            reason = f"OLT {short_name} ({origin}) failed after {elapsed:.1f}s: {exc}"
            failures.append(reason)
            print(f"  [SKIP] {reason}")

    return clients, failures


def close_clients(clients: list[OltClient]) -> None:
    for client in clients:
        try:
            client.session.close()
        except Exception:
            pass
    clients.clear()


def label_row(root: Tag | BeautifulSoup, label: str) -> Tag | None:
    wanted = clean_text(label).casefold()
    for row in root.find_all("tr"):
        cells = row.find_all(["td", "th"], recursive=False)
        if not cells:
            continue
        first_text = clean_text(cells[0].get_text(" ", strip=True)).rstrip(":").casefold()
        if first_text == wanted:
            return row
    return None


def labeled_control(root: Tag | BeautifulSoup, label: str, tags: tuple[str, ...]) -> Tag | None:
    row = label_row(root, label)
    if row:
        for tag_name in tags:
            control = row.find(tag_name)
            if isinstance(control, Tag):
                return control
    for lab in root.find_all("label"):
        if clean_text(lab.get_text(" ", strip=True)).rstrip(":").casefold() == label.casefold():
            target_id = lab.get("for")
            if target_id:
                control = root.find(id=target_id)
                if isinstance(control, Tag) and control.name in tags:
                    return control
    return None


def get_port_options(soup: BeautifulSoup) -> tuple[Tag, list[dict[str, str]]]:
    port_select = labeled_control(soup, "Port ID", ("select",))
    if not isinstance(port_select, Tag):
        for sel in soup.find_all("select"):
            if any(
                re.search(r"\bpon\s*\d*", opt.get_text(" ", strip=True), re.I)
                for opt in sel.find_all("option")
            ):
                port_select = sel
                break
    if not isinstance(port_select, Tag):
        raise RuntimeError("Could not find the Port ID dropdown in ONU AuthList HTML.")

    options: list[dict[str, str]] = []
    for opt in port_select.find_all("option"):
        if opt.has_attr("disabled"):
            continue
        label = clean_text(opt.get_text(" ", strip=True))
        value = str(opt.get("value", label))
        if not label or label.casefold() in {"select", "all", "--select--", "choose"}:
            continue
        options.append({"value": value, "label": label})

    pon_options = [item for item in options if re.search(r"pon", item["label"], re.I)]
    if pon_options:
        options = pon_options

    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in options:
        if item["value"] not in seen:
            seen.add(item["value"])
            deduped.append(item)

    if not deduped:
        raise RuntimeError("The Port ID dropdown did not contain any usable PON options.")
    return port_select, deduped


def set_select_value(select: Tag, preferred_label: str | None = None) -> str:
    options = select.find_all("option")
    if not options:
        return ""
    if preferred_label:
        for opt in options:
            if clean_text(opt.get_text(" ", strip=True)).casefold() == preferred_label.casefold():
                return str(opt.get("value", opt.get_text(strip=True)))
    selected = next((opt for opt in options if opt.has_attr("selected")), options[0])
    return str(selected.get("value", selected.get_text(strip=True)))


def selected_option_text(select: Tag | None) -> str:
    if not isinstance(select, Tag):
        return ""
    options = select.find_all("option")
    if not options:
        return ""
    selected = next((opt for opt in options if opt.has_attr("selected")), options[0])
    return clean_text(selected.get_text(" ", strip=True))


def selected_option_value(select: Tag | None) -> str:
    if not isinstance(select, Tag):
        return ""
    options = select.find_all("option")
    if not options:
        return ""
    selected = next((opt for opt in options if opt.has_attr("selected")), options[0])
    return str(selected.get("value", clean_text(selected.get_text(" ", strip=True))))


def form_payload(
    form: Tag, overrides: dict[str, str], submit_control: Tag | None
) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    for control in form.find_all(["input", "select", "textarea"]):
        name = control.get("name")
        if not name or control.has_attr("disabled"):
            continue
        name = str(name)
        if control.name == "input":
            kind = str(control.get("type", "text")).lower()
            if kind in {"submit", "button", "reset", "image", "file"}:
                if submit_control is control:
                    fields.append((name, str(control.get("value", "Search"))))
                continue
            if kind in {"checkbox", "radio"} and not control.has_attr("checked"):
                continue
            fields.append((name, str(control.get("value", ""))))
        elif control.name == "select":
            options = control.find_all("option")
            selected_options = [opt for opt in options if opt.has_attr("selected")]
            if not selected_options and options:
                selected_options = [options[0]]
            for opt in selected_options:
                fields.append((name, str(opt.get("value", opt.get_text(strip=True)))))
        elif control.name == "textarea":
            fields.append((name, control.get_text()))

    for name, value in overrides.items():
        replaced = False
        new_fields: list[tuple[str, str]] = []
        for current_name, current_value in fields:
            if current_name == name and not replaced:
                new_fields.append((current_name, value))
                replaced = True
            elif current_name == name:
                continue
            else:
                new_fields.append((current_name, current_value))
        if not replaced:
            new_fields.append((name, value))
        fields = new_fields
    return fields


def find_search_submit(form: Tag) -> Tag | None:
    for control in form.find_all(["input", "button"]):
        if control.name == "input":
            kind = str(control.get("type", "text")).lower()
            label = clean_text(str(control.get("value", "")))
            if kind in {"submit", "button"} and label.casefold() == "search":
                return control
        else:
            if clean_text(control.get_text(" ", strip=True)).casefold() == "search":
                return control
    return None


def fetch_port_page(
    session: Session,
    list_url: str,
    page_response: requests.Response,
    search_term: str,
    port: dict[str, str],
) -> requests.Response:
    soup = BeautifulSoup(page_response.text, "html.parser")
    port_select, _ = get_port_options(soup)
    search_input = labeled_control(soup, "Search Info", ("input", "textarea"))
    mode_select = labeled_control(soup, "Search Mode", ("select",))

    port_form = port_select.find_parent("form")
    search_form = search_input.find_parent("form") if isinstance(search_input, Tag) else None
    headers = {"Referer": page_response.url}

    # Strategy A: Combined form with Port ID + Search Info
    if (
        isinstance(port_form, Tag)
        and isinstance(search_input, Tag)
        and port_form is search_form
        and port_select.get("name")
        and search_input.get("name")
    ):
        overrides = {
            str(port_select.get("name")): port["value"],
            str(search_input.get("name")): search_term,
        }
        if mode_select and mode_select.get("name"):
            mode_labels = {
                clean_text(opt.get_text(" ", strip=True)).casefold()
                for opt in mode_select.find_all("option")
            }
            if "all" in mode_labels:
                overrides[str(mode_select.get("name"))] = set_select_value(mode_select, "All")
            else:
                for candidate in ("Description", "Descriptions", "Name", "ONU Name"):
                    if candidate.casefold() in mode_labels:
                        overrides[str(mode_select.get("name"))] = set_select_value(
                            mode_select, candidate
                        )
                        break

        submit_control = find_search_submit(port_form)
        who_val = extract_whichfun_value(submit_control)
        if who_val is not None:
            overrides["who"] = who_val

        payload = form_payload(port_form, overrides, submit_control)
        action = urljoin(page_response.url, str(port_form.get("action") or list_url))
        method = str(port_form.get("method", "get")).lower()
        resp = (
            request_page(session, "POST", action, data=payload, headers=headers)
            if method == "post"
            else request_page(session, "GET", action, params=payload, headers=headers)
        )
        if parse_onu_rows(resp.text) or (
            "onu id" in resp.text.lower() and "descriptions" in resp.text.lower()
        ):
            return resp

    # Strategy B: Port ID in its own form
    if isinstance(port_form, Tag) and port_select.get("name"):
        overrides = {str(port_select.get("name")): port["value"]}
        who_val = extract_whichfun_value(port_select)
        if who_val is not None:
            overrides["who"] = who_val
        payload = form_payload(port_form, overrides, None)
        action = urljoin(page_response.url, str(port_form.get("action") or list_url))
        method = str(port_form.get("method", "get")).lower()
        resp = (
            request_page(session, "POST", action, data=payload, headers=headers)
            if method == "post"
            else request_page(session, "GET", action, params=payload, headers=headers)
        )
        if parse_onu_rows(resp.text):
            return resp

    # Strategy C: Direct GET with ?ponid=<value>
    return request_page(session, "GET", list_url, params={"ponid": port["value"]}, headers=headers)


def parse_onu_rows(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    required = {"ONU ID", "Status", "Descriptions", "Model", "Profile", "Mode", "Info", "Action"}
    for table in soup.find_all("table"):
        header = table.find("tr")
        if not header:
            continue
        headings = [
            clean_text(cell.get_text(" ", strip=True))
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
                headings[i]: clean_text(cells[i].get_text(" ", strip=True))
                for i in range(min(len(headings), len(cells)))
            }
            for link in cells[-1].find_all("a", href=True):
                link_text = clean_text(link.get_text(" ", strip=True)).casefold()
                if link_text == "optical info":
                    record["_optical_href"] = str(link["href"])
                elif link_text == "config":
                    record["_config_href"] = str(link["href"])
                elif link_text == "reboot":
                    record["_reboot_href"] = str(link["href"])
            if record.get("_optical_href") or record.get("_config_href"):
                results.append(record)
        return results
    return []


def parse_optical_table(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    readings: dict[str, str] = {}
    for label_cell in soup.select("td.hd"):
        value_cell = label_cell.find_next_sibling("td")
        if value_cell:
            label = clean_text(label_cell.get_text(" ", strip=True))
            value = clean_text(value_cell.get_text(" ", strip=True))
            if label:
                readings[label] = value
    return readings


# ---------------------------------------------------------------------------
# CONFIG TABS + WAN (Status, PPPoE, Service Mode, Port Binding) + WIFI
# ---------------------------------------------------------------------------
def extract_url_from_js(js_text: str) -> str | None:
    if not js_text:
        return None
    match = re.search(r"""['"]([^'"]+\.html(?:\?[^'"]*)?)['"]""", js_text, re.I)
    return match.group(1) if match else None


def find_tab_url(html: str, page_url: str, tab_label: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    wanted = tab_label.strip().casefold()

    for link in soup.find_all("a"):
        if clean_text(link.get_text(" ", strip=True)).casefold() != wanted:
            continue
        href = str(link.get("href") or "").strip()
        if href and not href.lower().startswith(("javascript:", "#")):
            return urljoin(page_url, href)
        js_url = extract_url_from_js(str(link.get("onclick") or "") + " " + href)
        if js_url:
            return urljoin(page_url, js_url)

    for el in soup.find_all(["td", "th", "li", "span", "div", "input", "button"]):
        text = clean_text(el.get("value") if el.name == "input" else el.get_text(" ", strip=True))
        if text.casefold() != wanted:
            continue
        js_url = extract_url_from_js(str(el.get("onclick") or ""))
        if js_url:
            return urljoin(page_url, js_url)

    return None


def parse_kv_config_blob(blob: str) -> dict[str, str]:
    """Parse comma-separated 'Key:Value' strings while preserving multi-item values like 'Port Binding:Lan1,Lan2,SSID1'."""
    parsed: dict[str, str] = {}
    key_matches = list(re.finditer(r"(?:^|,)\s*([A-Za-z][A-Za-z0-9 _/-]*?)\s*:", blob))
    for i, m in enumerate(key_matches):
        key = clean_text(m.group(1))
        val_start = m.end()
        val_end = key_matches[i + 1].start() if i + 1 < len(key_matches) else len(blob)
        val = clean_text(blob[val_start:val_end]).strip(",").strip()
        if key:
            parsed[key] = val
    return parsed


def get_ci(mapping: dict[str, str], *keys: str) -> str:
    lowered = {k.casefold(): v for k, v in mapping.items()}
    for key in keys:
        if key.casefold() in lowered and lowered[key.casefold()] != "":
            return lowered[key.casefold()]
    return ""


def extract_checked_port_bindings(soup: BeautifulSoup) -> str:
    row = label_row(soup, "Port Binding")
    if not isinstance(row, Tag):
        return ""
    bound: list[str] = []
    for cb in row.find_all("input", attrs={"type": re.compile(r"^checkbox$", re.I)}):
        if not cb.has_attr("checked"):
            continue
        label = ""
        if cb.next_sibling and isinstance(cb.next_sibling, str):
            label = clean_text(cb.next_sibling)
        if not label and cb.get("id"):
            lab = soup.find("label", attrs={"for": cb.get("id")})
            if isinstance(lab, Tag):
                label = clean_text(lab.get_text(" ", strip=True))
        if not label:
            label = str(cb.get("value") or cb.get("name") or "").strip()
        if label:
            bound.append(label)
    return ", ".join(bound)


def extract_bind_from_kv(kv: dict[str, str]) -> str:
    direct = get_ci(
        kv,
        "Port Binding",
        "Port Bind",
        "PortBind",
        "Bind",
        "Bind Port",
        "BindList",
        "Bind List",
        "Binding",
        "LAN Bind",
        "Bind Interface",
    )
    if direct:
        return direct
    for k, v in kv.items():
        if "bind" in k.casefold() and v:
            return v
    return ""


def parse_wan_table(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    entries: list[dict[str, str]] = []
    running_by_index: dict[str, dict[str, str]] = {}

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        headings = [
            clean_text(cell.get_text(" ", strip=True))
            for cell in rows[0].find_all(["td", "th"], recursive=False)
        ]
        if any("running-config" in h.casefold() for h in headings):
            for row in rows[1:]:
                cells = row.find_all(["td", "th"], recursive=False)
                if len(cells) < 2:
                    continue
                raw_row = {
                    headings[i]: clean_text(cells[i].get_text(" ", strip=True))
                    for i in range(min(len(headings), len(cells)))
                }
                idx_key = get_ci(raw_row, "Index") or str(len(running_by_index) + 1)
                kv = parse_kv_config_blob(get_ci(raw_row, "onu running-config"))
                if kv:
                    running_by_index[idx_key] = kv

    checked_bindings = extract_checked_port_bindings(soup)

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        headings = [
            clean_text(cell.get_text(" ", strip=True))
            for cell in rows[0].find_all(["td", "th"], recursive=False)
        ]
        heading_set = {h.casefold() for h in headings}
        if "status" in heading_set and "configuration information" in heading_set:
            for row in rows[1:]:
                cells = row.find_all(["td", "th"], recursive=False)
                if len(cells) < len(headings):
                    continue
                raw_row = {
                    headings[i]: clean_text(cells[i].get_text(" ", strip=True))
                    for i in range(len(headings))
                }
                idx_val = get_ci(raw_row, "Index") or str(len(entries) + 1)
                kv = parse_kv_config_blob(get_ci(raw_row, "Configuration Information"))
                run_kv = running_by_index.get(idx_val, {})

                service_mode = (
                    get_ci(raw_row, "Service Mode")
                    or get_ci(kv, "Service Mode")
                    or get_ci(run_kv, "Service Mode")
                )
                bind_val = (
                    get_ci(raw_row, "Port Binding", "Bind", "Bind Port")
                    or extract_bind_from_kv(kv)
                    or extract_bind_from_kv(run_kv)
                    or checked_bindings
                )
                entries.append(
                    {
                        "Index": idx_val,
                        "Status": get_ci(raw_row, "Status") or "Unknown",
                        "UserName": get_ci(kv, "UserName", "Username", "PPPoE UserName", "User")
                        or get_ci(run_kv, "UserName", "Username"),
                        "Password": get_ci(kv, "pwd", "Password", "Passwd", "PPPoE Password")
                        or get_ci(run_kv, "pwd", "Password", "Passwd"),
                        "Service Mode": service_mode,
                        "Bind": bind_val,
                    }
                )
            if entries:
                return entries

    for idx_val, kv in running_by_index.items():
        entries.append(
            {
                "Index": idx_val,
                "Status": "Not reported (running-config only)",
                "UserName": get_ci(kv, "UserName", "Username"),
                "Password": get_ci(kv, "pwd", "Password", "Passwd"),
                "Service Mode": get_ci(kv, "Service Mode"),
                "Bind": extract_bind_from_kv(kv) or checked_bindings,
            }
        )
    return entries


def find_wifi_ssid_container(soup: BeautifulSoup) -> tuple[Tag | None, Tag | None]:
    ssid_select = labeled_control(soup, "SSID", ("select",))
    if not isinstance(ssid_select, Tag):
        for sel in soup.find_all("select"):
            if any(
                re.search(r"ssid\s*\d+", opt.get_text(" ", strip=True), re.I)
                for opt in sel.find_all("option")
            ):
                ssid_select = sel
                break
    if not isinstance(ssid_select, Tag):
        return None, None
    container = ssid_select.find_parent("form") or ssid_select.find_parent("table") or soup
    return ssid_select, container


def parse_current_wifi_ssid(soup: BeautifulSoup) -> dict[str, str] | None:
    ssid_select, container = find_wifi_ssid_container(soup)
    if not isinstance(ssid_select, Tag) or container is None:
        return None

    name_input = labeled_control(container, "Name", ("input",))
    key_input = labeled_control(container, "Shared Key", ("input",))
    if not isinstance(key_input, Tag):
        key_input = container.find("input", attrs={"type": re.compile(r"^password$", re.I)})

    return {
        "SSID": selected_option_text(ssid_select),
        "_ssid_value": selected_option_value(ssid_select),
        "Name": str(name_input.get("value", "")).strip() if isinstance(name_input, Tag) else "",
        "Shared Key": str(key_input.get("value", "")) if isinstance(key_input, Tag) else "",
    }


def extract_js_wifi_ssids(html: str, options: list[dict[str, str]]) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    scripts = "\n".join(s.get_text() for s in soup.find_all("script") if s.get_text())
    if not scripts:
        return []

    def find_js_array(name_patterns: list[str]) -> list[str]:
        for pat in name_patterns:
            m = re.search(
                rf"(?:var|let|const)?\s*\b{pat}\b\s*=\s*(?:new\s+Array\s*\(|\[)([^\]\)]+)[\]\)]",
                scripts,
                re.I,
            )
            if m:
                items = re.findall(r"""['"]([^'"]*)['"]""", m.group(1))
                if items:
                    return items
        return []

    names = find_js_array([r"ssid_?name\w*", r"wlan_?name\w*", r"essid\w*", r"name_?arr\w*"])
    keys = find_js_array(
        [r"shared_?key\w*", r"wpa_?key\w*", r"wifi_?key\w*", r"psk\w*", r"key_?arr\w*", r"pwd_?arr\w*"]
    )

    if names and len(names) >= 2:
        results: list[dict[str, str]] = []
        for idx, opt in enumerate(options):
            if idx >= len(names):
                break
            results.append(
                {
                    "SSID": opt["label"],
                    "_ssid_value": opt["value"],
                    "Name": names[idx],
                    "Shared Key": keys[idx] if idx < len(keys) else "",
                }
            )
        return results

    case_blocks = re.findall(
        r"""(?:case\s+['"]?(\d+)['"]?\s*:|if\s*\([^)]*==\s*['"]?(\d+)['"]?\s*\)\s*\{)(.*?)(?=case\s+|else\s+if|default\s*:|\Z)""",
        scripts,
        re.S | re.I,
    )
    if len(case_blocks) >= 2:
        by_val: dict[str, dict[str, str]] = {}
        for c1, c2, body in case_blocks:
            idx_val = c1 or c2
            name_m = re.search(
                r"""(?:ssid_?name|name)[^\n=]*\.value\s*=\s*['"]([^'"]*)['"]""", body, re.I
            )
            key_m = re.search(
                r"""(?:shared_?key|key|psk|pwd|pass)[^\n=]*\.value\s*=\s*['"]([^'"]*)['"]""",
                body,
                re.I,
            )
            if name_m or key_m:
                by_val[idx_val] = {
                    "Name": name_m.group(1) if name_m else "",
                    "Shared Key": key_m.group(1) if key_m else "",
                }
        if len(by_val) >= 2:
            results = []
            for opt in options:
                hit = by_val.get(opt["value"])
                if hit:
                    results.append(
                        {
                            "SSID": opt["label"],
                            "_ssid_value": opt["value"],
                            "Name": hit["Name"],
                            "Shared Key": hit["Shared Key"],
                        }
                    )
            if results:
                return results

    return []


def detect_ssid_query_param(html: str, ssid_select: Tag) -> list[str]:
    candidates: list[str] = []
    onchange = str(ssid_select.get("onchange") or "")
    soup = BeautifulSoup(html, "html.parser")
    scripts = onchange + "\n" + "\n".join(s.get_text() for s in soup.find_all("script") if s.get_text())
    for match in re.finditer(
        r"[?&]([a-zA-Z0-9_]*ssid[a-zA-Z0-9_]*|wlan[a-zA-Z0-9_]*)\s*=", scripts, re.I
    ):
        param = match.group(1)
        if param not in candidates:
            candidates.append(param)

    select_name = str(ssid_select.get("name") or "").strip()
    if select_name and select_name not in candidates:
        candidates.append(select_name)

    for fallback in ("ssid", "ssid_id", "ssidid", "wlan_id", "index"):
        if fallback not in candidates:
            candidates.append(fallback)
    return candidates


def with_query_param(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key]
    pairs.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


def fetch_all_wifi_ssids(
    session: Session, wifi_url: str, initial_html: str
) -> tuple[list[dict[str, str]], str | None]:
    soup = BeautifulSoup(initial_html, "html.parser")
    ssid_select, _ = find_wifi_ssid_container(soup)
    if not isinstance(ssid_select, Tag):
        return [], "Could not locate WIFI SSID Configuration controls on the WIFI page."

    options = [
        {
            "value": str(opt.get("value", clean_text(opt.get_text(" ", strip=True)))),
            "label": clean_text(opt.get_text(" ", strip=True)),
        }
        for opt in ssid_select.find_all("option")
        if not opt.has_attr("disabled") and clean_text(opt.get_text(" ", strip=True))
    ]

    first_ssid = parse_current_wifi_ssid(soup)
    if not options or len(options) == 1:
        return ([first_ssid] if first_ssid else []), None

    js_ssids = extract_js_wifi_ssids(initial_html, options)
    if js_ssids:
        if first_ssid:
            for item in js_ssids:
                if item["_ssid_value"] == first_ssid["_ssid_value"]:
                    for k, v in first_ssid.items():
                        if v and not item.get(k):
                            item[k] = v
        return js_ssids, None

    first_val = first_ssid["_ssid_value"] if first_ssid else options[0]["value"]
    second_opt = next((opt for opt in options if opt["value"] != first_val), None)
    working_param: str | None = None
    results_by_val: dict[str, dict[str, str]] = {}
    if first_ssid:
        results_by_val[first_val] = first_ssid

    if second_opt:
        for param in detect_ssid_query_param(initial_html, ssid_select):
            test_url = with_query_param(wifi_url, param, second_opt["value"])
            try:
                resp = request_page(session, "GET", test_url, headers={"Referer": wifi_url})
                if is_login_page(resp.text):
                    raise RuntimeError("Session expired while reading WIFI SSIDs.")
                parsed = parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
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
            url = with_query_param(wifi_url, working_param, opt["value"])
            try:
                resp = request_page(session, "GET", url, headers={"Referer": wifi_url})
                if is_login_page(resp.text):
                    continue
                parsed = parse_current_wifi_ssid(BeautifulSoup(resp.text, "html.parser"))
                if parsed:
                    results_by_val[opt["value"]] = parsed
            except RequestException:
                continue
        ordered = [results_by_val[opt["value"]] for opt in options if opt["value"] in results_by_val]
        return ordered, None

    other_labels = ", ".join(opt["label"] for opt in options if opt["value"] != first_val)
    note = (
        f"Additional SSIDs detected in dropdown ({other_labels}), but this firmware requires "
        "custom JS/POST switching. Run with `--debug` and share debug_wifi_page.html so we can "
        "support all SSIDs safely."
    )
    return ([first_ssid] if first_ssid else []), note


def fetch_config_wan_wifi(
    olt: OltClient,
    config_href: str | None,
    debug: bool = False,
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str]]:
    notes: list[str] = []
    wan_entries: list[dict[str, str]] = []
    wifi_entries: list[dict[str, str]] = []

    if not config_href:
        notes.append("ONU row did not contain a Config link; skipped WAN & WIFI lookup.")
        return wan_entries, wifi_entries, notes

    config_url = urljoin(olt.list_url, config_href)
    config_resp = request_page(olt.session, "GET", config_url, headers={"Referer": olt.list_url})
    if is_login_page(config_resp.text):
        raise RuntimeError(f"Session expired on OLT {olt.short_name} while opening ONU Config page.")

    if debug:
        save_debug_file(f"debug_config_page_{olt.short_name}.html", config_resp.text)

    # --- WAN ---
    wan_url = find_tab_url(config_resp.text, config_resp.url, "WAN")
    if wan_url:
        try:
            wan_resp = request_page(olt.session, "GET", wan_url, headers={"Referer": config_resp.url})
            if is_login_page(wan_resp.text):
                notes.append("Session expired while opening WAN tab.")
            else:
                if debug:
                    save_debug_file(f"debug_wan_page_{olt.short_name}.html", wan_resp.text)
                wan_entries = parse_wan_table(wan_resp.text)
                if not wan_entries:
                    notes.append("WAN tab opened, but no WAN Connect entries were found.")
        except RequestException as exc:
            notes.append(f"Failed to read WAN tab ({wan_url}): {exc}")
    else:
        notes.append("Could not find WAN tab link on the Config page.")

    # --- WIFI ---
    wifi_url = find_tab_url(config_resp.text, config_resp.url, "WIFI")
    if wifi_url:
        try:
            wifi_resp = request_page(olt.session, "GET", wifi_url, headers={"Referer": config_resp.url})
            if is_login_page(wifi_resp.text):
                notes.append("Session expired while opening WIFI tab.")
            else:
                if debug:
                    save_debug_file(f"debug_wifi_page_{olt.short_name}.html", wifi_resp.text)
                wifi_entries, wifi_note = fetch_all_wifi_ssids(olt.session, wifi_resp.url, wifi_resp.text)
                if wifi_note:
                    notes.append(wifi_note)
                if not wifi_entries and not wifi_note:
                    notes.append("WIFI tab opened, but no SSID configuration was found.")
        except RequestException as exc:
            notes.append(f"Failed to read WIFI tab ({wifi_url}): {exc}")
    else:
        notes.append("Could not find WIFI tab link on the Config page.")

    return wan_entries, wifi_entries, notes


def prompt_and_reboot_onu(olt: OltClient, onu: dict[str, Any]) -> None:
    reboot_href = onu.get("_reboot_href")
    onu_name = onu.get("Descriptions") or onu.get("ONU ID") or "ONU"
    onu_id = onu.get("ONU ID", "")

    if not reboot_href:
        print("\n[INFO] Reboot link was not found in this ONU's Action column; cannot reboot.")
        return

    answer = input(
        f"\nDo you want to REBOOT '{onu_name} ({olt.short_name})' [{onu_id}]? (y/N): "
    ).strip().casefold()
    if answer not in {"y", "yes"}:
        print("Reboot skipped.")
        return

    reboot_url = urljoin(olt.list_url, str(reboot_href))
    print(f"Sending reboot command to OLT {olt.short_name} for {onu_name} ({onu_id}) ...")
    try:
        resp = request_page(olt.session, "GET", reboot_url, headers={"Referer": olt.list_url})
        if is_login_page(resp.text):
            print("ERROR: Session expired before reboot could be executed. Type 'r' to reconnect.")
            return
        alert_match = re.search(r"""alert\s*\(\s*['"]([^'"]+)['"]\s*\)""", resp.text, re.I)
        if alert_match:
            print(f"OLT Response: {alert_match.group(1)}")
        print(f"Reboot command sent for '{onu_name} ({olt.short_name})' [{onu_id}].")
    except RequestException as exc:
        print(f"ERROR sending reboot request: {exc}")


def save_debug_file(filename: str, content: str) -> Path:
    out_path = BASE_DIR / filename
    out_path.write_text(content, encoding="utf-8")
    print(f"[DEBUG] Saved {out_path}")
    return out_path


def get_value_case_insensitive(values: dict[str, str], label: str) -> str:
    for key, value in values.items():
        if key.casefold() == label.casefold():
            return value
    return ""


def choose_match(matches: list[dict[str, Any]], search_term: str) -> dict[str, Any] | None:
    if len(matches) == 1:
        return matches[0]

    term = search_term.strip().casefold()
    exact = [
        item for item in matches if str(item.get("Descriptions", "")).strip().casefold() == term
    ]
    if len(exact) == 1:
        return exact[0]

    print("\nMultiple ONUs matched across OLTs:")
    for index, item in enumerate(matches, start=1):
        olt: OltClient = item["_olt"]
        print(
            f"  {index}. {item.get('Descriptions')} ({olt.short_name}) | "
            f"{item.get('_port_label')} | {item.get('ONU ID')} | {item.get('Status')}"
        )

    while True:
        choice = input(f"Select number (1-{len(matches)}) or press Enter to cancel: ").strip()
        if not choice:
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(matches):
            return matches[int(choice) - 1]
        print("Invalid selection.")


def print_result(
    olt: OltClient,
    onu: dict[str, Any],
    optical: dict[str, str],
    wan_entries: list[dict[str, str]],
    wifi_entries: list[dict[str, str]],
    notes: list[str],
) -> None:
    rx = get_value_case_insensitive(optical, "Rx optical level") or "Not reported"
    name_with_olt = f"{onu.get('Descriptions', '')} ({olt.short_name})"

    print("\n" + "=" * 76)
    print(f"SYROTECH OLT ({olt.short_name}) - ONU REPORT")
    print("=" * 76)
    print(f"Customer / Description : {name_with_olt}")
    print(f"OLT Address            : {olt.origin} [OLT {olt.short_name}]")
    print(f"PON Port               : {onu.get('_port_label', '')}")
    print(f"ONU ID                 : {onu.get('ONU ID', '')}")
    print(f"Status                 : {onu.get('Status', '')}")
    print("-" * 76)
    print(f"RX OPTICAL LEVEL       : {rx}")
    print("-" * 76)
    print("WAN CONFIGURATION")
    print("-" * 76)
    if not wan_entries:
        print("  No WAN entries found.")
    else:
        for i, wan in enumerate(wan_entries, start=1):
            label = wan.get("Index") or str(i)
            print(f"  [WAN #{label}]")
            print(f"    WAN Status         : {wan.get('Status') or 'Not reported'}")
            print(f"    PPPoE UserName     : {wan.get('UserName') or '(none)'}")
            print(f"    PPPoE Password     : {wan.get('Password') or '(none)'}")

    print("-" * 76)
    print(f"WIFI SSID CONFIGURATION ({len(wifi_entries)} SSID(s))")
    print("-" * 76)
    if not wifi_entries:
        print("  No WIFI SSID details found.")
    else:
        for wifi in wifi_entries:
            ssid_label = wifi.get("SSID") or "(SSID)"
            print(f"  [{ssid_label}]")
            print(f"    Name (Wi-Fi Name)  : {wifi.get('Name') or '(empty)'}")
            print(f"    Shared Key         : {wifi.get('Shared Key') or '(empty/hidden)'}")

    print("-" * 76)
    print("WAN SERVICE MODE & BIND")
    print("-" * 76)
    if not wan_entries:
        print("  No WAN service/bind details found.")
    else:
        for i, wan in enumerate(wan_entries, start=1):
            label = wan.get("Index") or str(i)
            print(f"  [WAN #{label}]")
            print(f"    Service Mode       : {wan.get('Service Mode') or '(none)'}")
            print(f"    Bind (Port Binding): {wan.get('Bind') or '(none / not configured)'}")

    if notes:
        print("-" * 76)
        print("NOTES")
        for note in notes:
            print(f"  * {note}")
    print("=" * 76)


def dump_form_debug(olt: OltClient, html: str) -> Path:
    soup = BeautifulSoup(html, "html.parser")
    forms_html = "\n\n<!-- FORM -->\n".join(str(f) for f in soup.find_all("form"))
    return save_debug_file(
        f"debug_onuauthinfo_forms_{olt.short_name}.html",
        forms_html or "<!-- No <form> elements found -->",
    )


def scan_single_olt(
    olt: OltClient, search_term: str, debug: bool = False
) -> tuple[list[dict[str, Any]], list[str]]:
    initial = request_page(olt.session, "GET", olt.list_url)
    if is_login_page(initial.text):
        raise RuntimeError(f"Session expired on OLT {olt.short_name}.")
    if debug:
        dump_form_debug(olt, initial.text)

    soup = BeautifulSoup(initial.text, "html.parser")
    _, ports = get_port_options(soup)
    print(f"\n[OLT {olt.short_name}] Scanning {len(ports)} PON port(s) ({olt.origin}) ...")
    if len(ports) != EXPECTED_PON_PORT_COUNT:
        print(
            f"  WARNING: OLT {olt.short_name} exposes {len(ports)} port(s) "
            f"instead of {EXPECTED_PON_PORT_COUNT}."
        )

    matches: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    failed: list[str] = []
    term = search_term.casefold()

    for idx, port in enumerate(ports, start=1):
        print(f"  [OLT {olt.short_name}] {port['label']} ({idx}/{len(ports)}) ...", flush=True)
        try:
            response = fetch_port_page(olt.session, olt.list_url, initial, search_term, port)
            if is_login_page(response.text):
                raise RuntimeError(f"Session expired on OLT {olt.short_name} during search.")
            rows = parse_onu_rows(response.text)
            found = [
                row
                for row in rows
                if any(
                    term in str(row.get(field, "")).casefold()
                    for field in ("Descriptions", "ONU ID", "Info")
                )
            ]
            added = 0
            for row in found:
                dedupe_key = (str(row.get("ONU ID", "")), str(row.get("_optical_href", "")))
                if dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)
                row["_port_label"] = port["label"]
                row["_olt"] = olt
                matches.append(row)
                added += 1
            if added:
                print(f"    -> {added} match(es) found!")
        except Exception as exc:
            failed.append(f"OLT {olt.short_name}/{port['label']}")
            print(f"    ERROR: {exc}")

    return matches, failed


def scan_all_olts(clients: list[OltClient], search_term: str, debug: bool = False) -> None:
    all_matches: list[dict[str, Any]] = []
    all_failed: list[str] = []

    for olt in clients:
        try:
            olt_matches, olt_failed = scan_single_olt(olt, search_term, debug=debug)
            all_matches.extend(olt_matches)
            all_failed.extend(olt_failed)
        except Exception as exc:
            all_failed.append(f"OLT {olt.short_name}")
            print(f"  [OLT {olt.short_name}] Scan error: {exc}")

    if all_failed:
        print("\nWARNING: Some ports/OLTs could not be scanned: " + ", ".join(all_failed))
    if not all_matches:
        olt_list = ", ".join(c.short_name for c in clients)
        print(f"\nNo matching ONU found for '{search_term}' across OLT(s): {olt_list}.")
        return

    selected = choose_match(all_matches, search_term)
    if selected is None:
        return

    olt: OltClient = selected["_olt"]
    notes: list[str] = []

    # 1. Optical Info
    optical: dict[str, str] = {}
    optical_href = selected.get("_optical_href")
    if optical_href:
        optical_url = urljoin(olt.list_url, str(optical_href))
        print(
            f"\nReading Optical Info for {selected.get('Descriptions')} ({olt.short_name}) "
            f"[{selected.get('ONU ID')}] ..."
        )
        optical_response = request_page(
            olt.session, "GET", optical_url, headers={"Referer": olt.list_url}
        )
        if is_login_page(optical_response.text):
            raise RuntimeError(f"Session expired on OLT {olt.short_name} while opening Optical Info.")
        optical = parse_optical_table(optical_response.text)
        if not optical:
            notes.append("Optical Info page returned no label/value table.")
    else:
        notes.append("Selected ONU row did not contain an Optical Info link.")

    # 2. Config -> WAN & WIFI
    print(f"Reading Config -> WAN (Status/PPPoE/Service/Bind) and WIFI on OLT {olt.short_name} ...")
    wan_entries, wifi_entries, config_notes = fetch_config_wan_wifi(
        olt, selected.get("_config_href"), debug=debug
    )
    notes.extend(config_notes)

    print_result(olt, selected, optical, wan_entries, wifi_entries, notes)

    # 3. Optional ONU Reboot prompt at the end
    prompt_and_reboot_onu(olt, selected)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Syrotech Multi-OLT ONU Lookup v6 (No CSV, 10s Failover, Reboot)"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Save raw HTML for ONU AuthList forms, Config, WAN, and WIFI pages for troubleshooting",
    )
    args = parser.parse_args()

    print("Syrotech OLT - Direct HTTP Multi-OLT ONU Lookup v6 (No CSV)")
    warnings.simplefilter("ignore", InsecureRequestWarning)
    clients: list[OltClient] = []

    try:
        username = OLT_USERNAME.strip()
        password = OLT_PASSWORD
        if not username or not password or "YOUR_" in password or "CHANGE_THIS" in username:
            raise RuntimeError("Set OLT_USERNAME and OLT_PASSWORD at the top of the script first.")

        # Connection loop with option to restart if all OLTs fail (or when user types 'r')
        while True:
            close_clients(clients)
            print()
            clients, failures = connect_olts(OLT_BASE_URLS, username, password)

            if not clients:
                print("\n" + "!" * 76)
                print("CONNECTION FAILED: Both/all configured OLT IP addresses are unreachable.")
                print("!" * 76)
                for msg in failures:
                    print(f"  - {msg}")
                choice = input("\nPress 'r' to restart/retry connecting, or 'q' to quit (r/q): ").strip().casefold()
                if choice in {"", "r", "retry", "restart", "y", "yes"}:
                    continue
                return 1

            active_labels = ", ".join(f"{c.short_name} ({c.origin})" for c in clients)
            print(f"\nReady! Searching across: {active_labels}")
            if failures:
                print(
                    f"NOTE: {len(failures)} OLT(s) did not respond within {CONNECT_BUDGET_SECONDS:.0f}s "
                    "and were skipped. Type 'r' anytime to reconnect all OLTs."
                )

            restart_requested = False
            while True:
                term = input("\nEnter ONU/customer name (or 'r' to reconnect OLTs, 'q' to quit): ").strip()
                if term.casefold() in {"q", "quit", "exit"}:
                    return 0
                if term.casefold() in {"r", "restart", "reconnect"}:
                    restart_requested = True
                    break
                if not term:
                    continue
                try:
                    scan_all_olts(clients, term, debug=args.debug)
                except RequestException as exc:
                    print(f"Network/request error: {exc}")
                except Exception as exc:
                    print(f"Lookup failed: {exc}")
                    print("Tip: run with `py .\\olt_onu_optical_lookup_v6.py --debug` to save page HTML.")

            if restart_requested:
                continue
            return 0
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except (RuntimeError, RequestException) as exc:
        print(f"\nERROR: {exc}")
        return 1
    finally:
        close_clients(clients)


if __name__ == "__main__":
    raise SystemExit(main())
