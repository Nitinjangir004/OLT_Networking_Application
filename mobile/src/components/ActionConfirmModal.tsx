import React from "react";
import { ActivityIndicator, Modal, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";
import type { OnuActionType } from "../types";

interface Props {
  visible: boolean;
  action: OnuActionType | null;
  displayName: string;
  shortId: string;
  submitting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  theme: AppTheme;
}

const ACTION_META: Record<
  OnuActionType,
  { title: string; btnLabel: string; icon: keyof typeof Ionicons.glyphMap; desc: string }
> = {
  reboot: {
    title: "Reboot ONU?",
    btnLabel: "Confirm Reboot",
    icon: "power",
    desc: "The customer's internet will drop briefly while the ONU restarts.",
  },
  deactivate: {
    title: "Deactivate ONU?",
    btnLabel: "Confirm Deactivate",
    icon: "pause-circle-outline",
    desc: "This will disable service for this ONU until it is activated again.",
  },
  activate: {
    title: "Activate ONU?",
    btnLabel: "Confirm Activate",
    icon: "play-circle-outline",
    desc: "This will re-enable service for this ONU on the OLT.",
  },
  delete: {
    title: "Delete ONU?",
    btnLabel: "Confirm Delete",
    icon: "trash-outline",
    desc: "WARNING: This permanently removes the ONU authorization from the OLT. You will need to re-authorize it manually to restore service.",
  },
};

export function ActionConfirmModal({
  visible,
  action,
  displayName,
  shortId,
  submitting,
  onCancel,
  onConfirm,
  theme,
}: Props) {
  if (!action) return null;
  const meta = ACTION_META[action];
  const color =
    action === "activate"
      ? theme.success
      : action === "deactivate"
      ? theme.warning
      : theme.danger;
  const bg =
    action === "activate"
      ? theme.successBg
      : action === "deactivate"
      ? theme.warningBg
      : theme.dangerBg;

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onCancel}>
      <View style={styles.backdrop}>
        <View style={[styles.dialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={[styles.iconCircle, { backgroundColor: bg }]}>
            <Ionicons name={meta.icon} size={26} color={color} />
          </View>
          <Text style={[styles.title, { color: theme.text }]}>{meta.title}</Text>
          <Text style={[styles.body, { color: theme.textMuted }]}>
            <Text style={{ color: theme.text, fontWeight: "800" }}>{displayName}</Text> [{shortId}]
            {"\n\n"}
            {meta.desc}
          </Text>
          <View style={styles.actions}>
            <TouchableOpacity
              onPress={onCancel}
              disabled={submitting}
              style={[
                styles.btn,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border, borderWidth: 1 },
              ]}
            >
              <Text style={[styles.btnText, { color: theme.text }]}>Cancel</Text>
            </TouchableOpacity>
            <TouchableOpacity
              onPress={onConfirm}
              disabled={submitting}
              style={[styles.btn, { backgroundColor: color }]}
            >
              {submitting ? (
                <ActivityIndicator size="small" color="#FFFFFF" />
              ) : (
                <Text style={[styles.btnText, { color: "#FFFFFF" }]}>{meta.btnLabel}</Text>
              )}
            </TouchableOpacity>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.55)",
    justifyContent: "center",
    alignItems: "center",
    padding: 24,
  },
  dialog: {
    width: "100%",
    maxWidth: 380,
    borderRadius: 18,
    borderWidth: 1,
    padding: 20,
    alignItems: "center",
    gap: 12,
  },
  iconCircle: {
    width: 52,
    height: 52,
    borderRadius: 26,
    justifyContent: "center",
    alignItems: "center",
  },
  title: {
    fontSize: 19,
    fontWeight: "800",
  },
  body: {
    fontSize: 14,
    textAlign: "center",
    lineHeight: 20,
  },
  actions: {
    flexDirection: "row",
    gap: 10,
    marginTop: 6,
    width: "100%",
  },
  btn: {
    flex: 1,
    height: 44,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
  btnText: {
    fontSize: 13,
    fontWeight: "700",
  },
});
