import * as DocumentPicker from 'expo-document-picker';
import { File } from 'expo-file-system';
import { PDFDocument } from 'pdf-lib';
import { createElement, useEffect, useState } from 'react';
import { Text, View } from 'react-native';
import { Header, Loading, useDebounced, useLoad } from '../../components/kit';
import { Columns, Page } from '../../components/layout';
import { Button, Chip, colors, ErrorText, Field } from '../../components/ui';
import { api } from '../../lib/api';
import { toAppError } from '../../lib/errors';
import { buildDocumentPdf, samplePrintData, type PrintLayout } from '../../lib/invoicePdf';
import { isWeb, loadLetterhead, previewUrl, printPdf, releasePreview, uploadLetterhead } from '../../lib/output';
import { useActiveWorkspace, useCan } from '../../stores/session';

const MM = 72 / 25.4; // PDF points per millimetre
const toMm = (pt: number) => String(Math.round(pt / MM));
const toPt = (mm: string) => Math.max(0, Number(mm.replace(/[^\d.]/g, '')) || 0) * MM;

/**
 * Letterhead setup: upload the blank letterhead PDF the business already
 * prints on, say how much space its header and footer take, and see a sample
 * invoice on it straight away.
 */
export default function Letterhead() {
  const ws = useActiveWorkspace();
  const allowed = useCan('letterhead.manage');
  const current = useLoad(() => api.currentLetterhead(ws!.business_id), [ws?.business_id]);

  const [bytes, setBytes] = useState<Uint8Array | null>(null);
  const [fileLabel, setFileLabel] = useState<string | null>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [top, setTop] = useState('45');
  const [bottom, setBottom] = useState('25');
  const [dirty, setDirty] = useState(false);
  const [fileIsNew, setFileIsNew] = useState(false);
  const [preview, setPreview] = useState<{ url: string | null; bytes: Uint8Array } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  // Start from the saved letterhead, if any.
  useEffect(() => {
    const t = current.data;
    if (!t) return;
    setTop(toMm(t.field_layout?.top ?? 150));
    setBottom(toMm(t.field_layout?.bottom ?? 80));
    setFileLabel(t.name);
    loadLetterhead(t.blank_pdf_path)
      .then(setBytes)
      .catch((e) => setError(`Saved letterhead could not be loaded: ${toAppError(e).message}`));
  }, [current.data]);

  const layout: PrintLayout = { top: toPt(top), bottom: toPt(bottom) };
  const debouncedLayout = useDebounced(`${top}|${bottom}`, 300);

  // Redraw the sample invoice whenever the file or margins change.
  useEffect(() => {
    let live = true;
    let made: string | null = null;
    void (async () => {
      try {
        const sample = await buildDocumentPdf(samplePrintData(ws?.name ?? 'Your Company', layout), bytes);
        if (!live) return;
        made = previewUrl(sample);
        setPreview({ url: made, bytes: sample });
      } catch (e) {
        if (live) setError(toAppError(e).message);
      }
    })();
    return () => {
      live = false;
      releasePreview(made);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bytes, debouncedLayout, ws?.name]);

  async function pick() {
    setError(null);
    setSaved(false);
    const res = await DocumentPicker.getDocumentAsync({ type: 'application/pdf', copyToCacheDirectory: true, multiple: false });
    if (res.canceled || !res.assets?.[0]) return;
    const asset = res.assets[0];
    try {
      const data = asset.file ? new Uint8Array(await asset.file.arrayBuffer()) : await new File(asset.uri).bytes();
      if (data.byteLength > 10 * 1024 * 1024) throw new Error('That file is over 10 MB. Export the letterhead as a smaller PDF.');
      const doc = await PDFDocument.load(data, { ignoreEncryption: true });
      const page = doc.getPage(0);
      setSize({ w: page.getWidth(), h: page.getHeight() });
      setBytes(data);
      setFileLabel(asset.name);
      setFileIsNew(true);
      setDirty(true);
    } catch (e) {
      setError(e instanceof Error && e.message.includes('MB') ? e.message : 'That file could not be read as a PDF. Try exporting the letterhead again as PDF.');
    }
  }

  async function save() {
    if (!ws || !bytes) return;
    setBusy(true);
    setError(null);
    try {
      // Only upload when a new file was picked; a margin change keeps the saved file.
      const path = fileIsNew || !current.data ? await uploadLetterhead(ws.business_id, bytes) : current.data.blank_pdf_path;
      await api.saveLetterhead({
        business_id: ws.business_id,
        blank_pdf_path: path,
        field_layout: layout,
        page_width_pt: size?.w,
        page_height_pt: size?.h,
        name: fileLabel ?? 'Company Letterhead',
      });
      setDirty(false);
      setFileIsNew(false);
      setSaved(true);
      current.reload();
    } catch (e) {
      setError(toAppError(e).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!ws) return;
    setBusy(true);
    try {
      await api.clearLetterhead(ws.business_id);
      setBytes(null);
      setFileLabel(null);
      setSize(null);
      setSaved(false);
      current.reload();
    } catch (e) {
      setError(toAppError(e).message);
    } finally {
      setBusy(false);
    }
  }

  if (!allowed) {
    return (
      <Page>
        <Header title="Letterhead" />
        <Text style={{ color: colors.muted }}>Only a co-CEO or the sales team can change the letterhead.</Text>
      </Page>
    );
  }

  const controls = (
    <View style={{ gap: 14 }}>
      <Text style={{ color: colors.muted, fontSize: 15, lineHeight: 21 }}>
        Upload the blank letterhead you print on today (as a PDF). Apricot writes each invoice inside the space you leave below the
        header and above the footer, so your logo and address stay exactly as they are.
      </Text>
      <Button label={bytes ? 'Choose a different PDF' : 'Upload letterhead PDF'} variant={bytes ? 'secondary' : 'primary'} onPress={pick} />
      {fileLabel ? <Text style={{ color: colors.ink }}>Using: {fileLabel}</Text> : null}
      <View style={{ flexDirection: 'row', gap: 12 }}>
        <View style={{ flex: 1 }}>
          <Field label="Header space (mm)" value={top} onChangeText={(v) => { setTop(v); setDirty(true); setSaved(false); }} keyboardType="numeric" />
        </View>
        <View style={{ flex: 1 }}>
          <Field label="Footer space (mm)" value={bottom} onChangeText={(v) => { setBottom(v); setDirty(true); setSaved(false); }} keyboardType="numeric" />
        </View>
      </View>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {[['Small header', '35', '20'], ['Medium', '45', '25'], ['Large header', '60', '30']].map(([label, t, b]) => (
          <Chip key={label} label={label} selected={top === t && bottom === b} onPress={() => { setTop(t); setBottom(b); setDirty(true); setSaved(false); }} />
        ))}
      </View>
      {Number(top) + Number(bottom) > 200 ? <Text style={{ color: colors.warn }}>That leaves very little room for the invoice.</Text> : null}
      <Button label="Save letterhead" onPress={save} loading={busy} disabled={!bytes || busy || (!dirty && !!current.data)} />
      {!isWeb && preview ? <Button label="Preview sample invoice" variant="secondary" onPress={() => void printPdf(preview.bytes, 'Letterhead preview.pdf')} /> : null}
      {saved ? <Text style={{ color: colors.good }}>Saved. New invoices, POs and quotations will print on this letterhead.</Text> : null}
      {error ? <ErrorText>{error}</ErrorText> : null}
      {current.data ? (
        <Text style={{ color: colors.bad, fontWeight: '600', paddingVertical: 8 }} onPress={() => void remove()}>
          Stop using a letterhead
        </Text>
      ) : null}
    </View>
  );

  const pane = isWeb
    ? preview?.url
      ? createElement('iframe', {
          src: `${preview.url}#toolbar=0&view=FitH`,
          title: 'Letterhead preview',
          style: { width: '100%', height: 'calc(100vh - 140px)', minHeight: 560, border: `1px solid ${colors.line}`, borderRadius: 12, background: '#fff' },
        })
      : <Loading />
    : null;

  return (
    <Page>
      <Header title="Letterhead" />
      {current.loading && !current.data && !bytes ? <Loading /> : pane ? <Columns left={pane} right={controls} leftWidth={0.62} /> : controls}
    </Page>
  );
}
