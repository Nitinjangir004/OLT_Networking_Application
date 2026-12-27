import React, { useCallback, useEffect, useRef, useState } from "react";
import { ActivityIndicator, BackHandler, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { StatusBar } from "expo-status-bar";
import Toast from "react-native-toast-message";
import { ErrorBoundary } from "./src/components/ErrorBoundary";
import { LoginScreen } from "./src/screens/LoginScreen";
import { NotesScreen } from "./src/screens/NotesScreen";
import { OnuDetailsScreen } from "./src/screens/OnuDetailsScreen";
import { SearchScreen, type SearchScreenHandle } from "./src/screens/SearchScreen";
import { SettingsScreen } from "./src/screens/SettingsScreen";
import { logout, setCachedBaseUrl, setUnauthorizedHandler } from "./src/services/api";
import {
  clearToken,
  DEFAULT_SERVER_URL,
  loadServerUrl,
  loadThemeMode,
  loadToken,
  loadUsername,
} from "./src/services/storage";
import { getTheme } from "./src/theme";
import type { OnuMatch, ThemeMode } from "./src/types";

type OverlayScreen =
  | null
  | { name: "details"; match: OnuMatch }
  | { name: "notes" }
  | { name: "settings" };

export default function App() {
  const [booting, setBooting] = useState(true);
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [serverUrl, setServerUrl] = useState(DEFAULT_SERVER_URL);
  const [username, setUsername] = useState("");
  const [themeMode, setThemeMode] = useState<ThemeMode>("light");
  const [overlayStack, setOverlayStack] = useState<Exclude<OverlayScreen, null>[]>([]);
  const [statusRefreshKey, setStatusRefreshKey] = useState(0);

  const searchRef = useRef<SearchScreenHandle>(null);
  const theme = getTheme(themeMode);
  const topOverlay = overlayStack[overlayStack.length - 1] ?? null;

  const pushOverlay = useCallback((next: Exclude<OverlayScreen, null>) => {
    setOverlayStack((prev) => [...prev, next]);
  }, []);

  const goBack = useCallback((): boolean => {
    if (!isLoggedIn) return false;
    if (overlayStack.length > 0) {
      setOverlayStack((prev) => prev.slice(0, -1));
      return true;
    }
    // If inside search results, return to cached Home Port View without re-fetching
    if (searchRef.current?.handleBackFromSearch()) {
      return true;
    }
    return false;
  }, [isLoggedIn, overlayStack.length]);

  useEffect(() => {
    const sub = BackHandler.addEventListener("hardwareBackPress", () => {
      return goBack();
    });
    return () => sub.remove();
  }, [goBack]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      Toast.show({
        type: "error",
        text1: "Session expired",
        text2: "Please sign in again.",
      });
      setOverlayStack([]);
      setIsLoggedIn(false);
    });

    (async () => {
      const [url, token, user, mode] = await Promise.all([
        loadServerUrl(),
        loadToken(),
        loadUsername(),
        loadThemeMode(),
      ]);
      setServerUrl(url);
      setCachedBaseUrl(url);
      setUsername(user);
      setThemeMode(mode);
      if (token) {
        setIsLoggedIn(true);
        setStatusRefreshKey((k) => k + 1);
      }
      setBooting(false);
    })();

    return () => setUnauthorizedHandler(null);
  }, []);

  async function handleLogout() {
    await logout();
    await clearToken();
    Toast.show({ type: "info", text1: "Logged out" });
    setOverlayStack([]);
    setIsLoggedIn(false);
  }

  return (
    <ErrorBoundary>
      <SafeAreaProvider>
        <SafeAreaView style={{ flex: 1, backgroundColor: theme.bg }}>
          <StatusBar style={themeMode === "dark" ? "light" : "dark"} />
          {booting ? (
            <View style={{ flex: 1, justifyContent: "center", alignItems: "center" }}>
              <ActivityIndicator size="large" color={theme.primary} />
            </View>
          ) : !isLoggedIn ? (
            <LoginScreen
              initialServerUrl={serverUrl}
              initialUsername={username}
              theme={theme}
              onLoginSuccess={(savedUrl, loggedUser) => {
                setServerUrl(savedUrl);
                setUsername(loggedUser);
                setOverlayStack([]);
                setIsLoggedIn(true);
                setStatusRefreshKey((k) => k + 1);
              }}
            />
          ) : (
            <View style={{ flex: 1 }}>
              {/* Keep SearchScreen mounted so Back NEVER loses state or re-fetches API! */}
              <View style={{ flex: 1, display: topOverlay ? "none" : "flex" }}>
                <SearchScreen
                  ref={searchRef}
                  theme={theme}
                  statusRefreshKey={statusRefreshKey}
                  onSelectOnu={(match) => pushOverlay({ name: "details", match })}
                  onOpenSettings={() => pushOverlay({ name: "settings" })}
                  onOpenNotes={() => pushOverlay({ name: "notes" })}
                />
              </View>

              {topOverlay?.name === "details" && (
                <OnuDetailsScreen
                  match={topOverlay.match}
                  theme={theme}
                  onBack={goBack}
                  onActionCompleted={(oltShort, ponPort) =>
                    searchRef.current?.invalidateAfterAction(oltShort, ponPort)
                  }
                />
              )}

              {topOverlay?.name === "notes" && (
                <NotesScreen theme={theme} onBack={goBack} />
              )}

              {topOverlay?.name === "settings" && (
                <SettingsScreen
                  serverUrl={serverUrl}
                  username={username}
                  theme={theme}
                  onServerUrlSaved={(newUrl) => {
                    setServerUrl(newUrl);
                    setStatusRefreshKey((k) => k + 1);
                  }}
                  onThemeChanged={setThemeMode}
                  onLogout={handleLogout}
                  onBack={goBack}
                />
              )}
            </View>
          )}
          <Toast topOffset={54} />
        </SafeAreaView>
      </SafeAreaProvider>
    </ErrorBoundary>
  );
}
