import React, { useState } from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import * as Clipboard from "expo-clipboard";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";
import type { WanEntry } from "../types";

interface Props {
  entries: WanEntry[];
  theme: AppTheme;
}

export function WanCard({ entries, theme }: Props) {
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});

  async function copyValue(label: string, value: string) {
    if (!value) return;
    await Clipboard.setStringAsync(value);
    Haptics.selectionAsync().catch(() => undefined);
    Toast.show({ type: "success", text1: `${label} copied`, visibilityTime: 1800 });
  }

  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <Text style={[styles.sectionTitle, { color: theme.text }]}>WAN Configuration</Text>
      {entries.length === 0 ? (
        <Text style={{ color: theme.textMuted, fontSize: 14 }}>No WAN entries found.</Text>
      ) : (
        entries.map((wan, idx) => {
          const key = `${wan.index}-${idx}`;
          const isConnected = wan.status.toLowerCase() === "connected";
          const isShown = !!revealed[key];
          return (
            <View
              key={key}
              style={[styles.subCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <View style={styles.subHeader}>
                <Text style={[styles.subTitle, { color: theme.text }]}>WAN #{wan.index || idx + 1}</Text>
                <View
                  style={[
                    styles.statusPill,
                    { backgroundColor: isConnected ? theme.successBg : theme.warningBg },
                  ]}
                >
                  <Text
                    style={{
                      fontSize: 11,
                      fontWeight: "700",
                      color: isConnected ? theme.success : theme.warning,
                    }}
                  >
                    {wan.status || "Not reported"}
                  </Text>
                </View>
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE UserName</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable>
                    {wan.username || "(none)"}
                  </Text>
                </View>
                {!!wan.username && (
                  <TouchableOpacity
                    onPress={() => copyValue("PPPoE UserName", wan.username)}
                    style={styles.iconBtn}
                  >
                    <Ionicons name="copy-outline" size={18} color={theme.primary} />
                  </TouchableOpacity>
                )}
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE Password</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable={isShown}>
                    {wan.password ? (isShown ? wan.password : "••••••••••") : "(none)"}
                  </Text>
                </View>
                {!!wan.password && (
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
                      onPress={() => copyValue("PPPoE Password", wan.password)}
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
  subHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  subTitle: {
    fontSize: 13,
    fontWeight: "700",
  },
  statusPill: {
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
