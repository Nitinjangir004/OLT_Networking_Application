import React from "react";
import { ActivityIndicator, Modal, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { AppTheme } from "../theme";

interface Props {
  visible: boolean;
  displayName: string;
  onuId: string;
  submitting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  theme: AppTheme;
}

export function RebootModal({
  visible,
  displayName,
  onuId,
  submitting,
  onCancel,
  onConfirm,
  theme,
}: Props) {
  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onCancel}>
      <View style={styles.backdrop}>
        <View style={[styles.dialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={[styles.iconCircle, { backgroundColor: theme.dangerBg }]}>
            <Ionicons name="power" size={26} color={theme.danger} />
          </View>
          <Text style={[styles.title, { color: theme.text }]}>Reboot ONU?</Text>
          <Text style={[styles.body, { color: theme.textMuted }]}>
            Are you sure you want to reboot{" "}
            <Text style={{ color: theme.text, fontWeight: "700" }}>{displayName}</Text> [{onuId}]?
            The customer's internet will drop briefly.
          </Text>
          <View style={styles.actions}>
            <TouchableOpacity
              onPress={onCancel}
              disabled={submitting}
              style={[styles.btn, { backgroundColor: theme.surfaceAlt, borderColor: theme.border, borderWidth: 1 }]}
            >
              <Text style={[styles.btnText, { color: theme.text }]}>Cancel</Text>
            </TouchableOpacity>
            <TouchableOpacity
              onPress={onConfirm}
              disabled={submitting}
              style={[styles.btn, { backgroundColor: theme.danger }]}
            >
              {submitting ? (
                <ActivityIndicator size="small" color="#FFFFFF" />
              ) : (
                <Text style={[styles.btnText, { color: "#FFFFFF" }]}>Confirm Reboot</Text>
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
    fontSize: 14,
    fontWeight: "700",
  },
});
