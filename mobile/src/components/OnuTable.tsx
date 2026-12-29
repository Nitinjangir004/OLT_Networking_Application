import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { getSignalHealth, type AppTheme } from "../theme";
import type { OnuMatch } from "../types";

export type OnuMetricMode = "none" | "rx" | "wan";

interface Props {
  items: OnuMatch[];
  theme: AppTheme;
  metricMode: OnuMetricMode;
  onPressOnu: (item: OnuMatch) => void;
  maxVisible?: number;
  onShowMore?: () => void;
  emptyText?: string;
}

export function formatShortOnuId(onuId: string, shortId?: string): string {
  if (shortId) return shortId;
  return (onuId || "").replace(/^GPON\s*\d+\//i, "").trim();
}

export function isOnuDeactivated(item: {
  status?: string;
  activate_href?: string | null;
  can_activate?: boolean;
}): boolean {
  if (item.can_activate || item.activate_href) return true;
  return /deactiv|disable/i.test(item.status || "");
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
  metricMode,
  onPressOnu,
  maxVisible,
  onShowMore,
  emptyText = "No ONUs found.",
}: Props) {
  const showRx = metricMode === "rx";
  const showWan = metricMode === "wan";
  const showMetric = showRx || showWan;
  const visible = maxVisible && items.length > maxVisible ? items.slice(0, maxVisible) : items;
  const remaining = maxVisible ? Math.max(0, items.length - visible.length) : 0;

  return (
    <View style={[styles.wrapper, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <View
        style={[
          styles.headerRow,
          { backgroundColor: theme.surfaceAlt, borderBottomColor: theme.border },
        ]}
      >
        <Text style={[styles.th, styles.colId, { color: theme.textMuted }]}>ID</Text>
        <Text style={[styles.th, styles.colStatus, { color: theme.textMuted }]}>Status</Text>
        <Text style={[styles.th, styles.colDesc, { color: theme.textMuted }]}>Description</Text>
        {showMetric && (
          <Text style={[styles.th, showWan ? styles.colWan : styles.colRx, { color: theme.textMuted, textAlign: "right" }]}>
            {showWan ? "WAN" : "RX"}
          </Text>
        )}
      </View>

      {visible.length === 0 ? (
        <View style={styles.emptyBox}>
          <Text style={{ color: theme.textMuted, fontSize: 13 }}>{emptyText}</Text>
        </View>
      ) : (
        visible.map((item, idx) => {
          const isOnline = item.status.trim().toLowerCase() === "online";
          const deactivated = isOnuDeactivated(item);
          const statusColor = deactivated ? theme.warning : isOnline ? theme.success : theme.danger;
          const health = getSignalHealth(item.rx_dbm, theme);
          const isLast = idx === visible.length - 1 && remaining === 0;

          return (
            <TouchableOpacity
              key={`${item.olt_short}-${item.onu_id}-${idx}`}
              onPress={() => onPressOnu(item)}
              activeOpacity={0.7}
              style={[
                styles.dataRow,
                !isLast && { borderBottomWidth: 1, borderBottomColor: theme.border },
              ]}
            >
              <Text style={[styles.cell, styles.colId, { color: theme.text, fontWeight: "600" }]}>
                {formatShortOnuId(item.onu_id, item.short_id)}
              </Text>
              <Text style={[styles.cell, styles.colStatus, { color: statusColor, fontWeight: "700" }]}>
                {item.status || "?"}
              </Text>
              <Text style={[styles.cell, styles.colDesc, { color: theme.text, fontWeight: "800" }]}>
                {item.description}
              </Text>
              {(showMetric || deactivated) && (
                <View style={showWan ? styles.wanCellWrap : showRx ? styles.rxCellWrap : styles.deactOnlyWrap}>
                  {deactivated && (
                    <Ionicons
                      name="pause-circle"
                      size={20}
                      color={theme.warning}
                      accessibilityLabel="Deactivated ONU"
                    />
                  )}
                  {showRx && (
                    <Text
                      style={[
                        styles.cell,
                        {
                          color: item.rx_dbm !== null ? health.color : theme.textMuted,
                          fontWeight: "700",
                          textAlign: "right",
                        },
                      ]}
                    >
                      {formatShortRx(item.rx_optical_level, item.rx_dbm)}
                    </Text>
                  )}
                  {showWan && (() => {
                    const ws = (item.wan_status || "").trim();
                    const low = ws.toLowerCase();
                    const isConn = low === "connected";
                    const isDisc = low.includes("disconnect") || low === "none";
                    const label = isConn ? "Conn." : low.includes("disconnect") ? "Disc." : ws || "—";
                    const fg = isConn ? theme.success : isDisc ? theme.danger : theme.textMuted;
                    return (
                      <Text
                        style={[
                          styles.cell,
                          { color: fg, fontWeight: "800", textAlign: "right" },
                        ]}
                        numberOfLines={1}
                      >
                        {label}
                      </Text>
                    );
                  })()}
                </View>
              )}
            </TouchableOpacity>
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
  dataRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 10,
    paddingVertical: 11,
    gap: 6,
  },
  cell: {
    fontSize: 13,
    lineHeight: 17,
  },
  colId: {
    width: "14%",
  },
  colStatus: {
    width: "16%",
  },
  colDesc: {
    flex: 1,
  },
  descCell: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
  },
  colRx: {
    width: "22%",
  },
  colWan: {
    width: "22%",
  },
  rxCellWrap: {
    width: "22%",
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "flex-end",
    gap: 5,
  },
  wanCellWrap: {
    width: "22%",
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "flex-end",
    gap: 5,
  },
  deactOnlyWrap: {
    alignItems: "center",
    justifyContent: "flex-end",
    marginLeft: 4,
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
