export type ThemeMode = "light" | "dark";
export type OnuActionType = "reboot" | "deactivate" | "activate" | "delete";

export interface OltStatus {
  olt_short: string;
  configured_origin: string;
  active_origin: string | null;
  connected: boolean;
  response_time_ms: number | null;
  port_count?: number;
  error: string | null;
}

export interface OltsStatusResponse {
  olts: OltStatus[];
  connected_count: number;
  total_count: number;
  all_offline: boolean;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: { username: string };
}

export interface OnuMatch {
  olt_short: string;
  olt_origin: string;
  display_name: string;
  description: string;
  pon_port: string;
  ponid: string | null;
  onuid: string | null;
  onu_id: string;
  short_id?: string;
  status: string;
  rx_optical_level: string;
  rx_dbm: number | null;
  note_count: number;
  optical_href: string | null;
  config_href: string | null;
  detail_href?: string | null;
  reboot_href: string | null;
  deactivate_href?: string | null;
  activate_href?: string | null;
  delete_href?: string | null;
  can_reboot: boolean;
  can_deactivate?: boolean;
  can_activate?: boolean;
  can_delete?: boolean;
}

export interface SearchGroup {
  olt_short: string;
  matches: OnuMatch[];
  count: number;
}

export interface SearchResponse {
  query: string;
  connected_olts: string[];
  groups: SearchGroup[];
  matches: OnuMatch[];
  warnings: string[];
}

export interface RxBatchResponse {
  olt_short: string;
  readings: Record<string, { rx_optical_level: string; rx_dbm: number | null }>;
}

export interface PortOption {
  value: number;
  label: string;
}

export interface PortOnusResponse {
  olt_short: string;
  olt_origin: string;
  ponid: number;
  pon_port: string;
  total_ports: number;
  ports: PortOption[];
  onu_count: string;
  online_count: number;
  total_count: number;
  onus: OnuMatch[];
}

export interface WanEntry {
  index: string;
  status: string;
  username: string;
  password: string;
  service_mode: string;
  bind: string;
}

export interface WifiEntry {
  ssid: string;
  ssid_value?: string;
  band?: string;
  name: string;
  shared_key: string;
}

export interface WifiUpdateResponse {
  success: boolean;
  olt_short: string;
  ssid: string;
  name: string;
  message: string;
  alert_text: string | null;
}

export interface OnuDetails {
  display_name: string;
  description: string;
  olt_origin: string;
  olt_short: string;
  pon_port: string;
  onu_id: string;
  short_id?: string;
  status: string;
  rx_optical_level: string;
  rx_dbm: number | null;
  note_count?: number;
  wan: WanEntry[];
  wifi: WifiEntry[];
  can_reboot: boolean;
  can_deactivate?: boolean;
  can_activate?: boolean;
  can_delete?: boolean;
  reboot_href: string | null;
  deactivate_href?: string | null;
  activate_href?: string | null;
  delete_href?: string | null;
  config_href?: string | null;
  detail_href?: string | null;
  warnings: string[];
}

export interface OnuNameUpdateResponse {
  success: boolean;
  olt_short: string;
  description: string;
  message: string;
  alert_text: string | null;
}

export interface WanUpdateResponse {
  success: boolean;
  olt_short: string;
  username: string;
  deleted_old_index: string | null;
  committed: boolean;
  message: string;
  alert_text: string | null;
}

export interface OnuActionResponse {
  success: boolean;
  action: OnuActionType;
  olt_short: string;
  message: string;
  alert_text: string | null;
}

export interface OnuNote {
  id: number;
  olt_short: string;
  onu_name: string;
  onu_id: string;
  pon_port: string;
  note: string;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface NotesListResponse {
  notes: OnuNote[];
  count: number;
}
