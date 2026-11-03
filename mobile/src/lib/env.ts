import Constants from 'expo-constants';

type Extra = {
  appEnv?: 'development' | 'staging' | 'production';
  buildNumber?: number;
  supabaseUrl?: string;
  supabaseAnonKey?: string;
};

const extra = (Constants.expoConfig?.extra ?? {}) as Extra;

function required(name: string, value: string | undefined): string {
  if (!value) {
    throw new Error(`Missing ${name}. Copy mobile/.env.example to mobile/.env.local and fill it in.`);
  }
  return value;
}

export const env = {
  appEnv: extra.appEnv ?? 'development',
  buildNumber: extra.buildNumber ?? 1,
  supabaseUrl: required('EXPO_PUBLIC_SUPABASE_URL', extra.supabaseUrl),
  supabaseAnonKey: required('EXPO_PUBLIC_SUPABASE_ANON_KEY', extra.supabaseAnonKey),
} as const;
