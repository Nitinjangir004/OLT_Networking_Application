import React, { useCallback, useEffect, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import Toast from "react-native-toast-message";
import { NotesModal, type NoteTarget } from "../components/NotesModal";
import { OltStatusBar } from "../components/OltStatusBar";
import { OnuTable } from "../components/OnuTable";
import {
  extractApiError,
  getOltStatus,
  getPortOnus,
  reconnectOlts,
  searchOnus,
} from "../services/api";
import { addRecentSearch, loadRecentSearches } from "../services/storage";
import type { AppTheme } from "../theme";
import type { OltStatus, OnuMatch, SearchGroup } from "../types";

interface Props {
  theme: AppTheme;
  onSelectOnu: (match: OnuMatch) => void;
  onOpenSettings: () => void;
  onOpenNotes: () => void;
  statusRefreshKey: number;
}

const DEFAULT_PORT_COUNT: Record<string, number> = { "200": 8, "201": 16 };
const INITIAL_VISIBLE_COUNT = 12;

export function SearchScreen({
  theme,
  onSelectOnu,
  onOpenSettings,
  onOpenNotes,
  statusRefreshKey,
}: Props) {
  const [olts, setOlts] = useState<OltStatus[]>([]);
  const [allOffline, setAllOffline] = useState(false);
  const [loadingStatus, setLoadingStatus] = useState(false);

  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [isSearchMode, setIsSearchMode] = useState(false);
  const [searchFilter, setSearchFilter] = useState<"all" | "200" | "201">("all");
  const [groups, setGroups] = useState<SearchGroup[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const [visiblePerGroup, setVisiblePerGroup] = useState<Record<string, number>>({});

  // Before-Search Browse State (shows ONLY one OLT at a time: 200 OR 201)
  const [browseOlt, setBrowseOlt] = useState<"200" | "201">("200");
  const [browsePort, setBrowsePort] = useState<number>(1);
  const [portPickerVisible, setPortPickerVisible] = useState(false);
  const [portTotalCount, setPortTotalCount] = useState<number>(8);
  const [onuCountLabel, setOnuCountLabel] = useState<string>("—");
  const [portOnus, setPortOnus] = useState<OnuMatch[]>([]);
  const [loadingPort, setLoadingPort] = useState(false);
  const [browseVisibleCount, setBrowseVisibleCount] = useState<number>(20);

  // Per-ONU Note Modal
  const [noteTarget, setNoteTarget] = useState<NoteTarget | null>(null);

  const fetchStatus = useCallback(async (showFailoverToast = false) => {
    setLoadingStatus(true);
    try {
      const data = await getOltStatus();
      // Keep 200 before 201
      const sorted = [...data.olts].sort((a, b) => (a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0));
      setOlts(sorted);
      setAllOffline(data.all_offline);
      if (showFailoverToast) {
        if (data.all_offline) {
          Toast.show({ type: "error", text1: "Both OLTs offline", text2: "Tap Reconnect to retry" });
        } else if (data.connected_count < data.total_count) {
          const offline = sorted.filter((o) => !o.connected).map((o) => o.olt_short).join(", ");
          const online = sorted.filter((o) => o.connected).map((o) => o.olt_short).join(", ");
          Toast.show({
            type: "info",
            text1: `OLT ${offline} unreachable`,
            text2: `Active: OLT ${online}`,
          });
        }
      }
    } catch (err) {
      Toast.show({ type: "error", text1: "Status check failed", text2: extractApiError(err) });
    } finally {
      setLoadingStatus(false);
    }
  }, []);

  const loadPortView = useCallback(async (olt: "200" | "201", ponid: number) => {
    setLoadingPort(true);
    setBrowseVisibleCount(20);
    try {
      const data = await getPortOnus(olt, ponid, true);
      setPortTotalCount(data.total_ports || DEFAULT_PORT_COUNT[olt] || 8);
      setOnuCountLabel(data.onu_count || `${data.online_count}/${data.total_count}`);
      setPortOnus(data.onus);
    } catch (err) {
      setPortOnus([]);
      setOnuCountLabel("—");
      Toast.show({
        type: "error",
        text1: `OLT ${olt} PON${ponid} load failed`,
        text2: extractApiError(err),
      });
    } finally {
      setLoadingPort(false);
    }
  }, []);

  useEffect(() => {
    loadRecentSearches().then(setRecentSearches).catch(() => undefined);
    fetchStatus(true);
  }, [fetchStatus, statusRefreshKey]);

  useEffect(() => {
    if (!isSearchMode) {
      const maxPorts = DEFAULT_PORT_COUNT[browseOlt] || 8;
      const safePort = browsePort > maxPorts ? 1 : browsePort;
      if (safePort !== browsePort) {
        setBrowsePort(safePort);
        return;
      }
      setPortTotalCount(maxPorts);
      loadPortView(browseOlt, safePort);
    }
  }, [browseOlt, browsePort, isSearchMode, statusRefreshKey, loadPortView]);

  async function handleReconnect() {
    setLoadingStatus(true);
    try {
      const data = await reconnectOlts();
      const sorted = [...data.olts].sort((a, b) => (a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0));
      setOlts(sorted);
      setAllOffline(data.all_offline);
      if (data.all_offline) {
        Toast.show({ type: "error", text1: "Both OLTs offline", text2: "Check LAN & retry" });
      } else if (data.connected_count < data.total_count) {
        const offline = sorted.filter((o) => !o.connected).map((o) => o.olt_short).join(", ");
        const online = sorted.filter((o) => o.connected).map((o) => o.olt_short).join(", ");
        Toast.show({
          type: "info",
          text1: `OLT ${offline} skipped`,
          text2: `Connected to OLT ${online}`,
        });
      } else {
        Toast.show({ type: "success", text1: "All OLTs connected" });
        if (!isSearchMode) loadPortView(browseOlt, browsePort);
      }
    } catch (err) {
      Toast.show({ type: "error", text1: "Reconnect failed", text2: extractApiError(err) });
    } finally {
      setLoadingStatus(false);
    }
  }

  async function runSearch(overrideQuery?: string) {
    const rawTerm = (overrideQuery ?? query).trim();
    if (!rawTerm) {
      setIsSearchMode(false);
      setGroups([]);
      setWarnings([]);
      return;
    }
    const lowerTerm = rawTerm.toLowerCase();
    setQuery(rawTerm);
    setSearching(true);
    setIsSearchMode(true);
    setWarnings([]);
    setVisiblePerGroup({});

    try {
      const resp = await searchOnus(lowerTerm, "all", true);
      // Guarantee 200 first, then 201
      const ordered = [...(resp.groups || [])].sort((a, b) =>
        a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0
      );
      setGroups(ordered);
      setWarnings(resp.warnings || []);

      const nextRecent = await addRecentSearch(lowerTerm);
      setRecentSearches(nextRecent);

      const totalFound = ordered.reduce((sum, g) => sum + g.count, 0);
      if (totalFound === 0) {
        Toast.show({ type: "info", text1: "No matching ONU found", text2: `"${lowerTerm}"` });
      } else {
        Toast.show({
          type: "success",
          text1: `Found ${totalFound} match(es)`,
          text2: ordered.map((g) => `OLT ${g.olt_short}: ${g.count}`).join(" • "),
          visibilityTime: 2200,
        });
      }
      if (resp.warnings && resp.warnings.length > 0) {
        Toast.show({ type: "info", text1: "Scan note", text2: resp.warnings[0] });
      }
    } catch (err) {
      setGroups([]);
      Toast.show({ type: "error", text1: "Search failed", text2: extractApiError(err) });
    } finally {
      setSearching(false);
    }
  }

  function clearSearch() {
    setQuery("");
    setIsSearchMode(false);
    setGroups([]);
    setWarnings([]);
    setSearchFilter("all");
  }

  function handleSelectBrowseOlt(nextOlt: "200" | "201") {
    if (nextOlt === browseOlt) return;
    setBrowseOlt(nextOlt);
    setBrowsePort(1);
  }

  function refreshCurrentListAfterNoteChange() {
    if (isSearchMode && query.trim()) {
      runSearch(query);
    } else if (!isSearchMode) {
      loadPortView(browseOlt, browsePort);
    }
  }

  const displayedGroups = groups.filter((g) =>
    searchFilter === "all" ? true : g.olt_short === searchFilter
  );

  const portNumbers = Array.from({ length: portTotalCount }, (_, i) => i + 1);

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      {/* Header */}
      <View style={styles.header}>
        <View style={{ flex: 1 }}>
          <Text style={[styles.title, { color: theme.text }]}>ONU Search</Text>
          <Text style={[styles.subtitle, { color: theme.textMuted }]}>
            Syrotech GPON Multi-OLT
          </Text>
        </View>
        <TouchableOpacity
          onPress={onOpenNotes}
          style={[styles.headerBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
          accessibilityLabel="Open all notes"
        >
          <Ionicons name="document-text-outline" size={18} color={theme.primary} />
          <Text style={{ color: theme.primary, fontSize: 12, fontWeight: "700" }}>Notes</Text>
        </TouchableOpacity>
        <TouchableOpacity
          onPress={onOpenSettings}
          style={[styles.iconBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
          accessibilityLabel="Open settings"
        >
          <Ionicons name="settings-outline" size={20} color={theme.text} />
        </TouchableOpacity>
      </View>

      <ScrollView
        contentContainerStyle={styles.scrollContent}
        keyboardShouldPersistTaps="handled"
      >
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

        {/* Search Input */}
        <View style={styles.searchRow}>
          <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Ionicons name="search" size={18} color={theme.textMuted} />
            <TextInput
              value={query}
              onChangeText={setQuery}
              placeholder="Search ONU / Customer Name..."
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
              returnKeyType="search"
              onSubmitEditing={() => runSearch()}
              style={[styles.searchInput, { color: theme.text }]}
            />
            {!!query && (
              <TouchableOpacity onPress={clearSearch} accessibilityLabel="Clear search">
                <Ionicons name="close-circle" size={18} color={theme.textMuted} />
              </TouchableOpacity>
            )}
          </View>

          <TouchableOpacity
            onPress={() => runSearch()}
            disabled={searching}
            style={[styles.searchBtn, { backgroundColor: theme.primary, opacity: searching ? 0.7 : 1 }]}
          >
            {searching ? (
              <ActivityIndicator size="small" color="#FFFFFF" />
            ) : (
              <Text style={styles.searchBtnText}>Search</Text>
            )}
          </TouchableOpacity>
        </View>

        {/* Recent Searches */}
        {recentSearches.length > 0 && (
          <View style={styles.recentWrap}>
            <Text style={[styles.sectionMicro, { color: theme.textMuted }]}>Recent</Text>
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

        {/* ================================================================ */}
        {/* MODE A: AFTER SEARCH (Separated 200 List first, then 201 List)   */}
        {/* ================================================================ */}
        {isSearchMode ? (
          <View style={{ gap: 12 }}>
            <View style={styles.filterHeader}>
              <Text style={[styles.sectionMicro, { color: theme.textMuted }]}>Filter</Text>
              <TouchableOpacity onPress={clearSearch}>
                <Text style={{ color: theme.primary, fontSize: 12, fontWeight: "700" }}>
                  Back to Port View
                </Text>
              </TouchableOpacity>
            </View>

            <View style={[styles.segmentBar, { backgroundColor: theme.surface, borderColor: theme.border }]}>
              {(["all", "200", "201"] as const).map((opt) => {
                const active = searchFilter === opt;
                return (
                  <TouchableOpacity
                    key={opt}
                    onPress={() => setSearchFilter(opt)}
                    style={[styles.segmentBtn, { backgroundColor: active ? theme.primary : "transparent" }]}
                  >
                    <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "700", fontSize: 13 }}>
                      {opt === "all" ? "All" : `OLT ${opt}`}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>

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
                  Searching OLT 200 & OLT 201...
                </Text>
              </View>
            ) : displayedGroups.length === 0 ? (
              <View style={styles.centerState}>
                <Ionicons name="search-outline" size={36} color={theme.textMuted} />
                <Text style={[styles.stateText, { color: theme.textMuted }]}>
                  No matching ONUs found.
                </Text>
              </View>
            ) : (
              displayedGroups.map((group) => {
                const maxVis = visiblePerGroup[group.olt_short] || INITIAL_VISIBLE_COUNT;
                return (
                  <View key={group.olt_short} style={{ gap: 6 }}>
                    <View style={styles.groupHeading}>
                      <Text style={[styles.groupTitle, { color: theme.text }]}>
                        {group.olt_short} List
                      </Text>
                      <Text style={{ color: theme.textMuted, fontSize: 12, fontWeight: "700" }}>
                        {group.count} result(s)
                      </Text>
                    </View>
                    <OnuTable
                      items={group.matches}
                      theme={theme}
                      onPressOnu={onSelectOnu}
                      onPressNotes={(item) =>
                        setNoteTarget({
                          olt_short: item.olt_short,
                          onu_name: item.description,
                          onu_id: item.onu_id,
                          pon_port: item.pon_port,
                        })
                      }
                      maxVisible={maxVis}
                      onShowMore={() =>
                        setVisiblePerGroup((prev) => ({
                          ...prev,
                          [group.olt_short]: maxVis + 20,
                        }))
                      }
                      emptyText={`No match on OLT ${group.olt_short}.`}
                    />
                  </View>
                );
              })
            )}
          </View>
        ) : (
          /* ================================================================ */
          /* MODE B: BEFORE SEARCH (One OLT at a time + Port ID + ONU Count)  */
          /* ================================================================ */
          <View style={{ gap: 12 }}>
            <View style={[styles.segmentBar, { backgroundColor: theme.surface, borderColor: theme.border }]}>
              {(["200", "201"] as const).map((oltKey) => {
                const active = browseOlt === oltKey;
                const portsLabel = oltKey === "200" ? "8 PON" : "16 PON";
                return (
                  <TouchableOpacity
                    key={oltKey}
                    onPress={() => handleSelectBrowseOlt(oltKey)}
                    style={[styles.segmentBtn, { backgroundColor: active ? theme.primary : "transparent" }]}
                  >
                    <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "800", fontSize: 13 }}>
                      {oltKey} ({portsLabel})
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>

            {/* Port ID dropdown + ONU Count row matching hand-drawn diagram */}
            <View style={[styles.controlsCard, { backgroundColor: theme.surface, borderColor: theme.border }]}>
              <View style={styles.controlItem}>
                <Text style={[styles.controlLabel, { color: theme.textMuted }]}>Port ID</Text>
                <TouchableOpacity
                  onPress={() => setPortPickerVisible(true)}
                  style={[styles.dropdownBtn, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
                >
                  <Text style={{ color: theme.text, fontWeight: "700", fontSize: 14 }}>
                    PON-{browsePort}
                  </Text>
                  <Ionicons name="chevron-down" size={16} color={theme.textMuted} />
                </TouchableOpacity>
              </View>

              <View style={styles.controlItem}>
                <Text style={[styles.controlLabel, { color: theme.textMuted }]}>ONU Count</Text>
                <View style={[styles.countBox, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}>
                  <Text style={{ color: theme.text, fontWeight: "800", fontSize: 14 }}>
                    {onuCountLabel}
                  </Text>
                </View>
              </View>

              <TouchableOpacity
                onPress={() => loadPortView(browseOlt, browsePort)}
                disabled={loadingPort}
                style={[styles.reloadPortBtn, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
                accessibilityLabel="Refresh port list"
              >
                {loadingPort ? (
                  <ActivityIndicator size="small" color={theme.primary} />
                ) : (
                  <Ionicons name="refresh" size={18} color={theme.primary} />
                )}
              </TouchableOpacity>
            </View>

            {loadingPort ? (
              <View style={styles.centerState}>
                <ActivityIndicator size="large" color={theme.primary} />
                <Text style={[styles.stateText, { color: theme.textMuted }]}>
                  Loading OLT {browseOlt} • PON{browsePort} ONUs & RX levels...
                </Text>
              </View>
            ) : (
              <OnuTable
                items={portOnus}
                theme={theme}
                onPressOnu={onSelectOnu}
                onPressNotes={(item) =>
                  setNoteTarget({
                    olt_short: item.olt_short,
                    onu_name: item.description,
                    onu_id: item.onu_id,
                    pon_port: item.pon_port,
                  })
                }
                maxVisible={browseVisibleCount}
                onShowMore={() => setBrowseVisibleCount((c) => c + 25)}
                emptyText={`No ONUs found on OLT ${browseOlt} PON${browsePort}.`}
              />
            )}
          </View>
        )}
      </ScrollView>

      {/* Port ID Picker Modal (1-8 for 200, 1-16 for 201) */}
      <Modal
        visible={portPickerVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setPortPickerVisible(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={[styles.pickerDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <View style={styles.pickerHeader}>
              <Text style={[styles.pickerTitle, { color: theme.text }]}>
                Select Port ID — OLT {browseOlt}
              </Text>
              <TouchableOpacity onPress={() => setPortPickerVisible(false)}>
                <Ionicons name="close" size={22} color={theme.text} />
              </TouchableOpacity>
            </View>
            <View style={styles.portGrid}>
              {portNumbers.map((num) => {
                const active = num === browsePort;
                return (
                  <TouchableOpacity
                    key={num}
                    onPress={() => {
                      setPortPickerVisible(false);
                      setBrowsePort(num);
                    }}
                    style={[
                      styles.portTile,
                      {
                        backgroundColor: active ? theme.primary : theme.surfaceAlt,
                        borderColor: active ? theme.primary : theme.border,
                      },
                    ]}
                  >
                    <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "700", fontSize: 13 }}>
                      PON-{num}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>
          </View>
        </View>
      </Modal>

      <NotesModal
        visible={!!noteTarget}
        target={noteTarget}
        theme={theme}
        onClose={() => setNoteTarget(null)}
        onChanged={refreshCurrentListAfterNoteChange}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingHorizontal: 14,
    paddingTop: 10,
  },
  header: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    marginBottom: 10,
  },
  title: {
    fontSize: 21,
    fontWeight: "800",
  },
  subtitle: {
    fontSize: 12,
    fontWeight: "500",
  },
  headerBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    height: 38,
    paddingHorizontal: 10,
    borderRadius: 10,
    borderWidth: 1,
  },
  iconBtn: {
    width: 38,
    height: 38,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  scrollContent: {
    gap: 11,
    paddingBottom: 32,
  },
  offlineBanner: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
    gap: 8,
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
    height: 45,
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
  searchBtn: {
    height: 45,
    paddingHorizontal: 15,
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
  sectionMicro: {
    fontSize: 11,
    fontWeight: "800",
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
    paddingHorizontal: 10,
    paddingVertical: 4,
  },
  chipText: {
    fontSize: 12,
    fontWeight: "600",
  },
  filterHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  segmentBar: {
    flexDirection: "row",
    borderRadius: 12,
    borderWidth: 1,
    padding: 4,
    gap: 4,
  },
  segmentBtn: {
    flex: 1,
    paddingVertical: 9,
    borderRadius: 9,
    alignItems: "center",
  },
  controlsCard: {
    flexDirection: "row",
    alignItems: "flex-end",
    borderRadius: 12,
    borderWidth: 1,
    padding: 10,
    gap: 10,
  },
  controlItem: {
    flex: 1,
    gap: 4,
  },
  controlLabel: {
    fontSize: 11,
    fontWeight: "700",
  },
  dropdownBtn: {
    height: 40,
    borderRadius: 9,
    borderWidth: 1,
    paddingHorizontal: 12,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  countBox: {
    height: 40,
    borderRadius: 9,
    borderWidth: 1,
    paddingHorizontal: 12,
    justifyContent: "center",
    alignItems: "center",
  },
  reloadPortBtn: {
    width: 40,
    height: 40,
    borderRadius: 9,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  groupHeading: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 2,
  },
  groupTitle: {
    fontSize: 16,
    fontWeight: "800",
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
  centerState: {
    alignItems: "center",
    paddingVertical: 32,
    gap: 10,
  },
  stateText: {
    fontSize: 13,
    textAlign: "center",
  },
  modalBackdrop: {
    flex: 1,
    backgroundColor: "rgba(0,0,0,0.5)",
    justifyContent: "center",
    padding: 20,
  },
  pickerDialog: {
    borderRadius: 16,
    borderWidth: 1,
    padding: 16,
    gap: 14,
  },
  pickerHeader: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  pickerTitle: {
    fontSize: 16,
    fontWeight: "800",
  },
  portGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
  },
  portTile: {
    width: "22.5%",
    paddingVertical: 11,
    borderRadius: 9,
    borderWidth: 1,
    alignItems: "center",
  },
});
