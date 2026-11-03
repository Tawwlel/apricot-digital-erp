import { useLocalSearchParams, useRouter } from 'expo-router';
import { Button, Muted, Screen, Title } from '../../../components/ui';
import type { HomeCard } from '../../../lib/permissions';
import { useStrings } from '../../../stores/session';

/** Landing page for modules that arrive in Phase 1 and later. */
export default function ModuleScreen() {
  const { key } = useLocalSearchParams<{ key: HomeCard }>();
  const t = useStrings();
  const router = useRouter();
  return (
    <Screen>
      <Title>{t.home[key] ?? key}</Title>
      <Muted>{t.common.comingSoon}</Muted>
      <Button label={t.common.back} variant="secondary" onPress={() => router.back()} />
    </Screen>
  );
}
