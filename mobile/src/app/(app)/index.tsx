import { useRouter } from 'expo-router';
import { BadgeCheck, BookOpen, Boxes, ClipboardList, Mic, Package, Receipt, TrendingUp, Wallet, Zap, type LucideIcon } from 'lucide-react-native';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Page } from '../../components/layout';
import { colors } from '../../components/ui';
import { can, visibleHomeCards, type HomeCard } from '../../lib/permissions';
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

  function open(card: HomeCard) {
    if (flags[cardFlag[card]] !== true) return router.push({ pathname: '/(app)/module/[key]', params: { key: card } });
    switch (card) {
      case 'products':
        return router.push('/(app)/products');
      case 'orders':
        return router.push({ pathname: '/(app)/documents', params: { kind: 'purchases' } });
      case 'sales':
        return router.push({ pathname: '/(app)/documents', params: { kind: 'sales' } });
      case 'receipts':
        return router.push('/(app)/parties');
      default:
        return router.push({ pathname: '/(app)/module/[key]', params: { key: card } });
    }
  }

  return (
    <Page>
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

      {flags.quick_deal && cards.includes('sales') ? (
        <Pressable accessibilityRole="button" onPress={() => router.push('/(app)/deal')} style={styles.dealBar}>
          <Zap size={24} color="#fff" />
          <Text style={styles.dealText}>Quick Deal</Text>
        </Pressable>
      ) : null}

      <View style={styles.grid}>
        {cards.map((card) => {
          const Icon = icons[card];
          const enabled = flags[cardFlag[card]] === true;
          return (
            <Pressable
              key={card}
              accessibilityRole="button"
              onPress={() => open(card)}
              style={({ pressed }) => [styles.card, !enabled && styles.cardLocked, pressed && { opacity: 0.8 }]}>
              <Icon size={36} color={enabled ? colors.apricot : colors.muted} />
              <Text style={styles.cardLabel}>{t.home[card]}</Text>
            </Pressable>
          );
        })}
      </View>

      {can(ws.roles, 'books.read') ? (
        <Pressable accessibilityRole="button" onPress={() => router.push('/(app)/books')} style={styles.booksBar}>
          <BookOpen size={22} color={colors.apricotDark} />
          <Text style={styles.booksText}>Books: trial balance, day book, ledgers</Text>
        </Pressable>
      ) : null}

      <Pressable onPress={() => void signOut()}>
        <Text style={{ color: colors.muted, textAlign: 'center' }}>{t.home.signOut}</Text>
      </Pressable>
    </Page>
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
    flexGrow: 1,
    flexBasis: '45%',
    maxWidth: 360,
    minHeight: 130,
    borderRadius: 18,
    backgroundColor: colors.surface,
    borderWidth: 1,
    borderColor: colors.line,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 10,
  },
  cardLocked: { opacity: 0.55 },
  dealBar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 10, minHeight: 60, borderRadius: 16, backgroundColor: colors.apricot },
  dealText: { color: '#fff', fontSize: 20, fontWeight: '800' },
  booksBar: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 16, borderRadius: 14, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  booksText: { fontSize: 16, fontWeight: '700', color: colors.ink },
  cardLabel: { fontSize: 18, fontWeight: '700', color: colors.ink },
});
