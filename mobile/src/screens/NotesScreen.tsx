import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  FlatList,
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

interface Props {
  theme: AppTheme;
  onBack: () => void;
}

export function NotesScreen({ theme, onBack }: Props) {
  const [notes, setNotes] = useState<OnuNote[]>([]);
  const [loading, setLoading] = useState(true);
  const [filterOlt, setFilterOlt] = useState<"all" | "200" | "201">("all");
  const [searchQ, setSearchQ] = useState("");

  const [createVisible, setCreateVisible] = useState(false);
  const [newOlt, setNewOlt] = useState<"200" | "201">("200");
  const [newOnuName, setNewOnuName] = useState("");
  const [newOnuId, setNewOnuId] = useState("");
  const [newNoteText, setNewNoteText] = useState("");
  const [saving, setSaving] = useState(false);

  const [editingNote, setEditingNote] = useState<OnuNote | null>(null);
  const [editText, setEditText] = useState("");

  const loadNotes = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await listNotes({
        olt_short: filterOlt,
        q: searchQ.trim() ? searchQ.trim().toLowerCase() : undefined,
      });
      setNotes(resp.notes);
    } catch (err) {
      Toast.show({ type: "error", text1: "Failed to load notes", text2: extractApiError(err) });
    } finally {
      setLoading(false);
    }
  }, [filterOlt, searchQ]);

  useEffect(() => {
    loadNotes();
  }, [loadNotes]);

  async function handleCreate() {
    if (!newOnuName.trim() || !newNoteText.trim()) {
      Toast.show({ type: "error", text1: "Fill ONU name and note text" });
      return;
    }
    setSaving(true);
    try {
      await createNote({
        olt_short: newOlt,
        onu_name: newOnuName.trim(),
        onu_id: newOnuId.trim(),
        note: newNoteText.trim(),
      });
      setCreateVisible(false);
      setNewOnuName("");
      setNewOnuId("");
      setNewNoteText("");
      Toast.show({ type: "success", text1: "Note created" });
      loadNotes();
    } catch (err) {
      Toast.show({ type: "error", text1: "Create failed", text2: extractApiError(err) });
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveEdit() {
    if (!editingNote || !editText.trim()) return;
    setSaving(true);
    try {
      await updateNote(editingNote.id, editText.trim());
      setEditingNote(null);
      setEditText("");
      Toast.show({ type: "success", text1: "Note updated" });
      loadNotes();
    } catch (err) {
      Toast.show({ type: "error", text1: "Update failed", text2: extractApiError(err) });
    } finally {
      setSaving(false);
    }
  }

  function handleDelete(note: OnuNote) {
    Alert.alert(
      "Delete Note?",
      `Remove remark for "${note.onu_name} (${note.olt_short})"?`,
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Delete",
          style: "destructive",
          onPress: async () => {
            try {
              await deleteNote(note.id);
              Toast.show({ type: "success", text1: "Note deleted" });
              loadNotes();
            } catch (err) {
              Toast.show({ type: "error", text1: "Delete failed", text2: extractApiError(err) });
            }
          },
        },
      ]
    );
  }

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      <View style={styles.topBar}>
        <TouchableOpacity
          onPress={onBack}
          style={[styles.iconBox, { backgroundColor: theme.surface, borderColor: theme.border }]}
        >
          <Ionicons name="arrow-back" size={20} color={theme.text} />
        </TouchableOpacity>
        <Text style={[styles.title, { color: theme.text, flex: 1 }]}>
          Remarks / Notes ({notes.length})
        </Text>
        <TouchableOpacity
          onPress={() => setCreateVisible(true)}
          style={[styles.addBtn, { backgroundColor: theme.primary }]}
        >
          <Ionicons name="add" size={18} color="#FFFFFF" />
          <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 13 }}>Add</Text>
        </TouchableOpacity>
      </View>

      <View style={styles.searchRow}>
        <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <Ionicons name="search" size={17} color={theme.textMuted} />
          <TextInput
            value={searchQ}
            onChangeText={setSearchQ}
            placeholder="Search ONU name or remark..."
            placeholderTextColor={theme.textMuted}
            autoCapitalize="none"
            autoCorrect={false}
            style={[styles.searchInput, { color: theme.text }]}
          />
          {!!searchQ && (
            <TouchableOpacity onPress={() => setSearchQ("")}>
              <Ionicons name="close-circle" size={17} color={theme.textMuted} />
            </TouchableOpacity>
          )}
        </View>
      </View>

      <View style={[styles.filterBar, { backgroundColor: theme.surface, borderColor: theme.border }]}>
        {(["all", "200", "201"] as const).map((opt) => {
          const active = filterOlt === opt;
          return (
            <TouchableOpacity
              key={opt}
              onPress={() => setFilterOlt(opt)}
              style={[
                styles.filterBtn,
                { backgroundColor: active ? theme.primary : "transparent" },
              ]}
            >
              <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "700", fontSize: 13 }}>
                {opt === "all" ? "All" : `OLT ${opt}`}
              </Text>
            </TouchableOpacity>
          );
        })}
      </View>

      {loading ? (
        <View style={styles.center}>
          <ActivityIndicator size="large" color={theme.primary} />
        </View>
      ) : (
        <FlatList
          data={notes}
          keyExtractor={(item) => String(item.id)}
          contentContainerStyle={{ gap: 10, paddingBottom: 24, flexGrow: 1 }}
          renderItem={({ item }) => (
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
              <View style={styles.cardHeader}>
                <Text style={[styles.onuTitle, { color: theme.text }]} numberOfLines={2}>
                  {item.onu_name} ({item.olt_short})
                </Text>
                <View style={styles.cardActions}>
                  <TouchableOpacity
                    onPress={() => {
                      setEditingNote(item);
                      setEditText(item.note);
                    }}
                    style={{ padding: 5 }}
                  >
                    <Ionicons name="create-outline" size={19} color={theme.primary} />
                  </TouchableOpacity>
                  <TouchableOpacity onPress={() => handleDelete(item)} style={{ padding: 5 }}>
                    <Ionicons name="trash-outline" size={19} color={theme.danger} />
                  </TouchableOpacity>
                </View>
              </View>
              {(item.pon_port || item.onu_id) && (
                <Text style={{ color: theme.textMuted, fontSize: 12 }}>
                  {[item.pon_port, item.onu_id].filter(Boolean).join(" • ")}
                </Text>
              )}
              <Text style={{ color: theme.text, fontSize: 14, lineHeight: 20 }}>{item.note}</Text>
              <Text style={{ color: theme.textMuted, fontSize: 11 }}>
                {item.created_by ? `${item.created_by} • ` : ""}
                {new Date(item.updated_at).toLocaleString()}
              </Text>
            </View>
          )}
          ListEmptyComponent={
            <View style={styles.center}>
              <Ionicons name="document-text-outline" size={40} color={theme.textMuted} />
              <Text style={{ color: theme.textMuted, fontSize: 14 }}>No notes saved yet.</Text>
            </View>
          }
        />
      )}

      {/* Create Note Modal */}
      <Modal visible={createVisible} transparent animationType="fade" onRequestClose={() => setCreateVisible(false)}>
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.backdrop}
        >
          <ScrollView contentContainerStyle={{ flexGrow: 1, justifyContent: "center" }} keyboardShouldPersistTaps="handled">
          <View style={[styles.dialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.dialogTitle, { color: theme.text }]}>Add ONU Note</Text>

            <View style={[styles.filterBar, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}>
              {(["200", "201"] as const).map((o) => {
                const active = newOlt === o;
                return (
                  <TouchableOpacity
                    key={o}
                    onPress={() => setNewOlt(o)}
                    style={[styles.filterBtn, { backgroundColor: active ? theme.primary : "transparent" }]}
                  >
                    <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "700", fontSize: 13 }}>
                      OLT {o}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>

            <TextInput
              value={newOnuName}
              onChangeText={setNewOnuName}
              placeholder="Customer / ONU Name"
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              style={[styles.input, { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text }]}
            />
            <TextInput
              value={newOnuId}
              onChangeText={setNewOnuId}
              placeholder="ONU ID (optional, e.g. GPON0/2:1)"
              placeholderTextColor={theme.textMuted}
              autoCapitalize="characters"
              style={[styles.input, { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text }]}
            />
            <TextInput
              value={newNoteText}
              onChangeText={setNewNoteText}
              placeholder="Write remark / note..."
              placeholderTextColor={theme.textMuted}
              multiline
              style={[
                styles.input,
                { minHeight: 80, textAlignVertical: "top", backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
            <View style={styles.dialogActions}>
              <TouchableOpacity
                onPress={() => setCreateVisible(false)}
                style={[styles.dialogBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleCreate}
                disabled={saving}
                style={[styles.dialogBtn, { backgroundColor: theme.primary }]}
              >
                <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>{saving ? "Saving..." : "Save"}</Text>
              </TouchableOpacity>
            </View>
          </View>
          </ScrollView>
        </KeyboardAvoidingView>
      </Modal>

      {/* Edit Note Modal */}
      <Modal visible={!!editingNote} transparent animationType="fade" onRequestClose={() => setEditingNote(null)}>
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.backdrop}
        >
          <View style={[styles.dialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.dialogTitle, { color: theme.text }]}>
              Edit Note — {editingNote?.onu_name} ({editingNote?.olt_short})
            </Text>
            <TextInput
              value={editText}
              onChangeText={setEditText}
              multiline
              style={[
                styles.input,
                { minHeight: 90, textAlignVertical: "top", backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
            <View style={styles.dialogActions}>
              <TouchableOpacity
                onPress={() => setEditingNote(null)}
                style={[styles.dialogBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleSaveEdit}
                disabled={saving}
                style={[styles.dialogBtn, { backgroundColor: theme.primary }]}
              >
                <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>{saving ? "Saving..." : "Update"}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingHorizontal: 16,
    paddingTop: 12,
    gap: 10,
  },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
  },
  iconBox: {
    width: 38,
    height: 38,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  title: {
    fontSize: 18,
    fontWeight: "800",
  },
  addBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 12,
    height: 36,
    borderRadius: 10,
  },
  searchRow: {
    flexDirection: "row",
  },
  searchBox: {
    flex: 1,
    height: 44,
    borderRadius: 12,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 12,
    gap: 8,
  },
  searchInput: {
    flex: 1,
    height: "100%",
    fontSize: 14,
  },
  filterBar: {
    flexDirection: "row",
    borderRadius: 10,
    borderWidth: 1,
    padding: 3,
    gap: 4,
  },
  filterBtn: {
    flex: 1,
    paddingVertical: 7,
    borderRadius: 8,
    alignItems: "center",
  },
  card: {
    borderRadius: 14,
    borderWidth: 1,
    padding: 14,
    gap: 6,
  },
  cardHeader: {
    flexDirection: "row",
    alignItems: "flex-start",
    justifyContent: "space-between",
    gap: 8,
  },
  onuTitle: {
    fontSize: 15,
    fontWeight: "700",
    flex: 1,
  },
  cardActions: {
    flexDirection: "row",
    gap: 2,
  },
  center: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    gap: 8,
    paddingVertical: 40,
  },
  backdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 20,
  },
  dialog: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 10,
  },
  dialogTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
  input: {
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
  },
  dialogActions: {
    flexDirection: "row",
    gap: 10,
    marginTop: 4,
  },
  dialogBtn: {
    flex: 1,
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
});
