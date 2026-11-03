import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Button, ErrorText, Field, Muted, Screen, Title } from '../../components/ui';
import { api } from '../../lib/api';
import { toAppError } from '../../lib/errors';
import { useActiveWorkspace, useSession, useStrings } from '../../stores/session';

/** "Go live" from the demo: creates a clean real business; demo data never mixes in. */
export default function GoLive() {
  const t = useStrings();
  const router = useRouter();
  const demo = useActiveWorkspace();
  const { refreshWorkspaces, selectBusiness } = useSession();
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function goLive() {
    setBusy(true);
    setError(null);
    try {
      const biz = await api.createBusiness({
        name: name.trim(),
        business_role: 'supplier',
        industry_preset: (demo?.industry_preset as 'general') ?? 'general',
      });
      await refreshWorkspaces();
      await selectBusiness(biz.id);
      router.replace('/(app)');
    } catch (e) {
      setError(toAppError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Screen>
      <Title>{t.home.goLive}</Title>
      <Muted>{t.onboarding.demoHint}</Muted>
      <Field label={t.onboarding.name} value={name} onChangeText={setName} />
      <Button label={t.onboarding.create} onPress={goLive} loading={busy} disabled={name.trim().length < 2} />
      {error ? <ErrorText>{error}</ErrorText> : null}
    </Screen>
  );
}
