import type { ReactNode } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, View, type TextInputProps } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

export const colors = {
  bg: '#FFFBF5',
  surface: '#FFFFFF',
  ink: '#1F1A17',
  muted: '#6B625B',
  line: '#E9DED3',
  apricot: '#E8762C',
  apricotDark: '#B95412',
  good: '#1E8E5A',
  warn: '#B7791F',
  bad: '#C0392B',
};

/** Simple centred screen (sign-in, onboarding); stays narrow on desktop. */
export function Screen({ children }: { children: ReactNode }) {
  return (
    <SafeAreaView style={styles.screen}>
      <View style={styles.screenInner}>{children}</View>
    </SafeAreaView>
  );
}

export function Title({ children }: { children: ReactNode }) {
  return <Text style={styles.title}>{children}</Text>;
}

export function Muted({ children }: { children: ReactNode }) {
  return <Text style={styles.muted}>{children}</Text>;
}

export function Button(props: {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary';
  disabled?: boolean;
  loading?: boolean;
}) {
  const primary = (props.variant ?? 'primary') === 'primary';
  return (
    <Pressable
      accessibilityRole="button"
      onPress={props.onPress}
      disabled={props.disabled || props.loading}
      style={({ pressed }) => [
        styles.button,
        primary ? styles.buttonPrimary : styles.buttonSecondary,
        (pressed || props.disabled) && { opacity: 0.7 },
      ]}>
      {props.loading ? (
        <ActivityIndicator color={primary ? '#fff' : colors.apricot} />
      ) : (
        <Text style={[styles.buttonText, !primary && { color: colors.apricotDark }]}>{props.label}</Text>
      )}
    </Pressable>
  );
}

export function Field(props: TextInputProps & { label: string }) {
  const { label, style, ...rest } = props;
  return (
    <View style={{ gap: 6 }}>
      <Text style={styles.label}>{label}</Text>
      <TextInput placeholderTextColor={colors.muted} style={[styles.input, style]} {...rest} />
    </View>
  );
}

export function Chip(props: { label: string; selected: boolean; onPress: () => void }) {
  return (
    <Pressable
      onPress={props.onPress}
      style={[styles.chip, props.selected && { backgroundColor: colors.apricot, borderColor: colors.apricot }]}>
      <Text style={[styles.chipText, props.selected && { color: '#fff' }]}>{props.label}</Text>
    </Pressable>
  );
}

export function ErrorText({ children }: { children: ReactNode }) {
  return <Text style={{ color: colors.bad, fontSize: 15 }}>{children}</Text>;
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  screenInner: { flex: 1, width: '100%', maxWidth: 560, alignSelf: 'center', padding: 20, gap: 16 },
  title: { fontSize: 26, fontWeight: '700', color: colors.ink },
  muted: { fontSize: 15, color: colors.muted },
  label: { fontSize: 15, fontWeight: '600', color: colors.ink },
  input: {
    minHeight: 52,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 12,
    paddingHorizontal: 14,
    fontSize: 18,
    backgroundColor: colors.surface,
    color: colors.ink,
  },
  button: { minHeight: 56, borderRadius: 14, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 20 },
  buttonPrimary: { backgroundColor: colors.apricot },
  buttonSecondary: { backgroundColor: colors.surface, borderWidth: 1.5, borderColor: colors.apricot },
  buttonText: { color: '#fff', fontSize: 18, fontWeight: '700' },
  chip: { paddingHorizontal: 14, paddingVertical: 10, borderRadius: 999, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  chipText: { fontSize: 15, color: colors.ink },
});
