import { useLocalSearchParams, useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Empty, formatDate, Header, Loading, useLoad } from '../../../components/kit';
import { Page, useIsWide } from '../../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../../components/ui';
import { api } from '../../../lib/api';
import { accountLedgerSheet, fileName } from '../../../lib/exports';
import { formatPKR } from '../../../lib/format';
import { MIME, saveFile } from '../../../lib/output';
import { buildXlsx } from '../../../lib/xlsx';
import { useActiveWorkspace } from '../../../stores/session';

const iso = (d: Date) => d.toISOString().slice(0, 10);
const monthStart = () => { const d = new Date(); return iso(new Date(Date.UTC(d.getFullYear(), d.getMonth(), 1))); };
const valid = (s: string) => s === '' || /^\d{4}-\d{2}-\d{2}$/.test(s);
const money = (n: number) => (n ? formatPKR(n).replace('Rs ', '') : '');
const drcr = (n: number) => `${formatPKR(Math.abs(n))} ${n > 0 ? 'Dr' : n < 0 ? 'Cr' : ''}`;

/** Ledger of one account (cash, bank, sales...) with running balance. */
export default function AccountLedger() {
  const { account, name } = useLocalSearchParams<{ account: string; name?: string }>();
  const router = useRouter();
  const ws = useActiveWorkspace();
  const wide = useIsWide();
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const ok = valid(from) && valid(to);
  const { data, error, loading } = useLoad(
    () => (ok ? api.accountLedger(account, from || undefined, to || undefined) : Promise.resolve(null)),
    [account, from, to],
  );
  const rows = data ?? [];
  const closing = rows.length ? rows[rows.length - 1].balance : 0;

  return (
    <Page>
      <Header title={name ?? 'Ledger'} />
      <View style={styles.toolbar}>
        <View style={{ width: 150 }}>
          <Field label="From" value={from} onChangeText={setFrom} placeholder="Beginning" />
        </View>
        <View style={{ width: 150 }}>
          <Field label="To" value={to} onChangeText={setTo} placeholder="Today" />
        </View>
        <Chip label="All time" selected={!from && !to} onPress={() => { setFrom(''); setTo(''); }} />
        <Chip label="This month" selected={from === monthStart() && !to} onPress={() => { setFrom(monthStart()); setTo(''); }} />
        <View style={{ flex: 1 }} />
        <Text style={{ fontSize: 20, fontWeight: '800', color: colors.ink }}>{drcr(closing)}</Text>
        {rows.length ? (
          <Button
            label="Download Excel"
            variant="secondary"
            onPress={() =>
              void saveFile(
                buildXlsx([accountLedgerSheet(ws?.name ?? '', name ?? '', rows, from || to ? `${from || 'start'} to ${to || 'today'}` : undefined)]),
                `${fileName('Ledger', name)}.xlsx`,
                MIME.xlsx,
              )
            }
          />
        ) : null}
      </View>
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && rows.length === 0 ? <Empty>No postings yet.</Empty> : null}
      {rows.length ? (
        <View style={styles.card}>
          <View style={[styles.tr, { paddingTop: 0 }]}>
            <Text style={[styles.cell, { width: 96 }]}>Date</Text>
            <Text style={[styles.cell, { flex: 2 }]}>Details</Text>
            <Text style={[styles.cell, styles.num]}>Debit</Text>
            <Text style={[styles.cell, styles.num]}>Credit</Text>
            <Text style={[styles.cell, styles.num]}>Balance</Text>
          </View>
          {rows.map((r, i) => (
            <Pressable
              key={r.entry_id ?? `open-${i}`}
              style={styles.tr}
              disabled={r.source_type !== 'document' || !r.source_id}
              onPress={() => router.push({ pathname: '/(app)/document/[id]', params: { id: r.source_id! } })}>
              <Text style={[styles.cell, { width: 96 }]}>{formatDate(r.entry_date)}</Text>
              <View style={{ flex: 2 }}>
                <Text style={[styles.cell, { fontWeight: '600', color: r.source_type === 'document' ? colors.apricotDark : colors.ink }]}>{r.reference}</Text>
                <Text style={[styles.cell, { color: colors.muted, fontSize: 13 }]} numberOfLines={wide ? 2 : 1}>{r.description}</Text>
              </View>
              <Text style={[styles.cell, styles.num]}>{money(r.debit)}</Text>
              <Text style={[styles.cell, styles.num]}>{money(r.credit)}</Text>
              <Text style={[styles.cell, styles.num, { fontWeight: '600' }]}>{drcr(r.balance)}</Text>
            </Pressable>
          ))}
        </View>
      ) : null}
    </Page>
  );
}

const styles = StyleSheet.create({
  toolbar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-end', gap: 10 },
  card: { backgroundColor: colors.surface, borderRadius: 14, borderWidth: 1, borderColor: colors.line, padding: 14 },
  tr: { flexDirection: 'row', alignItems: 'center', paddingVertical: 9, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line, gap: 8 },
  cell: { fontSize: 14, color: colors.ink },
  num: { flex: 1, textAlign: 'right', fontVariant: ['tabular-nums'] },
});
