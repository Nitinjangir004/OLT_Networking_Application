import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { getSignalHealth, type AppTheme } from "../theme";
import type { OnuMatch } from "../types";

interface Props {
  items: OnuMatch[];
  theme: AppTheme;
  onPressOnu: (item: OnuMatch) => void;
  onPressNotes: (item: OnuMatch) => void;
  maxVisible?: number;
  onShowMore?: () => void;
  emptyText?: string;
}

function formatShortRx(rxText: string | undefined, rxDbm: number | null): string {
  if (rxDbm !== null && !Number.isNaN(rxDbm)) {
    return `${rxDbm.toFixed(2)}`;
  }
  if (!rxText || rxText.toLowerCase() === "not reported") return "—";
  return rxText.replace(/\(dBm\)/i, "").trim();
}

export function OnuTable({
  items,
  theme,
  onPressOnu,
  onPressNotes,
  maxVisible,
  onShowMore,
  emptyText = "No ONUs found.",
}: Props) {
  const visible = maxVisible && items.length > maxVisible ? items.slice(0, maxVisible) : items;
  const remaining = maxVisible ? Math.max(0, items.length - visible.length) : 0;

  return (
    <View style={[styles.wrapper, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      {/* Table Header matching hand-drawn diagram: ONUID | Status | Description | RX Level */}
      <View style={[styles.headerRow, { backgroundColor: theme.surfaceAlt, borderBottomColor: theme.border }]}>
        <Text style={[styles.th, styles.colId, { color: theme.textMuted }]}>ONU ID</Text>
        <Text style={[styles.th, styles.colStatus, { color: theme.textMuted }]}>Status</Text>
        <Text style={[styles.th, styles.colDesc, { color: theme.textMuted }]}>Description</Text>
        <Text style={[styles.th, styles.colRx, { color: theme.textMuted, textAlign: "right" }]}>RX</Text>
      </View>

      {visible.length === 0 ? (
        <View style={styles.emptyBox}>
          <Text style={{ color: theme.textMuted, fontSize: 13 }}>{emptyText}</Text>
        </View>
      ) : (
        visible.map((item, idx) => {
          const isOnline = item.status.trim().toLowerCase() === "online";
          const statusColor = isOnline ? theme.success : theme.danger;
          const health = getSignalHealth(item.rx_dbm, theme);
          const isLast = idx === visible.length - 1 && remaining === 0;
          const noteCount = item.note_count || 0;

          return (
            <View
              key={`${item.olt_short}-${item.onu_id}-${idx}`}
              style={[
                styles.rowContainer,
                !isLast && { borderBottomWidth: 1, borderBottomColor: theme.border },
              ]}
            >
              <TouchableOpacity
                onPress={() => onPressOnu(item)}
                activeOpacity={0.7}
                style={styles.dataRow}
              >
                <Text style={[styles.cell, styles.colId, { color: theme.text, fontWeight: "700" }]}>
                  {item.onu_id}
                </Text>
                <Text style={[styles.cell, styles.colStatus, { color: statusColor, fontWeight: "700" }]}>
                  {item.status || "?"}
                </Text>
                <Text style={[styles.cell, styles.colDesc, { color: theme.text }]}>
                  {item.description}
                </Text>
                <Text
                  style={[
                    styles.cell,
                    styles.colRx,
                    { color: item.rx_dbm !== null ? health.color : theme.textMuted, fontWeight: "700", textAlign: "right" },
                  ]}
                >
                  {formatShortRx(item.rx_optical_level, item.rx_dbm)}
                </Text>
              </TouchableOpacity>

              <View style={styles.rowActions}>
                <TouchableOpacity
                  onPress={() => onPressNotes(item)}
                  style={[
                    styles.actionChip,
                    {
                      backgroundColor: noteCount > 0 ? theme.warningBg : theme.surfaceAlt,
                      borderColor: noteCount > 0 ? theme.warning : theme.border,
                    },
                  ]}
                >
                  <Ionicons
                    name={noteCount > 0 ? "document-text" : "document-text-outline"}
                    size={13}
                    color={noteCount > 0 ? theme.warning : theme.textMuted}
                  />
                  <Text
                    style={{
                      fontSize: 11,
                      fontWeight: "700",
                      color: noteCount > 0 ? theme.warning : theme.textMuted,
                    }}
                  >
                    {noteCount > 0 ? `Notes (${noteCount})` : "Add Note"}
                  </Text>
                </TouchableOpacity>

                <TouchableOpacity
                  onPress={() => onPressOnu(item)}
                  style={[
                    styles.actionChip,
                    { backgroundColor: theme.surfaceAlt, borderColor: theme.border },
                  ]}
                >
                  <Text style={{ fontSize: 11, fontWeight: "700", color: theme.primary }}>
                    Details
                  </Text>
                  <Ionicons name="chevron-forward" size={13} color={theme.primary} />
                </TouchableOpacity>
              </View>
            </View>
          );
        })
      )}

      {remaining > 0 && onShowMore && (
        <TouchableOpacity
          onPress={onShowMore}
          style={[styles.showMoreBtn, { borderTopColor: theme.border, backgroundColor: theme.surfaceAlt }]}
        >
          <Text style={{ color: theme.primary, fontSize: 13, fontWeight: "700" }}>
            Show more ({remaining} more)
          </Text>
        </TouchableOpacity>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  wrapper: {
    borderRadius: 14,
    borderWidth: 1,
    overflow: "hidden",
  },
  headerRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 10,
    paddingVertical: 9,
    borderBottomWidth: 1,
    gap: 6,
  },
  th: {
    fontSize: 11,
    fontWeight: "800",
    textTransform: "uppercase",
    letterSpacing: 0.3,
  },
  rowContainer: {
    paddingHorizontal: 10,
    paddingVertical: 9,
    gap: 6,
  },
  dataRow: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 6,
  },
  cell: {
    fontSize: 12,
    lineHeight: 16,
  },
  colId: {
    width: "24%",
  },
  colStatus: {
    width: "16%",
  },
  colDesc: {
    flex: 1,
  },
  colRx: {
    width: "16%",
  },
  rowActions: {
    flexDirection: "row",
    justifyContent: "flex-end",
    gap: 8,
  },
  actionChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 999,
    borderWidth: 1,
  },
  emptyBox: {
    padding: 18,
    alignItems: "center",
  },
  showMoreBtn: {
    borderTopWidth: 1,
    paddingVertical: 10,
    alignItems: "center",
  },
});
