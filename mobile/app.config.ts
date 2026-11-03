import type { ConfigContext, ExpoConfig } from 'expo/config';

/**
 * One codebase, three environments. APP_ENV picks which Supabase project,
 * bundle id and OTA update channel a build talks to:
 *
 *   development  -> local / dev Supabase,   channel "development"
 *   staging      -> staging Supabase,        channel "staging"
 *   production   -> production Supabase,     channel "production"
 *
 * Only PUBLIC values belong here. The Supabase anon key is designed to be
 * public; Row Level Security protects the data. Never put the service-role
 * key, WhatsApp tokens or AI keys in the app.
 */
type AppEnv = 'development' | 'staging' | 'production';
const APP_ENV = (process.env.APP_ENV ?? 'development') as AppEnv;

const ids: Record<AppEnv, { name: string; bundle: string }> = {
  development: { name: 'Apricot (Dev)', bundle: 'xyz.apricotdigital.app.dev' },
  staging: { name: 'Apricot (Staging)', bundle: 'xyz.apricotdigital.app.staging' },
  production: { name: 'Apricot', bundle: 'xyz.apricotdigital.app' },
};

// Bumped for every store build. The server's app_config.min_supported_build
// can force builds below a number to update from the store.
const BUILD_NUMBER = 1;

export default ({ config }: ConfigContext): ExpoConfig => ({
  ...config,
  name: ids[APP_ENV].name,
  slug: 'apricot',
  scheme: 'apricot',
  version: '0.1.0',
  orientation: 'portrait',
  icon: './assets/icon.png',
  userInterfaceStyle: 'automatic',
  // OTA updates only reach builds with the same native fingerprint, so a JS
  // update can never crash an app that lacks the native code it needs.
  runtimeVersion: { policy: 'fingerprint' },
  updates: {
    url: process.env.EAS_UPDATE_URL,
    checkAutomatically: 'ON_LOAD',
    fallbackToCacheTimeout: 0,
  },
  ios: {
    bundleIdentifier: ids[APP_ENV].bundle,
    buildNumber: String(BUILD_NUMBER),
    supportsTablet: true,
    config: { usesNonExemptEncryption: false },
  },
  android: {
    package: ids[APP_ENV].bundle,
    versionCode: BUILD_NUMBER,
    adaptiveIcon: {
      backgroundColor: '#FFF4E6',
      foregroundImage: './assets/android-icon-foreground.png',
      backgroundImage: './assets/android-icon-background.png',
      monochromeImage: './assets/android-icon-monochrome.png',
    },
    predictiveBackGestureEnabled: false,
  },
  web: { favicon: './assets/favicon.png' },
  plugins: ['expo-router', 'expo-secure-store', 'expo-localization', 'expo-sharing'],
  experiments: { typedRoutes: true },
  extra: {
    appEnv: APP_ENV,
    buildNumber: BUILD_NUMBER,
    supabaseUrl: process.env.EXPO_PUBLIC_SUPABASE_URL,
    supabaseAnonKey: process.env.EXPO_PUBLIC_SUPABASE_ANON_KEY,
    eas: { projectId: process.env.EAS_PROJECT_ID },
  },
});
