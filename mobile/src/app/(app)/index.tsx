import { useRouter } from 'expo-router';
import { BadgeCheck, Boxes, ClipboardList, Mic, Package, Receipt, TrendingUp, Wallet, type LucideIcon } from 'lucide-react-native';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { colors, Screen } from '../../components/ui';
import { visibleHomeCards, type HomeCard } from '../../lib/permissions';
import { useActiveWorkspace, useSession, useStrings } from '../../stores/session';

const icons: Record<HomeCard, LucideIcon> = {
  products: Package,
  orders: ClipboardList,
  receipts: Receipt,
  sales: TrendingUp,
  warehouse: Boxes,
  fixed_costs: Wallet,
};

// Which feature flag switches each card on. Cards stay visible but locked
// until their module ships, so the layout people learn never changes.
const cardFlag: Record<HomeCard, string> = {
  products: 'quick_deal',
  orders: 'quick_deal',
  receipts: 'quick_deal',
  sales: 'quick_deal',
  warehouse: 'warehouse_map',
  fixed_costs: 'ceo_vault',
};

export default function Home() {
  const t = useStrings();
  const router = useRouter();
  const ws = useActiveWorkspace();
  const { flags, workspaces, signOut } = useSession();
  if (!ws) return null;

  const cards = visibleHomeCards(ws.roles);

  return (
    <Screen>
      <View style={styles.topBar}>
        <View style={{ flex: 1 }}>
          <Text style={styles.business} numberOfLines={1}>{ws.name}</Text>
          {ws.verified ? (
            <View style={styles.badge}>
              <BadgeCheck size={16} color={colors.good} />
              <Text style={{ color: colors.good, fontWeight: '600' }}>{t.home.verified}</Text>
            </View>
          ) : null}
        </View>
        <Pressable accessibilityLabel={t.home.voice} style={styles.mic} disabled={!flags.ai_voice_orders}>
          <Mic size={26} color="#fff" />
        </Pressable>
      </View>

      {ws.is_demo ? (
        <View style={styles.demoBanner}>
          <Text style={{ color: colors.apricotDark, fontWeight: '700', flex: 1 }}>{t.home.demo}</Text>
          {workspaces.some((w) => !w.is_demo) ? null : (
            <Pressable onPress={() => router.push('/(app)/go-live')}>
              <Text style={{ color: colors.apricotDark, fontWeight: '700' }}>{t.home.goLive} →</Text>
            </Pressable>
          )}
        </View>
      ) : null}

      <ScrollView contentContainerStyle={styles.grid}>
        {cards.map((card) => {
          const Icon = icons[card];
          const enabled = flags[cardFlag[card]] === true;
          return (
            <Pressable
              key={card}
              accessibilityRole="button"
              onPress={() => router.push({ pathname: '/(app)/module/[key]', params: { key: card } })}
              style={({ pressed }) => [styles.card, !enabled && styles.cardLocked, pressed && { opacity: 0.8 }]}>
              <Icon size={36} color={enabled ? colors.apricot : colors.muted} />
              <Text style={styles.cardLabel}>{t.home[card]}</Text>
            </Pressable>
          );
        })}
      </ScrollView>

      <Pressable onPress={() => void signOut()}>
        <Text style={{ color: colors.muted, textAlign: 'center' }}>{t.home.signOut}</Text>
      </Pressable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  topBar: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  business: { fontSize: 22, fontWeight: '700', color: colors.ink },
  badge: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 2 },
  mic: { width: 56, height: 56, borderRadius: 28, backgroundColor: colors.apricot, alignItems: 'center', justifyContent: 'center' },
  demoBanner: { flexDirection: 'row', padding: 12, borderRadius: 12, backgroundColor: '#FFE8D6' },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  card: {
    width: '47%',
    aspectRatio: 1.1,
    borderRadius: 18,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
  },
  cardLocked: { opacity: 0.55 },
  cardLabel: { fontSize: 18, fontWeight: '700', color: colors.ink },
});
