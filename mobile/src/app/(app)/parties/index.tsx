import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';
import { Balance, Empty, Header, Loading, Row, useDebounced, useLoad } from '../../../components/kit';
import { Page } from '../../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../../components/ui';
import { api, type PartnerRow } from '../../../lib/api';
import { formatPKR } from '../../../lib/format';
import { useActiveWorkspace, useCan } from '../../../stores/session';

type Filter = 'all' | 'customer' | 'supplier';

/** Khata book: every customer and supplier with what they owe or are owed. */
export default function Parties() {
  const router = useRouter();
  const ws = useActiveWorkspace();
  const canAdd = useCan('partners.write');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const q = useDebounced(query);
  const { data, error, loading } = useLoad(() => api.searchPartners(ws!.business_id, q, 100), [ws?.business_id, q]);

  const rows = (data ?? []).filter(
    (p) => filter === 'all' || p.partner_type === filter || p.partner_type === 'both',
  );
  const lena = rows.reduce((s, p) => s + Math.max(p.balance, 0), 0);
  const dena = rows.reduce((s, p) => s + Math.max(-p.balance, 0), 0);

  return (
    <Page>
      <Header title="Khata" right={canAdd ? <Button label="+ Add" variant="secondary" onPress={() => router.push('/(app)/parties/new')} /> : null} />
      <View style={{ flexDirection: 'row', gap: 12 }}>
        <Summary label="To receive (Lena)" amount={lena} color={colors.good} />
        <Summary label="To pay (Dena)" amount={dena} color={colors.bad} />
      </View>
      <Field label="Search name or phone" value={query} onChangeText={setQuery} placeholder="e.g. Gulberg or 0321" autoFocus />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        {(['all', 'customer', 'supplier'] as Filter[]).map((f) => (
          <Chip key={f} label={f === 'all' ? 'All' : f === 'customer' ? 'Customers' : 'Suppliers'} selected={filter === f} onPress={() => setFilter(f)} />
        ))}
      </View>
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && rows.length === 0 ? <Empty>No customers or suppliers yet. They are added automatically by the Quick Deal pad.</Empty> : null}
      {rows.map((p: PartnerRow) => (
        <Row
          key={p.partner_id}
          title={p.name + (p.is_credit_hold ? '  ⛔ credit hold' : '')}
          subtitle={[p.phone_whatsapp, p.area_location].filter(Boolean).join(' · ') || typeLabel(p.partner_type)}
          right={<Balance amount={p.balance} />}
          onPress={() => router.push({ pathname: '/(app)/parties/[id]', params: { id: p.partner_id, name: p.name } })}
        />
      ))}
    </Page>
  );
}

function Summary({ label, amount, color }: { label: string; amount: number; color: string }) {
  return (
    <View style={{ flex: 1, padding: 14, borderRadius: 14, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.line }}>
      <Text style={{ color: colors.muted }}>{label}</Text>
      <Text style={{ color, fontSize: 20, fontWeight: '700' }}>{formatPKR(amount)}</Text>
    </View>
  );
}

const typeLabel = (t: PartnerRow['partner_type']) => (t === 'both' ? 'Customer & supplier' : t === 'customer' ? 'Customer' : 'Supplier');
