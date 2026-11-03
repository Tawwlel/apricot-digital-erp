import { useLocalSearchParams, useRouter } from 'expo-router';
import { Text } from 'react-native';
import { Empty, formatDate, Header, Loading, Row, useLoad } from '../../components/kit';
import { Page } from '../../components/layout';
import { Button, colors, ErrorText } from '../../components/ui';
import { api, type DocumentInput } from '../../lib/api';
import { formatPKR } from '../../lib/format';
import { useActiveWorkspace } from '../../stores/session';

const sets: Record<'sales' | 'purchases', { title: string; types: DocumentInput['doc_type'][]; newType: DocumentInput['doc_type'] }> = {
  sales: { title: 'Sales', types: ['sale_invoice', 'quotation', 'credit_note'], newType: 'sale_invoice' },
  purchases: { title: 'Orders & purchases', types: ['purchase_order', 'purchase_invoice', 'debit_note'], newType: 'purchase_invoice' },
};

const label: Record<DocumentInput['doc_type'], string> = {
  sale_invoice: 'Invoice',
  quotation: 'Quotation',
  credit_note: 'Return',
  purchase_order: 'PO',
  purchase_invoice: 'Purchase',
  debit_note: 'Return',
};

export default function Documents() {
  const { kind = 'sales' } = useLocalSearchParams<{ kind?: 'sales' | 'purchases' }>();
  const set = sets[kind];
  const router = useRouter();
  const ws = useActiveWorkspace();
  const { data, error, loading } = useLoad(() => api.recentDocuments(ws!.business_id, set.types, 100), [ws?.business_id, kind]);

  return (
    <Page>
      <Header title={set.title} />
      <Button label="+ New Quick Deal" onPress={() => router.push({ pathname: '/(app)/deal', params: { type: set.newType } })} />
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && data.length === 0 ? <Empty>Nothing here yet.</Empty> : null}
      {(data ?? []).map((d) => (
        <Row
          key={d.document_id}
          title={d.partner_name ?? '—'}
          subtitle={`${label[d.doc_type]} ${d.doc_number ?? 'draft'} · ${formatDate(d.issue_date)}${d.status === 'cancelled' ? ' · cancelled' : ''}`}
          right={
            <Text style={{ fontSize: 16, fontWeight: '700', color: d.status === 'cancelled' ? colors.muted : colors.ink, textDecorationLine: d.status === 'cancelled' ? 'line-through' : 'none' }}>
              {formatPKR(d.grand_total)}
            </Text>
          }
          onPress={d.partner_id ? () => router.push({ pathname: '/(app)/parties/[id]', params: { id: d.partner_id!, name: d.partner_name ?? '' } }) : undefined}
        />
      ))}
    </Page>
  );
}
