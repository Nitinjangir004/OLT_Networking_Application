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
import { Ionicons } from "@expo/vector-icons";
import Toast from "react-native-toast-message";
import { extractApiError, login, setCachedBaseUrl } from "../services/api";
import { saveServerUrl, saveToken, saveUsername } from "../services/storage";
import type { AppTheme } from "../theme";

interface Props {
  initialServerUrl: string;
  initialUsername: string;
  theme: AppTheme;
  onLoginSuccess: (serverUrl: string, username: string) => void;
}

export function LoginScreen({ initialServerUrl, initialUsername, theme, onLoginSuccess }: Props) {
  const [serverUrl, setServerUrl] = useState(initialServerUrl);
  const [urlModalVisible, setUrlModalVisible] = useState(false);
  const [urlDraft, setUrlDraft] = useState(initialServerUrl);

  const [username, setUsername] = useState(initialUsername);
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  async function handleSaveServerUrl() {
    const cleaned = urlDraft.trim().replace(/\/+$/, "");
    if (!cleaned || !/^https?:\/\//i.test(cleaned)) {
      Toast.show({ type: "error", text1: "Invalid URL", text2: "Must start with http:// or https://" });
      return;
    }
    await saveServerUrl(cleaned);
    setCachedBaseUrl(cleaned);
    setServerUrl(cleaned);
    setUrlModalVisible(false);
    Toast.show({ type: "success", text1: "API URL updated" });
  }

  async function handleSignIn() {
    setErrorMsg(null);
    const cleanedUrl = serverUrl.trim().replace(/\/+$/, "");
    if (!cleanedUrl || !/^https?:\/\//i.test(cleanedUrl)) {
      setErrorMsg("Set a valid API URL from the top-right ⋮ menu.");
      return;
    }
    if (!username.trim() || !password) {
      setErrorMsg("Enter both username and password.");
      return;
    }

    setLoading(true);
    try {
      const resp = await login(cleanedUrl, username.trim(), password);
      await saveServerUrl(cleanedUrl);
      await saveToken(resp.access_token);
      await saveUsername(resp.user.username);
      Toast.show({ type: "success", text1: "Signed in", text2: `Welcome, ${resp.user.username}` });
      onLoginSuccess(cleanedUrl, resp.user.username);
    } catch (err) {
      const msg = extractApiError(err, "Sign in failed.");
      setErrorMsg(msg);
      Toast.show({ type: "error", text1: "Sign in failed", text2: msg });
    } finally {
      setLoading(false);
    }
  }

  return (
    <KeyboardAvoidingView
      style={{ flex: 1, backgroundColor: theme.bg }}
      behavior={Platform.OS === "ios" ? "padding" : "height"}
      keyboardVerticalOffset={Platform.OS === "ios" ? 16 : 24}
    >
      {/* Top-right 3-dot menu for Edit API URL */}
      <View style={styles.topRow}>
        <TouchableOpacity
          onPress={() => {
            setUrlDraft(serverUrl);
            setUrlModalVisible(true);
          }}
          style={[styles.menuBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
          accessibilityLabel="Edit API URL"
        >
          <Ionicons name="ellipsis-vertical" size={20} color={theme.text} />
        </TouchableOpacity>
      </View>

      <ScrollView
        contentContainerStyle={styles.scroll}
        keyboardShouldPersistTaps="handled"
        automaticallyAdjustKeyboardInsets
      >
        <View style={styles.brand}>
          <View style={[styles.logoCircle, { backgroundColor: theme.primary }]}>
            <Ionicons name="hardware-chip-outline" size={32} color="#FFFFFF" />
          </View>
          <Text style={[styles.title, { color: theme.text }]}>Syrotech-OLT</Text>
          <Text style={[styles.subtitle, { color: theme.textMuted }]}>
            Sign in to continue
          </Text>
        </View>

        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.border }]}>
          <View style={styles.field}>
            <Text style={[styles.label, { color: theme.textMuted }]}>Username</Text>
            <TextInput
              value={username}
              onChangeText={setUsername}
              placeholder="Enter username"
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
              returnKeyType="next"
              style={[
                styles.input,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
          </View>

          <View style={styles.field}>
            <Text style={[styles.label, { color: theme.textMuted }]}>Password</Text>
            <View
              style={[
                styles.passwordRow,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border },
              ]}
            >
              <TextInput
                value={password}
                onChangeText={setPassword}
                placeholder="Enter password"
                placeholderTextColor={theme.textMuted}
                secureTextEntry={!showPassword}
                autoCapitalize="none"
                autoCorrect={false}
                style={[styles.passwordInput, { color: theme.text }]}
                onSubmitEditing={handleSignIn}
              />
              <TouchableOpacity
                onPress={() => setShowPassword((prev) => !prev)}
                style={styles.eyeBtn}
                accessibilityLabel={showPassword ? "Hide password" : "Show password"}
              >
                <Ionicons
                  name={showPassword ? "eye-off-outline" : "eye-outline"}
                  size={20}
                  color={theme.textMuted}
                />
              </TouchableOpacity>
            </View>
          </View>

          {errorMsg && (
            <View style={[styles.errorBox, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}>
              <Ionicons name="alert-circle-outline" size={18} color={theme.danger} />
              <Text style={[styles.errorText, { color: theme.danger }]}>{errorMsg}</Text>
            </View>
          )}

          <TouchableOpacity
            onPress={handleSignIn}
            disabled={loading}
            style={[styles.submitBtn, { backgroundColor: theme.primary, opacity: loading ? 0.75 : 1 }]}
          >
            {loading ? (
              <ActivityIndicator size="small" color={theme.primaryText} />
            ) : (
              <Text style={[styles.submitText, { color: theme.primaryText }]}>Sign In</Text>
            )}
          </TouchableOpacity>
        </View>
      </ScrollView>

      {/* Edit API Server URL Modal */}
      <Modal
        visible={urlModalVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setUrlModalVisible(false)}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === "ios" ? "padding" : "height"}
          style={styles.modalBackdrop}
        >
          <View style={[styles.modalDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Text style={[styles.modalTitle, { color: theme.text }]}>Edit API Server URL</Text>
            <TextInput
              value={urlDraft}
              onChangeText={setUrlDraft}
              placeholder="https://hadlee-gallooned-miley.ngrok-free.app"
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
              keyboardType="url"
              style={[
                styles.input,
                { backgroundColor: theme.surfaceAlt, borderColor: theme.border, color: theme.text },
              ]}
            />
            <View style={styles.modalActions}>
              <TouchableOpacity
                onPress={() => setUrlModalVisible(false)}
                style={[styles.modalBtn, { borderColor: theme.border, borderWidth: 1 }]}
              >
                <Text style={{ color: theme.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={handleSaveServerUrl}
                style={[styles.modalBtn, { backgroundColor: theme.primary }]}
              >
                <Text style={{ color: "#FFFFFF", fontWeight: "700" }}>Save</Text>
              </TouchableOpacity>
            </View>
          </View>
        </KeyboardAvoidingView>
      </Modal>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  topRow: {
    flexDirection: "row",
    justifyContent: "flex-end",
    paddingHorizontal: 16,
    paddingTop: 12,
  },
  menuBtn: {
    width: 40,
    height: 40,
    borderRadius: 12,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  scroll: {
    flexGrow: 1,
    justifyContent: "center",
    paddingHorizontal: 20,
    paddingBottom: 40,
    gap: 24,
  },
  brand: {
    alignItems: "center",
    gap: 8,
  },
  logoCircle: {
    width: 68,
    height: 68,
    borderRadius: 20,
    justifyContent: "center",
    alignItems: "center",
    marginBottom: 4,
  },
  title: {
    fontSize: 25,
    fontWeight: "800",
  },
  subtitle: {
    fontSize: 13,
    textAlign: "center",
  },
  card: {
    borderRadius: 18,
    borderWidth: 1,
    padding: 18,
    gap: 14,
  },
  field: {
    gap: 6,
  },
  label: {
    fontSize: 12,
    fontWeight: "700",
  },
  input: {
    height: 46,
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    fontSize: 15,
  },
  passwordRow: {
    height: 46,
    borderRadius: 10,
    borderWidth: 1,
    flexDirection: "row",
    alignItems: "center",
  },
  passwordInput: {
    flex: 1,
    height: "100%",
    paddingHorizontal: 12,
    fontSize: 15,
  },
  eyeBtn: {
    paddingHorizontal: 12,
    height: "100%",
    justifyContent: "center",
  },
  errorBox: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    padding: 10,
    borderRadius: 10,
    borderWidth: 1,
  },
  errorText: {
    fontSize: 13,
    flex: 1,
    fontWeight: "500",
  },
  submitBtn: {
    height: 48,
    borderRadius: 12,
    justifyContent: "center",
    alignItems: "center",
    marginTop: 4,
  },
  submitText: {
    fontSize: 16,
    fontWeight: "700",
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
  modalActions: {
    flexDirection: "row",
    gap: 10,
  },
  modalBtn: {
    flex: 1,
    height: 42,
    borderRadius: 10,
    justifyContent: "center",
    alignItems: "center",
  },
});
