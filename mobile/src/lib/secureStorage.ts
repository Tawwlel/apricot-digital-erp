import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

/**
 * Session storage for Supabase Auth backed by the OS keychain / keystore.
 * SecureStore values are limited to about 2 KB, and a Supabase session is
 * larger, so values are split into chunks.
 */
const CHUNK = 1800;
const countKey = (key: string) => `${key}.chunks`;
const safe = (key: string) => key.replace(/[^A-Za-z0-9._-]/g, '_');

async function getItem(key: string): Promise<string | null> {
  const k = safe(key);
  const count = Number(await SecureStore.getItemAsync(countKey(k)));
  if (!count) return null;
  const parts: string[] = [];
  for (let i = 0; i < count; i++) {
    const part = await SecureStore.getItemAsync(`${k}.${i}`);
    if (part == null) return null;
    parts.push(part);
  }
  return parts.join('');
}

async function removeItem(key: string): Promise<void> {
  const k = safe(key);
  const count = Number(await SecureStore.getItemAsync(countKey(k)));
  for (let i = 0; i < (count || 0); i++) await SecureStore.deleteItemAsync(`${k}.${i}`);
  await SecureStore.deleteItemAsync(countKey(k));
}

async function setItem(key: string, value: string): Promise<void> {
  await removeItem(key);
  const k = safe(key);
  const total = Math.ceil(value.length / CHUNK);
  for (let i = 0; i < total; i++) {
    await SecureStore.setItemAsync(`${k}.${i}`, value.slice(i * CHUNK, (i + 1) * CHUNK));
  }
  await SecureStore.setItemAsync(countKey(k), String(total));
}

// The web build (admin preview only) falls back to localStorage.
const webStorage = {
  getItem: async (k: string) => globalThis.localStorage?.getItem(k) ?? null,
  setItem: async (k: string, v: string) => globalThis.localStorage?.setItem(k, v),
  removeItem: async (k: string) => globalThis.localStorage?.removeItem(k),
};

export const secureStorage = Platform.OS === 'web' ? webStorage : { getItem, setItem, removeItem };
