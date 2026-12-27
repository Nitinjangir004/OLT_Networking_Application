import React, { useCallback, useEffect, useState } from "react";
import { ActivityIndicator, BackHandler, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { StatusBar } from "expo-status-bar";
import Toast from "react-native-toast-message";
import { ErrorBoundary } from "./src/components/ErrorBoundary";
import { LoginScreen } from "./src/screens/LoginScreen";
import { NotesScreen } from "./src/screens/NotesScreen";
import { OnuDetailsScreen } from "./src/screens/OnuDetailsScreen";
import { SearchScreen } from "./src/screens/SearchScreen";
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

type Screen =
  | { name: "login" }
  | { name: "search" }
  | { name: "details"; match: OnuMatch }
  | { name: "notes" }
  | { name: "settings" };

export default function App() {
  const [booting, setBooting] = useState(true);
  const [serverUrl, setServerUrl] = useState(DEFAULT_SERVER_URL);
  const [username, setUsername] = useState("");
  const [themeMode, setThemeMode] = useState<ThemeMode>("light");
  const [stack, setStack] = useState<Screen[]>([{ name: "login" }]);
  const [statusRefreshKey, setStatusRefreshKey] = useState(0);

  const theme = getTheme(themeMode);
  const currentScreen = stack[stack.length - 1] ?? { name: "login" };

  const navigate = useCallback((next: Screen) => {
    setStack((prev) => [...prev, next]);
  }, []);

  const resetTo = useCallback((next: Screen) => {
    setStack([next]);
  }, []);

  const goBack = useCallback((): boolean => {
    if (stack.length > 1) {
      setStack((prev) => prev.slice(0, -1));
      return true;
    }
    return false;
  }, [stack.length]);

  // Handle Android hardware / gesture back button inside the app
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
      resetTo({ name: "login" });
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
      resetTo(token ? { name: "search" } : { name: "login" });
      setBooting(false);
    })();

    return () => setUnauthorizedHandler(null);
  }, [resetTo]);

  async function handleLogout() {
    await logout();
    await clearToken();
    Toast.show({ type: "info", text1: "Logged out" });
    resetTo({ name: "login" });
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
          ) : currentScreen.name === "login" ? (
            <LoginScreen
              initialServerUrl={serverUrl}
              initialUsername={username}
              theme={theme}
              onLoginSuccess={(savedUrl, loggedUser) => {
                setServerUrl(savedUrl);
                setUsername(loggedUser);
                setStatusRefreshKey((k) => k + 1);
                resetTo({ name: "search" });
              }}
            />
          ) : currentScreen.name === "details" ? (
            <OnuDetailsScreen
              match={currentScreen.match}
              theme={theme}
              onBack={goBack}
            />
          ) : currentScreen.name === "notes" ? (
            <NotesScreen theme={theme} onBack={goBack} />
          ) : currentScreen.name === "settings" ? (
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
          ) : (
            <SearchScreen
              theme={theme}
              statusRefreshKey={statusRefreshKey}
              onSelectOnu={(match) => navigate({ name: "details", match })}
              onOpenSettings={() => navigate({ name: "settings" })}
              onOpenNotes={() => navigate({ name: "notes" })}
            />
          )}
          <Toast topOffset={54} />
        </SafeAreaView>
      </SafeAreaProvider>
    </ErrorBoundary>
  );
}
