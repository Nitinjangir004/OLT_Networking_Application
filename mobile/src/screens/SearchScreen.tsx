import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ActivityIndicator,
  Modal,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  TouchableOpacity,
  View,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import Toast from "react-native-toast-message";
import { OnuTable, formatShortOnuId } from "../components/OnuTable";
import {
  extractApiError,
  fetchRxBatch,
  fetchWanStatusBatch,
  getOltStatus,
  getPortOnus,
  reconnectOlts,
  searchOnus,
} from "../services/api";
import { addRecentOnu, loadRecentOnus } from "../services/storage";
import type { AppTheme } from "../theme";
import type { OltStatus, OnuMatch, SearchGroup } from "../types";

export interface SearchScreenHandle {
  handleBackFromSearch: () => boolean;
  invalidateAfterAction: (oltShort: string, ponPort?: string) => void;
}

interface Props {
  theme: AppTheme;
  onSelectOnu: (match: OnuMatch) => void;
  onOpenSettings: () => void;
  onOpenNotes: () => void;
  statusRefreshKey: number;
}

interface CachedPortData {
  totalPorts: number;
  onuCount: string;
  onus: OnuMatch[];
}

const DEFAULT_PORT_COUNT: Record<string, number> = { "200": 8, "201": 16 };
const INITIAL_VISIBLE_COUNT = 12;

function sortItems(items: OnuMatch[], offlineFirst: boolean, sortByRx: boolean, rxOn: boolean): OnuMatch[] {
  const copy = [...items];
  copy.sort((a, b) => {
    if (offlineFirst) {
      const aOff = a.status.trim().toLowerCase() !== "online" ? 0 : 1;
      const bOff = b.status.trim().toLowerCase() !== "online" ? 0 : 1;
      if (aOff !== bOff) return aOff - bOff;
    }
    if (sortByRx && rxOn) {
      // Weakest (most negative) RX dBm first; missing readings last
      const aVal = a.rx_dbm !== null && !Number.isNaN(a.rx_dbm) ? a.rx_dbm : 999;
      const bVal = b.rx_dbm !== null && !Number.isNaN(b.rx_dbm) ? b.rx_dbm : 999;
      if (aVal !== bVal) return aVal - bVal;
    }
    return 0;
  });
  return copy;
}

export const SearchScreen = forwardRef<SearchScreenHandle, Props>(function SearchScreen(
  { theme, onSelectOnu, onOpenSettings, onOpenNotes, statusRefreshKey },
  ref
) {
  const [olts, setOlts] = useState<OltStatus[]>([]);
  const [statusModalVisible, setStatusModalVisible] = useState(false);
  const [loadingStatus, setLoadingStatus] = useState(false);

  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [isSearchMode, setIsSearchMode] = useState(false);
  const [searchFilter, setSearchFilter] = useState<"all" | "200" | "201">("all");
  const [groups, setGroups] = useState<SearchGroup[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [visiblePerGroup, setVisiblePerGroup] = useState<Record<string, number>>({});

  // Recently viewed ONUs (show 3 + "More" modal for all)
  const [recentOnus, setRecentOnus] = useState<OnuMatch[]>([]);
  const [recentModalVisible, setRecentModalVisible] = useState(false);

  // Independent RX and WAN toggles (both default OFF for low latency) + Sort
  const [showRx, setShowRx] = useState(false);
  const [showWan, setShowWan] = useState(false);
  const [loadingRx, setLoadingRx] = useState(false);
  const [loadingWan, setLoadingWan] = useState(false);
  const [offlineFirst, setOfflineFirst] = useState(false);
  const [sortByRx, setSortByRx] = useState(false);

  // Browse State (one OLT at a time: 200 OR 201) + client-side port cache
  const [browseOlt, setBrowseOlt] = useState<"200" | "201">("200");
  const [browsePort, setBrowsePort] = useState<number>(1);
  const [portPickerVisible, setPortPickerVisible] = useState(false);
  const [portTotalCount, setPortTotalCount] = useState<number>(8);
  const [onuCountLabel, setOnuCountLabel] = useState<string>("—");
  const [portOnus, setPortOnus] = useState<OnuMatch[]>([]);
  const [loadingPort, setLoadingPort] = useState(false);

  const portCacheRef = useRef<Record<string, CachedPortData>>({});
  const lastStatusKeyRef = useRef<number>(-1);

  const markAllOffline = useCallback((reason: string) => {
    setOlts((prev) => {
      if (prev.length === 0) {
        return [
          {
            olt_short: "200",
            configured_origin: "",
            active_origin: null,
            connected: false,
            response_time_ms: null,
            error: reason,
          },
          {
            olt_short: "201",
            configured_origin: "",
            active_origin: null,
            connected: false,
            response_time_ms: null,
            error: reason,
          },
        ];
      }
      return prev.map((o) => ({
        ...o,
        connected: false,
        response_time_ms: null,
        error: reason,
      }));
    });
  }, []);

  const isServerUnreachableError = useCallback((err: unknown): boolean => {
    if (err && typeof err === "object") {
      const e = err as { response?: { status?: number }; code?: string };
      if (!e.response) return true;
      if (e.code === "ECONNABORTED") return true;
      if (e.response.status === 503) return true;
    }
    return false;
  }, []);

  const fetchStatus = useCallback(async (showToast = false) => {
    setLoadingStatus(true);
    try {
      const data = await getOltStatus();
      const sorted = [...data.olts].sort((a, b) =>
        a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0
      );
      setOlts(sorted);
      if (showToast && data.all_offline) {
        Toast.show({ type: "error", text1: "Both OLTs offline", text2: "Tap status circle to reconnect" });
      }
    } catch (err) {
      const msg = extractApiError(err);
      if (isServerUnreachableError(err)) {
        markAllOffline("API server unreachable");
      }
      if (showToast) {
        Toast.show({ type: "error", text1: "Status check failed", text2: msg });
      }
    } finally {
      setLoadingStatus(false);
    }
  }, [isServerUnreachableError, markAllOffline]);

  const populateRxForOltItems = useCallback(
    async (oltShort: string, items: OnuMatch[]): Promise<Record<string, { rx_optical_level: string; rx_dbm: number | null }>> => {
      const missing = items.filter(
        (it) => it.olt_short === oltShort && it.optical_href && it.rx_dbm === null && it.rx_optical_level === "Not reported"
      );
      if (missing.length === 0) return {};
      const resp = await fetchRxBatch(
        oltShort,
        missing.map((m) => ({ key: m.onu_id, optical_href: String(m.optical_href) }))
      );
      return resp.readings || {};
    },
    []
  );

  const applyRxReadings = useCallback(
    (
      list: OnuMatch[],
      oltShort: string,
      readings: Record<string, { rx_optical_level: string; rx_dbm: number | null }>
    ): OnuMatch[] =>
      list.map((item) => {
        if (item.olt_short !== oltShort) return item;
        const hit = readings[item.onu_id];
        if (!hit) return item;
        return { ...item, rx_optical_level: hit.rx_optical_level, rx_dbm: hit.rx_dbm };
      }),
    []
  );

  const populateWanForOltItems = useCallback(
    async (oltShort: string, items: OnuMatch[]): Promise<Record<string, { wan_status: string }>> => {
      const missing = items.filter(
        (it) => it.olt_short === oltShort && it.config_href && !it.wan_status
      );
      if (missing.length === 0) return {};
      const resp = await fetchWanStatusBatch(
        oltShort,
        missing.map((m) => ({ key: m.onu_id, config_href: String(m.config_href) }))
      );
      return resp.statuses || {};
    },
    []
  );

  const applyWanStatuses = useCallback(
    (
      list: OnuMatch[],
      oltShort: string,
      statuses: Record<string, { wan_status: string }>
    ): OnuMatch[] =>
      list.map((item) => {
        if (item.olt_short !== oltShort) return item;
        const hit = statuses[item.onu_id];
        if (!hit) return item;
        return { ...item, wan_status: hit.wan_status };
      }),
    []
  );

  const loadPortView = useCallback(
    async (olt: "200" | "201", ponid: number, forceRefresh = false) => {
      const cacheKey = `${olt}:${ponid}`;
      const cached = portCacheRef.current[cacheKey];
      if (!forceRefresh && cached) {
        setPortTotalCount(cached.totalPorts);
        setOnuCountLabel(cached.onuCount);
        setPortOnus(cached.onus);
        return;
      }

      setLoadingPort(true);
      try {
        const data = await getPortOnus(olt, ponid, showRx);
        const total = data.total_ports || DEFAULT_PORT_COUNT[olt] || 8;
        const countStr = data.onu_count || `${data.online_count}/${data.total_count}`;
        portCacheRef.current[cacheKey] = {
          totalPorts: total,
          onuCount: countStr,
          onus: data.onus,
        };
        setPortTotalCount(total);
        setOnuCountLabel(countStr);
        setPortOnus(data.onus);
      } catch (err) {
        if (!cached) {
          setPortOnus([]);
          setOnuCountLabel("—");
        }
        if (isServerUnreachableError(err)) {
          markAllOffline("API server unreachable");
        }
        Toast.show({
          type: "error",
          text1: `OLT ${olt} PON${ponid} load failed`,
          text2: extractApiError(err),
        });
      } finally {
        setLoadingPort(false);
      }
    },
    [showRx, isServerUnreachableError, markAllOffline]
  );

  // Initial load + explicit server URL / login refresh only
  useEffect(() => {
    if (lastStatusKeyRef.current === statusRefreshKey) return;
    lastStatusKeyRef.current = statusRefreshKey;
    portCacheRef.current = {};
    loadRecentOnus().then(setRecentOnus).catch(() => undefined);
    fetchStatus(true);
    loadPortView(browseOlt, browsePort, true);
  }, [statusRefreshKey, fetchStatus, loadPortView, browseOlt, browsePort]);

  const handleToggleRx = useCallback(
    async (enabled: boolean) => {
      setShowRx(enabled);
      if (!enabled) {
        setSortByRx(false);
        return;
      }
      setLoadingRx(true);
      try {
        if (isSearchMode) {
          const nextGroups: SearchGroup[] = [];
          for (const g of groups) {
            const readings = await populateRxForOltItems(g.olt_short, g.matches);
            const updatedMatches =
              Object.keys(readings).length > 0
                ? applyRxReadings(g.matches, g.olt_short, readings)
                : g.matches;
            nextGroups.push({ ...g, matches: updatedMatches });
          }
          setGroups(nextGroups);
        } else {
          const readings = await populateRxForOltItems(browseOlt, portOnus);
          if (Object.keys(readings).length > 0) {
            const updated = applyRxReadings(portOnus, browseOlt, readings);
            setPortOnus(updated);
            const key = `${browseOlt}:${browsePort}`;
            if (portCacheRef.current[key]) {
              portCacheRef.current[key] = { ...portCacheRef.current[key], onus: updated };
            }
          }
        }
      } catch (err) {
        Toast.show({ type: "error", text1: "RX fetch failed", text2: extractApiError(err) });
      } finally {
        setLoadingRx(false);
      }
    },
    [isSearchMode, groups, browseOlt, browsePort, portOnus, populateRxForOltItems, applyRxReadings]
  );

  const handleToggleWan = useCallback(
    async (enabled: boolean) => {
      setShowWan(enabled);
      if (!enabled) {
        return;
      }
      setLoadingWan(true);
      try {
        if (isSearchMode) {
          const nextGroups: SearchGroup[] = [];
          for (const g of groups) {
            const statuses = await populateWanForOltItems(g.olt_short, g.matches);
            const updatedMatches =
              Object.keys(statuses).length > 0
                ? applyWanStatuses(g.matches, g.olt_short, statuses)
                : g.matches;
            nextGroups.push({ ...g, matches: updatedMatches });
          }
          setGroups(nextGroups);
        } else {
          const statuses = await populateWanForOltItems(browseOlt, portOnus);
          if (Object.keys(statuses).length > 0) {
            const updated = applyWanStatuses(portOnus, browseOlt, statuses);
            setPortOnus(updated);
            const key = `${browseOlt}:${browsePort}`;
            if (portCacheRef.current[key]) {
              portCacheRef.current[key] = { ...portCacheRef.current[key], onus: updated };
            }
          }
        }
      } catch (err) {
        Toast.show({ type: "error", text1: "WAN fetch failed", text2: extractApiError(err) });
      } finally {
        setLoadingWan(false);
      }
    },
    [isSearchMode, groups, browseOlt, browsePort, portOnus, populateWanForOltItems, applyWanStatuses]
  );

  const runSearch = useCallback(
    async (overrideQuery?: string) => {
      const rawTerm = (overrideQuery ?? query).trim();
      if (!rawTerm) {
        setIsSearchMode(false);
        return;
      }
      const lowerTerm = rawTerm.toLowerCase();
      setQuery(rawTerm);
      setSearching(true);
      setIsSearchMode(true);
      setWarnings([]);
      setVisiblePerGroup({});

      try {
        const resp = await searchOnus(lowerTerm, "all", showRx);
        const ordered = [...(resp.groups || [])].sort((a, b) =>
          a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0
        );
        setGroups(ordered);
        setWarnings(resp.warnings || []);

        const totalFound = ordered.reduce((sum, g) => sum + g.count, 0);
        Toast.show({
          type: totalFound === 0 ? "info" : "success",
          text1: totalFound === 0 ? "No matching ONU found" : `Found ${totalFound} match(es)`,
          text2: ordered.map((g) => `OLT ${g.olt_short}: ${g.count}`).join(" • "),
          visibilityTime: 2000,
        });
      } catch (err) {
        setGroups([]);
        if (isServerUnreachableError(err)) {
          markAllOffline("API server unreachable");
        }
        Toast.show({ type: "error", text1: "Search failed", text2: extractApiError(err) });
      } finally {
        setSearching(false);
      }
    },
    [query, showRx, isServerUnreachableError, markAllOffline]
  );

  async function handleReconnect() {
    setLoadingStatus(true);
    try {
      const data = await reconnectOlts();
      const sorted = [...data.olts].sort((a, b) =>
        a.olt_short === "200" ? -1 : b.olt_short === "200" ? 1 : 0
      );
      setOlts(sorted);
      if (data.all_offline) {
        Toast.show({ type: "error", text1: "Both OLTs offline" });
      } else if (data.connected_count < data.total_count) {
        const offline = sorted.filter((o) => !o.connected).map((o) => o.olt_short).join(", ");
        Toast.show({ type: "info", text1: `OLT ${offline} offline` });
      } else {
        Toast.show({ type: "success", text1: "Both OLTs connected" });
      }
    } catch (err) {
      if (isServerUnreachableError(err)) {
        markAllOffline("API server unreachable");
      }
      Toast.show({ type: "error", text1: "Reconnect failed", text2: extractApiError(err) });
    } finally {
      setLoadingStatus(false);
    }
  }

  function handleHeaderRefresh() {
    if (isSearchMode && query.trim()) {
      runSearch(query);
    } else {
      loadPortView(browseOlt, browsePort, true);
    }
    fetchStatus(false);
  }

  function handleSelectBrowseOlt(nextOlt: "200" | "201") {
    if (nextOlt === browseOlt) return;
    setBrowseOlt(nextOlt);
    const maxPorts = DEFAULT_PORT_COUNT[nextOlt] || 8;
    const nextPort = browsePort > maxPorts ? 1 : browsePort;
    setBrowsePort(nextPort);
    setPortTotalCount(maxPorts);
    loadPortView(nextOlt, nextPort, false);
  }

  function handleSelectBrowsePort(nextPort: number) {
    setPortPickerVisible(false);
    setBrowsePort(nextPort);
    loadPortView(browseOlt, nextPort, false);
  }

  async function handleOpenOnu(match: OnuMatch) {
    const updated = await addRecentOnu(match).catch(() => recentOnus);
    setRecentOnus(updated);
    onSelectOnu(match);
  }

  useImperativeHandle(
    ref,
    () => ({
      // Back from Search results returns to cached Home Port View (0 API calls!)
      handleBackFromSearch: () => {
        if (isSearchMode) {
          setIsSearchMode(false);
          return true;
        }
        return false;
      },
      // Called only after destructive actions (delete/activate/deactivate) so cache updates
      invalidateAfterAction: (oltShort: string, ponPort?: string) => {
        const m = ponPort?.match(/(\d+)/);
        if (m) {
          delete portCacheRef.current[`${oltShort}:${m[1]}`];
        }
      },
    }),
    [isSearchMode]
  );

  // Dual-color circle colors: left half = 200, right half = 201
  const olt200 = olts.find((o) => o.olt_short === "200");
  const olt201 = olts.find((o) => o.olt_short === "201");
  const color200 = olt200?.connected ? theme.success : theme.danger;
  const color201 = olt201?.connected ? theme.success : theme.danger;

  const sortedPortOnus = useMemo(
    () => sortItems(portOnus, offlineFirst, sortByRx, showRx),
    [portOnus, offlineFirst, sortByRx, showRx]
  );

  const displayedGroups = useMemo(
    () =>
      groups
        .filter((g) => (searchFilter === "all" ? true : g.olt_short === searchFilter))
        .map((g) => ({
          ...g,
          matches: sortItems(g.matches, offlineFirst, sortByRx, showRx),
        })),
    [groups, searchFilter, offlineFirst, sortByRx, showRx]
  );

  const portNumbers = Array.from({ length: portTotalCount }, (_, i) => i + 1);

  return (
    <View style={[styles.container, { backgroundColor: theme.bg }]}>
      {/* Compact Header: Syrotech-OLT | Notes | Dual-color Status Circle | Refresh | Settings */}
      <View style={styles.header}>
        <Text style={[styles.title, { color: theme.text }]} numberOfLines={1}>
          Syrotech-OLT
        </Text>

        <View style={styles.headerActions}>
          <TouchableOpacity
            onPress={onOpenNotes}
            style={[styles.iconBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
            accessibilityLabel="Open notes"
          >
            <Ionicons name="document-text-outline" size={19} color={theme.primary} />
          </TouchableOpacity>

          <TouchableOpacity
            onPress={() => {
              setStatusModalVisible(true);
              fetchStatus(false);
            }}
            style={[styles.iconBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
            accessibilityLabel="OLT connection status"
          >
            <View style={styles.dualCircle}>
              <View style={[styles.halfCircle, { backgroundColor: color200 }]} />
              <View style={[styles.halfCircle, { backgroundColor: color201 }]} />
            </View>
          </TouchableOpacity>

          <TouchableOpacity
            onPress={handleHeaderRefresh}
            disabled={loadingPort || searching}
            style={[styles.iconBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
            accessibilityLabel="Refresh data"
          >
            {loadingPort || searching ? (
              <ActivityIndicator size="small" color={theme.primary} />
            ) : (
              <Ionicons name="refresh" size={19} color={theme.primary} />
            )}
          </TouchableOpacity>

          <TouchableOpacity
            onPress={onOpenSettings}
            style={[styles.iconBtn, { backgroundColor: theme.surface, borderColor: theme.border }]}
            accessibilityLabel="Open settings"
          >
            <Ionicons name="settings-outline" size={19} color={theme.text} />
          </TouchableOpacity>
        </View>
      </View>

      <ScrollView
        contentContainerStyle={styles.scrollContent}
        keyboardShouldPersistTaps="handled"
        stickyHeaderIndices={[1]}
      >
        {/* [0] Scrolls away: Search Input + Recent Viewed ONUs */}
        <View style={{ gap: 10 }}>
        {/* Search Input */}
        <View style={styles.searchRow}>
          <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <Ionicons name="search" size={18} color={theme.textMuted} />
            <TextInput
              value={query}
              onChangeText={setQuery}
              placeholder="Search ONU / Customer..."
              placeholderTextColor={theme.textMuted}
              autoCapitalize="none"
              autoCorrect={false}
              spellCheck={false}
              returnKeyType="search"
              onSubmitEditing={() => runSearch()}
              style={[styles.searchInput, { color: theme.text }]}
            />
            {!!query && (
              <TouchableOpacity
                onPress={() => {
                  setQuery("");
                  setIsSearchMode(false);
                }}
                accessibilityLabel="Clear search"
              >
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

        {/* Recent Viewed ONUs: Show 3 + "More" modal button */}
        {recentOnus.length > 0 && (
          <View style={styles.recentWrap}>
            <Text style={[styles.sectionMicro, { color: theme.textMuted }]}>Recent</Text>
            <View style={styles.chipsWrap}>
              {recentOnus.slice(0, 3).map((item) => (
                <TouchableOpacity
                  key={`${item.olt_short}-${item.onu_id}`}
                  onPress={() => handleOpenOnu(item)}
                  style={[styles.chip, { backgroundColor: theme.surface, borderColor: theme.border }]}
                >
                  <Text style={[styles.chipText, { color: theme.text }]} numberOfLines={1}>
                    {item.description}
                  </Text>
                  <Text style={{ fontSize: 10, fontWeight: "700", color: theme.textMuted }}>
                    {formatShortOnuId(item.onu_id, item.short_id)}
                  </Text>
                </TouchableOpacity>
              ))}
              {recentOnus.length > 3 && (
                <TouchableOpacity
                  onPress={() => setRecentModalVisible(true)}
                  style={[styles.moreChip, { backgroundColor: theme.surfaceAlt, borderColor: theme.primary }]}
                >
                  <Text style={{ fontSize: 12, fontWeight: "700", color: theme.primary }}>
                    More ({recentOnus.length - 3})
                  </Text>
                </TouchableOpacity>
              )}
            </View>
          </View>
        )}
        </View>

        {/* [1] STICKY HEADER: Controls Bar (RX / WAN / Offline First / Sort RX) + OLT/Port Bar */}
        <View style={{ backgroundColor: theme.bg, paddingTop: 4, paddingBottom: 6, gap: 8 }}>
        {/* Controls Bar: RX Toggle | WAN Toggle | Offline First | Sort RX (when RX ON) */}
        <View style={styles.toolsRow}>
          <View style={[styles.rxTogglePill, { backgroundColor: theme.surface, borderColor: showRx ? theme.primary : theme.border }]}>
            <Text style={{ color: showRx ? theme.primary : theme.text, fontSize: 12, fontWeight: "700" }}>RX</Text>
            {loadingRx ? (
              <ActivityIndicator size="small" color={theme.primary} style={{ marginHorizontal: 6 }} />
            ) : (
              <Switch
                value={showRx}
                onValueChange={handleToggleRx}
                style={{ transform: [{ scaleX: 0.78 }, { scaleY: 0.78 }] }}
              />
            )}
          </View>

          <View style={[styles.rxTogglePill, { backgroundColor: theme.surface, borderColor: showWan ? theme.success : theme.border }]}>
            <Text style={{ color: showWan ? theme.success : theme.text, fontSize: 12, fontWeight: "700" }}>WAN</Text>
            {loadingWan ? (
              <ActivityIndicator size="small" color={theme.success} style={{ marginHorizontal: 6 }} />
            ) : (
              <Switch
                value={showWan}
                onValueChange={handleToggleWan}
                style={{ transform: [{ scaleX: 0.78 }, { scaleY: 0.78 }] }}
              />
            )}
          </View>

          <TouchableOpacity
            onPress={() => setOfflineFirst((prev) => !prev)}
            style={[
              styles.sortBtn,
              {
                backgroundColor: offlineFirst ? theme.dangerBg : theme.surface,
                borderColor: offlineFirst ? theme.danger : theme.border,
              },
            ]}
          >
            <Ionicons
              name="swap-vertical"
              size={14}
              color={offlineFirst ? theme.danger : theme.textMuted}
            />
            <Text
              style={{
                fontSize: 12,
                fontWeight: "700",
                color: offlineFirst ? theme.danger : theme.text,
              }}
            >
              Offline First
            </Text>
          </TouchableOpacity>

          {showRx && (
            <TouchableOpacity
              onPress={() => setSortByRx((prev) => !prev)}
              style={[
                styles.sortBtn,
                {
                  backgroundColor: sortByRx ? theme.primary : theme.surface,
                  borderColor: sortByRx ? theme.primary : theme.border,
                },
              ]}
            >
              <Ionicons
                name="pulse"
                size={14}
                color={sortByRx ? "#FFFFFF" : theme.textMuted}
              />
              <Text
                style={{
                  fontSize: 12,
                  fontWeight: "700",
                  color: sortByRx ? "#FFFFFF" : theme.text,
                }}
              >
                Sort RX
              </Text>
            </TouchableOpacity>
          )}
        </View>

        {isSearchMode ? (
          <View style={{ gap: 8 }}>
            <View style={styles.filterHeader}>
              <Text style={[styles.sectionMicro, { color: theme.textMuted }]}>Search Results</Text>
              <TouchableOpacity onPress={() => setIsSearchMode(false)}>
                <Text style={{ color: theme.primary, fontSize: 12, fontWeight: "700" }}>
                  ← Back to Home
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
          </View>
        ) : (
          <View style={[styles.compactControlBar, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <View style={[styles.inlineOltGroup, { backgroundColor: theme.surfaceAlt }]}>
              {(["200", "201"] as const).map((oltKey) => {
                const active = browseOlt === oltKey;
                return (
                  <TouchableOpacity
                    key={oltKey}
                    onPress={() => handleSelectBrowseOlt(oltKey)}
                    style={[
                      styles.inlineOltBtn,
                      { backgroundColor: active ? theme.primary : "transparent" },
                    ]}
                  >
                    <Text style={{ color: active ? "#FFFFFF" : theme.text, fontWeight: "800", fontSize: 13 }}>
                      {oltKey}
                    </Text>
                  </TouchableOpacity>
                );
              })}
            </View>

            <TouchableOpacity
              onPress={() => setPortPickerVisible(true)}
              style={[styles.inlineDropdownBtn, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}
            >
              <Text style={{ color: theme.text, fontWeight: "700", fontSize: 13 }}>
                PON-{browsePort}
              </Text>
              <Ionicons name="chevron-down" size={14} color={theme.textMuted} />
            </TouchableOpacity>

            <View style={[styles.inlineCountBox, { backgroundColor: theme.surfaceAlt, borderColor: theme.border }]}>
              <Text style={{ color: theme.text, fontWeight: "800", fontSize: 13 }}>
                {onuCountLabel}
              </Text>
            </View>
          </View>
        )}
        </View>

        {/* [2] Scrollable List Content */}
        {/* MODE A: AFTER SEARCH (Separated 200 List first, then 201 List) */}
        {isSearchMode ? (
          <View style={{ gap: 11 }}>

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
                      showRx={showRx}
                      showWan={showWan}
                      onPressOnu={handleOpenOnu}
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
          /* MODE B: BEFORE SEARCH (List only — controls are in sticky header above) */
          <View style={{ gap: 10 }}>
            {loadingPort ? (
              <View style={styles.centerState}>
                <ActivityIndicator size="large" color={theme.primary} />
                <Text style={[styles.stateText, { color: theme.textMuted }]}>
                  Loading OLT {browseOlt} • PON{browsePort}...
                </Text>
              </View>
            ) : (
              <OnuTable
                items={sortedPortOnus}
                theme={theme}
                showRx={showRx}
                showWan={showWan}
                onPressOnu={handleOpenOnu}
                emptyText={`No ONUs found on OLT ${browseOlt} PON${browsePort}.`}
              />
            )}
          </View>
        )}
      </ScrollView>

      {/* OLT Status & Reconnect Popup (opened by dual-color circle) */}
      <Modal
        visible={statusModalVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setStatusModalVisible(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={[styles.pickerDialog, { backgroundColor: theme.surface, borderColor: theme.border }]}>
            <View style={styles.pickerHeader}>
              <Text style={[styles.pickerTitle, { color: theme.text }]}>OLT Status</Text>
              <TouchableOpacity onPress={() => setStatusModalVisible(false)}>
                <Ionicons name="close" size={22} color={theme.text} />
              </TouchableOpacity>
            </View>

            {olts.length === 0 ? (
              <Text style={{ color: theme.textMuted }}>No OLT status loaded yet.</Text>
            ) : (
              olts.map((o) => {
                const bg = o.connected ? theme.successBg : theme.dangerBg;
                const fg = o.connected ? theme.success : theme.danger;
                return (
                  <View
                    key={o.olt_short}
                    style={[
                      styles.statusRow,
                      { backgroundColor: bg, borderColor: fg, flexDirection: "row", alignItems: "center", gap: 10 },
                    ]}
                  >
                    <View
                      style={{
                        width: 12,
                        height: 12,
                        borderRadius: 6,
                        backgroundColor: fg,
                      }}
                    />
                    <View style={{ flex: 1, gap: 2 }}>
                      <Text style={{ color: fg, fontSize: 15, fontWeight: "800" }}>
                        OLT {o.olt_short} — {o.connected ? "Connected" : "Offline"}
                      </Text>
                      <Text style={{ color: theme.textMuted, fontSize: 11 }}>
                        {o.configured_origin}
                        {o.response_time_ms !== null ? ` • ${o.response_time_ms} ms` : ""}
                      </Text>
                      {o.error && <Text style={{ color: theme.danger, fontSize: 11 }}>{o.error}</Text>}
                    </View>
                  </View>
                );
              })
            )}

            <TouchableOpacity
              onPress={handleReconnect}
              disabled={loadingStatus}
              style={[styles.reconnectFullBtn, { backgroundColor: theme.primary }]}
            >
              {loadingStatus ? (
                <ActivityIndicator size="small" color="#FFFFFF" />
              ) : (
                <>
                  <Ionicons name="refresh" size={18} color="#FFFFFF" />
                  <Text style={{ color: "#FFFFFF", fontWeight: "700", fontSize: 14 }}>
                    Reconnect OLTs
                  </Text>
                </>
              )}
            </TouchableOpacity>
          </View>
        </View>
      </Modal>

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
                    onPress={() => handleSelectBrowsePort(num)}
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

      {/* All Recent ONUs Modal */}
      <Modal
        visible={recentModalVisible}
        transparent
        animationType="fade"
        onRequestClose={() => setRecentModalVisible(false)}
      >
        <View style={styles.modalBackdrop}>
          <View style={[styles.pickerDialog, { backgroundColor: theme.surface, borderColor: theme.border, maxHeight: "75%" }]}>
            <View style={styles.pickerHeader}>
              <Text style={[styles.pickerTitle, { color: theme.text }]}>
                Recent ONUs ({recentOnus.length})
              </Text>
              <TouchableOpacity onPress={() => setRecentModalVisible(false)}>
                <Ionicons name="close" size={22} color={theme.text} />
              </TouchableOpacity>
            </View>
            <ScrollView contentContainerStyle={{ gap: 8 }}>
              {recentOnus.map((item) => (
                <TouchableOpacity
                  key={`${item.olt_short}-${item.onu_id}`}
                  onPress={() => {
                    setRecentModalVisible(false);
                    handleOpenOnu(item);
                  }}
                  style={[
                    styles.recentListItem,
                    { backgroundColor: theme.surfaceAlt, borderColor: theme.border },
                  ]}
                >
                  <Text style={{ color: theme.text, fontWeight: "800", fontSize: 13, flex: 1 }}>
                    {item.description}
                  </Text>
                  <Text style={{ color: theme.textMuted, fontSize: 12, fontWeight: "700" }}>
                    {item.olt_short} • {formatShortOnuId(item.onu_id, item.short_id)}
                  </Text>
                  <Ionicons name="chevron-forward" size={16} color={theme.textMuted} />
                </TouchableOpacity>
              ))}
            </ScrollView>
          </View>
        </View>
      </Modal>
    </View>
  );
});

const styles = StyleSheet.create({
  container: {
    flex: 1,
    paddingHorizontal: 14,
    paddingTop: 10,
  },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    gap: 8,
    marginBottom: 10,
  },
  title: {
    fontSize: 20,
    fontWeight: "800",
    flex: 1,
  },
  headerActions: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  iconBtn: {
    width: 38,
    height: 38,
    borderRadius: 10,
    borderWidth: 1,
    justifyContent: "center",
    alignItems: "center",
  },
  dualCircle: {
    width: 22,
    height: 22,
    borderRadius: 11,
    overflow: "hidden",
    flexDirection: "row",
  },
  halfCircle: {
    flex: 1,
    height: "100%",
  },
  scrollContent: {
    gap: 10,
    paddingBottom: 32,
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
    gap: 5,
  },
  sectionMicro: {
    fontSize: 11,
    fontWeight: "800",
    textTransform: "uppercase",
    letterSpacing: 0.5,
  },
  chipsWrap: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 6,
  },
  chip: {
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 10,
    paddingVertical: 5,
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    maxWidth: "48%",
  },
  moreChip: {
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 11,
    paddingVertical: 5,
    alignItems: "center",
    justifyContent: "center",
  },
  chipText: {
    fontSize: 12,
    fontWeight: "700",
    flexShrink: 1,
  },
  recentListItem: {
    borderRadius: 10,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 11,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
  },
  toolsRow: {
    flexDirection: "row",
    alignItems: "center",
    flexWrap: "wrap",
    gap: 8,
  },
  rxTogglePill: {
    flexDirection: "row",
    alignItems: "center",
    borderRadius: 999,
    borderWidth: 1,
    paddingLeft: 12,
    paddingRight: 4,
    height: 36,
    gap: 2,
  },
  sortBtn: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    borderRadius: 999,
    borderWidth: 1,
    paddingHorizontal: 12,
    height: 36,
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
  compactControlBar: {
    flexDirection: "row",
    alignItems: "center",
    borderRadius: 12,
    borderWidth: 1,
    padding: 6,
    gap: 8,
  },
  inlineOltGroup: {
    flexDirection: "row",
    borderRadius: 9,
    padding: 3,
    gap: 3,
    flex: 1.35,
  },
  inlineOltBtn: {
    flex: 1,
    height: 34,
    borderRadius: 7,
    justifyContent: "center",
    alignItems: "center",
  },
  inlineDropdownBtn: {
    flex: 1,
    height: 40,
    borderRadius: 9,
    borderWidth: 1,
    paddingHorizontal: 10,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  inlineCountBox: {
    minWidth: 62,
    height: 40,
    borderRadius: 9,
    borderWidth: 1,
    paddingHorizontal: 10,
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
    gap: 12,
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
  statusRow: {
    borderRadius: 12,
    borderWidth: 1,
    padding: 12,
  },
  reconnectFullBtn: {
    height: 44,
    borderRadius: 10,
    flexDirection: "row",
    justifyContent: "center",
    alignItems: "center",
    gap: 8,
    marginTop: 4,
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
