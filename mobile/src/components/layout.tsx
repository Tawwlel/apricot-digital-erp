import { useEffect, type ReactNode } from 'react';
import { Platform, ScrollView, StyleSheet, useWindowDimensions, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { colors } from './ui';

/** Desktop (Windows/Mac app) and tablets get the wide layout. */
export function useIsWide(): boolean {
  const { width } = useWindowDimensions();
  return width >= 900;
}

/**
 * Page shell used by every Phase 1 screen. On wide screens content is
 * centred and capped so tables stay readable on big office monitors.
 */
export function Page({ children, scroll = true }: { children: ReactNode; scroll?: boolean }) {
  const wide = useIsWide();
  const inner = <View style={[styles.inner, wide && styles.innerWide]}>{children}</View>;
  return (
    <SafeAreaView style={styles.page}>
      {scroll ? <ScrollView contentContainerStyle={{ flexGrow: 1 }} keyboardShouldPersistTaps="handled">{inner}</ScrollView> : inner}
    </SafeAreaView>
  );
}

/** Two columns on desktop (e.g. list + detail, form + summary), stacked on phones. */
export function Columns({ left, right, leftWidth = 0.58 }: { left: ReactNode; right: ReactNode; leftWidth?: number }) {
  const wide = useIsWide();
  if (!wide) {
    return (
      <View style={{ gap: 16 }}>
        {left}
        {right}
      </View>
    );
  }
  return (
    <View style={{ flexDirection: 'row', gap: 24, alignItems: 'flex-start' }}>
      <View style={{ flex: leftWidth }}>{left}</View>
      <View style={{ flex: 1 - leftWidth }}>{right}</View>
    </View>
  );
}

/**
 * Keyboard shortcuts for the desktop app (no-op on phones).
 * keys like 'ctrl+s', 'ctrl+enter', 'escape'.
 */
export function useShortcuts(map: Record<string, () => void>, deps: unknown[]) {
  useEffect(() => {
    if (Platform.OS !== 'web' || typeof window === 'undefined') return;
    const handler = (e: KeyboardEvent) => {
      const key = [e.ctrlKey || e.metaKey ? 'ctrl' : '', e.shiftKey ? 'shift' : '', e.key.toLowerCase()]
        .filter(Boolean)
        .join('+');
      const fn = map[key];
      if (fn) {
        e.preventDefault();
        fn();
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.bg },
  inner: { flex: 1, padding: 16, gap: 14 },
  innerWide: { width: '100%', maxWidth: 1200, alignSelf: 'center', padding: 28 },
});
