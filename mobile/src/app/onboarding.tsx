import { useState } from 'react';
import { ScrollView, View } from 'react-native';
import { Button, Chip, ErrorText, Field, Muted, Screen, Title } from '../components/ui';
import { api, type BusinessInput } from '../lib/api';
import { toAppError } from '../lib/errors';
import { useSession, useStrings } from '../stores/session';

const roles: BusinessInput['business_role'][] = ['manufacturer', 'supplier', 'customer', 'hybrid'];
const industries: NonNullable<BusinessInput['industry_preset']>[] = ['general', 'steel', 'textiles', 'fmcg', 'electronics'];

/**
 * Deliberately short: name, what you do, industry. Size mode and the rest are
 * asked later inside the app, once the person has seen value.
 */
export default function Onboarding() {
  const t = useStrings();
  const refresh = useSession((s) => s.refreshWorkspaces);
  const [name, setName] = useState('');
  const [role, setRole] = useState<BusinessInput['business_role']>('supplier');
  const [industry, setIndustry] = useState<NonNullable<BusinessInput['industry_preset']>>('general');
  const [busy, setBusy] = useState<'create' | 'demo' | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(kind: 'create' | 'demo') {
    setBusy(kind);
    setError(null);
    try {
      if (kind === 'create') await api.createBusiness({ name: name.trim(), business_role: role, industry_preset: industry });
      else await api.createDemoBusiness(industry);
      await refresh();
    } catch (e) {
      setError(toAppError(e).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: 18 }}>
        <Title>{t.onboarding.title}</Title>
        <Field label={t.onboarding.name} value={name} onChangeText={setName} placeholder="Al-Madina Traders" />
        <Muted>{t.onboarding.role}</Muted>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {roles.map((r) => (
            <Chip key={r} label={t.roles[r]} selected={role === r} onPress={() => setRole(r)} />
          ))}
        </View>
        <Muted>{t.onboarding.industry}</Muted>
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
          {industries.map((i) => (
            <Chip key={i} label={t.industries[i]} selected={industry === i} onPress={() => setIndustry(i)} />
          ))}
        </View>
        <Button label={t.onboarding.create} onPress={() => run('create')} loading={busy === 'create'} disabled={name.trim().length < 2} />
        <Button label={t.onboarding.tryDemo} variant="secondary" onPress={() => run('demo')} loading={busy === 'demo'} />
        <Muted>{t.onboarding.demoHint}</Muted>
        {error ? <ErrorText>{error}</ErrorText> : null}
      </ScrollView>
    </Screen>
  );
}
