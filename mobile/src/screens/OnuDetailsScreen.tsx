import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TouchableOpacity,
  View,
} from "react-native";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { NotesModal } from "../components/NotesModal";
import { OpticalCard } from "../components/OpticalCard";
import { RebootModal } from "../components/RebootModal";
import { WanBindCard } from "../components/WanBindCard";
import { WanCard } from "../components/WanCard";
import { WifiCard } from "../components/WifiCard";
import { extractApiError, getOnuDetails, rebootOnu } from "../services/api";
import type { AppTheme } from "../theme";
import type { OnuDetails, OnuMatch } from "../types";

interface Props {
  match: OnuMatch;
  theme: AppTheme;
  onBack: () => void;
}

export function OnuDetailsScreen({ match, theme, onBack }: Props) {
  const [details, setDetails] = useState<OnuDetails | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [rebootModalVisible, setRebootModalVisible] = useState(false);
  const [rebooting, setRebooting] = useState(false);
  const [notesVisible, setNotesVisible] = useState(false);

  const loadDetails = useCallback(
    async (isRefresh = false) => {
      if (isRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setErrorMsg(null);
      try {
        const data = await getOnuDetails(match);
        setDetails(data);
      } catch (err) {
        const msg = extractApiError(err, "Could not load ONU details.");
        setErrorMsg(msg);
        Toast.show({ type: "error", text1: "Failed to load details", text2: msg });
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [match]
  );

  useEffect(() => {
    loadDetails(false);
  }, [loadDetails]);

  async function handleConfirmReboot() {
    if (!details?.reboot_href) return;
    setRebooting(true);
    try {
      const resp = await rebootOnu(details.olt_short, details.reboot_href);
      setRebootModalVisible(false);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      Toast.show({
        type: "success",
        text1: "Reboot command sent",
        text2: resp.alert_text || resp.message,
      });
    } catch (err) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
      Toast.show({ type: "error", text1: "Reboot failed", text2: extractApiError(err) });
    } finally {
      setRebooting(false);
    }
  }

  const displayName = details?.display_name || match.display_name;
  const statusVal = details?.status || match.status;
  const isOnline = statusVal.toLowerCase() === "online";
  const noteCount = details?.note_count ?? match.note_count ?? 0;

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      <View style={styles.topBar}>
        <TouchableOpacity
          onPress={onBack}
          style={[styles.backBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
        >
          <Ionicons name="arrow-back" size={20} color={theme.text} />
        </TouchableOpacity>
        <Text style={[styles.topTitle, { color: theme.text }]} numberOfLines={1}>
          {displayName}
        </Text>
        <TouchableOpacity
          onPress={() => setNotesVisible(true)}
          style={[
            styles.noteHeaderBtn,
            {
              backgroundColor: noteCount > 0 ? theme.warningBg : theme.surface,
              borderColor: noteCount > 0 ? theme.warning : theme.border,
            },
          ]}
        >
          <Ionicons
            name={noteCount > 0 ? "document-text" : "document-text-outline"}
            size={16}
            color={noteCount > 0 ? theme.warning : theme.primary}
          />
          <Text
            style={{
              fontSize: 12,
              fontWeight: "700",
              color: noteCount > 0 ? theme.warning : theme.primary,
            }}
          >
            {noteCount > 0 ? `Notes (${noteCount})` : "Notes"}
          </Text>
        </TouchableOpacity>
      </View>

      <ScrollView
        contentContainerStyle={styles.scroll}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => loadDetails(true)}
            tintColor={theme.primary}
          />
        }
      >
        <View style={[styles.headerCard, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.headerTop}>
            <Text style={[styles.onuTitle, { color: theme.text }]} selectable>
              {displayName}
            </Text>
            <View
              style={[
                styles.statusBadge,
                { backgroundColor: isOnline ? theme.successBg : theme.dangerBg },
              ]}
            >
              <Text
                style={{
                  fontSize: 12,
                  fontWeight: "700",
                  color: isOnline ? theme.success : theme.danger,
                }}
              >
                {statusVal}
              </Text>
            </View>
          </View>
          <Text style={[styles.metaLine, { color: theme.textMuted }]}>
            OLT Address: {details?.olt_origin || match.olt_origin} [OLT {match.olt_short}]
          </Text>
          <Text style={[styles.metaLine, { color: theme.textMuted }]}>
            {details?.pon_port || match.pon_port} • {details?.onu_id || match.onu_id}
          </Text>
        </View>

        {loading && !details ? (
          <View style={styles.loadingWrap}>
            <ActivityIndicator size="large" color={theme.primary} />
            <Text style={{ color: theme.textMuted, fontSize: 14 }}>
              Reading Optical, WAN & Wi-Fi details...
            </Text>
          </View>
        ) : errorMsg && !details ? (
          <View style={[styles.errorCard, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}>
            <Text style={{ color: theme.danger, fontSize: 14, fontWeight: "600" }}>{errorMsg}</Text>
            <TouchableOpacity
              onPress={() => loadDetails(false)}
              style={[styles.retryBtn, { backgroundColor: theme.danger }]}
            >
              <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>Retry</Text>
            </TouchableOpacity>
          </View>
        ) : details ? (
          <>
            <OpticalCard
              rxOpticalLevel={details.rx_optical_level}
              rxDbm={details.rx_dbm}
              theme={theme}
            />

            <WanCard entries={details.wan} theme={theme} />

            <WifiCard entries={details.wifi} theme={theme} />

            <WanBindCard entries={details.wan} theme={theme} />

            {details.warnings.length > 0 && (
              <View style={[styles.notesCard, { backgroundColor: theme.warningBg, borderColor: theme.warning }]}>
                <Text style={[styles.notesTitle, { color: theme.warning }]}>Info</Text>
                {details.warnings.map((note, idx) => (
                  <Text key={idx} style={{ color: theme.warning, fontSize: 12 }}>
                    • {note}
                  </Text>
                ))}
              </View>
            )}

            {details.can_reboot && details.reboot_href && (
              <TouchableOpacity
                onPress={() => {
                  Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => undefined);
                  setRebootModalVisible(true);
                }}
                style={[styles.rebootBtn, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}
              >
                <Ionicons name="power" size={18} color={theme.danger} />
                <Text style={[styles.rebootBtnText, { color: theme.danger }]}>Reboot ONU</Text>
              </TouchableOpacity>
            )}
          </>
        ) : null}
      </ScrollView>

      <RebootModal
        visible={rebootModalVisible}
        displayName={displayName}
        onuId={details?.onu_id || match.onu_id}
        submitting={rebooting}
        onCancel={() => setRebootModalVisible(false)}
        onConfirm={handleConfirmReboot}
        theme={theme}
      />

      <NotesModal
        visible={notesVisible}
        target={{
          olt_short: details?.olt_short || match.olt_short,
          onu_name: details?.description || match.description,
          onu_id: details?.onu_id || match.onu_id,
          pon_port: details?.pon_port || match.pon_port,
        }}
        theme={theme}
        onClose={() => setNotesVisible(false)}
        onChanged={() => loadDetails(true)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingTop: 12,
  },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 14,
    paddingBottom: 10,
    gap: 8,
  },
  backBtn: {
    width: 38,
    height: 38,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  topTitle: {
    fontSize: 16,
    fontWeight: "800",
    flex: 1,
  },
  noteHeaderBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    height: 36,
    paddingHorizontal: 10,
    borderRadius: 10,
    borderWidth: 1,
  },
  scroll: {
    paddingHorizontal: 14,
    paddingBottom: 32,
    gap: 12,
  },
  headerCard: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 6,
  },
  headerTop: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
  },
  onuTitle: {
    fontSize: 18,
    fontWeight: "800",
    flex: 1,
  },
  statusBadge: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 999,
  },
  metaLine: {
    fontSize: 13,
    fontWeight: "500",
  },
  loadingWrap: {
    alignItems: "center",
    paddingVertical: 40,
    gap: 12,
  },
  errorCard: {
    borderRadius: 14,
    borderWidth: 1,
    padding: 16,
    gap: 12,
  },
  retryBtn: {
    alignSelf: "flex-start",
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 8,
  },
  notesCard: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
    gap: 4,
  },
  notesTitle: {
    fontSize: 12,
    fontWeight: "800",
    textTransform: "uppercase",
  },
  rebootBtn: {
    height: 50,
    borderRadius: 14,
    borderWidth: 1.5,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    marginTop: 6,
  },
  rebootBtnText: {
    fontSize: 15,
    fontWeight: "800",
  },
});
