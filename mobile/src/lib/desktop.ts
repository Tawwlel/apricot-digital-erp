/**
 * Windows desktop app helpers (Tauri shell in /desktop).
 *
 * The desktop app runs the web bundle, so everything works there already;
 * these helpers only swap in native behaviour where it is clearly better:
 * a real "Save as" dialog, opening WhatsApp links in the default browser,
 * opening PDFs in the default viewer, and signed automatic updates.
 * Tauri modules are loaded on demand so the phone and web bundles never run them.
 */
export const isDesktop = typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;

/** "Save as" dialog, then write the file. Returns the saved path, or null if the person cancelled. */
export async function desktopSave(bytes: Uint8Array, name: string, kind: 'pdf' | 'xlsx'): Promise<string | null> {
  const { save } = await import('@tauri-apps/plugin-dialog');
  const { writeFile } = await import('@tauri-apps/plugin-fs');
  const path = await save({
    defaultPath: name,
    filters: [kind === 'pdf' ? { name: 'PDF', extensions: ['pdf'] } : { name: 'Excel', extensions: ['xlsx'] }],
  });
  if (!path) return null;
  await writeFile(path, bytes);
  return path;
}

export async function desktopOpenUrl(url: string): Promise<void> {
  const { openUrl } = await import('@tauri-apps/plugin-opener');
  await openUrl(url);
}

/** Write to the temp folder and open in the default PDF app (Edge, Acrobat...), where it can be printed. */
export async function desktopOpenPdf(bytes: Uint8Array, name: string): Promise<void> {
  const { tempDir, join } = await import('@tauri-apps/api/path');
  const { writeFile } = await import('@tauri-apps/plugin-fs');
  const { openPath } = await import('@tauri-apps/plugin-opener');
  const path = await join(await tempDir(), name.replace(/[\\/:*?"<>|]/g, '-'));
  await writeFile(path, bytes);
  await openPath(path);
}

export type DesktopUpdate = { version: string; notes?: string; install: () => Promise<void> };

/**
 * Looks for a newer signed release. Returns null when up to date, when this
 * build has no update feed (development builds), or when offline.
 */
export async function checkDesktopUpdate(): Promise<DesktopUpdate | null> {
  if (!isDesktop) return null;
  try {
    const { check } = await import('@tauri-apps/plugin-updater');
    const update = await check();
    if (!update) return null;
    return {
      version: update.version,
      notes: update.body ?? undefined,
      install: async () => {
        await update.downloadAndInstall();
        const { relaunch } = await import('@tauri-apps/plugin-process');
        await relaunch();
      },
    };
  } catch {
    return null;
  }
}
