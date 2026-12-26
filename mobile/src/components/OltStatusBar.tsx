import React from "react";
import { ActivityIndicator, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";
import type { OltStatus } from "../types";

interface Props {
  olts: OltStatus[];
  loading: boolean;
  onReconnect: () => void;
  theme: AppTheme;
}

export function OltStatusBar({ olts, loading, onReconnect, theme }: Props) {
  return (
    <View style={[styles.container, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <View style={styles.pills}>
        {olts.length === 0 ? (
          <Text style={{ color: theme.textMuted, fontSize: 13 }}>No OLTs configured</Text>
        ) : (
          olts.map((olt) => {
            const bg = olt.connected ? theme.successBg : theme.dangerBg;
            const fg = olt.connected ? theme.success : theme.danger;
            return (
              <View key={olt.olt_short} style={[styles.pill, { backgroundColor: bg }]}>
                <View style={[styles.dot, { backgroundColor: fg }]} />
                <Text style={[styles.pillText, { color: fg }]}>
                  OLT {olt.olt_short}
                </Text>
              </View>
            );
          })
        )}
      </View>

      <TouchableOpacity
        onPress={onReconnect}
        disabled={loading}
        style={[styles.refreshBtn, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
        accessibilityLabel="Reconnect OLTs"
      >
        {loading ? (
          <ActivityIndicator size="small" color={theme.primary} />
        ) : (
          <Ionicons name="refresh" size={18} color={theme.primary} />
        )}
        <Text style={[styles.refreshText, { color: theme.primary }]}>Reconnect</Text>
      </TouchableOpacity>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 12,
    borderWidth: 1,
    gap: 8,
  },
  pills: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
    flex: 1,
  },
  pill: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 999,
    gap: 6,
  },
  dot: {
    width: 8,
    height: 8,
    borderRadius: 4,
  },
  pillText: {
    fontSize: 12,
    fontWeight: "700",
  },
  refreshBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 8,
    borderWidth: 1,
  },
  refreshText: {
    fontSize: 12,
    fontWeight: "600",
  },
});
