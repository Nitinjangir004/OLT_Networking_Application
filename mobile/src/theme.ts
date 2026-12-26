import type { ThemeMode } from "./types";

export interface AppTheme {
  mode: ThemeMode;
  bg: string;
  surface: string;
  surfaceAlt: string;
  border: string;
  text: string;
  textMuted: string;
  primary: string;
  primaryText: string;
  success: string;
  successBg: string;
  warning: string;
  warningBg: string;
  danger: string;
  dangerBg: string;
}

export const LIGHT_THEME: AppTheme = {
  mode: "light",
  bg: "#F4F6FA",
  surface: "#FFFFFF",
  surfaceAlt: "#EEF2F7",
  border: "#DCE3EE",
  text: "#111827",
  textMuted: "#5B6475",
  primary: "#1D4ED8",
  primaryText: "#FFFFFF",
  success: "#15803D",
  successBg: "#DCFCE7",
  warning: "#B45309",
  warningBg: "#FEF3C7",
  danger: "#B91C1C",
  dangerBg: "#FEE2E2",
};

export const DARK_THEME: AppTheme = {
  mode: "dark",
  bg: "#0B1120",
  surface: "#111A2E",
  surfaceAlt: "#18243E",
  border: "#263451",
  text: "#F3F4F6",
  textMuted: "#94A3B8",
  primary: "#3B82F6",
  primaryText: "#FFFFFF",
  success: "#4ADE80",
  successBg: "#0F2F1D",
  warning: "#FBBF24",
  warningBg: "#332508",
  danger: "#F87171",
  dangerBg: "#3B1214",
};

export function getTheme(mode: ThemeMode): AppTheme {
  return mode === "dark" ? DARK_THEME : LIGHT_THEME;
}

export function getSignalHealth(
  rxDbm: number | null,
  theme: AppTheme
): { label: string; color: string; bg: string } {
  if (rxDbm === null || Number.isNaN(rxDbm)) {
    return { label: "Unknown", color: theme.textMuted, bg: theme.surfaceAlt };
  }
  if (rxDbm > -24) {
    return { label: "Good", color: theme.success, bg: theme.successBg };
  }
  if (rxDbm >= -27) {
    return { label: "Warning", color: theme.warning, bg: theme.warningBg };
  }
  return { label: "Weak", color: theme.danger, bg: theme.dangerBg };
}
