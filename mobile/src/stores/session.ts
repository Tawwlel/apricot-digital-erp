import type { Session } from '@supabase/supabase-js';
import { create } from 'zustand';
import { api, type Workspace } from '../lib/api';
import { canOpenVault, can, type Capability } from '../lib/permissions';
import { supabase } from '../lib/supabase';
import { deviceLanguage, dictionaries, type Language } from '../i18n';

type SessionState = {
  ready: boolean;
  session: Session | null;
  workspaces: Workspace[];
  activeBusinessId: string | null;
  flags: Record<string, boolean>;
  language: Language;
  error: string | null;

  init: () => Promise<void>;
  refreshWorkspaces: () => Promise<void>;
  selectBusiness: (businessId: string) => Promise<void>;
  setLanguage: (lang: Language) => void;
  signOut: () => Promise<void>;
};

export const useSession = create<SessionState>((set, get) => ({
  ready: false,
  session: null,
  workspaces: [],
  activeBusinessId: null,
  flags: {},
  language: deviceLanguage(),
  error: null,

  init: async () => {
    const { data } = await supabase.auth.getSession();
    set({ session: data.session });
    supabase.auth.onAuthStateChange((_event, session) => {
      set({ session });
      if (session) void get().refreshWorkspaces();
      else set({ workspaces: [], activeBusinessId: null, flags: {} });
    });
    if (data.session) await get().refreshWorkspaces();
    set({ ready: true });
  },

  refreshWorkspaces: async () => {
    try {
      const workspaces = await api.myWorkspaces();
      const current = get().activeBusinessId;
      const keep = workspaces.find((w) => w.business_id === current);
      const next = keep ?? workspaces.find((w) => !w.is_demo) ?? workspaces[0];
      set({ workspaces, error: null });
      if (next && next.business_id !== current) await get().selectBusiness(next.business_id);
      if (!next) set({ activeBusinessId: null, flags: {} });
    } catch (e) {
      set({ error: (e as Error).message });
    }
  },

  selectBusiness: async (businessId) => {
    set({ activeBusinessId: businessId });
    try {
      set({ flags: await api.featureFlags(businessId) });
    } catch {
      set({ flags: {} });
    }
  },

  setLanguage: (language) => set({ language }),

  signOut: async () => {
    await supabase.auth.signOut();
  },
}));

export function useActiveWorkspace(): Workspace | undefined {
  return useSession((s) => s.workspaces.find((w) => w.business_id === s.activeBusinessId));
}

export function useCan(capability: Capability): boolean {
  const ws = useActiveWorkspace();
  return ws ? can(ws.roles, capability) : false;
}

export function useCanOpenVault(): boolean {
  const ws = useActiveWorkspace();
  return ws ? canOpenVault(ws.roles, ws.vault_access_until) : false;
}

export function useFeature(key: string): boolean {
  return useSession((s) => s.flags[key] === true);
}

export function useStrings() {
  return dictionaries[useSession((s) => s.language)];
}
