import axios, { AxiosError } from "axios";
import type {
  LoginResponse,
  OltsStatusResponse,
  OnuDetails,
  OnuMatch,
  RebootResponse,
  SearchResponse,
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
  timeout: 45000, // Accommodates 16-port scan + 10s failover per OLT
  headers: {
    "Content-Type": "application/json",
    "ngrok-skip-browser-warning": "true",
  },
});

api.interceptors.request.use(async (config) => {
  const baseUrl = cachedBaseUrl || (await loadServerUrl());
  if (!baseUrl) {
    throw new Error("Server URL is not configured. Please enter the backend URL on the Login screen.");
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
      return "OLT device(s) are currently unreachable. Tap Retry/Reconnect.";
    }
    if (status === 502) {
      return "Upstream OLT returned an unexpected error. Try again or reconnect.";
    }
    if (error.code === "ECONNABORTED") {
      return "Request timed out. The server or OLT took too long to respond.";
    }
    if (!error.response) {
      return "Cannot reach the API server. Check Server URL and LAN Wi-Fi.";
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

export async function searchOnus(query: string): Promise<SearchResponse> {
  const { data } = await api.get<SearchResponse>("/api/onus/search", {
    params: { q: query.trim() },
  });
  return data;
}

export async function getOnuDetails(match: OnuMatch): Promise<OnuDetails> {
  const { data } = await api.post<OnuDetails>("/api/onus/details", {
    olt_short: match.olt_short,
    optical_href: match.optical_href,
    config_href: match.config_href,
    reboot_href: match.reboot_href,
    description: match.description,
    pon_port: match.pon_port,
    onu_id: match.onu_id,
    status: match.status,
  });
  return data;
}

export async function rebootOnu(oltShort: string, rebootHref: string): Promise<RebootResponse> {
  const { data } = await api.post<RebootResponse>("/api/onus/reboot", {
    olt_short: oltShort,
    reboot_href: rebootHref,
    confirm: true,
  });
  return data;
}
