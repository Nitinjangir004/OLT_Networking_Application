export type ThemeMode = "light" | "dark";

export interface OltStatus {
  olt_short: string;
  configured_origin: string;
  active_origin: string | null;
  connected: boolean;
  response_time_ms: number | null;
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
  status: string;
  optical_href: string | null;
  config_href: string | null;
  reboot_href: string | null;
  can_reboot: boolean;
}

export interface SearchResponse {
  query: string;
  connected_olts: string[];
  matches: OnuMatch[];
  warnings: string[];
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
  name: string;
  shared_key: string;
}

export interface OnuDetails {
  display_name: string;
  description: string;
  olt_origin: string;
  olt_short: string;
  pon_port: string;
  onu_id: string;
  status: string;
  rx_optical_level: string;
  rx_dbm: number | null;
  wan: WanEntry[];
  wifi: WifiEntry[];
  can_reboot: boolean;
  reboot_href: string | null;
  warnings: string[];
}

export interface RebootResponse {
  success: boolean;
  olt_short: string;
  message: string;
  alert_text: string | null;
}
