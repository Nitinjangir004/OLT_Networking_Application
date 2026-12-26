import React from "react";
import { StyleSheet, Text, View } from "react-native";
import type { AppTheme } from "../theme";
import type { WanEntry } from "../types";

interface Props {
  entries: WanEntry[];
  theme: AppTheme;
}

export function WanBindCard({ entries, theme }: Props) {
  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <Text style={[styles.sectionTitle, { color: theme.text }]}>WAN Service Mode & Bind</Text>
      {entries.length === 0 ? (
        <Text style={{ color: theme.textMuted, fontSize: 14 }}>No WAN service/bind details found.</Text>
      ) : (
        entries.map((wan, idx) => {
          const bindItems = wan.bind
            ? wan.bind.split(",").map((b) => b.trim()).filter(Boolean)
            : [];
          return (
            <View
              key={`${wan.index}-${idx}`}
              style={[styles.subCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <Text style={[styles.subTitle, { color: theme.text }]}>WAN #{wan.index || idx + 1}</Text>
              <View style={styles.row}>
                <Text style={[styles.label, { color: theme.textMuted }]}>Service Mode:</Text>
                <Text style={[styles.value, { color: theme.text }]}>
                  {wan.service_mode || "(none)"}
                </Text>
              </View>
              <View style={styles.bindWrap}>
                <Text style={[styles.label, { color: theme.textMuted }]}>Bind (Port Binding):</Text>
                {bindItems.length === 0 ? (
                  <Text style={[styles.value, { color: theme.textMuted }]}>
                    (none / not configured)
                  </Text>
                ) : (
                  <View style={styles.chips}>
                    {bindItems.map((chip) => (
                      <View
                        key={chip}
                        style={[styles.chip, { backgroundColor: theme.surface, borderColor: theme.border }]}
                      >
                        <Text style={[styles.chipText, { color: theme.text }]}>{chip}</Text>
                      </View>
                    ))}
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
    gap: 8,
  },
  subTitle: {
    fontSize: 13,
    fontWeight: "700",
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  label: {
    fontSize: 12,
    fontWeight: "600",
  },
  value: {
    fontSize: 13,
    fontWeight: "700",
  },
  bindWrap: {
    gap: 6,
  },
  chips: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 6,
  },
  chip: {
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 10,
    paddingVertical: 4,
  },
  chipText: {
    fontSize: 12,
    fontWeight: "600",
  },
});
