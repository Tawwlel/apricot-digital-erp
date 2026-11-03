/**
 * Getting files out of the app: save, print, share and WhatsApp.
 *
 * Phone (Android/iOS): files are written to the cache folder and handed to
 * the system share sheet or print dialog (WhatsApp shows up in the share
 * sheet with the PDF attached).
 * Desktop and web: files download straight away and print through the
 * browser engine's own print dialog, which lists every installed printer.
 */
import { File, Paths } from 'expo-file-system';
import * as Print from 'expo-print';
import * as Sharing from 'expo-sharing';
import { Linking, Platform } from 'react-native';
import { desktopOpenPdf, desktopOpenUrl, desktopSave, isDesktop } from './desktop';
import { toAppError } from './errors';
import { supabase } from './supabase';

export const isWeb = Platform.OS === 'web';
export const MIME = {
  pdf: 'application/pdf',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
} as const;

function webBlobUrl(bytes: Uint8Array, mime: string): string {
  // Copy into a fresh ArrayBuffer so the Blob never sees a shared/oversized buffer.
  return URL.createObjectURL(new Blob([bytes.slice().buffer as ArrayBuffer], { type: mime }));
}

async function writeCacheFile(bytes: Uint8Array, name: string): Promise<File> {
  const file = new File(Paths.cache, name);
  file.create({ overwrite: true });
  await file.write(bytes);
  return file;
}

/** A URL the screen can show the PDF from (desktop/web preview pane). */
export function previewUrl(bytes: Uint8Array): string | null {
  return isWeb ? webBlobUrl(bytes, MIME.pdf) : null;
}

export function releasePreview(url: string | null) {
  if (url && isWeb) URL.revokeObjectURL(url);
}

/** Save the file: a download on desktop, the share sheet ("Save to Files", Drive, WhatsApp...) on phones. */
export async function saveFile(bytes: Uint8Array, name: string, mime: string): Promise<void> {
  if (isDesktop) {
    await desktopSave(bytes, name, mime === MIME.pdf ? 'pdf' : 'xlsx');
    return;
  }
  if (isWeb) {
    const url = webBlobUrl(bytes, mime);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30_000);
    return;
  }
  const file = await writeCacheFile(bytes, name);
  await Sharing.shareAsync(file.uri, { mimeType: mime, dialogTitle: name, UTI: mime === MIME.pdf ? 'com.adobe.pdf' : undefined });
}

/** Open the print dialog for a PDF. */
export async function printPdf(bytes: Uint8Array, name: string): Promise<void> {
  if (isWeb) {
    const url = webBlobUrl(bytes, MIME.pdf);
    const frame = document.createElement('iframe');
    frame.style.position = 'fixed';
    frame.style.width = '0';
    frame.style.height = '0';
    frame.style.border = '0';
    frame.src = url;
    frame.onload = () => {
      frame.contentWindow?.focus();
      frame.contentWindow?.print();
      setTimeout(() => {
        frame.remove();
        URL.revokeObjectURL(url);
      }, 60_000);
    };
    document.body.appendChild(frame);
    return;
  }
  const file = await writeCacheFile(bytes, name);
  await Print.printAsync({ uri: file.uri });
}

/** Put the PDF in the business's private cloud folder; returns its storage path. */
export async function uploadDocumentPdf(businessId: string, documentId: string, bytes: Uint8Array): Promise<string> {
  const path = `${businessId}/invoices/${documentId}.pdf`;
  const { error } = await supabase.storage.from('documents').upload(path, bytes, { contentType: MIME.pdf, upsert: true });
  if (error) throw toAppError(error);
  return path;
}

/** A link anyone can open for a limited time (default 7 days). */
export async function signedLink(path: string, days = 7): Promise<string> {
  const { data, error } = await supabase.storage.from('documents').createSignedUrl(path, days * 86_400);
  if (error || !data) throw toAppError(error ?? new Error('Could not create link'));
  return data.signedUrl;
}

/** Open WhatsApp at this number with the message typed in. No number: WhatsApp asks who to send to. */
export async function openWhatsApp(phone: string | null | undefined, message: string): Promise<void> {
  const digits = (phone ?? '').replace(/\D/g, '').replace(/^0(?=3\d{9}$)/, '92');
  const url = `https://wa.me/${digits}?text=${encodeURIComponent(message)}`;
  if (isDesktop) {
    await desktopOpenUrl(url);
    return;
  }
  if (isWeb) {
    window.open(url, '_blank', 'noopener');
    return;
  }
  await Linking.openURL(url);
}

/** Desktop app only: open the PDF in the default PDF program (handy for printers the app can't see). */
export async function openPdfExternally(bytes: Uint8Array, name: string): Promise<void> {
  if (isDesktop) await desktopOpenPdf(bytes, name);
}

/** Share the PDF file itself on a phone (WhatsApp, email, Drive...). */
export async function shareFile(bytes: Uint8Array, name: string, mime: string): Promise<boolean> {
  if (isWeb) return false;
  if (!(await Sharing.isAvailableAsync())) return false;
  const file = await writeCacheFile(bytes, name);
  await Sharing.shareAsync(file.uri, { mimeType: mime, dialogTitle: name });
  return true;
}

// Letterheads are downloaded once per session.
const letterheadCache = new Map<string, Uint8Array>();

export async function loadLetterhead(path: string): Promise<Uint8Array> {
  const hit = letterheadCache.get(path);
  if (hit) return hit;
  const { data, error } = await supabase.storage.from('templates').download(path);
  if (error || !data) throw toAppError(error ?? new Error('Letterhead not found'));
  const bytes = new Uint8Array(await data.arrayBuffer());
  letterheadCache.set(path, bytes);
  return bytes;
}

export async function uploadLetterhead(businessId: string, bytes: Uint8Array): Promise<string> {
  const path = `${businessId}/letterheads/${Date.now()}.pdf`;
  const { error } = await supabase.storage.from('templates').upload(path, bytes, { contentType: MIME.pdf });
  if (error) throw toAppError(error);
  letterheadCache.set(path, bytes);
  return path;
}
