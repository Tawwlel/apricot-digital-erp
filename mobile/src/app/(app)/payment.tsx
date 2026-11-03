import { randomUUID } from 'expo-crypto';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useMemo, useState } from 'react';
import { Text, View } from 'react-native';
import { Header, useLoad } from '../../components/kit';
import { Page, useShortcuts } from '../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../components/ui';
import { api, type PaymentInput } from '../../lib/api';
import { toAppError } from '../../lib/errors';
import { formatPKR } from '../../lib/format';
import { useActiveWorkspace } from '../../stores/session';

const methods: { key: PaymentInput['payment_method']; label: string; pocket: string[] }[] = [
  { key: 'physical_cash_galla', label: 'Cash', pocket: ['cash_galla'] },
  { key: 'bank_transfer', label: 'Bank transfer', pocket: ['bank'] },
  { key: 'mobile_wallet_raast', label: 'Raast / Wallet', pocket: ['bank', 'mobile_wallet'] },
  { key: 'pdc_cheque', label: 'Cheque (PDC)', pocket: [] },
];

export default function Payment() {
  const params = useLocalSearchParams<{ partner: string; name?: string; direction?: PaymentInput['direction'] }>();
  const direction = params.direction ?? 'money_in';
  const router = useRouter();
  const ws = useActiveWorkspace();
  const pockets = useLoad(() => api.pocketAccounts(ws!.business_id), [ws?.business_id]);

  const [method, setMethod] = useState<PaymentInput['payment_method']>('physical_cash_galla');
  const [accountId, setAccountId] = useState<string | undefined>();
  const [amount, setAmount] = useState('');
  const [tid, setTid] = useState('');
  const [chequeNo, setChequeNo] = useState('');
  const [chequeDate, setChequeDate] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<number | null>(null);
  // One key per form: tapping Save twice on a weak connection books it once.
  const clientRef = useMemo(() => randomUUID(), []);

  const allowed = methods.find((m) => m.key === method)!.pocket;
  const choices = (pockets.data ?? []).filter((a) => allowed.includes(a.subtype));
  const value = Number(amount.replace(/,/g, ''));
  const needsAccount = method === 'bank_transfer' || method === 'mobile_wallet_raast';

  async function save() {
    if (!ws || !(value > 0)) return;
    setBusy(true);
    setError(null);
    try {
      await api.recordPayment({
        business_id: ws.business_id,
        client_ref: clientRef,
        direction,
        payment_method: method,
        partner_id: params.partner,
        amount: value,
        account_id: needsAccount ? accountId : undefined,
        transaction_tid: tid.trim() || undefined,
        cheque_number: method === 'pdc_cheque' ? chequeNo.trim() : undefined,
        pdc_clearance_date: method === 'pdc_cheque' ? chequeDate.trim() : undefined,
        notes: notes.trim() || undefined,
      });
      setDone(value);
    } catch (e) {
      const err = toAppError(e);
      setError(err.code === 'DUPLICATE_TID' ? `This slip was already recorded: ${err.message}` : err.message);
    } finally {
      setBusy(false);
    }
  }

  useShortcuts({ 'ctrl+s': () => void save() }, [save]);

  if (done != null) {
    return (
      <Page>
        <Header title="Saved" />
        <Text style={{ fontSize: 22, fontWeight: '700', color: colors.good }}>
          {direction === 'money_in' ? 'Received' : 'Paid'} {formatPKR(done)}
        </Text>
        <Text style={{ color: colors.muted, fontSize: 16 }}>{params.name}</Text>
        <Button label="Back to khata" onPress={() => router.back()} />
      </Page>
    );
  }

  const chequeOk = method !== 'pdc_cheque' || (chequeNo.trim() && /^\d{4}-\d{2}-\d{2}$/.test(chequeDate.trim()));
  const accountOk = !needsAccount || accountId;

  return (
    <Page>
      <Header title={`${direction === 'money_in' ? 'Receive from' : 'Pay to'} ${params.name ?? ''}`} />
      <Field label="Amount (Rs)" value={amount} onChangeText={setAmount} keyboardType="numeric" autoFocus placeholder="0" style={{ fontSize: 26 }} />
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {methods
          .filter((m) => !(direction === 'money_out' && m.key === 'pdc_cheque'))
          .map((m) => (
            <Chip key={m.key} label={m.label} selected={method === m.key} onPress={() => { setMethod(m.key); setAccountId(undefined); }} />
          ))}
      </View>
      {needsAccount ? (
        <View style={{ gap: 8 }}>
          <Text style={{ fontWeight: '600', color: colors.ink }}>Which account?</Text>
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
            {choices.map((a) => (
              <Chip key={a.id} label={a.name} selected={accountId === a.id} onPress={() => setAccountId(a.id)} />
            ))}
          </View>
          {pockets.data && choices.length === 0 ? (
            <Text style={{ color: colors.warn }}>No bank or wallet account yet. A co-CEO can add one in Settings.</Text>
          ) : null}
          <Field label="Transaction ID (from the slip)" value={tid} onChangeText={setTid} autoCapitalize="characters" />
        </View>
      ) : null}
      {method === 'pdc_cheque' ? (
        <View style={{ gap: 8 }}>
          <Field label="Cheque number" value={chequeNo} onChangeText={setChequeNo} keyboardType="numeric" />
          <Field label="Cheque date (YYYY-MM-DD)" value={chequeDate} onChangeText={setChequeDate} placeholder="2026-12-01" />
        </View>
      ) : null}
      <Field label="Note (optional)" value={notes} onChangeText={setNotes} />
      {error ? <ErrorText>{error}</ErrorText> : null}
      <Button label={`Save ${value > 0 ? formatPKR(value) : ''}`} onPress={save} loading={busy} disabled={!(value > 0) || !chequeOk || !accountOk} />
    </Page>
  );
}
