import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  FlatList,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import Toast from "react-native-toast-message";
import { OltStatusBar } from "../components/OltStatusBar";
import { OnuCard } from "../components/OnuCard";
import { extractApiError, getOltStatus, reconnectOlts, searchOnus } from "../services/api";
import { sendLocalNotification } from "../services/notifications";
import { addRecentSearch, loadRecentSearches } from "../services/storage";
import type { AppTheme } from "../theme";
import type { OltStatus, OnuMatch } from "../types";

interface Props {
  theme: AppTheme;
  onSelectOnu: (match: OnuMatch) => void;
  onOpenSettings: () => void;
  statusRefreshKey: number;
}

export function SearchScreen({ theme, onSelectOnu, onOpenSettings, statusRefreshKey }: Props) {
  const [olts, setOlts] = useState<OltStatus[]>([]);
  const [allOffline, setAllOffline] = useState(false);
  const [loadingStatus, setLoadingStatus] = useState(false);

  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [matches, setMatches] = useState<OnuMatch[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);

  const fetchStatus = useCallback(async (showFailoverToast = false) => {
    setLoadingStatus(true);
    try {
      const data = await getOltStatus();
      setOlts(data.olts);
      setAllOffline(data.all_offline);
      if (showFailoverToast) {
        if (data.all_offline) {
          Toast.show({ type: "error", text1: "Both OLTs offline", text2: "Tap Retry to reconnect" });
        } else if (data.connected_count < data.total_count) {
          const offline = data.olts.filter((o) => !o.connected).map((o) => o.olt_short).join(", ");
          const online = data.olts.filter((o) => o.connected).map((o) => o.olt_short).join(", ");
          Toast.show({
            type: "info",
            text1: `OLT ${offline} unreachable`,
            text2: `Searching OLT ${online} only`,
          });
        }
      }
    } catch (err) {
      Toast.show({ type: "error", text1: "Status check failed", text2: extractApiError(err) });
    } finally {
      setLoadingStatus(false);
    }
  }, []);

  useEffect(() => {
    loadRecentSearches().then(setRecentSearches).catch(() => undefined);
    fetchStatus(true);
  }, [fetchStatus, statusRefreshKey]);

  async function handleReconnect() {
    setLoadingStatus(true);
    try {
      const data = await reconnectOlts();
      setOlts(data.olts);
      setAllOffline(data.all_offline);
      if (data.all_offline) {
        Toast.show({ type: "error", text1: "Both OLTs still offline", text2: "Check LAN & try again" });
      } else if (data.connected_count < data.total_count) {
        const offline = data.olts.filter((o) => !o.connected).map((o) => o.olt_short).join(", ");
        const online = data.olts.filter((o) => o.connected).map((o) => o.olt_short).join(", ");
        Toast.show({
          type: "info",
          text1: `OLT ${offline} skipped (timeout)`,
          text2: `Connected to OLT ${online}`,
        });
      } else {
        Toast.show({ type: "success", text1: "All OLTs connected" });
      }
    } catch (err) {
      Toast.show({ type: "error", text1: "Reconnect failed", text2: extractApiError(err) });
    } finally {
      setLoadingStatus(false);
    }
  }

  async function runSearch(overrideQuery?: string) {
    const term = (overrideQuery ?? query).trim();
    if (!term) return;
    if (overrideQuery !== undefined) {
      setQuery(overrideQuery);
    }

    setSearching(true);
    setHasSearched(true);
    setWarnings([]);
    try {
      const resp = await searchOnus(term);
      setMatches(resp.matches);
      setWarnings(resp.warnings);
      const nextRecent = await addRecentSearch(term);
      setRecentSearches(nextRecent);

      if (resp.matches.length === 0) {
        Toast.show({ type: "info", text1: "No matching ONU found", text2: `Query: "${term}"` });
      } else {
        await sendLocalNotification(
          "ONU Scan Complete",
          `Found ${resp.matches.length} match(es) for "${term}".`
        );
      }
      if (resp.warnings.length > 0) {
        Toast.show({ type: "info", text1: "Scan warning", text2: resp.warnings[0] });
      }
    } catch (err) {
      setMatches([]);
      Toast.show({ type: "error", text1: "Search failed", text2: extractApiError(err) });
    } finally {
      setSearching(false);
    }
  }

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      <View style={styles.header}>
        <View>
          <Text style={[styles.title, { color: theme.text }]}>ONU Search</Text>
          <Text style={[styles.subtitle, { color: theme.textMuted }]}>
            Syrotech GPON Multi-OLT
          </Text>
        </View>
        <TouchableOpacity
          onPress={onOpenSettings}
          style={[styles.settingsBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
          accessibilityLabel="Open settings"
        >
          <Ionicons name="settings-outline" size={20} color={theme.text} />
        </TouchableOpacity>
      </View>

      <OltStatusBar
        olts={olts}
        loading={loadingStatus}
        onReconnect={handleReconnect}
        theme={theme}
      />

      {allOffline && (
        <View style={[styles.offlineBanner, { backgroundColor: theme.dangerBg, borderColor: theme.danger }]}>
          <View style={styles.offlineTextWrap}>
            <Ionicons name="cloud-offline-outline" size={20} color={theme.danger} />
            <Text style={[styles.offlineText, { color: theme.danger }]}>
              Both OLTs are offline. Tap Retry when network is back.
            </Text>
          </View>
          <TouchableOpacity
            onPress={handleReconnect}
            disabled={loadingStatus}
            style={[styles.retryBtn, { backgroundColor: theme.danger }]}
          >
            <Text style={styles.retryText}>Retry</Text>
          </TouchableOpacity>
        </View>
      )}

      <View style={styles.searchRow}>
        <View
          style={[
            styles.searchBox,
            { backgroundColor: theme.surface, borderColor: theme.border },
          ]}
        >
          <Ionicons name="search" size={18} color={theme.textMuted} />
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="Search ONU / Customer Name..."
            placeholderTextColor={theme.textMuted}
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="search"
            onSubmitEditing={() => runSearch()}
            style={[styles.searchInput, { color: theme.text }]}
          />
          {!!query && (
            <TouchableOpacity onPress={() => setQuery("")} accessibilityLabel="Clear search">
              <Ionicons name="close-circle" size={18} color={theme.textMuted} />
            </TouchableOpacity>
          )}
        </View>

        <TouchableOpacity
          onPress={() => runSearch()}
          disabled={searching || !query.trim()}
          style={[
            styles.searchBtn,
            { backgroundColor: theme.primary, opacity: searching || !query.trim() ? 0.65 : 1 },
          ]}
        >
          {searching ? (
            <ActivityIndicator size="small" color="#FFFFFF" />
          ) : (
            <Text style={styles.searchBtnText}>Search</Text>
          )}
        </TouchableOpacity>
      </View>

      {recentSearches.length > 0 && (
        <View style={styles.recentWrap}>
          <Text style={[styles.recentLabel, { color: theme.textMuted }]}>Recent</Text>
          <View style={styles.chipsRow}>
            {recentSearches.map((item) => (
              <TouchableOpacity
                key={item}
                onPress={() => runSearch(item)}
                style={[styles.chip, { backgroundColor: theme.surface, borderColor: theme.border }]}
              >
                <Text style={[styles.chipText, { color: theme.text }]}>{item}</Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>
      )}

      {warnings.length > 0 && (
        <View style={[styles.warnBox, { backgroundColor: theme.warningBg, borderColor: theme.warning }]}>
          {warnings.map((w, i) => (
            <Text key={i} style={[styles.warnText, { color: theme.warning }]}>
              • {w}
            </Text>
          ))}
        </View>
      )}

      {searching ? (
        <View style={styles.centerState}>
          <ActivityIndicator size="large" color={theme.primary} />
          <Text style={[styles.stateText, { color: theme.textMuted }]}>
            Scanning 16 PON ports per connected OLT...
          </Text>
        </View>
      ) : (
        <FlatList
          data={matches}
          keyExtractor={(item, idx) => `${item.olt_short}-${item.onu_id}-${idx}`}
          renderItem={({ item }) => (
            <OnuCard item={item} onPress={onSelectOnu} theme={theme} />
          )}
          contentContainerStyle={styles.listContent}
          ListEmptyComponent={
            <View style={styles.centerState}>
              <Ionicons
                name={hasSearched ? "search-outline" : "radio-outline"}
                size={38}
                color={theme.textMuted}
              />
              <Text style={[styles.stateText, { color: theme.textMuted }]}>
                {hasSearched
                  ? "No matching ONUs found."
                  : "Enter a customer name, ONU ID, or serial number to search."}
              </Text>
            </View>
          }
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingHorizontal: 16,
    paddingTop: 12,
    gap: 12,
  },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  title: {
    fontSize: 22,
    fontWeight: "800",
  },
  subtitle: {
    fontSize: 12,
    fontWeight: "500",
  },
  settingsBtn: {
    width: 40,
    height: 40,
    borderRadius: 12,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  offlineBanner: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
    gap: 10,
  },
  offlineTextWrap: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  offlineText: {
    fontSize: 13,
    fontWeight: "600",
    flex: 1,
  },
  retryBtn: {
    alignSelf: "flex-start",
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 8,
  },
  retryText: {
    color: "#FFFFFF",
    fontSize: 13,
    fontWeight: "700",
  },
  searchRow: {
    flexDirection: "row",
    gap: 8,
  },
  searchBox: {
    flex: 1,
    height: 46,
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
    fontSize: 15,
  },
  searchBtn: {
    height: 46,
    paddingHorizontal: 16,
    borderRadius: 12,
    justifyContent: "center",
    alignItems: "center",
  },
  searchBtnText: {
    color: "#FFFFFF",
    fontWeight: "700",
    fontSize: 14,
  },
  recentWrap: {
    gap: 6,
  },
  recentLabel: {
    fontSize: 11,
    fontWeight: "700",
    textTransform: "uppercase",
    letterSpacing: 0.5,
  },
  chipsRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 6,
  },
  chip: {
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 11,
    paddingVertical: 5,
  },
  chipText: {
    fontSize: 12,
    fontWeight: "600",
  },
  warnBox: {
    borderRadius: 10,
    borderWidth: 1,
    padding: 10,
    gap: 4,
  },
  warnText: {
    fontSize: 12,
    fontWeight: "600",
  },
  listContent: {
    gap: 10,
    paddingBottom: 24,
    flexGrow: 1,
  },
  centerState: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    paddingVertical: 48,
    gap: 10,
  },
  stateText: {
    fontSize: 14,
    textAlign: "center",
  },
});
