import React from "react";
import { StyleSheet, Text, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { getSignalHealth, type AppTheme } from "../theme";

interface Props {
  rxOpticalLevel: string;
  rxDbm: number | null;
  theme: AppTheme;
}

export function OpticalCard({ rxOpticalLevel, rxDbm, theme }: Props) {
  const health = getSignalHealth(rxDbm, theme);

  return (
    <View style={[styles.card, { backgroundColor: health.bg, borderColor: health.color }]}>
      <View style={styles.header}>
        <View style={styles.titleRow}>
          <Ionicons name="pulse" size={18} color={health.color} />
          <Text style={[styles.title, { color: health.color }]}>RX OPTICAL LEVEL</Text>
        </View>
        <View style={[styles.healthPill, { backgroundColor: theme.surface }]}>
          <Text style={[styles.healthText, { color: health.color }]}>{health.label}</Text>
        </View>
      </View>

      <Text style={[styles.reading, { color: health.color }]}>
        {rxOpticalLevel || "Not reported"}
      </Text>
      <Text style={[styles.legend, { color: theme.textMuted }]}>
        Good &gt; -24 dBm • Warning -24 to -27 dBm • Weak &lt; -27 dBm
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 16,
    borderWidth: 1.5,
    padding: 16,
    gap: 8,
  },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  titleRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  title: {
    fontSize: 12,
    fontWeight: "800",
    letterSpacing: 0.6,
  },
  healthPill: {
    paddingHorizontal: 10,
    paddingVertical: 3,
    borderRadius: 999,
  },
  healthText: {
    fontSize: 12,
    fontWeight: "700",
  },
  reading: {
    fontSize: 30,
    fontWeight: "800",
    letterSpacing: -0.5,
  },
  legend: {
    fontSize: 11,
  },
});
