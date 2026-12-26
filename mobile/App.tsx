import React, { useEffect, useState } from "react";
import { ActivityIndicator, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";
import { StatusBar } from "expo-status-bar";
import Toast from "react-native-toast-message";
import { ErrorBoundary } from "./src/components/ErrorBoundary";
import { LoginScreen } from "./src/screens/LoginScreen";
import { OnuDetailsScreen } from "./src/screens/OnuDetailsScreen";
import { SearchScreen } from "./src/screens/SearchScreen";
import { SettingsScreen } from "./src/screens/SettingsScreen";
import { logout, setCachedBaseUrl, setUnauthorizedHandler } from "./src/services/api";
import { initNotifications } from "./src/services/notifications";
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
  | { name: "settings" };

export default function App() {
  const [booting, setBooting] = useState(true);
  const [serverUrl, setServerUrl] = useState(DEFAULT_SERVER_URL);
  const [username, setUsername] = useState("");
  const [themeMode, setThemeMode] = useState<ThemeMode>("light");
  const [screen, setScreen] = useState<Screen>({ name: "login" });
  const [statusRefreshKey, setStatusRefreshKey] = useState(0);

  const theme = getTheme(themeMode);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      Toast.show({
        type: "error",
        text1: "Session expired",
        text2: "Please sign in again.",
      });
      setScreen({ name: "login" });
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
      setScreen(token ? { name: "search" } : { name: "login" });
      await initNotifications();
      setBooting(false);
    })();

    return () => setUnauthorizedHandler(null);
  }, []);

  async function handleLogout() {
    await logout();
    await clearToken();
    Toast.show({ type: "info", text1: "Logged out" });
    setScreen({ name: "login" });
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
          ) : screen.name === "login" ? (
            <LoginScreen
              initialServerUrl={serverUrl}
              initialUsername={username}
              theme={theme}
              onLoginSuccess={(savedUrl, loggedUser) => {
                setServerUrl(savedUrl);
                setUsername(loggedUser);
                setStatusRefreshKey((k) => k + 1);
                setScreen({ name: "search" });
              }}
            />
          ) : screen.name === "details" ? (
            <OnuDetailsScreen
              match={screen.match}
              theme={theme}
              onBack={() => setScreen({ name: "search" })}
            />
          ) : screen.name === "settings" ? (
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
              onBack={() => setScreen({ name: "search" })}
            />
          ) : (
            <SearchScreen
              theme={theme}
              statusRefreshKey={statusRefreshKey}
              onSelectOnu={(match) => setScreen({ name: "details", match })}
              onOpenSettings={() => setScreen({ name: "settings" })}
            />
          )}
          <Toast />
        </SafeAreaView>
      </SafeAreaProvider>
    </ErrorBoundary>
  );
}
