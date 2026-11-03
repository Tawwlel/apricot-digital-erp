import { useLocalSearchParams, useRouter } from 'expo-router';
import { Pressable, Share, StyleSheet, Text, View } from 'react-native';
import { Balance, Empty, formatDate, Header, Loading, useLoad } from '../../../components/kit';
import { Columns, useIsWide } from '../../../components/layout';
import { Page } from '../../../components/layout';
import { Button, colors, ErrorText } from '../../../components/ui';
import { api, type LedgerRow } from '../../../lib/api';
import { fileName, khataSheet } from '../../../lib/exports';
import { formatPKR } from '../../../lib/format';
import { MIME, saveFile } from '../../../lib/output';
import { buildXlsx } from '../../../lib/xlsx';
import { useActiveWorkspace, useCan } from '../../../stores/session';

/** Khata statement for one customer or supplier, with running balance. */
export default function PartyStatement() {
  const { id, name } = useLocalSearchParams<{ id: string; name?: string }>();
  const router = useRouter();
  const ws = useActiveWorkspace();
  const wide = useIsWide();
  const canReceive = useCan('payments.receive');
  const canPay = useCan('payments.pay');
  const { data, error, loading } = useLoad(() => api.partyLedger(id), [id]);

  const rows = data ?? [];
  const balance = rows.length ? rows[rows.length - 1].balance : 0;

  async function shareText() {
    const lines = rows.map(
      (r) => `${formatDate(r.entry_date)}  ${r.reference}  ${r.debit ? '+' + formatPKR(r.debit) : '-' + formatPKR(r.credit)}  = ${formatPKR(r.balance)}`,
    );
    await Share.share({
      message: `${ws?.name}\nKhata statement: ${name ?? ''}\n\n${lines.join('\n')}\n\nBalance: ${formatPKR(balance)}${balance > 0 ? ' (payable to us)' : ''}`,
    });
  }

  const actions = (
    <View style={{ gap: 10 }}>
      <View style={styles.card}>
        <Text style={{ color: colors.muted }}>Current balance</Text>
        <Balance amount={balance} size={26} />
      </View>
      {canReceive ? (
        <Button label="Receive payment" onPress={() => router.push({ pathname: '/(app)/payment', params: { partner: id, name, direction: 'money_in' } })} />
      ) : null}
      {canPay ? (
        <Button label="Pay" variant="secondary" onPress={() => router.push({ pathname: '/(app)/payment', params: { partner: id, name, direction: 'money_out' } })} />
      ) : null}
      <Button label="Share statement" variant="secondary" onPress={() => void shareText()} />
      <Button
        label="Download Excel"
        variant="secondary"
        disabled={!data}
        onPress={() => void saveFile(buildXlsx([khataSheet(ws?.name ?? '', name ?? '', rows)]), `${fileName('Khata', name)}.xlsx`, MIME.xlsx)}
      />
    </View>
  );

  const table = (
    <View style={styles.card}>
      <View style={[styles.tr, styles.th]}>
        <Text style={[styles.cell, { flex: 1.1 }]}>Date</Text>
        <Text style={[styles.cell, { flex: 2 }]}>Details</Text>
        {wide ? <Text style={[styles.cell, styles.num]}>Debit</Text> : null}
        {wide ? <Text style={[styles.cell, styles.num]}>Credit</Text> : null}
        {!wide ? <Text style={[styles.cell, styles.num]}>Amount</Text> : null}
        <Text style={[styles.cell, styles.num]}>Balance</Text>
      </View>
      {rows.map((r: LedgerRow, i) => (
        <Pressable
          key={r.entry_id ?? `open-${i}`}
          style={styles.tr}
          disabled={r.source_type !== 'document' || !r.source_id}
          onPress={() => router.push({ pathname: '/(app)/document/[id]', params: { id: r.source_id! } })}>
          <Text style={[styles.cell, { flex: 1.1 }]}>{formatDate(r.entry_date)}</Text>
          <View style={{ flex: 2 }}>
            <Text style={[styles.cell, { fontWeight: '600' }]}>{r.reference}</Text>
            <Text style={[styles.cell, { color: colors.muted, fontSize: 13 }]}>{r.description}</Text>
          </View>
          {wide ? <Text style={[styles.cell, styles.num]}>{r.debit ? formatPKR(r.debit) : ''}</Text> : null}
          {wide ? <Text style={[styles.cell, styles.num]}>{r.credit ? formatPKR(r.credit) : ''}</Text> : null}
          {!wide ? (
            <Text style={[styles.cell, styles.num, { color: r.debit ? colors.ink : colors.good }]}>
              {r.debit ? formatPKR(r.debit) : r.credit ? `-${formatPKR(r.credit)}` : ''}
            </Text>
          ) : null}
          <Text style={[styles.cell, styles.num, { fontWeight: '600' }]}>{formatPKR(r.balance)}</Text>
        </Pressable>
      ))}
      {data && rows.length === 0 ? <Empty>No entries yet.</Empty> : null}
    </View>
  );

  return (
    <Page>
      <Header title={name ?? 'Khata'} />
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : <Columns left={table} right={actions} leftWidth={0.68} />}
    </Page>
  );
}

const styles = StyleSheet.create({
  card: { backgroundColor: colors.surface, borderRadius: 14, borderWidth: 1, borderColor: colors.line, padding: 14, gap: 4 },
  tr: { flexDirection: 'row', alignItems: 'center', paddingVertical: 10, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line, gap: 8 },
  th: { paddingTop: 0 },
  cell: { fontSize: 14, color: colors.ink },
  num: { flex: 1.3, textAlign: 'right' },
});
