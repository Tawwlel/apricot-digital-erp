import { randomUUID } from 'expo-crypto';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useMemo, useState } from 'react';
import { Pressable, Share, StyleSheet, Text, TextInput, View } from 'react-native';
import { Balance, Header, useDebounced, useLoad } from '../../components/kit';
import { Columns, Page, useShortcuts } from '../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../components/ui';
import { api, type DocumentInput, type PartnerRow, type PostedDocument, type ProductRow } from '../../lib/api';
import { toAppError } from '../../lib/errors';
import { formatPKR } from '../../lib/format';
import { dealTotals, parseAmount, type DealLine } from '../../lib/deal';
import { useActiveWorkspace, useCan } from '../../stores/session';

type DealType = Extract<DocumentInput['doc_type'], 'sale_invoice' | 'purchase_invoice' | 'quotation' | 'purchase_order'>;

const typeLabels: Record<DealType, string> = {
  sale_invoice: 'Sale',
  purchase_invoice: 'Purchase',
  quotation: 'Quotation',
  purchase_order: 'Purchase order',
};

const newLine = (p?: Partial<DealLine>): DealLine => ({
  key: randomUUID(),
  product_id: undefined,
  product_name: '',
  unit_of_measure: 'units',
  quantity: '',
  unit_price: '',
  ...p,
});

/**
 * The 3-second Quick Deal pad: client, item, quantity, price, save.
 * New clients and items are created automatically by the server.
 * Desktop: Tab moves between fields, Ctrl+Enter adds a line, Ctrl+S saves.
 */
export default function QuickDeal() {
  const params = useLocalSearchParams<{
    type?: DealType;
    partner?: string;
    partnerName?: string;
    product?: string;
    productName?: string;
    unit?: string;
    qty?: string;
    price?: string;
  }>();
  const router = useRouter();
  const ws = useActiveWorkspace();
  const canOverride = useCan('credit.override');

  const [type, setType] = useState<DealType>(params.type ?? 'sale_invoice');
  const isSale = type === 'sale_invoice' || type === 'quotation';
  const [partnerName, setPartnerName] = useState(params.partnerName ?? '');
  const [partner, setPartner] = useState<Pick<PartnerRow, 'partner_id' | 'name'> & Partial<PartnerRow> | null>(
    params.partner ? { partner_id: params.partner, name: params.partnerName ?? '' } : null,
  );
  const [lines, setLines] = useState<DealLine[]>([
    newLine(
      params.productName
        ? { product_id: params.product, product_name: params.productName, unit_of_measure: params.unit ?? 'units', quantity: params.qty ?? '', unit_price: params.price ?? '' }
        : {},
    ),
  ]);
  const [activeLine, setActiveLine] = useState<string | null>(null);
  const [logistics, setLogistics] = useState('');
  const [discount, setDiscount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [creditBlocked, setCreditBlocked] = useState<string | null>(null);
  const [overrideReason, setOverrideReason] = useState('');
  const [result, setResult] = useState<PostedDocument | null>(null);
  const [clientRef, setClientRef] = useState(() => randomUUID());

  // Suggestions
  const pq = useDebounced(partnerName);
  const partnerSuggestions = useLoad(
    () => (partner && partner.name === partnerName ? Promise.resolve([]) : api.searchPartners(ws!.business_id, pq, 6)),
    [ws?.business_id, pq, partner?.partner_id],
  );
  const active = lines.find((l) => l.key === activeLine);
  const iq = useDebounced(active?.product_name ?? '');
  const itemSuggestions = useLoad(
    () => (active && !active.product_id ? api.searchProducts(ws!.business_id, iq, 6) : Promise.resolve([])),
    [ws?.business_id, iq, activeLine, active?.product_id],
  );

  const totals = useMemo(() => dealTotals(lines, logistics, discount), [lines, logistics, discount]);

  function update(key: string, patch: Partial<DealLine>) {
    setLines((ls) => ls.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  }

  async function pickProduct(line: DealLine, p: ProductRow) {
    const fallback = isSale ? p.default_sale_price : (p.last_order_rate ?? p.default_purchase_price);
    update(line.key, { product_id: p.product_id, product_name: p.name, unit_of_measure: p.unit_of_measure, unit_price: fallback ? String(fallback) : line.unit_price });
    setActiveLine(null);
    if (partner?.partner_id) {
      try {
        const hint = await api.priceHint(partner.partner_id, p.product_id, type);
        if (hint?.unit_price) update(line.key, { unit_price: String(hint.unit_price) });
      } catch {
        // keep the default price
      }
    }
  }

  const ready =
    partnerName.trim().length >= 2 &&
    totals.validLines > 0 &&
    totals.validLines === lines.filter((l) => l.product_name.trim() || l.quantity || l.unit_price).length;

  async function save(override?: string) {
    if (!ws || !ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      const doc = await api.submitQuickDeal({
        business_id: ws.business_id,
        client_ref: clientRef,
        doc_type: type,
        partner_id: partner?.partner_id,
        partner_name: partner ? undefined : partnerName.trim(),
        logistics_type: parseAmount(logistics) > 0 ? 'outsourced' : 'none',
        logistics_charge: parseAmount(logistics) || undefined,
        discount_amount: parseAmount(discount) || undefined,
        credit_override_reason: override,
        lines: lines
          .filter((l) => l.product_name.trim())
          .map((l) => ({
            product_id: l.product_id,
            product_name: l.product_id ? undefined : l.product_name.trim(),
            description: l.product_name.trim(),
            unit_of_measure: l.unit_of_measure,
            quantity: parseAmount(l.quantity),
            unit_price: parseAmount(l.unit_price),
          })),
      });
      setResult({ ...doc, grand_total: Number(doc.grand_total) });
      setCreditBlocked(null);
    } catch (e) {
      const err = toAppError(e);
      if (err.code === 'CREDIT_BLOCKED') setCreditBlocked(err.message);
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function reset() {
    setResult(null);
    setPartner(null);
    setPartnerName('');
    setLines([newLine()]);
    setLogistics('');
    setDiscount('');
    setOverrideReason('');
    setClientRef(randomUUID());
  }

  useShortcuts(
    {
      'ctrl+s': () => void save(),
      'ctrl+enter': () => setLines((ls) => [...ls, newLine()]),
      escape: () => setActiveLine(null),
    },
    [save],
  );

  if (result) {
    return (
      <Page>
        <Header title={`${typeLabels[type]} saved`} />
        <View style={styles.card}>
          <Text style={{ fontSize: 15, color: colors.muted }}>{result.doc_number}</Text>
          <Text style={{ fontSize: 30, fontWeight: '800', color: colors.ink }}>{formatPKR(result.grand_total)}</Text>
          <Text style={{ fontSize: 17, color: colors.ink }}>{partner?.name ?? partnerName}</Text>
        </View>
        <Button label="New deal" onPress={reset} />
        <Button
          label="Share on WhatsApp"
          variant="secondary"
          onPress={() =>
            void Share.share({
              message: `${ws?.name}\n${typeLabels[type]} ${result.doc_number}\n${partner?.name ?? partnerName}\n\n${lines
                .filter((l) => l.product_name.trim())
                .map((l) => `${l.product_name} — ${l.quantity} ${l.unit_of_measure} × ${formatPKR(parseAmount(l.unit_price))}`)
                .join('\n')}\n\nTotal: ${formatPKR(result.grand_total)}`,
            })
          }
        />
        <Button
          label="Open khata"
          variant="secondary"
          onPress={() => router.replace({ pathname: '/(app)/parties/[id]', params: { id: result.partner_id, name: partner?.name ?? partnerName } })}
        />
      </Page>
    );
  }

  const form = (
    <View style={{ gap: 14 }}>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {(Object.keys(typeLabels) as DealType[]).map((t) => (
          <Chip key={t} label={typeLabels[t]} selected={type === t} onPress={() => setType(t)} />
        ))}
      </View>

      <View>
        <Field
          label={isSale ? 'Customer' : 'Supplier'}
          value={partnerName}
          onChangeText={(v) => {
            setPartnerName(v);
            if (partner && v !== partner.name) setPartner(null);
          }}
          placeholder="Type a name (new names are added automatically)"
          autoFocus={!params.partner}
        />
        {!partner && partnerName.trim() && (partnerSuggestions.data?.length ?? 0) > 0 ? (
          <View style={styles.suggest}>
            {partnerSuggestions.data!.map((p) => (
              <Pressable
                key={p.partner_id}
                style={styles.suggestRow}
                onPress={() => {
                  setPartner(p);
                  setPartnerName(p.name);
                }}>
                <Text style={{ flex: 1, fontSize: 16 }}>{p.name}</Text>
                <Balance amount={p.balance} size={14} />
              </Pressable>
            ))}
          </View>
        ) : null}
        {partner?.is_credit_hold ? <Text style={{ color: colors.bad, marginTop: 6 }}>⛔ This customer is on credit hold</Text> : null}
        {!partner && partnerName.trim().length >= 2 && partnerSuggestions.data?.length === 0 ? (
          <Text style={{ color: colors.muted, marginTop: 6 }}>New {isSale ? 'customer' : 'supplier'} will be added</Text>
        ) : null}
      </View>

      {lines.map((l, i) => (
        <View key={l.key} style={styles.line}>
          <View style={{ flexDirection: 'row', alignItems: 'center' }}>
            <Text style={{ flex: 1, fontWeight: '700', color: colors.muted }}>Item {i + 1}</Text>
            {lines.length > 1 ? (
              <Pressable onPress={() => setLines((ls) => ls.filter((x) => x.key !== l.key))} hitSlop={10}>
                <Text style={{ color: colors.bad }}>Remove</Text>
              </Pressable>
            ) : null}
          </View>
          <TextInput
            style={styles.input}
            value={l.product_name}
            placeholder="Item name"
            placeholderTextColor={colors.muted}
            onFocus={() => setActiveLine(l.key)}
            onChangeText={(v) => update(l.key, { product_name: v, product_id: undefined })}
          />
          {activeLine === l.key && !l.product_id && l.product_name.trim() && (itemSuggestions.data?.length ?? 0) > 0 ? (
            <View style={styles.suggest}>
              {itemSuggestions.data!.map((p) => (
                <Pressable key={p.product_id} style={styles.suggestRow} onPress={() => void pickProduct(l, p)}>
                  <Text style={{ flex: 1, fontSize: 16 }}>{p.name}</Text>
                  <Text style={{ color: colors.muted }}>{p.on_hand} {p.unit_of_measure}</Text>
                </Pressable>
              ))}
            </View>
          ) : null}
          <View style={{ flexDirection: 'row', gap: 8 }}>
            <TextInput
              style={[styles.input, { flex: 1 }]}
              value={l.quantity}
              placeholder={`Qty (${l.unit_of_measure})`}
              placeholderTextColor={colors.muted}
              keyboardType="decimal-pad"
              onChangeText={(v) => update(l.key, { quantity: v })}
            />
            <TextInput
              style={[styles.input, { flex: 1 }]}
              value={l.unit_price}
              placeholder="Rate (Rs)"
              placeholderTextColor={colors.muted}
              keyboardType="decimal-pad"
              onChangeText={(v) => update(l.key, { unit_price: v })}
              onSubmitEditing={() => setLines((ls) => (ls[ls.length - 1].key === l.key ? [...ls, newLine()] : ls))}
            />
          </View>
        </View>
      ))}
      <Button label="+ Add another item" variant="secondary" onPress={() => setLines((ls) => [...ls, newLine()])} />
    </View>
  );

  const summary = (
    <View style={{ gap: 12 }}>
      <View style={styles.card}>
        <SummaryRow label="Items" value={formatPKR(totals.subtotal)} />
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <TextInput style={[styles.input, { flex: 1 }]} value={logistics} onChangeText={setLogistics} placeholder="Bilty / delivery (Rs)" placeholderTextColor={colors.muted} keyboardType="decimal-pad" />
          <TextInput style={[styles.input, { flex: 1 }]} value={discount} onChangeText={setDiscount} placeholder="Discount (Rs)" placeholderTextColor={colors.muted} keyboardType="decimal-pad" />
        </View>
        <SummaryRow label="Total" value={formatPKR(totals.total)} big />
        <Text style={{ color: colors.muted, fontSize: 12 }}>Sales tax is added by the server for taxed items.</Text>
      </View>
      {creditBlocked ? (
        <View style={[styles.card, { borderColor: colors.bad }]}>
          <Text style={{ color: colors.bad, fontWeight: '700' }}>Credit limit reached</Text>
          <Text style={{ color: colors.ink }}>{creditBlocked}</Text>
          {canOverride ? (
            <>
              <Field label="Reason for approving anyway" value={overrideReason} onChangeText={setOverrideReason} />
              <Button label="Approve and save" onPress={() => void save(overrideReason.trim())} loading={busy} disabled={overrideReason.trim().length < 5} />
            </>
          ) : (
            <Text style={{ color: colors.muted }}>Ask a co-CEO to approve this sale, or take a payment first.</Text>
          )}
        </View>
      ) : null}
      {error ? <ErrorText>{error}</ErrorText> : null}
      <Button label={`Save ${typeLabels[type].toLowerCase()}`} onPress={() => void save()} loading={busy} disabled={!ready} />
      <Text style={{ color: colors.muted, fontSize: 12, textAlign: 'center' }}>Desktop: Ctrl+S save · Ctrl+Enter new line</Text>
    </View>
  );

  return (
    <Page>
      <Header title="Quick Deal" />
      <Columns left={form} right={summary} />
    </Page>
  );
}

function SummaryRow({ label, value, big }: { label: string; value: string; big?: boolean }) {
  return (
    <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline' }}>
      <Text style={{ fontSize: big ? 18 : 15, color: colors.ink, fontWeight: big ? '700' : '400' }}>{label}</Text>
      <Text style={{ fontSize: big ? 26 : 16, color: colors.ink, fontWeight: big ? '800' : '600' }}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { backgroundColor: colors.surface, borderRadius: 14, borderWidth: 1, borderColor: colors.line, padding: 14, gap: 10 },
  line: { backgroundColor: colors.surface, borderRadius: 14, borderWidth: 1, borderColor: colors.line, padding: 12, gap: 8 },
  input: {
    minHeight: 50,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: 10,
    paddingHorizontal: 12,
    fontSize: 17,
    backgroundColor: colors.bg,
    color: colors.ink,
  },
  suggest: { marginTop: 4, borderWidth: 1, borderColor: colors.line, borderRadius: 10, backgroundColor: colors.surface, overflow: 'hidden' },
  suggestRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 12, paddingHorizontal: 12, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
});
