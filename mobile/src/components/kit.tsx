import { useRouter } from 'expo-router';
import { ChevronLeft } from 'lucide-react-native';
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { formatPKR } from '../lib/format';
import { toAppError } from '../lib/errors';
import { colors } from './ui';

/** Screen header with a big back button and an optional action on the right. */
export function Header({ title, right }: { title: string; right?: ReactNode }) {
  const router = useRouter();
  return (
    <View style={styles.header}>
      <Pressable accessibilityRole="button" accessibilityLabel="Back" onPress={() => router.back()} hitSlop={12}>
        <ChevronLeft size={30} color={colors.ink} />
      </Pressable>
      <Text style={styles.headerTitle} numberOfLines={1}>{title}</Text>
      {right}
    </View>
  );
}

export function Row(props: { title: string; subtitle?: string | null; right?: ReactNode; onPress?: () => void }) {
  return (
    <Pressable
      onPress={props.onPress}
      disabled={!props.onPress}
      style={({ pressed }) => [styles.row, pressed && { backgroundColor: '#FFF1E4' }]}>
      <View style={{ flex: 1, gap: 2 }}>
        <Text style={styles.rowTitle} numberOfLines={1}>{props.title}</Text>
        {props.subtitle ? <Text style={styles.rowSub} numberOfLines={1}>{props.subtitle}</Text> : null}
      </View>
      {props.right}
    </Pressable>
  );
}

/** Khata balance: green when they owe us, red when we owe them. */
export function Balance({ amount, size = 16 }: { amount: number; size?: number }) {
  const color = amount > 0 ? colors.good : amount < 0 ? colors.bad : colors.muted;
  const label = amount > 0 ? 'Lena' : amount < 0 ? 'Dena' : '';
  return (
    <View style={{ alignItems: 'flex-end' }}>
      <Text style={{ color, fontSize: size, fontWeight: '700' }}>{formatPKR(Math.abs(amount))}</Text>
      {label ? <Text style={{ color, fontSize: 12 }}>{label}</Text> : null}
    </View>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <Text style={{ color: colors.muted, textAlign: 'center', padding: 24, fontSize: 15 }}>{children}</Text>;
}

export function Loading() {
  return <ActivityIndicator style={{ padding: 24 }} color={colors.apricot} />;
}

export function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/** Load data for a screen; re-runs when deps change; ignores stale responses. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);

  const run = useCallback(async () => {
    const id = ++seq.current;
    setLoading(true);
    try {
      const result = await load();
      if (id === seq.current) {
        setData(result);
        setError(null);
      }
    } catch (e) {
      if (id === seq.current) setError(toAppError(e).message);
    } finally {
      if (id === seq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    void run();
  }, [run]);

  return { data, error, loading, reload: run };
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const [y, m, d] = iso.slice(0, 10).split('-');
  return `${d}/${m}/${y}`;
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44 },
  headerTitle: { flex: 1, fontSize: 22, fontWeight: '700', color: colors.ink },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingVertical: 14,
    paddingHorizontal: 4,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.line,
  },
  rowTitle: { fontSize: 17, fontWeight: '600', color: colors.ink },
  rowSub: { fontSize: 14, color: colors.muted },
});
