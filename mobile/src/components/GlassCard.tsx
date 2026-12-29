import React from "react";
import { Platform, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";
import { BlurView } from "expo-blur";
import { GlassView, isLiquidGlassAvailable } from "expo-glass-effect";
import { LinearGradient } from "expo-linear-gradient";
import type { AppTheme } from "../theme";
import { useGlassContext } from "./GlassBackdrop";

export type GlassIntensity = "regular" | "strong" | "subtle";

interface Props {
  theme: AppTheme;
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
  contentStyle?: StyleProp<ViewStyle>;
  radius?: number;
  intensity?: GlassIntensity;
  /** Skip native blur and render a solid translucent surface for performance */
  solidFallback?: boolean;
  /** Disable outer drop shadow (useful for nested cards) */
  flat?: boolean;
  /** Show top specular highlight sheen */
  highlight?: boolean;
}

const USE_NATIVE_IOS_GLASS =
  Platform.OS === "ios" &&
  (() => {
    try {
      return isLiquidGlassAvailable();
    } catch {
      return false;
    }
  })();

export function GlassCard({
  theme,
  children,
  style,
  contentStyle,
  radius,
  intensity = "regular",
  solidFallback = false,
  flat = false,
  highlight = true,
}: Props) {
  const { blurTargetRef, reduceTransparency } = useGlassContext();
  const r = radius ?? theme.glass.radiusCard;
  const g = theme.glass;
  const useFallback = solidFallback || reduceTransparency;

  const fillColor = useFallback
    ? intensity === "strong"
      ? g.fallbackFillStrong
      : g.fallbackFill
    : intensity === "strong"
      ? g.fillStrong
      : intensity === "subtle"
        ? g.fillSubtle
        : g.fill;

  const borderColor = intensity === "subtle" ? g.borderSubtle : g.border;

  const shadowStyle: ViewStyle | null = flat
    ? null
    : {
      shadowColor: g.shadowColor,
      shadowOffset: { width: 0, height: 10 },
      shadowOpacity: g.shadowOpacity,
      shadowRadius: 20,
      elevation: theme.mode === "dark" ? 8 : 5,
    };

  const renderSurfaceLayer = () => {
    if (useFallback) {
      return (
        <View
          pointerEvents="none"
          style={[StyleSheet.absoluteFill, { backgroundColor: fillColor }]}
        />
      );
    }

    if (USE_NATIVE_IOS_GLASS) {
      return (
        <GlassView
          pointerEvents="none"
          glassEffectStyle={intensity === "subtle" ? "clear" : "regular"}
          colorScheme={theme.mode}
          tintColor={fillColor}
          style={StyleSheet.absoluteFill}
        />
      );
    }

    return (
      <>
        <BlurView
          pointerEvents="none"
          blurTarget={Platform.OS === "android" ? blurTargetRef : undefined}
          blurMethod={Platform.OS === "android" ? "dimezisBlurViewSdk31Plus" : undefined}
          tint={g.blurTint}
          intensity={intensity === "strong" ? g.sheetBlurIntensity : g.blurIntensity}
          blurReductionFactor={g.blurReductionFactor}
          style={StyleSheet.absoluteFill}
        />
        <View
          pointerEvents="none"
          style={[StyleSheet.absoluteFill, { backgroundColor: fillColor }]}
        />
      </>
    );
  };

  return (
    <View style={[shadowStyle, { borderRadius: r }, style]}>
      <View style={[styles.clip, { borderRadius: r, borderColor }]}>
        {renderSurfaceLayer()}

        {highlight && (
          <>
            <LinearGradient
              pointerEvents="none"
              colors={
                theme.mode === "dark"
                  ? ["rgba(255,255,255,0.12)", "rgba(255,255,255,0.02)", "rgba(255,255,255,0)"]
                  : ["rgba(255,255,255,0.48)", "rgba(255,255,255,0.08)", "rgba(255,255,255,0)"]
              }
              start={{ x: 0, y: 0 }}
              end={{ x: 0, y: 1 }}
              style={styles.topSheen}
            />
            <View
              pointerEvents="none"
              style={[styles.topHairline, { backgroundColor: g.highlight }]}
            />
          </>
        )}

        <View style={contentStyle}>{children}</View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  clip: {
    borderWidth: 1,
    overflow: "hidden",
  },
  topSheen: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    height: 28,
  },
  topHairline: {
    position: "absolute",
    top: 0,
    left: 14,
    right: 14,
    height: 1,
    opacity: 0.9,
  },
});
