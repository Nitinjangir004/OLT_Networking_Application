import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import type { ThemeMode } from "../types";

const KEYS = {
  serverUrl: "syrotech_server_url",
  token: "syrotech_auth_token",
  username: "syrotech_username",
  recentSearches: "syrotech_recent_searches",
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

export async function loadRecentSearches(): Promise<string[]> {
  const raw = await getItem(KEYS.recentSearches);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export async function addRecentSearch(query: string): Promise<string[]> {
  const trimmed = query.trim();
  if (!trimmed) return loadRecentSearches();
  const current = await loadRecentSearches();
  const next = [trimmed, ...current.filter((q) => q.toLowerCase() !== trimmed.toLowerCase())].slice(0, 6);
  await setItem(KEYS.recentSearches, JSON.stringify(next));
  return next;
}

export async function saveThemeMode(mode: ThemeMode): Promise<void> {
  await setItem(KEYS.themeMode, mode);
}

export async function loadThemeMode(): Promise<ThemeMode> {
  const stored = await getItem(KEYS.themeMode);
  return stored === "dark" ? "dark" : "light";
}
