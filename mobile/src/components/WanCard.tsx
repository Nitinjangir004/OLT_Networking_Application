import React, { useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Modal,
  Platform,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import * as Clipboard from "expo-clipboard";
import * as Haptics from "expo-haptics";
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { extractApiError, updateWanPppoe } from "../services/api";
import type { AppTheme } from "../theme";
import type { WanEntry } from "../types";

interface Props {
  entries: WanEntry[];
  oltShort: string;
  configHref?: string | null;
  theme: AppTheme;
  onUpdated?: () => void;
}

export function WanCard({ entries, oltShort, configHref, theme, onUpdated }: Props) {
  const [editing, setEditing] = useState<WanEntry | null>(null);
  const [draftUser, setDraftUser] = useState("");
  const [draftPass, setDraftPass] = useState("");
  const [saving, setSaving] = useState(false);

  async function copyValue(label: string, value: string) {
    if (!value) return;
    await Clipboard.setStringAsync(value);
    Haptics.selectionAsync().catch(() => undefined);
    Toast.show({ type: "success", text1: `${label} copied`, visibilityTime: 1800 });
  }

  function openEdit(wan: WanEntry) {
    setEditing(wan);
    setDraftUser(wan.username || "");
    setDraftPass(wan.password || "");
  }

  async function handleDone() {
    if (!editing || !configHref) return;
    const cleanUser = draftUser.trim();
    if (!cleanUser || cleanUser.length > 64) {
      Toast.show({ type: "error", text1: "Invalid PPPoE Username", text2: "Use 1–64 characters." });
      return;
    }
    if (!draftPass || draftPass.length > 64) {
      Toast.show({ type: "error", text1: "Invalid PPPoE Password", text2: "Use 1–64 characters." });
      return;
    }

    setSaving(true);
    try {
      const resp = await updateWanPppoe({
        olt_short: oltShort,
        config_href: configHref,
        old_index: editing.index || undefined,
        username: cleanUser,
        password: draftPass,
      });
      setEditing(null);
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => undefined);
      Toast.show({
        type: "success",
        text1: "WAN PPPoE updated",
        text2: resp.alert_text || resp.message,
      });
      onUpdated?.();
    } catch (err) {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error).catch(() => undefined);
      Toast.show({
        type: "error",
        text1: "WAN update failed",
        text2: extractApiError(err),
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
      <Text style={[styles.sectionTitle, { color: theme.text }]}>WAN Configuration</Text>
      {entries.length === 0 ? (
        <Text style={{ color: theme.textMuted, fontSize: 14 }}>No WAN entries found.</Text>
      ) : (
        entries.map((wan, idx) => {
          const isConnected = wan.status.toLowerCase() === "connected";
          return (
            <View
              key={`${wan.index}-${idx}`}
              style={[styles.subCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <View style={styles.subHeader}>
                <View style={styles.leftHead}>
                  <Text style={[styles.subTitle, { color: theme.text }]}>
                    WAN #{wan.index || idx + 1}
                  </Text>
                  <View
                    style={[
                      styles.statusPill,
                      { backgroundColor: isConnected ? theme.successBg : theme.warningBg },
                    ]}
                  >
                    <Text
                      style={{
                        fontSize: 11,
                        fontWeight: "700",
                        color: isConnected ? theme.success : theme.warning,
                      }}
                    >
                      {wan.status || "Not reported"}
                    </Text>
                  </View>
                </View>

                {!!configHref && (
                  <TouchableOpacity
                    onPress={() => openEdit(wan)}
                    style={[
                      styles.editBtn,
                      { backgroundColor: theme.surface, borderColor: theme.border },
                    ]}
                  >
                    <Ionicons name="create-outline" size={14} color={theme.primary} />
                    <Text style={{ color: theme.primary, fontSize: 11, fontWeight: "700" }}>
                      Edit
                    </Text>
                  </TouchableOpacity>
                )}
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE UserName</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable>
                    {wan.username || "(none)"}
                  </Text>
                </View>
                {!!wan.username && (
                  <TouchableOpacity
                    onPress={() => copyValue("PPPoE UserName", wan.username)}
                    style={styles.iconBtn}
                  >
                    <Ionicons name="copy-outline" size={18} color={theme.primary} />
                  </TouchableOpacity>
                )}
              </View>

              <View style={styles.fieldRow}>
                <View style={styles.fieldText}>
                  <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE Password</Text>
                  <Text style={[styles.value, { color: theme.text }]} selectable>
                    {wan.password || "(none)"}
                  </Text>
                </View>
                {!!wan.password && (
                  <TouchableOpacity
                    onPress={() => copyValue("PPPoE Password", wan.password)}
                    style={styles.iconBtn}
                  >
                    <Ionicons name="copy-outline" size={18} color={theme.primary} />
                  </TouchableOpacity>
                )}
              </View>
            </View>
          );
        })
      )}

      {/* Edit WAN PPPoE Modal (one Done button runs full create -> delete old -> commit flow) */}
      <Modal
        visible={!!editing}
        transparent
        animationType="fade"
        onRequestClose={() => {
          if (!saving) setEditing(null);
        }}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.modalBackdrop}
        >
          <ScrollView
            contentContainerStyle={{ flexGrow: 1, justifyContent: "center" }}
            keyboardShouldPersistTaps="handled"
          >
          <View style={[styles.modalDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.modalTitle, { color: theme.text }]}>
              Edit WAN #{editing?.index} (Route • PPPoE)
            </Text>
            <Text style={{ fontSize: 12, color: theme.textMuted, lineHeight: 17 }}>
              Tapping Done creates the new PPPoE entry, deletes the old index #{editing?.index}, and commits running-config.
            </Text>

            <View style={{ gap: 5 }}>
              <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE Username</Text>
              <TextInput
                value={draftUser}
                onChangeText={setDraftUser}
                placeholder="Enter PPPoE username"
                placeholderTextColor={theme.textMuted}
                autoCapitalize="none"
                autoCorrect={false}
                maxLength={64}
                style={[
                  styles.input,
                  { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
                ]}
              />
            </View>

            <View style={{ gap: 5 }}>
              <Text style={[styles.label, { color: theme.textMuted }]}>PPPoE Password</Text>
              <TextInput
                value={draftPass}
                onChangeText={setDraftPass}
                placeholder="Enter PPPoE password"
                placeholderTextColor={theme.textMuted}
                autoCapitalize="none"
                autoCorrect={false}
                maxLength={64}
                style={[
                  styles.input,
                  { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
                ]}
              />
            </View>

            <View style={styles.modalActions}>
              <TouchableOpacity
                onPress={() => setEditing(null)}
                disabled={saving}
                style={[styles.modalBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleDone}
                disabled={saving}
                style={[styles.modalBtn, { backgroundColor: theme.primary }]}
              >
                {saving ? (
                  <ActivityIndicator size="small" color="#FFFFFF" />
                ) : (
                  <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>Done</Text>
                )}
              </TouchableOpacity>
            </View>
          </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </Modal>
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
    gap: 10,
  },
  subHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    gap: 8,
  },
  leftHead: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    flexWrap: "wrap",
  },
  subTitle: {
    fontSize: 13,
    fontWeight: "700",
  },
  statusPill: {
    paddingHorizontal: 9,
    paddingVertical: 3,
    borderRadius: 999,
  },
  editBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 9,
    paddingVertical: 4,
    borderRadius: 8,
    borderWidth: 1,
  },
  fieldRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
  },
  fieldText: {
    flex: 1,
  },
  label: {
    fontSize: 11,
    fontWeight: "600",
    marginBottom: 2,
  },
  value: {
    fontSize: 14,
    fontWeight: "700",
  },
  iconBtn: {
    padding: 6,
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 20,
  },
  modalDialog: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 12,
  },
  modalTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
  input: {
    height: 44,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 14,
  },
  modalActions: {
    flexDirection: "row",
    gap: 10,
    marginTop: 4,
  },
  modalBtn: {
    flex: 1,
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
});
