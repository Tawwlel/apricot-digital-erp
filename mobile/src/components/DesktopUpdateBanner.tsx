import { useEffect, useState } from 'react';
import { Pressable, Text, View } from 'react-native';
import { checkDesktopUpdate, isDesktop, type DesktopUpdate } from '../lib/desktop';
import { colors } from './ui';

/**
 * Desktop app: checks for a new signed release at start-up and every 6 hours.
 * The update is never forced mid-work; people restart when it suits them.
 */
export function DesktopUpdateBanner() {
  const [update, setUpdate] = useState<DesktopUpdate | null>(null);
  const [state, setState] = useState<'idle' | 'installing' | 'failed'>('idle');

  useEffect(() => {
    if (!isDesktop) return;
    const look = () => void checkDesktopUpdate().then((u) => u && setUpdate(u));
    look();
    const timer = setInterval(look, 6 * 60 * 60 * 1000);
    return () => clearInterval(timer);
  }, []);

  if (!update) return null;
  return (
    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 16, paddingVertical: 8, backgroundColor: '#FFF1E4', borderBottomWidth: 1, borderBottomColor: colors.line }}>
      <Text style={{ flex: 1, color: colors.ink }}>
        {state === 'failed' ? 'The update could not be installed. It will be tried again later.' : `Apricot ${update.version} is ready. Save your work, then restart to update.`}
      </Text>
      {state !== 'failed' ? (
        <Pressable
          accessibilityRole="button"
          disabled={state === 'installing'}
          onPress={() => {
            setState('installing');
            update.install().catch(() => setState('failed'));
          }}
          style={{ backgroundColor: colors.apricot, paddingHorizontal: 14, paddingVertical: 6, borderRadius: 8 }}>
          <Text style={{ color: '#fff', fontWeight: '700' }}>{state === 'installing' ? 'Updating…' : 'Restart and update'}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}
