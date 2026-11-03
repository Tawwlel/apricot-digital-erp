import { useRouter } from 'expo-router';
import { useState } from 'react';
import { View } from 'react-native';
import { Header } from '../../../components/kit';
import { Page } from '../../../components/layout';
import { Button, Chip, ErrorText, Field } from '../../../components/ui';
import { api, type PartnerRow } from '../../../lib/api';
import { toAppError } from '../../../lib/errors';
import { toE164 } from '../../../lib/phone';
import { useActiveWorkspace } from '../../../stores/session';

export default function NewParty() {
  const router = useRouter();
  const ws = useActiveWorkspace();
  const [type, setType] = useState<PartnerRow['partner_type']>('customer');
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [area, setArea] = useState('');
  const [limit, setLimit] = useState('');
  const [terms, setTerms] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (!ws) return;
    const e164 = phone.trim() ? toE164(phone) : null;
    if (phone.trim() && !e164) return setError('Enter a Pakistani mobile number, e.g. 0300 1234567');
    setBusy(true);
    setError(null);
    try {
      const row = await api.createPartner({
        business_id: ws.business_id,
        partner_type: type,
        name: name.trim(),
        phone_whatsapp: e164 ?? undefined,
        area_location: area.trim() || undefined,
        credit_limit: limit ? Number(limit) : undefined,
        payment_terms_days: terms ? Number(terms) : undefined,
      });
      router.replace({ pathname: '/(app)/parties/[id]', params: { id: row.id, name: name.trim() } });
    } catch (e) {
      setError(toAppError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Page>
      <Header title="Add customer or supplier" />
      <View style={{ flexDirection: 'row', gap: 8 }}>
        <Chip label="Customer" selected={type === 'customer'} onPress={() => setType('customer')} />
        <Chip label="Supplier" selected={type === 'supplier'} onPress={() => setType('supplier')} />
        <Chip label="Both" selected={type === 'both'} onPress={() => setType('both')} />
      </View>
      <Field label="Name" value={name} onChangeText={setName} autoFocus />
      <Field label="WhatsApp number" value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="0300 1234567" />
      <Field label="Area / market" value={area} onChangeText={setArea} placeholder="e.g. Shah Alam Market" />
      <Field label="Credit limit (Rs, 0 = no limit)" value={limit} onChangeText={setLimit} keyboardType="numeric" />
      <Field label="Payment terms (days)" value={terms} onChangeText={setTerms} keyboardType="numeric" />
      {error ? <ErrorText>{error}</ErrorText> : null}
      <Button label="Save" onPress={save} loading={busy} disabled={name.trim().length < 2} />
    </Page>
  );
}
