import React, { useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import * as Clipboard from "expo-clipboard";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { extractApiError, updateWifiSsid } from "../services/api";
import type { AppTheme } from "../theme";
import type { WifiEntry } from "../types";

interface Props {
  entries: WifiEntry[];
  oltShort: string;
  configHref?: string | null;
  theme: AppTheme;
  onUpdated?: () => void;
}

export function WifiCard({ entries, oltShort, configHref, theme, onUpdated }: Props) {
  const [editing, setEditing] = useState<WifiEntry | null>(null);
  const [draftName, setDraftName] = useState("");
  const [draftKey, setDraftKey] = useState("");
  const [saving, setSaving] = useState(false);

  async function copyValue(label: string, value: string) {
    if (!value) return;
    await Clipboard.setStringAsync(value);
    Haptics.selectionAsync().catch(() => undefined);
    Toast.show({ type: "success", text1: `${label} copied`, visibilityTime: 1800 });
  }

  function openEdit(wifi: WifiEntry) {
    setEditing(wifi);
    setDraftName(wifi.name || "");
    setDraftKey(wifi.shared_key || "");
  }

  async function handleSave() {
    if (!editing || !configHref) return;
    const trimmedName = draftName.trim();
    if (!trimmedName || trimmedName.length > 32) {
      Toast.show({ type: "error", text1: "Invalid Wi-Fi Name", text2: "Use 1–32 characters." });
      return;
    }
    if (draftKey.length > 0 && (draftKey.length < 8 || draftKey.length > 63)) {
      Toast.show({
        type: "error",
        text1: "Invalid Shared Key",
        text2: "Use 8–63 characters (or leave empty).",
      });
      return;
    }

    setSaving(true);
    try {
      const resp = await updateWifiSsid({
        olt_short: oltShort,
        config_href: configHref,
        ssid: editing.ssid,
        ssid_value: editing.ssid_value,
        name: trimmedName,
        shared_key: draftKey,
      });
      setEditing(null);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      Toast.show({
        type: "success",
        text1: "Wi-Fi updated on OLT",
        text2: resp.alert_text || resp.message,
      });
      onUpdated?.();
    } catch (err) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
      Toast.show({
        type: "error",
        text1: "Wi-Fi update failed",
        text2: extractApiError(err),
      });
    } finally {
      setSaving(false);
    }
  }

  // Only display SSIDs with BOTH non-empty Name & Shared Key.
  // Normalize labels & bands: 5G (WIFI0, blue) and 4G (WIFI1, emerald/green).
  const nonEmptyEntries = entries.filter(
    (w) => (w.name || "").trim().length > 0 && (w.shared_key || "").trim().length > 0
  );

  const configuredEntries = nonEmptyEntries.map((w, idx) => {
    const upperSsid = (w.ssid || "").trim().toUpperCase();
    const upperBand = (w.band || "").trim().toUpperCase();

    // If only one Wi-Fi is present, it is always 5G / SSID1(WIFI0)
    if (nonEmptyEntries.length === 1) {
      return {
        ...w,
        ssid: upperSsid.includes("WIFI1") || upperSsid.includes("WIFI0") ? w.ssid : "SSID1(WIFI0)",
        band: "5G",
      };
    }

    // Handle duplicate SSID1(WIFI0) returned by OLT stale selected option: 1st = 5G, 2nd = 4G
    const allSameWifi0 =
      nonEmptyEntries.length === 2 &&
      (nonEmptyEntries[0].ssid || "").trim().toUpperCase() ===
        (nonEmptyEntries[1].ssid || "").trim().toUpperCase() &&
      upperSsid.includes("WIFI0");

    if (allSameWifi0) {
      return {
        ...w,
        ssid: idx === 0 ? "SSID1(WIFI0)" : "SSID1(WIFI1)",
        band: idx === 0 ? "5G" : "4G",
      };
    }

    const is4g =
      upperSsid.includes("WIFI1") ||
      upperBand === "4G" ||
      upperBand === "2.4GHZ" ||
      upperBand.includes("2.4");

    return {
      ...w,
      band: is4g ? "4G" : "5G",
    };
  });

  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <Text style={[styles.sectionTitle, { color: theme.text }]}>
        Wi-Fi SSID Configuration ({configuredEntries.length})
      </Text>
      {configuredEntries.length === 0 ? (
        <Text style={{ color: theme.textMuted, fontSize: 14 }}>
          No configured Wi-Fi SSIDs (with Name & Shared Key) found.
        </Text>
      ) : (
        configuredEntries.map((wifi, idx) => {
          const bandLabel = wifi.band || "";
          return (
            <View
              key={`${wifi.ssid}-${idx}`}
              style={[styles.subCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <View style={styles.ssidBadgeRow}>
                <View style={styles.ssidLeft}>
                  <Ionicons name="wifi" size={15} color={theme.primary} />
                  <Text style={[styles.ssidLabel, { color: theme.primary }]}>
                    {wifi.ssid || `SSID${idx + 1}`}
                  </Text>
                  {!!bandLabel && (
                    <View
                      style={[
                        styles.bandPill,
                        {
                          backgroundColor: bandLabel === "5G" ? theme.primary : "#059669",
                        },
                      ]}
                    >
                      <Text
                        style={{
                          fontSize: 10,
                          fontWeight: "800",
                          color: "#FFFFFF",
                        }}
                      >
                        {bandLabel}
                      </Text>
                    </View>
                  )}
                </View>

                {!!configHref && (
                  <TouchableOpacity
                    onPress={() => openEdit(wifi)}
                    style={[
                      styles.editBtn,
                      { backgroundColor: theme.surface, borderColor: theme.border },
                    ]}
                  >
                    <Ionicons name="create-outline" size={14} color={theme.primary} />
                    <Text style={{ color: theme.primary, fontSize: 11, fontWeight: "700" }}>
                      Edit
                    </Text>
                  </TouchableOpacity>
                )}
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>Name (Wi-Fi Name)</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable>
                    {wifi.name || "(empty)"}
                  </Text>
                </View>
                {!!wifi.name && (
                  <TouchableOpacity
                    onPress={() => copyValue("Wi-Fi Name", wifi.name)}
                    style={styles.iconBtn}
                  >
                    <Ionicons name="copy-outline" size={18} color={theme.primary} />
                  </TouchableOpacity>
                )}
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>Shared Key</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable>
                    {wifi.shared_key || "(empty/hidden)"}
                  </Text>
                </View>
                {!!wifi.shared_key && (
                  <TouchableOpacity
                    onPress={() => copyValue("Wi-Fi Shared Key", wifi.shared_key)}
                    style={styles.iconBtn}
                  >
                    <Ionicons name="copy-outline" size={18} color={theme.primary} />
                  </TouchableOpacity>
                )}
              </View>
            </View>
          );
        })
      )}

      {/* Edit Wi-Fi Name & Shared Key Modal */}
      <Modal
        visible={!!editing}
        transparent
        animationType="fade"
        onRequestClose={() => setEditing(null)}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.modalBackdrop}
        >
          <View style={[styles.modalDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.modalTitle, { color: theme.text }]}>
              Edit {editing?.ssid}
              {editing?.band ? ` (${editing.band})` : ""}
            </Text>

            <View style={{ gap: 5 }}>
              <Text style={[styles.label, { color: theme.textMuted }]}>Wi-Fi Name</Text>
              <TextInput
                value={draftName}
                onChangeText={setDraftName}
                placeholder="Wi-Fi network name"
                placeholderTextColor={theme.textMuted}
                autoCapitalize="none"
                autoCorrect={false}
                maxLength={32}
                style={[
                  styles.input,
                  { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
                ]}
              />
            </View>

            <View style={{ gap: 5 }}>
              <Text style={[styles.label, { color: theme.textMuted }]}>Shared Key (8–63 chars)</Text>
              <TextInput
                value={draftKey}
                onChangeText={setDraftKey}
                placeholder="Wi-Fi password"
                placeholderTextColor={theme.textMuted}
                autoCapitalize="none"
                autoCorrect={false}
                maxLength={63}
                style={[
                  styles.input,
                  { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
                ]}
              />
            </View>

            <View style={styles.modalActions}>
              <TouchableOpacity
                onPress={() => setEditing(null)}
                disabled={saving}
                style={[styles.modalBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleSave}
                disabled={saving}
                style={[styles.modalBtn, { backgroundColor: theme.primary }]}
              >
                {saving ? (
                  <ActivityIndicator size="small" color="#FFFFFF" />
                ) : (
                  <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>Save to OLT</Text>
                )}
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 12,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
  subCard: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
    gap: 10,
  },
  ssidBadgeRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 6,
  },
  ssidLeft: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    flexWrap: "wrap",
  },
  ssidLabel: {
    fontSize: 13,
    fontWeight: "700",
  },
  bandPill: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
  },
  editBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 9,
    paddingVertical: 4,
    borderRadius: 8,
    borderWidth: 1,
  },
  fieldRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  fieldText: {
    flex: 1,
  },
  label: {
    fontSize: 11,
    fontWeight: "600",
    marginBottom: 2,
  },
  value: {
    fontSize: 14,
    fontWeight: "700",
  },
  iconBtn: {
    padding: 6,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 20,
  },
  modalDialog: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 12,
  },
  modalTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
  input: {
    height: 44,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 14,
  },
  modalActions: {
    flexDirection: "row",
    gap: 10,
    marginTop: 4,
  },
  modalBtn: {
    flex: 1,
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
});
