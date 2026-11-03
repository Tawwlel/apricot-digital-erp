import { useRouter } from 'expo-router';
import { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Empty, formatDate, Header, Loading, Row, useLoad } from '../../../components/kit';
import { Page, useIsWide } from '../../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../../components/ui';
import { api, type DayBookRow } from '../../../lib/api';
import { dayBookSheet, fileName, trialBalanceSheet } from '../../../lib/exports';
import { formatPKR } from '../../../lib/format';
import { MIME, saveFile } from '../../../lib/output';
import { buildXlsx } from '../../../lib/xlsx';
import { useActiveWorkspace, useCan } from '../../../stores/session';

type Tab = 'trial' | 'day' | 'accounts';
const iso = (d: Date) => d.toISOString().slice(0, 10);
const today = () => iso(new Date());
const daysAgo = (n: number) => iso(new Date(Date.now() - n * 86_400_000));
const monthStart = () => { const d = new Date(); return iso(new Date(Date.UTC(d.getFullYear(), d.getMonth(), 1))); };
const validDate = (s: string) => /^\d{4}-\d{2}-\d{2}$/.test(s);
const money = (n: number) => (n ? formatPKR(n).replace('Rs ', '') : '');

/** Books: trial balance, day book (Roznamcha) and every account's ledger. CEO and finance only. */
export default function Books() {
  const allowed = useCan('books.read');
  const [tab, setTab] = useState<Tab>('trial');

  return (
    <Page>
      <Header title="Books" />
      {!allowed ? (
        <Text style={{ color: colors.muted }}>Only a co-CEO or the finance manager can open the books.</Text>
      ) : (
        <>
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
            <Chip label="Trial balance" selected={tab === 'trial'} onPress={() => setTab('trial')} />
            <Chip label="Day book (Roznamcha)" selected={tab === 'day'} onPress={() => setTab('day')} />
            <Chip label="Accounts" selected={tab === 'accounts'} onPress={() => setTab('accounts')} />
          </View>
          {tab === 'trial' ? <TrialBalanceTab /> : tab === 'day' ? <DayBookTab /> : <AccountsTab />}
        </>
      )}
    </Page>
  );
}

function TrialBalanceTab() {
  const ws = useActiveWorkspace();
  const router = useRouter();
  const [asOf, setAsOf] = useState(today());
  const ok = validDate(asOf);
  const { data, error, loading } = useLoad(() => (ok ? api.trialBalance(ws!.business_id, asOf) : Promise.resolve(null)), [ws?.business_id, asOf]);
  const balanced = data ? Math.abs(Number(data.total_debit) - Number(data.total_credit)) < 0.005 : false;

  return (
    <View style={{ gap: 12 }}>
      <View style={styles.toolbar}>
        <View style={{ width: 180 }}>
          <Field label="As of (YYYY-MM-DD)" value={asOf} onChangeText={setAsOf} />
        </View>
        <Chip label="Today" selected={asOf === today()} onPress={() => setAsOf(today())} />
        <Chip label="End of last month" selected={false} onPress={() => setAsOf(daysAgo(new Date().getDate()))} />
        <View style={{ flex: 1 }} />
        {data ? (
          <Button
            label="Download Excel"
            variant="secondary"
            onPress={() =>
              void saveFile(
                buildXlsx([trialBalanceSheet(ws?.name ?? '', data.as_of, data.accounts, data.restricted)]),
                `${fileName('Trial balance', data.as_of)}.xlsx`,
                MIME.xlsx,
              )
            }
          />
        ) : null}
      </View>
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data ? (
        <View style={styles.card}>
          <View style={[styles.tr, styles.th]}>
            <Text style={[styles.cell, { width: 64 }]}>Code</Text>
            <Text style={[styles.cell, { flex: 2 }]}>Account</Text>
            <Text style={[styles.cell, styles.num]}>Debit</Text>
            <Text style={[styles.cell, styles.num]}>Credit</Text>
          </View>
          {data.accounts.map((a) => (
            <Row2
              key={a.account_id}
              onPress={() => router.push({ pathname: '/(app)/books/[account]', params: { account: a.account_id, name: `${a.code} ${a.name}` } })}
              cells={[a.code, a.name, money(Number(a.debit_balance)), money(Number(a.credit_balance))]}
            />
          ))}
          <View style={[styles.tr, { borderBottomWidth: 0 }]}>
            <Text style={[styles.cell, { width: 64 }]} />
            <Text style={[styles.cell, { flex: 2, fontWeight: '800' }]}>Total</Text>
            <Text style={[styles.cell, styles.num, { fontWeight: '800' }]}>{formatPKR(Number(data.total_debit))}</Text>
            <Text style={[styles.cell, styles.num, { fontWeight: '800' }]}>{formatPKR(Number(data.total_credit))}</Text>
          </View>
          {data.accounts.length === 0 ? <Empty>Nothing posted up to this date.</Empty> : null}
          {data.restricted ? (
            <Text style={{ color: colors.warn, marginTop: 8 }}>
              Some accounts are kept in the CEO Vault and are not shown, so the two totals will not match for you.
            </Text>
          ) : balanced ? (
            <Text style={{ color: colors.good, marginTop: 8 }}>Balanced: debits equal credits.</Text>
          ) : (
            <Text style={{ color: colors.bad, marginTop: 8 }}>Not balanced. Please report this, it should never happen.</Text>
          )}
        </View>
      ) : null}
    </View>
  );
}

function DayBookTab() {
  const ws = useActiveWorkspace();
  const router = useRouter();
  const wide = useIsWide();
  const [from, setFrom] = useState(today());
  const [to, setTo] = useState(today());
  const ok = validDate(from) && validDate(to);
  const { data, error, loading } = useLoad(() => (ok ? api.dayBook(ws!.business_id, from, to) : Promise.resolve(null)), [ws?.business_id, from, to]);

  // Group lines by entry so each voucher reads as one block.
  const groups: { id: string; first: DayBookRow; lines: DayBookRow[] }[] = [];
  for (const r of data ?? []) {
    const g = groups[groups.length - 1];
    if (g && g.id === r.entry_id) g.lines.push(r);
    else groups.push({ id: r.entry_id, first: r, lines: [r] });
  }
  const totalDr = (data ?? []).reduce((a, r) => a + r.debit, 0);
  const totalCr = (data ?? []).reduce((a, r) => a + r.credit, 0);

  return (
    <View style={{ gap: 12 }}>
      <View style={styles.toolbar}>
        <View style={{ width: 150 }}>
          <Field label="From" value={from} onChangeText={setFrom} />
        </View>
        <View style={{ width: 150 }}>
          <Field label="To" value={to} onChangeText={setTo} />
        </View>
        <Chip label="Today" selected={from === today() && to === today()} onPress={() => { setFrom(today()); setTo(today()); }} />
        <Chip label="Yesterday" selected={from === daysAgo(1) && to === daysAgo(1)} onPress={() => { setFrom(daysAgo(1)); setTo(daysAgo(1)); }} />
        <Chip label="This month" selected={from === monthStart() && to === today()} onPress={() => { setFrom(monthStart()); setTo(today()); }} />
        <View style={{ flex: 1 }} />
        {data && data.length ? (
          <Button
            label="Download Excel"
            variant="secondary"
            onPress={() => {
              const period = from === to ? formatDate(from) : `${formatDate(from)} to ${formatDate(to)}`;
              void saveFile(buildXlsx([dayBookSheet(ws?.name ?? '', period, data)]), `${fileName('Day book', from, to === from ? '' : to)}.xlsx`, MIME.xlsx);
            }}
          />
        ) : null}
      </View>
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && data.length === 0 ? <Empty>No postings in these dates.</Empty> : null}
      {groups.map((g) => (
        <View key={g.id} style={styles.card}>
          <Text
            style={{ fontWeight: '700', color: g.first.source_type === 'document' ? colors.apricotDark : colors.ink }}
            onPress={g.first.source_type === 'document' && g.first.source_id ? () => router.push({ pathname: '/(app)/document/[id]', params: { id: g.first.source_id! } }) : undefined}>
            {formatDate(g.first.entry_date)} · {g.first.reference}
          </Text>
          <Text style={{ color: colors.muted, marginBottom: 4 }}>{g.first.description}</Text>
          {g.lines.map((l, i) => (
            <View key={i} style={[styles.tr, { paddingVertical: 6 }]}>
              <Text style={[styles.cell, { flex: 2, paddingLeft: l.credit ? 24 : 0 }]}>
                {l.account_code} {l.account_name}
                {wide && l.partner_name ? <Text style={{ color: colors.muted }}> · {l.partner_name}</Text> : null}
              </Text>
              <Text style={[styles.cell, styles.num]}>{money(l.debit)}</Text>
              <Text style={[styles.cell, styles.num]}>{money(l.credit)}</Text>
            </View>
          ))}
        </View>
      ))}
      {data && data.length ? (
        <Text style={{ color: colors.ink, fontWeight: '700', textAlign: 'right' }}>
          Total debit {formatPKR(totalDr)} · Total credit {formatPKR(totalCr)}
        </Text>
      ) : null}
    </View>
  );
}

function AccountsTab() {
  const ws = useActiveWorkspace();
  const router = useRouter();
  const { data, error, loading } = useLoad(() => api.chartOfAccounts(ws!.business_id), [ws?.business_id]);
  const kinds: [string, string][] = [['asset', 'Assets'], ['liability', 'Liabilities'], ['equity', 'Equity'], ['income', 'Income'], ['expense', 'Expenses']];
  return (
    <View style={{ gap: 12 }}>
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {kinds.map(([kind, label]) => {
        const rows = (data ?? []).filter((a) => a.kind === kind);
        if (!rows.length) return null;
        return (
          <View key={kind} style={{ gap: 4 }}>
            <Text style={{ fontWeight: '700', color: colors.muted, marginTop: 6 }}>{label}</Text>
            {rows.map((a) => (
              <Row
                key={a.account_id}
                title={`${a.code} ${a.name}`}
                subtitle={a.is_vault_only ? 'CEO Vault' : null}
                right={<Text style={{ fontWeight: '700', color: colors.ink }}>{formatPKR(Math.abs(a.balance))} {a.balance > 0 ? 'Dr' : a.balance < 0 ? 'Cr' : ''}</Text>}
                onPress={() => router.push({ pathname: '/(app)/books/[account]', params: { account: a.account_id, name: `${a.code} ${a.name}` } })}
              />
            ))}
          </View>
        );
      })}
    </View>
  );
}

function Row2({ cells, onPress }: { cells: string[]; onPress: () => void }) {
  return (
    <View style={styles.tr}>
      <Text style={[styles.cell, { width: 64, color: colors.muted }]}>{cells[0]}</Text>
      <Text style={[styles.cell, { flex: 2, color: colors.apricotDark, fontWeight: '600' }]} onPress={onPress}>{cells[1]}</Text>
      <Text style={[styles.cell, styles.num]}>{cells[2]}</Text>
      <Text style={[styles.cell, styles.num]}>{cells[3]}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  toolbar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-end', gap: 10 },
  card: { backgroundColor: colors.surface, borderRadius: 14, borderWidth: 1, borderColor: colors.line, padding: 14, gap: 2 },
  tr: { flexDirection: 'row', alignItems: 'center', paddingVertical: 9, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line, gap: 8 },
  th: { paddingTop: 0 },
  cell: { fontSize: 14, color: colors.ink },
  num: { flex: 1, textAlign: 'right', fontVariant: ['tabular-nums'] },
});
