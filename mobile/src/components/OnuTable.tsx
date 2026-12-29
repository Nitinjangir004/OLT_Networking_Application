import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { getSignalHealth, type AppTheme } from "../theme";
import type { OnuMatch } from "../types";

interface Props {
  items: OnuMatch[];
  theme: AppTheme;
  showRx: boolean;
  showWan: boolean;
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
  showRx,
  showWan,
  onPressOnu,
  maxVisible,
  onShowMore,
  emptyText = "No ONUs found.",
}: Props) {
  const bothOn = showRx && showWan;
  const visible = maxVisible && items.length > maxVisible ? items.slice(0, maxVisible) : items;
  const remaining = maxVisible ? Math.max(0, items.length - visible.length) : 0;

  const idColStyle = bothOn ? styles.colIdCompact : styles.colId;
  const statusColStyle = bothOn ? styles.colStatusCompact : styles.colStatus;
  const cellFontSize = bothOn ? 11.5 : 13;

  return (
    <View style={[styles.wrapper, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <View
        style={[
          styles.headerRow,
          { backgroundColor: theme.surfaceAlt, borderBottomColor: theme.border },
        ]}
      >
        <Text style={[styles.th, idColStyle, { color: theme.textMuted }]}>ID</Text>
        <Text style={[styles.th, statusColStyle, { color: theme.textMuted }]}>Status</Text>
        <Text style={[styles.th, styles.colDesc, { color: theme.textMuted }]}>Description</Text>
        {showRx && (
          <Text
            style={[
              styles.th,
              bothOn ? styles.colRxCompact : styles.colMetric,
              { color: theme.textMuted, textAlign: "right" },
            ]}
          >
            RX
          </Text>
        )}
        {showWan && (
          <Text
            style={[
              styles.th,
              bothOn ? styles.colWanCompact : styles.colMetric,
              { color: theme.textMuted, textAlign: "right" },
            ]}
          >
            WAN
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

          const ws = (item.wan_status || "").trim();
          const low = ws.toLowerCase();
          const isConn = low === "connected";
          const isDisc = low.includes("disconnect") || low === "none";
          const wanLabel = isConn ? "Conn." : low.includes("disconnect") ? "Disc." : ws || "—";
          const wanColor = isConn ? theme.success : isDisc ? theme.danger : theme.textMuted;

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
              <Text style={[styles.cell, idColStyle, { color: theme.text, fontWeight: "600", fontSize: cellFontSize }]}>
                {formatShortOnuId(item.onu_id, item.short_id)}
              </Text>
              <Text style={[styles.cell, statusColStyle, { color: statusColor, fontWeight: "700", fontSize: cellFontSize }]}>
                {item.status || "?"}
              </Text>
              <Text style={[styles.cell, styles.colDesc, { color: theme.text, fontWeight: "800", fontSize: cellFontSize }]}>
                {item.description}
              </Text>

              {showRx && (
                <View style={[bothOn ? styles.colRxCompact : styles.colMetric, styles.metricCell]}>
                  {deactivated && !showWan && (
                    <Ionicons
                      name="pause-circle"
                      size={20}
                      color={theme.warning}
                      accessibilityLabel="Deactivated ONU"
                    />
                  )}
                  <Text
                    style={[
                      styles.cell,
                      {
                        color: item.rx_dbm !== null ? health.color : theme.textMuted,
                        fontWeight: "700",
                        fontSize: cellFontSize,
                        textAlign: "right",
                      },
                    ]}
                    numberOfLines={1}
                  >
                    {formatShortRx(item.rx_optical_level, item.rx_dbm)}
                  </Text>
                </View>
              )}

              {showWan && (
                <View style={[bothOn ? styles.colWanCompact : styles.colMetric, styles.metricCell]}>
                  {deactivated && (
                    <Ionicons
                      name="pause-circle"
                      size={20}
                      color={theme.warning}
                      accessibilityLabel="Deactivated ONU"
                    />
                  )}
                  <Text
                    style={[
                      styles.cell,
                      {
                        color: wanColor,
                        fontWeight: "800",
                        fontSize: cellFontSize,
                        textAlign: "right",
                      },
                    ]}
                    numberOfLines={1}
                  >
                    {wanLabel}
                  </Text>
                </View>
              )}

              {!showRx && !showWan && deactivated && (
                <View style={styles.deactOnlyWrap}>
                  <Ionicons
                    name="pause-circle"
                    size={20}
                    color={theme.warning}
                    accessibilityLabel="Deactivated ONU"
                  />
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
    gap: 5,
  },
  th: {
    fontSize: 10.5,
    fontWeight: "800",
    textTransform: "uppercase",
    letterSpacing: 0.3,
  },
  dataRow: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 10,
    paddingVertical: 11,
    gap: 5,
  },
  cell: {
    lineHeight: 16,
  },
  colId: {
    width: "14%",
  },
  colIdCompact: {
    width: "11%",
  },
  colStatus: {
    width: "16%",
  },
  colStatusCompact: {
    width: "14%",
  },
  colDesc: {
    flex: 1,
  },
  colMetric: {
    width: "22%",
  },
  colRxCompact: {
    width: "15%",
  },
  colWanCompact: {
    width: "16%",
  },
  metricCell: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "flex-end",
    gap: 4,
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
