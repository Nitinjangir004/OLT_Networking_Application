import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import type { OnuMatch, ThemeMode } from "../types";

const KEYS = {
  serverUrl: "syrotech_server_url",
  token: "syrotech_auth_token",
  username: "syrotech_username",
  recentOnus: "syrotech_recent_onus",
  themeMode: "syrotech_theme_mode",
};

const memoryFallback = new Map<string, string>();

async function setItem(key: string, value: string): Promise<void> {
  if (Platform.OS === "web") {
    try {
      globalThis.localStorage?.setItem(key, value);
      return;
    } catch {
      memoryFallback.set(key, value);
      return;
    }
  }
  await SecureStore.setItemAsync(key, value);
}

async function getItem(key: string): Promise<string | null> {
  if (Platform.OS === "web") {
    try {
      return globalThis.localStorage?.getItem(key) ?? null;
    } catch {
      return memoryFallback.get(key) ?? null;
    }
  }
  return SecureStore.getItemAsync(key);
}

async function deleteItem(key: string): Promise<void> {
  if (Platform.OS === "web") {
    try {
      globalThis.localStorage?.removeItem(key);
      return;
    } catch {
      memoryFallback.delete(key);
      return;
    }
  }
  await SecureStore.deleteItemAsync(key);
}

export const DEFAULT_SERVER_URL = "https://hadlee-gallooned-miley.ngrok-free.app";

export async function saveServerUrl(url: string): Promise<string> {
  const cleaned = url.trim().replace(/\/+$/, "");
  await setItem(KEYS.serverUrl, cleaned);
  return cleaned;
}

export async function loadServerUrl(): Promise<string> {
  return (await getItem(KEYS.serverUrl)) || DEFAULT_SERVER_URL;
}

export async function saveToken(token: string): Promise<void> {
  await setItem(KEYS.token, token);
}

export async function loadToken(): Promise<string | null> {
  return getItem(KEYS.token);
}

export async function clearToken(): Promise<void> {
  await deleteItem(KEYS.token);
}

export async function saveUsername(username: string): Promise<void> {
  await setItem(KEYS.username, username);
}

export async function loadUsername(): Promise<string> {
  return (await getItem(KEYS.username)) || "";
}

export async function loadRecentOnus(): Promise<OnuMatch[]> {
  const raw = await getItem(KEYS.recentOnus);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((x) => x && typeof x.description === "string" && typeof x.olt_short === "string")
      : [];
  } catch {
    return [];
  }
}

export async function addRecentOnu(onu: OnuMatch): Promise<OnuMatch[]> {
  const current = await loadRecentOnus();
  const key = `${onu.olt_short}:${onu.onu_id}`.toLowerCase();
  const next = [
    onu,
    ...current.filter((item) => `${item.olt_short}:${item.onu_id}`.toLowerCase() !== key),
  ].slice(0, 6);
  try {
    await setItem(KEYS.recentOnus, JSON.stringify(next));
  } catch {
    // If SecureStore hits size limit, trim to 4 items
    await setItem(KEYS.recentOnus, JSON.stringify(next.slice(0, 4)));
  }
  return next;
}

export async function saveThemeMode(mode: ThemeMode): Promise<void> {
  await setItem(KEYS.themeMode, mode);
}

export async function loadThemeMode(): Promise<ThemeMode> {
  const stored = await getItem(KEYS.themeMode);
  return stored === "dark" ? "dark" : "light";
}
