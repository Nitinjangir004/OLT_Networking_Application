import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";
import type { OnuMatch } from "../types";

interface Props {
  item: OnuMatch;
  onPress: (item: OnuMatch) => void;
  theme: AppTheme;
}

export function OnuCard({ item, onPress, theme }: Props) {
  const isOnline = item.status.trim().toLowerCase() === "online";
  const statusColor = isOnline ? theme.success : theme.danger;
  const statusBg = isOnline ? theme.successBg : theme.dangerBg;

  return (
    <TouchableOpacity
      onPress={() => onPress(item)}
      activeOpacity={0.75}
      style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}
    >
      <View style={styles.topRow}>
        <Text style={[styles.name, { color: theme.text }]} numberOfLines={1}>
          {item.display_name}
        </Text>
        <View style={[styles.badge, { backgroundColor: statusBg }]}>
          <Text style={[styles.badgeText, { color: statusColor }]}>{item.status || "Unknown"}</Text>
        </View>
      </View>

      <View style={styles.bottomRow}>
        <Text style={[styles.meta, { color: theme.textMuted }]}>
          {item.pon_port} • {item.onu_id}
        </Text>
        <Ionicons name="chevron-forward" size={18} color={theme.textMuted} />
      </View>
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 14,
    borderWidth: 1,
    padding: 14,
    gap: 8,
  },
  topRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 10,
  },
  name: {
    fontSize: 16,
    fontWeight: "700",
    flex: 1,
  },
  badge: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 999,
  },
  badgeText: {
    fontSize: 12,
    fontWeight: "700",
  },
  bottomRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  meta: {
    fontSize: 13,
    fontWeight: "500",
  },
});
