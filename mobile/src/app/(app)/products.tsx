import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';
import { Empty, formatDate, Header, Loading, Row, useDebounced, useLoad } from '../../components/kit';
import { Page } from '../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../components/ui';
import { api, type ProductRow } from '../../lib/api';
import { stockSheet } from '../../lib/exports';
import { formatPKR } from '../../lib/format';
import { MIME, saveFile } from '../../lib/output';
import { buildXlsx } from '../../lib/xlsx';
import { useActiveWorkspace } from '../../stores/session';

type Filter = 'all' | 'raw_material' | 'finished_good' | 'low';

export default function Products() {
  const router = useRouter();
  const ws = useActiveWorkspace();
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [selected, setSelected] = useState<ProductRow | null>(null);
  const q = useDebounced(query);
  const { data, error, loading } = useLoad(() => api.searchProducts(ws!.business_id, q, 200), [ws?.business_id, q]);

  const rows = (data ?? []).filter((p) =>
    filter === 'all' ? true : filter === 'low' ? p.below_reorder : p.product_type === filter,
  );

  return (
    <Page>
      <Header title="Products" />
      <Field label="Search" value={query} onChangeText={setQuery} placeholder="Name, brand or SKU" autoFocus />
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        <Chip label="All" selected={filter === 'all'} onPress={() => setFilter('all')} />
        <Chip label="Raw material" selected={filter === 'raw_material'} onPress={() => setFilter('raw_material')} />
        <Chip label="Finished goods" selected={filter === 'finished_good'} onPress={() => setFilter('finished_good')} />
        <Chip label="Low stock" selected={filter === 'low'} onPress={() => setFilter('low')} />
      </View>
      {rows.length > 0 ? (
        <Button
          label="Download stock list (Excel)"
          variant="secondary"
          onPress={() => void saveFile(buildXlsx([stockSheet(ws?.name ?? '', rows)]), `Stock ${new Date().toISOString().slice(0, 10)}.xlsx`, MIME.xlsx)}
        />
      ) : null}
      {error ? <ErrorText>{error}</ErrorText> : null}
      {loading && !data ? <Loading /> : null}
      {data && rows.length === 0 ? <Empty>No products yet. Items are added automatically when you make a Quick Deal.</Empty> : null}
      {rows.map((p) => (
        <Row
          key={p.product_id}
          title={p.name}
          subtitle={[p.brand_company_name, p.product_type === 'raw_material' ? 'Raw material' : 'Finished good'].filter(Boolean).join(' · ')}
          right={
            <Text style={{ fontSize: 16, fontWeight: '700', color: p.below_reorder ? colors.bad : colors.ink }}>
              {p.on_hand} {p.unit_of_measure}
            </Text>
          }
          onPress={() => setSelected(p)}
        />
      ))}

      {/* "Last order" pop-up with 1-tap reorder */}
      <Modal visible={selected != null} transparent animationType="slide" onRequestClose={() => setSelected(null)}>
        <Pressable style={styles.backdrop} onPress={() => setSelected(null)}>
          <Pressable style={styles.sheet} onPress={() => undefined}>
            {selected ? (
              <>
                <Text style={styles.sheetTitle}>{selected.name}</Text>
                <Text style={{ color: colors.muted }}>In stock: {selected.on_hand} {selected.unit_of_measure}</Text>
                {selected.last_order_date ? (
                  <View style={styles.grid}>
                    <Cell label="Last order" value={formatDate(selected.last_order_date)} />
                    <Cell label="Quantity" value={`${selected.last_order_qty} ${selected.unit_of_measure}`} />
                    <Cell label="Rate paid" value={formatPKR(selected.last_order_rate ?? 0)} />
                    <Cell label="Supplier" value={selected.last_supplier_name ?? '—'} />
                  </View>
                ) : (
                  <Text style={{ color: colors.muted }}>No purchase recorded yet.</Text>
                )}
                {selected.last_order_date ? (
                  <Button
                    label="Reorder same"
                    onPress={() => {
                      const p = selected;
                      setSelected(null);
                      router.push({
                        pathname: '/(app)/deal',
                        params: {
                          type: 'purchase_order',
                          partnerName: p.last_supplier_name ?? '',
                          product: p.product_id,
                          productName: p.name,
                          unit: p.unit_of_measure,
                          qty: String(p.last_order_qty ?? ''),
                          price: String(p.last_order_rate ?? ''),
                        },
                      });
                    }}
                  />
                ) : null}
                <Button
                  label="Sell this item"
                  variant="secondary"
                  onPress={() => {
                    const p = selected;
                    setSelected(null);
                    router.push({
                      pathname: '/(app)/deal',
                      params: { type: 'sale_invoice', product: p.product_id, productName: p.name, unit: p.unit_of_measure, price: String(p.default_sale_price ?? '') },
                    });
                  }}
                />
              </>
            ) : null}
          </Pressable>
        </Pressable>
      </Modal>
    </Page>
  );
}

function Cell({ label, value }: { label: string; value: string }) {
  return (
    <View style={{ width: '50%', paddingVertical: 8 }}>
      <Text style={{ color: colors.muted, fontSize: 13 }}>{label}</Text>
      <Text style={{ color: colors.ink, fontSize: 17, fontWeight: '600' }}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', justifyContent: 'flex-end', alignItems: 'center' },
  sheet: { width: '100%', maxWidth: 560, backgroundColor: colors.bg, borderTopLeftRadius: 22, borderTopRightRadius: 22, padding: 20, gap: 12 },
  sheetTitle: { fontSize: 22, fontWeight: '700', color: colors.ink },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
});
