import React, { useEffect, useState } from "react";
import {
  ActivityIndicator,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { extractApiError, getOltStatus, reconnectOlts, setCachedBaseUrl } from "../services/api";
import { saveServerUrl, saveThemeMode } from "../services/storage";
import type { AppTheme } from "../theme";
import type { OltStatus, ThemeMode } from "../types";

interface Props {
  serverUrl: string;
  username: string;
  theme: AppTheme;
  onServerUrlSaved: (newUrl: string) => void;
  onThemeChanged: (mode: ThemeMode) => void;
  onLogout: () => void;
  onBack: () => void;
}

export function SettingsScreen({
  serverUrl,
  username,
  theme,
  onServerUrlSaved,
  onThemeChanged,
  onLogout,
  onBack,
}: Props) {
  const [urlInput, setUrlInput] = useState(serverUrl);
  const [olts, setOlts] = useState<OltStatus[]>([]);
  const [loading, setLoading] = useState(false);

  async function refreshDiagnostics(reconnect = false) {
    setLoading(true);
    try {
      const data = reconnect ? await reconnectOlts() : await getOltStatus();
      setOlts(data.olts);
      if (reconnect) {
        Toast.show({ type: "success", text1: "OLT diagnostics refreshed" });
      }
    } catch (err) {
      Toast.show({ type: "error", text1: "Diagnostics failed", text2: extractApiError(err) });
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refreshDiagnostics(false);
  }, []);

  async function handleSaveServer() {
    const cleaned = urlInput.trim().replace(/\/+$/, "");
    if (!/^https?:\/\//i.test(cleaned)) {
      Toast.show({ type: "error", text1: "Invalid URL", text2: "Must start with http:// or https://" });
      return;
    }
    await saveServerUrl(cleaned);
    setCachedBaseUrl(cleaned);
    onServerUrlSaved(cleaned);
    Toast.show({ type: "success", text1: "Server URL saved" });
  }

  async function toggleDarkMode(enabled: boolean) {
    const next: ThemeMode = enabled ? "dark" : "light";
    await saveThemeMode(next);
    onThemeChanged(next);
  }

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      <View style={styles.topBar}>
        <TouchableOpacity
          onPress={onBack}
          style={[styles.backBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
        >
          <Ionicons name="arrow-back" size={20} color={theme.text} />
        </TouchableOpacity>
        <Text style={[styles.title, { color: theme.text }]}>Settings</Text>
      </View>

      <ScrollView contentContainerStyle={styles.scroll}>
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <Text style={[styles.sectionTitle, { color: theme.text }]}>Python API Server</Text>
          <TextInput
            value={urlInput}
            onChangeText={setUrlInput}
            placeholder="https://hadlee-gallooned-miley.ngrok-free.app"
            placeholderTextColor={theme.textMuted}
            autoCapitalize="none"
            autoCorrect={false}
            spellCheck={false}
            keyboardType="url"
            style={[
              styles.input,
              { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
            ]}
          />
          <TouchableOpacity
            onPress={handleSaveServer}
            style={[styles.primaryBtn, { backgroundColor: theme.primary }]}
          >
            <Text style={styles.primaryBtnText}>Save Server URL</Text>
          </TouchableOpacity>
        </View>

        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.rowBetween}>
            <Text style={[styles.sectionTitle, { color: theme.text }]}>OLT Diagnostics</Text>
            <TouchableOpacity onPress={() => refreshDiagnostics(true)} disabled={loading}>
              {loading ? (
                <ActivityIndicator size="small" color={theme.primary} />
              ) : (
                <Text style={{ color: theme.primary, fontWeight: "700", fontSize: 13 }}>
                  Reconnect
                </Text>
              )}
            </TouchableOpacity>
          </View>
          {olts.map((olt) => (
            <View
              key={olt.olt_short}
              style={[styles.diagRow, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <View style={styles.rowBetween}>
                <Text style={[styles.diagTitle, { color: theme.text }]}>
                  OLT {olt.olt_short} ({olt.configured_origin})
                </Text>
                <Text
                  style={{
                    fontSize: 12,
                    fontWeight: "700",
                    color: olt.connected ? theme.success : theme.danger,
                  }}
                >
                  {olt.connected ? "Connected" : "Offline"}
                </Text>
              </View>
              {olt.response_time_ms !== null && (
                <Text style={{ fontSize: 12, color: theme.textMuted }}>
                  Response time: {olt.response_time_ms} ms
                </Text>
              )}
              {olt.error && (
                <Text style={{ fontSize: 12, color: theme.danger }}>{olt.error}</Text>
              )}
            </View>
          ))}
        </View>

        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.rowBetween}>
            <Text style={[styles.sectionTitle, { color: theme.text }]}>Dark Mode</Text>
            <Switch value={theme.mode === "dark"} onValueChange={toggleDarkMode} />
          </View>
        </View>

        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <Text style={{ color: theme.textMuted, fontSize: 13 }}>
            Signed in as <Text style={{ color: theme.text, fontWeight: "700" }}>{username || "user"}</Text>
          </Text>
          <TouchableOpacity
            onPress={onLogout}
            style={[styles.logoutBtn, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}
          >
            <Ionicons name="log-out-outline" size={18} color={theme.danger} />
            <Text style={{ color: theme.danger, fontWeight: "700", fontSize: 15 }}>Logout</Text>
          </TouchableOpacity>
        </View>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingTop: 12,
  },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 16,
    paddingBottom: 10,
    gap: 10,
  },
  backBtn: {
    width: 38,
    height: 38,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  title: {
    fontSize: 20,
    fontWeight: "800",
  },
  scroll: {
    paddingHorizontal: 16,
    paddingBottom: 32,
    gap: 12,
  },
  card: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 10,
  },
  sectionTitle: {
    fontSize: 15,
    fontWeight: "800",
  },
  rowBetween: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  input: {
    height: 44,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 14,
  },
  primaryBtn: {
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
  primaryBtnText: {
    color: "#FFFFFF",
    fontWeight: "700",
    fontSize: 14,
  },
  diagRow: {
    borderRadius: 10,
    borderWidth: 1,
    padding: 10,
    gap: 4,
  },
  diagTitle: {
    fontSize: 12,
    fontWeight: "700",
    flex: 1,
  },
  logoutBtn: {
    height: 44,
    borderRadius: 10,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
});
