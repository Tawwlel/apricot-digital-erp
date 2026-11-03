import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { Text, View } from 'react-native';
import { Empty, formatDate, Header, Loading, Row, useLoad } from '../../components/kit';
import { Page } from '../../components/layout';
import { Button, colors, ErrorText } from '../../components/ui';
import { api, type DocumentInput } from '../../lib/api';
import { fileName, registerSheet } from '../../lib/exports';
import { toAppError } from '../../lib/errors';
import { formatPKR } from '../../lib/format';
import { MIME, saveFile } from '../../lib/output';
import { buildXlsx } from '../../lib/xlsx';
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
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  // Register for a whole month, this one or the last.
  async function exportMonth(offset: 0 | -1) {
    if (!ws) return;
    setExporting(true);
    setExportError(null);
    try {
      const now = new Date();
      const first = new Date(Date.UTC(now.getFullYear(), now.getMonth() + offset, 1));
      const last = new Date(Date.UTC(now.getFullYear(), now.getMonth() + offset + 1, 0));
      const iso = (d: Date) => d.toISOString().slice(0, 10);
      const label = first.toLocaleString('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' });
      const rows = await api.documentRegister(ws.business_id, set.types, iso(first), iso(last));
      const sheet = registerSheet(ws.name, set.title, rows, label);
      await saveFile(buildXlsx([sheet]), `${fileName(set.title, label)}.xlsx`, MIME.xlsx);
    } catch (e) {
      setExportError(toAppError(e).message);
    } finally {
      setExporting(false);
    }
  }

  return (
    <Page>
      <Header title={set.title} />
      <Button label="+ New Quick Deal" onPress={() => router.push({ pathname: '/(app)/deal', params: { type: set.newType } })} />
      <View style={{ flexDirection: 'row', gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Button label="Excel: this month" variant="secondary" loading={exporting} disabled={exporting} onPress={() => void exportMonth(0)} />
        </View>
        <View style={{ flex: 1 }}>
          <Button label="Excel: last month" variant="secondary" disabled={exporting} onPress={() => void exportMonth(-1)} />
        </View>
      </View>
      <Text style={{ color: colors.apricotDark, fontWeight: '600' }} onPress={() => router.push('/(app)/letterhead')}>
        Letterhead and print settings
      </Text>
      {exportError ? <ErrorText>{exportError}</ErrorText> : null}
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && data.length === 0 ? <Empty>Nothing here yet.</Empty> : null}
      {(data ?? []).map((d) => (
        <Row
          key={d.document_id}
          title={d.partner_name ?? '—'}
          subtitle={`${label[d.doc_type]} ${d.doc_number ?? 'draft'} · ${formatDate(d.issue_date)}${d.status === 'cancelled' ? ' · cancelled' : ''}${d.shared_whatsapp_at ? ' · sent' : ''}`}
          right={
            <Text style={{ fontSize: 16, fontWeight: '700', color: d.status === 'cancelled' ? colors.muted : colors.ink, textDecorationLine: d.status === 'cancelled' ? 'line-through' : 'none' }}>
              {formatPKR(d.grand_total)}
            </Text>
          }
          onPress={() => router.push({ pathname: '/(app)/document/[id]', params: { id: d.document_id } })}
        />
      ))}
    </Page>
  );
}
