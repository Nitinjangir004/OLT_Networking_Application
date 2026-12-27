import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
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
import Toast from "react-native-toast-message";
import { Ionicons } from "@expo/vector-icons";
import { createNote, deleteNote, extractApiError, listNotes, updateNote } from "../services/api";
import type { AppTheme } from "../theme";
import type { OnuNote } from "../types";

export interface NoteTarget {
  olt_short: string;
  onu_name: string;
  onu_id?: string;
  pon_port?: string;
}

interface Props {
  visible: boolean;
  target: NoteTarget | null;
  theme: AppTheme;
  onClose: () => void;
  onChanged?: () => void;
}

function formatDate(iso: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString();
  } catch {
    return iso;
  }
}

export function NotesModal({ visible, target, theme, onClose, onChanged }: Props) {
  const [notes, setNotes] = useState<OnuNote[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [newText, setNewText] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editText, setEditText] = useState("");

  const load = useCallback(async () => {
    if (!target) return;
    setLoading(true);
    try {
      const resp = await listNotes({ olt_short: target.olt_short, onu_name: target.onu_name });
      setNotes(resp.notes);
    } catch (err) {
      Toast.show({ type: "error", text1: "Failed to load notes", text2: extractApiError(err) });
    } finally {
      setLoading(false);
    }
  }, [target]);

  useEffect(() => {
    if (visible && target) {
      setNewText("");
      setEditingId(null);
      setEditText("");
      load();
    }
  }, [visible, target, load]);

  async function handleAdd() {
    if (!target || !newText.trim()) return;
    setSaving(true);
    try {
      await createNote({
        olt_short: target.olt_short,
        onu_name: target.onu_name,
        onu_id: target.onu_id || "",
        pon_port: target.pon_port || "",
        note: newText.trim(),
      });
      setNewText("");
      Toast.show({ type: "success", text1: "Note saved" });
      await load();
      onChanged?.();
    } catch (err) {
      Toast.show({ type: "error", text1: "Could not save note", text2: extractApiError(err) });
    } finally {
      setSaving(false);
    }
  }

  async function handleUpdate(noteId: number) {
    if (!editText.trim()) return;
    setSaving(true);
    try {
      await updateNote(noteId, editText.trim());
      setEditingId(null);
      setEditText("");
      Toast.show({ type: "success", text1: "Note updated" });
      await load();
      onChanged?.();
    } catch (err) {
      Toast.show({ type: "error", text1: "Could not update note", text2: extractApiError(err) });
    } finally {
      setSaving(false);
    }
  }

  function confirmDelete(noteId: number) {
    Alert.alert("Delete Note?", "This remark will be permanently removed.", [
      { text: "Cancel", style: "cancel" },
      {
        text: "Delete",
        style: "destructive",
        onPress: async () => {
          try {
            await deleteNote(noteId);
            Toast.show({ type: "success", text1: "Note deleted" });
            await load();
            onChanged?.();
          } catch (err) {
            Toast.show({ type: "error", text1: "Delete failed", text2: extractApiError(err) });
          }
        },
      },
    ]);
  }

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <KeyboardAvoidingView
        behavior={Platform.OS === "ios" ? "padding" : "height"}
        style={styles.backdrop}
      >
        <View style={[styles.sheet, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.header}>
            <View style={{ flex: 1 }}>
              <Text style={[styles.title, { color: theme.text }]} numberOfLines={2}>
                Notes — {target?.onu_name} ({target?.olt_short})
              </Text>
              {!!target?.onu_id && (
                <Text style={{ fontSize: 12, color: theme.textMuted }}>
                  {target.pon_port ? `${target.pon_port} • ` : ""}
                  {target.onu_id}
                </Text>
              )}
            </View>
            <TouchableOpacity onPress={onClose} style={styles.closeBtn}>
              <Ionicons name="close" size={22} color={theme.text} />
            </TouchableOpacity>
          </View>

          <View style={styles.addRow}>
            <TextInput
              value={newText}
              onChangeText={setNewText}
              placeholder="Write a remark / note..."
              placeholderTextColor={theme.textMuted}
              multiline
              style={[
                styles.input,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
            <TouchableOpacity
              onPress={handleAdd}
              disabled={saving || !newText.trim()}
              style={[
                styles.saveBtn,
                { backgroundColor: theme.primary, opacity: saving || !newText.trim() ? 0.6 : 1 },
              ]}
            >
              {saving ? (
                <ActivityIndicator size="small" color="#FFFFFF" />
              ) : (
                <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 13 }}>Add</Text>
              )}
            </TouchableOpacity>
          </View>

          <ScrollView style={styles.list} contentContainerStyle={{ gap: 8, paddingBottom: 12 }}>
            {loading ? (
              <ActivityIndicator size="small" color={theme.primary} style={{ marginVertical: 16 }} />
            ) : notes.length === 0 ? (
              <Text style={{ color: theme.textMuted, textAlign: "center", paddingVertical: 18 }}>
                No notes yet for this ONU.
              </Text>
            ) : (
              notes.map((n) => (
                <View
                  key={n.id}
                  style={[styles.noteCard, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
                >
                  {editingId === n.id ? (
                    <View style={{ gap: 8 }}>
                      <TextInput
                        value={editText}
                        onChangeText={setEditText}
                        multiline
                        style={[
                          styles.input,
                          { backgroundColor: theme.surface, borderColor: theme.border, color: theme.text },
                        ]}
                      />
                      <View style={styles.editActions}>
                        <TouchableOpacity
                          onPress={() => setEditingId(null)}
                          style={[styles.smallBtn, { borderColor: theme.border }]}
                        >
                          <Text style={{ color: theme.text, fontWeight: "600", fontSize: 12 }}>Cancel</Text>
                        </TouchableOpacity>
                        <TouchableOpacity
                          onPress={() => handleUpdate(n.id)}
                          disabled={saving || !editText.trim()}
                          style={[styles.smallBtn, { backgroundColor: theme.primary, borderColor: theme.primary }]}
                        >
                          <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 12 }}>Save</Text>
                        </TouchableOpacity>
                      </View>
                    </View>
                  ) : (
                    <>
                      <Text style={{ color: theme.text, fontSize: 14, lineHeight: 20 }}>{n.note}</Text>
                      <View style={styles.noteFooter}>
                        <Text style={{ color: theme.textMuted, fontSize: 11, flex: 1 }}>
                          {n.created_by ? `${n.created_by} • ` : ""}
                          {formatDate(n.updated_at)}
                        </Text>
                        <TouchableOpacity
                          onPress={() => {
                            setEditingId(n.id);
                            setEditText(n.note);
                          }}
                          style={{ padding: 4 }}
                        >
                          <Ionicons name="create-outline" size={17} color={theme.primary} />
                        </TouchableOpacity>
                        <TouchableOpacity onPress={() => confirmDelete(n.id)} style={{ padding: 4 }}>
                          <Ionicons name="trash-outline" size={17} color={theme.danger} />
                        </TouchableOpacity>
                      </View>
                    </>
                  )}
                </View>
              ))
            )}
          </ScrollView>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "flex-end",
  },
  sheet: {
    maxHeight: "82%",
    borderTopLeftRadius: 20,
    borderTopRightRadius: 20,
    borderWidth: 1,
    padding: 16,
    gap: 12,
  },
  header: {
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 8,
  },
  title: {
    fontSize: 16,
    fontWeight: "800",
  },
  closeBtn: {
    padding: 4,
  },
  addRow: {
    flexDirection: "row",
    alignItems: "flex-end",
    gap: 8,
  },
  input: {
    flex: 1,
    minHeight: 44,
    maxHeight: 110,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 8,
    fontSize: 14,
  },
  saveBtn: {
    height: 44,
    paddingHorizontal: 16,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
  list: {
    flexGrow: 0,
  },
  noteCard: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
    gap: 6,
  },
  noteFooter: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  editActions: {
    flexDirection: "row",
    justifyContent: "flex-end",
    gap: 8,
  },
  smallBtn: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 8,
    borderWidth: 1,
  },
});
