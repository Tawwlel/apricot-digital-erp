import { Linking } from 'react-native';
import { Button, Muted, Screen, Title } from '../components/ui';
import { useStrings } from '../stores/session';

export default function UpdateRequired() {
  const t = useStrings();
  return (
    <Screen>
      <Title>{t.update.title}</Title>
      <Muted>{t.update.body}</Muted>
      <Button
        label={t.update.cta}
        onPress={() => void Linking.openURL('market://details?id=xyz.apricotdigital.app')}
      />
    </Screen>
  );
}
