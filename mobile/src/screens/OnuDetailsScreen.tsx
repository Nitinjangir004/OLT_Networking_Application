import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { ActionConfirmModal } from "../components/ActionConfirmModal";
import { NotesModal } from "../components/NotesModal";
import { formatShortOnuId, isOnuDeactivated } from "../components/OnuTable";
import { OpticalCard } from "../components/OpticalCard";
import { WanBindCard } from "../components/WanBindCard";
import { WanCard } from "../components/WanCard";
import { WifiCard } from "../components/WifiCard";
import { executeOnuAction, extractApiError, getOnuDetails, updateOnuName } from "../services/api";
import type { AppTheme } from "../theme";
import type { OnuActionType, OnuDetails, OnuMatch } from "../types";

interface Props {
  match: OnuMatch;
  theme: AppTheme;
  onBack: () => void;
  onActionCompleted?: (oltShort: string, ponPort?: string) => void;
}

export function OnuDetailsScreen({ match, theme, onBack, onActionCompleted }: Props) {
  const [details, setDetails] = useState<OnuDetails | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [pendingAction, setPendingAction] = useState<{
    type: OnuActionType;
    href: string;
  } | null>(null);
  const [submittingAction, setSubmittingAction] = useState(false);

  const [notesVisible, setNotesVisible] = useState(false);
  const [infoVisible, setInfoVisible] = useState(false);

  const [editNameVisible, setEditNameVisible] = useState(false);
  const [nameDraft, setNameDraft] = useState("");
  const [savingName, setSavingName] = useState(false);
  const [localNameOverride, setLocalNameOverride] = useState<string | null>(null);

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

  async function handleConfirmAction() {
    if (!pendingAction) return;
    const oltShort = details?.olt_short || match.olt_short;
    setSubmittingAction(true);
    try {
      const resp = await executeOnuAction(oltShort, pendingAction.type, pendingAction.href);
      const actType = pendingAction.type;
      setPendingAction(null);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      Toast.show({
        type: "success",
        text1: `${actType.charAt(0).toUpperCase() + actType.slice(1)} sent`,
        text2: resp.alert_text || resp.message,
      });
      onActionCompleted?.(oltShort, details?.pon_port || match.pon_port);
      if (actType === "delete") {
        onBack();
      }
    } catch (err) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
      Toast.show({
        type: "error",
        text1: `${pendingAction.type} failed`,
        text2: extractApiError(err),
      });
    } finally {
      setSubmittingAction(false);
    }
  }

  const onuName = localNameOverride || details?.description || match.description;
  const statusVal = details?.status || match.status;
  const isOnline = statusVal.toLowerCase() === "online";
  const shortId = formatShortOnuId(details?.onu_id || match.onu_id, details?.short_id || match.short_id);
  const ponLabel = details?.pon_port || match.pon_port;
  const oltShort = details?.olt_short || match.olt_short;
  const detailHref = details?.detail_href || match.detail_href || null;
  const noteCount = details?.note_count ?? match.note_count ?? 0;
  const warnings = details?.warnings || [];

  async function handleSaveName() {
    if (!detailHref) {
      Toast.show({ type: "error", text1: "Cannot edit name", text2: "Detail Info link not found." });
      return;
    }
    const trimmed = nameDraft.trim();
    if (!trimmed || trimmed.length > 64) {
      Toast.show({ type: "error", text1: "Invalid ONU name", text2: "Use 1–64 characters." });
      return;
    }
    setSavingName(true);
    try {
      const resp = await updateOnuName({
        olt_short: oltShort,
        detail_href: detailHref,
        name: trimmed,
      });
      setLocalNameOverride(trimmed);
      setEditNameVisible(false);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      Toast.show({
        type: "success",
        text1: "ONU name updated",
        text2: resp.alert_text || resp.message,
      });
      onActionCompleted?.(oltShort, ponLabel);
    } catch (err) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
      Toast.show({ type: "error", text1: "Name update failed", text2: extractApiError(err) });
    } finally {
      setSavingName(false);
    }
  }

  const rebootHref = details?.reboot_href || match.reboot_href;
  const deactivateHref = details?.deactivate_href || match.deactivate_href;
  const activateHref = details?.activate_href || match.activate_href;
  const deleteHref = details?.delete_href || match.delete_href;
  const deactivated = isOnuDeactivated({
    status: statusVal,
    activate_href: activateHref,
    can_activate: details?.can_activate ?? match.can_activate,
  });

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      {/* Top Bar: Back + Clean ONU Name (no OLT tag) + Notes button */}
      <View style={styles.topBar}>
        <TouchableOpacity
          onPress={onBack}
          style={[styles.backBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
        >
          <Ionicons name="arrow-back" size={20} color={theme.text} />
        </TouchableOpacity>
        <Text style={[styles.topTitle, { color: theme.text }]} numberOfLines={1} selectable>
          {onuName}
        </Text>
        {!!detailHref && (
          <TouchableOpacity
            onPress={() => {
              setNameDraft(onuName);
              setEditNameVisible(true);
            }}
            style={[styles.editNameBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
            accessibilityLabel="Edit ONU name"
          >
            <Ionicons name="create-outline" size={18} color={theme.primary} />
          </TouchableOpacity>
        )}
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
        {/* Compact Summary Row: PON | Port ID | Status | OLT (colored badges only) */}
        <View style={[styles.summaryCard, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.metaChip}>
            <Text style={[styles.metaLabel, { color: theme.textMuted }]}>PON</Text>
            <Text style={[styles.metaValue, { color: theme.text }]}>{ponLabel || "—"}</Text>
          </View>
          <View style={styles.metaChip}>
            <Text style={[styles.metaLabel, { color: theme.textMuted }]}>Port ID</Text>
            <Text style={[styles.metaValue, { color: theme.text }]}>{shortId || "—"}</Text>
          </View>
          <View style={styles.metaChip}>
            <Text style={[styles.metaLabel, { color: theme.textMuted }]}>Status</Text>
            <View
              style={[
                styles.coloredPill,
                { backgroundColor: isOnline ? theme.successBg : theme.dangerBg },
              ]}
            >
              <Text
                style={{
                  fontSize: 12,
                  fontWeight: "800",
                  color: isOnline ? theme.success : theme.danger,
                }}
              >
                {statusVal}
              </Text>
            </View>
          </View>
          <View style={styles.metaChip}>
            <Text style={[styles.metaLabel, { color: theme.textMuted }]}>OLT</Text>
            <View
              style={[
                styles.coloredPill,
                {
                  backgroundColor: oltShort === "200" ? theme.successBg : theme.surfaceAlt,
                  borderColor: oltShort === "200" ? theme.success : theme.primary,
                  borderWidth: 1,
                },
              ]}
            >
              <Text
                style={{
                  fontSize: 12,
                  fontWeight: "800",
                  color: oltShort === "200" ? theme.success : theme.primary,
                }}
              >
                {oltShort}
              </Text>
            </View>
          </View>
        </View>

        {/* If ONU is DEACTIVATED, show prominent Activate button right at the TOP */}
        {deactivated && !!activateHref && (
          <TouchableOpacity
            onPress={() => {
              Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => undefined);
              setPendingAction({ type: "activate", href: activateHref });
            }}
            style={[
              styles.topActivateBtn,
              { backgroundColor: theme.successBg, borderColor: theme.success },
            ]}
          >
            <Ionicons name="play-circle" size={20} color={theme.success} />
            <Text style={{ color: theme.success, fontSize: 15, fontWeight: "800" }}>
              Activate ONU
            </Text>
          </TouchableOpacity>
        )}

        {loading && !details ? (
          <View style={styles.loadingWrap}>
            <ActivityIndicator size="large" color={theme.primary} />
            <Text style={{ color: theme.textMuted, fontSize: 14 }}>
              Loading Optical, WAN & Wi-Fi...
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

            <WanCard
              entries={details.wan}
              oltShort={oltShort}
              configHref={details.config_href || match.config_href}
              theme={theme}
              onUpdated={() => loadDetails(true)}
            />

            <WifiCard
              entries={details.wifi}
              oltShort={oltShort}
              configHref={details.config_href || match.config_href}
              theme={theme}
              onUpdated={() => loadDetails(true)}
            />

            <WanBindCard entries={details.wan} theme={theme} />

            {/* Action Buttons: Delete | Deactivate / Activate | Reboot (Reboot & Delete swapped) */}
            <View style={styles.actionsCard}>
              <View style={styles.actionGrid}>
                {!!deleteHref && (
                  <TouchableOpacity
                    onPress={() => {
                      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Heavy).catch(() => undefined);
                      setPendingAction({ type: "delete", href: deleteHref });
                    }}
                    style={[styles.actionBtn, { backgroundColor: theme.danger, borderColor: theme.danger }]}
                  >
                    <Ionicons name="trash-outline" size={17} color="#FFFFFF" />
                    <Text style={[styles.actionText, { color: "#FFFFFF" }]}>Delete</Text>
                  </TouchableOpacity>
                )}

                {!!deactivateHref && (
                  <TouchableOpacity
                    onPress={() => {
                      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => undefined);
                      setPendingAction({ type: "deactivate", href: deactivateHref });
                    }}
                    style={[styles.actionBtn, { backgroundColor: theme.warningBg, borderColor: theme.warning }]}
                  >
                    <Ionicons name="pause-circle-outline" size={17} color={theme.warning} />
                    <Text style={[styles.actionText, { color: theme.warning }]}>Deactivate</Text>
                  </TouchableOpacity>
                )}

                {!deactivated && !!activateHref && (
                  <TouchableOpacity
                    onPress={() => {
                      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => undefined);
                      setPendingAction({ type: "activate", href: activateHref });
                    }}
                    style={[styles.actionBtn, { backgroundColor: theme.successBg, borderColor: theme.success }]}
                  >
                    <Ionicons name="play-circle-outline" size={17} color={theme.success} />
                    <Text style={[styles.actionText, { color: theme.success }]}>Activate</Text>
                  </TouchableOpacity>
                )}

                {!!rebootHref && (
                  <TouchableOpacity
                    onPress={() => {
                      Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium).catch(() => undefined);
                      setPendingAction({ type: "reboot", href: rebootHref });
                    }}
                    style={[styles.actionBtn, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}
                  >
                    <Ionicons name="power" size={17} color={theme.danger} />
                    <Text style={[styles.actionText, { color: theme.danger }]}>Reboot</Text>
                  </TouchableOpacity>
                )}
              </View>

              {warnings.length > 0 && (
                <TouchableOpacity
                  onPress={() => setInfoVisible(true)}
                  style={[styles.infoCircleBtn, { backgroundColor: theme.warningBg, borderColor: theme.warning }]}
                  accessibilityLabel="Show info details"
                >
                  <Text style={{ color: theme.warning, fontSize: 16, fontWeight: "800" }}>i</Text>
                </TouchableOpacity>
              )}
            </View>
          </>
        ) : null}
      </ScrollView>

      <ActionConfirmModal
        visible={!!pendingAction}
        action={pendingAction?.type || null}
        displayName={onuName}
        shortId={shortId}
        submitting={submittingAction}
        onCancel={() => setPendingAction(null)}
        onConfirm={handleConfirmAction}
        theme={theme}
      />

      <NotesModal
        visible={notesVisible}
        target={{
          olt_short: oltShort,
          onu_name: onuName,
          onu_id: details?.onu_id || match.onu_id,
          pon_port: ponLabel,
        }}
        theme={theme}
        onClose={() => setNotesVisible(false)}
        onChanged={() => loadDetails(true)}
      />

      {/* Edit ONU Name Modal (Detail Info -> Description -> Submit) */}
      <Modal
        visible={editNameVisible}
        transparent
        animationType="fade"
        onRequestClose={() => {
          if (!savingName) setEditNameVisible(false);
        }}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.modalBackdrop}
        >
          <View style={[styles.infoDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.infoTitle, { color: theme.text }]}>Edit ONU Name</Text>
            <TextInput
              value={nameDraft}
              onChangeText={setNameDraft}
              placeholder="Enter ONU / customer name"
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              autoCorrect={false}
              maxLength={64}
              style={[
                styles.nameInput,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
            <View style={styles.nameActions}>
              <TouchableOpacity
                onPress={() => setEditNameVisible(false)}
                disabled={savingName}
                style={[styles.nameModalBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleSaveName}
                disabled={savingName}
                style={[styles.nameModalBtn, { backgroundColor: theme.primary }]}
              >
                {savingName ? (
                  <ActivityIndicator size="small" color="#FFFFFF" />
                ) : (
                  <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>Save</Text>
                )}
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>

      {/* Info Modal triggered by circular 'i' button */}
      <Modal
        visible={infoVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setInfoVisible(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={[styles.infoDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <View style={styles.infoHeader}>
              <Text style={[styles.infoTitle, { color: theme.text }]}>Info</Text>
              <TouchableOpacity onPress={() => setInfoVisible(false)}>
                <Ionicons name="close" size={22} color={theme.text} />
              </TouchableOpacity>
            </View>
            {warnings.map((w, idx) => (
              <Text key={idx} style={{ color: theme.textMuted, fontSize: 13, lineHeight: 19 }}>
                • {w}
              </Text>
            ))}
          </View>
        </View>
      </Modal>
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
    fontSize: 17,
    fontWeight: "800",
    flex: 1,
  },
  editNameBtn: {
    width: 36,
    height: 36,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  nameInput: {
    height: 44,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 14,
  },
  nameActions: {
    flexDirection: "row",
    gap: 10,
    marginTop: 4,
  },
  nameModalBtn: {
    flex: 1,
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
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
  summaryCard: {
    borderRadius: 16,
    borderWidth: 1,
    paddingHorizontal: 14,
    paddingVertical: 12,
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  metaChip: {
    alignItems: "center",
    gap: 4,
  },
  metaLabel: {
    fontSize: 10,
    fontWeight: "700",
    textTransform: "uppercase",
    letterSpacing: 0.4,
  },
  metaValue: {
    fontSize: 14,
    fontWeight: "800",
  },
  coloredPill: {
    paddingHorizontal: 9,
    paddingVertical: 3,
    borderRadius: 999,
  },
  topActivateBtn: {
    height: 48,
    borderRadius: 14,
    borderWidth: 1.5,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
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
  actionsCard: {
    gap: 12,
    alignItems: "center",
    marginTop: 4,
  },
  actionGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
    width: "100%",
  },
  actionBtn: {
    flexGrow: 1,
    minWidth: "45%",
    height: 46,
    borderRadius: 12,
    borderWidth: 1.2,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
  },
  actionText: {
    fontSize: 14,
    fontWeight: "800",
  },
  infoCircleBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    borderWidth: 1.5,
    justifyContent: "center",
    alignItems: "center",
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 20,
  },
  infoDialog: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 10,
  },
  infoHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  infoTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
});
