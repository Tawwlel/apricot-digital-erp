import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { ActivityIndicator, I18nManager, View } from 'react-native';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { DesktopUpdateBanner } from '../components/DesktopUpdateBanner';
import { colors } from '../components/ui';
import { isRtl } from '../i18n';
import { checkVersion, prefetchOtaUpdate, type VersionStatus } from '../lib/versionGate';
import { useSession } from '../stores/session';

export default function RootLayout() {
  const { ready, session, workspaces, language, init } = useSession();
  const [version, setVersion] = useState<VersionStatus>({ kind: 'ok' });

  useEffect(() => {
    void init();
    void prefetchOtaUpdate();
  }, [init]);

  useEffect(() => {
    void checkVersion(language).then(setVersion);
    I18nManager.allowRTL(isRtl(language));
  }, [language]);

  if (!ready) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.bg }}>
        <ActivityIndicator size="large" color={colors.apricot} />
      </View>
    );
  }

  const mustUpdate = version.kind === 'store_update_required';
  const signedIn = session != null;
  const hasBusiness = workspaces.length > 0;

  return (
    <SafeAreaProvider>
      <StatusBar style="dark" />
      <DesktopUpdateBanner />
      <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.bg } }}>
        <Stack.Protected guard={mustUpdate}>
          <Stack.Screen name="update-required" />
        </Stack.Protected>
        <Stack.Protected guard={!mustUpdate && !signedIn}>
          <Stack.Screen name="(auth)" />
        </Stack.Protected>
        <Stack.Protected guard={!mustUpdate && signedIn && !hasBusiness}>
          <Stack.Screen name="onboarding" />
        </Stack.Protected>
        <Stack.Protected guard={!mustUpdate && signedIn && hasBusiness}>
          <Stack.Screen name="(app)" />
        </Stack.Protected>
      </Stack>
    </SafeAreaProvider>
  );
}
