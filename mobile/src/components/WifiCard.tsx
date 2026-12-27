import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";
import type { WifiEntry } from "../types";
import * as Clipboard from "expo-clipboard";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { useState } from "react";

interface Props {
  entries: WifiEntry[];
  theme: AppTheme;
}

export function WifiCard({ entries, theme }: Props) {
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});

  async function copyValue(label: string, value: string) {
    if (!value) return;
    await Clipboard.setStringAsync(value);
    Haptics.selectionAsync().catch(() => undefined);
    Toast.show({ type: "success", text1: `${label} copied`, visibilityTime: 1800 });
  }

  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <Text style={[styles.sectionTitle, { color: theme.text }]}>
        Wi-Fi SSID Configuration ({entries.length})
      </Text>
      {entries.length === 0 ? (
        <Text style={{ color: theme.textMuted, fontSize: 14 }}>No Wi-Fi SSID details found.</Text>
      ) : (
        entries.map((wifi, idx) => {
          const key = `${wifi.ssid}-${idx}`;
          const isShown = !!revealed[key];
          const bandLabel = wifi.band || "";
          return (
            <View
              key={key}
              style={[styles.subCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <View style={styles.ssidBadgeRow}>
                <View style={styles.ssidLeft}>
                  <Ionicons name="wifi" size={15} color={theme.primary} />
                  <Text style={[styles.ssidLabel, { color: theme.primary }]}>
                    {wifi.ssid || `SSID${idx + 1}`}
                  </Text>
                </View>
                {!!bandLabel && (
                  <View
                    style={[
                      styles.bandPill,
                      {
                        backgroundColor:
                          bandLabel === "5GHz" ? theme.primary : theme.successBg,
                      },
                    ]}
                  >
                    <Text
                      style={{
                        fontSize: 11,
                        fontWeight: "800",
                        color: bandLabel === "5GHz" ? "#FFFFFF" : theme.success,
                      }}
                    >
                      {bandLabel}
                    </Text>
                  </View>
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
                  <Text style={[styles.value, { color: theme.text }]} selectable={isShown}>
                    {wifi.shared_key ? (isShown ? wifi.shared_key : "••••••••••") : "(empty/hidden)"}
                  </Text>
                </View>
                {!!wifi.shared_key && (
                  <View style={styles.actions}>
                    <TouchableOpacity
                      onPress={() => setRevealed((prev) => ({ ...prev, [key]: !prev[key] }))}
                      style={styles.iconBtn}
                    >
                      <Ionicons
                        name={isShown ? "eye-off-outline" : "eye-outline"}
                        size={18}
                        color={theme.textMuted}
                      />
                    </TouchableOpacity>
                    <TouchableOpacity
                      onPress={() => copyValue("Wi-Fi Shared Key", wifi.shared_key)}
                      style={styles.iconBtn}
                    >
                      <Ionicons name="copy-outline" size={18} color={theme.primary} />
                    </TouchableOpacity>
                  </View>
                )}
              </View>
            </View>
          );
        })
      )}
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
  },
  ssidLabel: {
    fontSize: 13,
    fontWeight: "700",
  },
  bandPill: {
    paddingHorizontal: 9,
    paddingVertical: 3,
    borderRadius: 999,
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
    fontWeight: "600",
  },
  actions: {
    flexDirection: "row",
    gap: 4,
  },
  iconBtn: {
    padding: 6,
  },
});
