import React from "react";
import { StyleSheet, Text, TouchableOpacity, View } from "react-native";

interface State {
  hasError: boolean;
}

export class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  State
> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(): void {
    // Intentionally avoid logging sensitive state/props in production
  }

  handleReset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (this.state.hasError) {
      return (
        <View style={styles.container}>
          <Text style={styles.title}>Something went wrong</Text>
          <Text style={styles.body}>
            An unexpected display error occurred. Tap below to reload the screen.
          </Text>
          <TouchableOpacity onPress={this.handleReset} style={styles.btn}>
            <Text style={styles.btnText}>Reload</Text>
          </TouchableOpacity>
        </View>
      );
    }
    return this.props.children;
  }
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    justifyContent: "center",
    alignItems: "center",
    padding: 24,
    backgroundColor: "#0B1120",
    gap: 12,
  },
  title: {
    color: "#F3F4F6",
    fontSize: 20,
    fontWeight: "800",
  },
  body: {
    color: "#94A3B8",
    fontSize: 14,
    textAlign: "center",
    lineHeight: 20,
  },
  btn: {
    marginTop: 6,
    backgroundColor: "#3B82F6",
    paddingHorizontal: 22,
    paddingVertical: 11,
    borderRadius: 10,
  },
  btnText: {
    color: "#FFFFFF",
    fontSize: 15,
    fontWeight: "700",
  },
});
