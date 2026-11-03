import * as Updates from 'expo-updates';
import { Platform } from 'react-native';
import { env } from './env';
import { supabase } from './supabase';
import { evaluateVersion } from './version';

export type VersionStatus =
  | { kind: 'ok'; notice?: string }
  | { kind: 'store_update_required'; storeUrl: string | null; notice?: string };


/**
 * Runs on launch, before login. Never blocks the app when offline:
 * a warehouse with no internet must still be able to work.
 */
export async function checkVersion(language: 'en' | 'ur' | 'roman_ur'): Promise<VersionStatus> {
  try {
    const platform = Platform.OS === 'ios' ? 'ios' : Platform.OS === 'android' ? 'android' : 'web';
    const { data, error } = await supabase
      .from('app_config')
      .select('min_supported_build, store_url, notice_en, notice_ur')
      .eq('platform', platform)
      .maybeSingle();
    if (error || !data) return { kind: 'ok' };
    const notice = (language === 'ur' ? data.notice_ur : data.notice_en) ?? undefined;
    return evaluateVersion(env.buildNumber, data.min_supported_build) === 'ok'
      ? { kind: 'ok', notice }
      : { kind: 'store_update_required', storeUrl: data.store_url, notice };
  } catch {
    return { kind: 'ok' };
  }
}

/**
 * Over-the-air update: download in the background and apply on the next
 * launch, so nobody loses an invoice they are typing.
 */
export async function prefetchOtaUpdate(): Promise<void> {
  if (!Updates.isEnabled || __DEV__) return;
  try {
    const check = await Updates.checkForUpdateAsync();
    if (check.isAvailable) await Updates.fetchUpdateAsync();
  } catch {
    // Offline or server unreachable: try again next launch.
  }
}
