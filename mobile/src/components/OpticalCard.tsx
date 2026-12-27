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
      <View style={styles.titleRow}>
        <Ionicons name="pulse" size={18} color={health.color} />
        <Text style={[styles.title, { color: health.color }]}>RX OPTICAL LEVEL</Text>
      </View>
      <Text style={[styles.reading, { color: health.color }]}>
        {rxOpticalLevel || "Not reported"}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 16,
    borderWidth: 1.5,
    paddingHorizontal: 16,
    paddingVertical: 14,
    gap: 6,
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
  reading: {
    fontSize: 30,
    fontWeight: "800",
    letterSpacing: -0.5,
  },
});
