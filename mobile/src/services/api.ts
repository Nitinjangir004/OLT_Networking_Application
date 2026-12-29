import axios, { AxiosError } from "axios";
import type {
  LoginResponse,
  NotesListResponse,
  OltsStatusResponse,
  OnuActionResponse,
  OnuActionType,
  OnuDetails,
  OnuMatch,
  OnuNameUpdateResponse,
  OnuNote,
  PortOnusResponse,
  RxBatchResponse,
  SearchResponse,
  WanStatusBatchResponse,
  WifiUpdateResponse,
} from "../types";
import { clearToken, loadServerUrl, loadToken } from "./storage";

type UnauthorizedHandler = () => void;

let onUnauthorized: UnauthorizedHandler | null = null;
let cachedBaseUrl: string | null = null;
let handlingUnauthorized = false;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  onUnauthorized = handler;
}

export function resetUnauthorizedGuard(): void {
  handlingUnauthorized = false;
}

export function setCachedBaseUrl(url: string): void {
  cachedBaseUrl = url.trim().replace(/\/+$/, "");
}

const api = axios.create({
  timeout: 45000,
  headers: {
    "Content-Type": "application/json",
    "ngrok-skip-browser-warning": "true",
  },
});

api.interceptors.request.use(async (config) => {
  const baseUrl = cachedBaseUrl || (await loadServerUrl());
  if (!baseUrl) {
    throw new Error("Server URL is not configured. Tap the 3 dots on Login to set it.");
  }
  cachedBaseUrl = baseUrl;
  config.baseURL = baseUrl;

  const isLogin = config.url?.includes("/api/auth/login");
  if (!isLogin) {
    const token = await loadToken();
    if (token) {
      config.headers = config.headers ?? {};
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError<{ detail?: string }>) => {
    const isLogin = error.config?.url?.includes("/api/auth/login");
    if (error.response?.status === 401 && !isLogin && !handlingUnauthorized) {
      handlingUnauthorized = true;
      await clearToken();
      onUnauthorized?.();
    }
    return Promise.reject(error);
  }
);

export function extractApiError(error: unknown, fallback = "Request failed"): string {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    const detail = (error.response?.data as { detail?: string } | undefined)?.detail;
    if (detail) return detail;
    if (status === 429) {
      return "Too many login attempts. Please wait a moment and try again.";
    }
    if (status === 503) {
      return "OLT device(s) are currently unreachable. Tap Reconnect.";
    }
    if (status === 502) {
      return "Upstream OLT returned an unexpected error. Try again or reconnect.";
    }
    if (error.code === "ECONNABORTED") {
      return "Request timed out. The server or OLT took too long to respond.";
    }
    if (!error.response) {
      return "Cannot reach the API server. Check Server URL and internet/Wi-Fi.";
    }
    return error.message || fallback;
  }
  if (error instanceof Error) return error.message;
  return fallback;
}

export async function login(
  serverUrl: string,
  username: string,
  password: string
): Promise<LoginResponse> {
  setCachedBaseUrl(serverUrl);
  const { data } = await api.post<LoginResponse>("/api/auth/login", {
    username,
    password,
  });
  resetUnauthorizedGuard();
  return data;
}

export async function logout(): Promise<void> {
  try {
    await api.post("/api/auth/logout");
  } catch {
    // Discard token locally even if server is unreachable
  }
}

export async function getOltStatus(): Promise<OltsStatusResponse> {
  const { data } = await api.get<OltsStatusResponse>("/api/olts/status");
  return data;
}

export async function reconnectOlts(): Promise<OltsStatusResponse> {
  const { data } = await api.post<OltsStatusResponse>("/api/olts/reconnect");
  return data;
}

export async function getPortOnus(
  oltShort: string,
  ponid: number,
  includeRx = false
): Promise<PortOnusResponse> {
  const { data } = await api.get<PortOnusResponse>(
    `/api/olts/${encodeURIComponent(oltShort)}/ports/${ponid}/onus`,
    { params: { include_rx: includeRx } }
  );
  return data;
}

export async function searchOnus(
  query: string,
  olt: "all" | string = "all",
  includeRx = false
): Promise<SearchResponse> {
  const normalized = query.trim().toLowerCase();
  const { data } = await api.get<SearchResponse>("/api/onus/search", {
    params: { q: normalized, olt, include_rx: includeRx },
  });
  return data;
}

export async function fetchRxBatch(
  oltShort: string,
  items: { key: string; optical_href: string }[]
): Promise<RxBatchResponse> {
  const { data } = await api.post<RxBatchResponse>("/api/onus/rx", {
    olt_short: oltShort,
    items,
  });
  return data;
}

export async function fetchWanStatusBatch(
  oltShort: string,
  items: { key: string; config_href: string }[]
): Promise<WanStatusBatchResponse> {
  const { data } = await api.post<WanStatusBatchResponse>("/api/onus/wan-status", {
    olt_short: oltShort,
    items,
  });
  return data;
}

export async function getOnuDetails(match: OnuMatch): Promise<OnuDetails> {
  const { data } = await api.post<OnuDetails>("/api/onus/details", {
    olt_short: match.olt_short,
    optical_href: match.optical_href,
    config_href: match.config_href,
    detail_href: match.detail_href ?? null,
    modify_href: match.modify_href ?? null,
    reboot_href: match.reboot_href,
    deactivate_href: match.deactivate_href ?? null,
    activate_href: match.activate_href ?? null,
    delete_href: match.delete_href ?? null,
    description: match.description,
    pon_port: match.pon_port,
    onu_id: match.onu_id,
    status: match.status,
  });
  return data;
}

export async function updateOnuName(payload: {
  olt_short: string;
  detail_href?: string | null;
  modify_href?: string | null;
  name: string;
}): Promise<OnuNameUpdateResponse> {
  const { data } = await api.post<OnuNameUpdateResponse>("/api/onus/name/update", {
    ...payload,
    confirm: true,
  });
  return data;
}

export async function executeOnuAction(
  oltShort: string,
  action: OnuActionType,
  actionHref: string
): Promise<OnuActionResponse> {
  const { data } = await api.post<OnuActionResponse>("/api/onus/action", {
    olt_short: oltShort,
    action,
    action_href: actionHref,
    confirm: true,
  });
  return data;
}

export async function updateWifiSsid(payload: {
  olt_short: string;
  config_href: string;
  ssid: string;
  ssid_value?: string;
  name: string;
  shared_key: string;
}): Promise<WifiUpdateResponse> {
  const { data } = await api.post<WifiUpdateResponse>("/api/onus/wifi/update", {
    ...payload,
    confirm: true,
  });
  return data;
}

// ---------------------------------------------------------------------------
// Notes / Remarks CRUD
// ---------------------------------------------------------------------------
export async function listNotes(params?: {
  olt_short?: string;
  onu_name?: string;
  q?: string;
}): Promise<NotesListResponse> {
  const query: Record<string, string> = {};
  if (params?.olt_short && params.olt_short !== "all") query.olt_short = params.olt_short;
  if (params?.onu_name) query.onu_name = params.onu_name;
  if (params?.q) query.q = params.q.trim().toLowerCase();
  const { data } = await api.get<NotesListResponse>("/api/notes", { params: query });
  return data;
}

export async function createNote(payload: {
  olt_short: string;
  onu_name: string;
  onu_id?: string;
  pon_port?: string;
  note: string;
}): Promise<OnuNote> {
  const { data } = await api.post<OnuNote>("/api/notes", payload);
  return data;
}

export async function updateNote(noteId: number, note: string): Promise<OnuNote> {
  const { data } = await api.put<OnuNote>(`/api/notes/${noteId}`, { note });
  return data;
}

export async function deleteNote(noteId: number): Promise<void> {
  await api.delete(`/api/notes/${noteId}`);
}
