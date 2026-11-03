import { useLocalSearchParams, useRouter } from 'expo-router';
import { createElement, useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { formatDate, Header, Loading, useLoad } from '../../../components/kit';
import { Columns, Page, useShortcuts } from '../../../components/layout';
import { Button, colors, ErrorText, Field } from '../../../components/ui';
import { api } from '../../../lib/api';
import { documentFileName, documentXlsx, renderDocumentPdf, whatsappMessage, type RenderedPdf } from '../../../lib/documentFiles';
import { toAppError } from '../../../lib/errors';
import { formatPKR } from '../../../lib/format';
import { docTitles } from '../../../lib/invoicePdf';
import { isDesktop } from '../../../lib/desktop';
import { isWeb, MIME, openPdfExternally, openWhatsApp, previewUrl, printPdf, releasePreview, saveFile, shareFile, signedLink, uploadDocumentPdf } from '../../../lib/output';
import { useActiveWorkspace, useCan } from '../../../stores/session';

type Busy = null | 'print' | 'pdf' | 'whatsapp' | 'excel' | 'share' | 'cancel';

export default function DocumentScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const ws = useActiveWorkspace();
  const canCancel = useCan('documents.cancel_posted');
  const { data, error, loading, reload } = useLoad(() => api.documentForPrint(id), [id]);
  const [pdf, setPdf] = useState<RenderedPdf | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState('');

  // Draw the PDF as soon as the data arrives, so every button is instant.
  useEffect(() => {
    if (!data) return;
    let live = true;
    let made: string | null = null;
    void renderDocumentPdf(data).then((r) => {
      if (!live) return;
      setPdf(r);
      made = previewUrl(r.bytes);
      setUrl(made);
    });
    return () => {
      live = false;
      releasePreview(made);
    };
  }, [data]);

  async function act(kind: Exclude<Busy, null>, fn: () => Promise<string | void>) {
    setBusy(kind);
    setActionError(null);
    setNote(null);
    try {
      const msg = await fn();
      if (msg) setNote(msg);
    } catch (e) {
      setActionError(toAppError(e).message);
    } finally {
      setBusy(null);
    }
  }

  const print = () =>
    act('print', async () => {
      if (!pdf || !data) return;
      await printPdf(pdf.bytes, documentFileName(data, 'pdf'));
      void api.markDocumentOutput(id, 'print').catch(() => undefined);
    });

  const savePdf = () =>
    act('pdf', async () => {
      if (!pdf || !data) return;
      await saveFile(pdf.bytes, documentFileName(data, 'pdf'), MIME.pdf);
      void api.markDocumentOutput(id, 'pdf').catch(() => undefined);
    });

  const excel = () =>
    act('excel', async () => {
      if (!data) return;
      await saveFile(documentXlsx(data), documentFileName(data, 'xlsx'), MIME.xlsx);
      void api.markDocumentOutput(id, 'excel').catch(() => undefined);
    });

  // WhatsApp: the PDF goes to the business's private cloud folder and the
  // customer gets a 7-day link in a ready-typed message to their number.
  const whatsapp = () =>
    act('whatsapp', async () => {
      if (!pdf || !data || !ws) return;
      const path = await uploadDocumentPdf(ws.business_id, id, pdf.bytes);
      const link = await signedLink(path, 7);
      await openWhatsApp(data.partner?.phone_whatsapp, whatsappMessage(data, link));
      await api.markDocumentOutput(id, 'whatsapp', path);
      reload();
      return data.partner?.phone_whatsapp ? undefined : 'No WhatsApp number saved for this party, so WhatsApp will ask who to send it to.';
    });

  // Phones only: attach the PDF file itself (WhatsApp, Gmail, Drive...).
  const share = () =>
    act('share', async () => {
      if (!pdf || !data) return;
      await shareFile(pdf.bytes, documentFileName(data, 'pdf'), MIME.pdf);
      void api.markDocumentOutput(id, 'whatsapp').catch(() => undefined);
    });

  const cancel = () =>
    act('cancel', async () => {
      if (reason.trim().length < 3) throw new Error('Write a short reason, for example "wrong rate".');
      await api.cancelDocument(id, reason.trim());
      setCancelling(false);
      setReason('');
      reload();
      return 'Cancelled. The khata and stock have been reversed.';
    });

  useShortcuts({ 'ctrl+p': () => void print(), 'ctrl+s': () => void savePdf() }, [pdf, data]);

  if (loading && !data) return <Page><Loading /></Page>;
  if (error || !data) return <Page><Header title="Document" /><ErrorText>{error ?? 'Not found'}</ErrorText></Page>;

  const d = data.document;
  const ready = pdf != null;

  const summary = (
    <View style={{ gap: 14 }}>
      <View style={styles.card}>
        <Text style={styles.kicker}>{docTitles[d.doc_type]}</Text>
        <Text style={styles.number}>{d.doc_number ?? 'Draft'}</Text>
        <Text style={styles.total}>{formatPKR(d.grand_total)}</Text>
        <Text style={styles.party}>{data.partner?.name ?? 'Walk-in customer'}</Text>
        <Text style={styles.meta}>
          {formatDate(d.issue_date)} · {data.lines.length} item{data.lines.length === 1 ? '' : 's'}
          {d.status === 'cancelled' ? ' · CANCELLED' : d.status === 'draft' ? ' · draft' : ''}
        </Text>
        {d.shared_whatsapp_at ? <Text style={[styles.meta, { color: colors.good }]}>Sent on WhatsApp {formatDate(d.shared_whatsapp_at)}</Text> : null}
        {d.status === 'cancelled' && d.cancel_reason ? <Text style={[styles.meta, { color: colors.bad }]}>Reason: {d.cancel_reason}</Text> : null}
      </View>

      <Button label={busy === 'whatsapp' ? 'Opening WhatsApp…' : 'Send on WhatsApp'} onPress={whatsapp} loading={busy === 'whatsapp'} disabled={!ready || busy != null} />
      {!isWeb ? <Button label="Share PDF file" variant="secondary" onPress={share} loading={busy === 'share'} disabled={!ready || busy != null} /> : null}
      <Button label={isWeb ? 'Print  (Ctrl+P)' : 'Print or preview'} variant="secondary" onPress={print} loading={busy === 'print'} disabled={!ready || busy != null} />
      <Button label={isDesktop ? 'Save PDF  (Ctrl+S)' : isWeb ? 'Download PDF  (Ctrl+S)' : 'Save PDF'} variant="secondary" onPress={savePdf} loading={busy === 'pdf'} disabled={!ready || busy != null} />
      <Button label="Download Excel" variant="secondary" onPress={excel} loading={busy === 'excel'} disabled={busy != null} />
      {isDesktop ? (
        <Button
          label="Open in PDF viewer"
          variant="secondary"
          disabled={!ready || busy != null}
          onPress={() => void act('print', async () => { if (pdf && data) await openPdfExternally(pdf.bytes, documentFileName(data, 'pdf')); })}
        />
      ) : null}
      {pdf?.letterheadError ? <Text style={{ color: colors.warn }}>Letterhead could not be loaded, so the plain layout is used. ({pdf.letterheadError})</Text> : null}
      {!pdf?.usedLetterhead && !pdf?.letterheadError && ready ? (
        <Text style={{ color: colors.muted }}>
          Want your own letterhead on this?{' '}
          <Text style={{ color: colors.apricotDark, fontWeight: '600' }} onPress={() => router.push('/(app)/letterhead')}>
            Set it up
          </Text>
        </Text>
      ) : null}
      {note ? <Text style={{ color: colors.good }}>{note}</Text> : null}
      {actionError ? <ErrorText>{actionError}</ErrorText> : null}

      {data.partner ? (
        <Button
          label="Open khata"
          variant="secondary"
          onPress={() => router.push({ pathname: '/(app)/parties/[id]', params: { id: data.partner!.id, name: data.partner!.name } })}
        />
      ) : null}

      {d.status === 'posted' && canCancel ? (
        cancelling ? (
          <View style={{ gap: 8 }}>
            <Field label="Why cancel? (shown on the document)" value={reason} onChangeText={setReason} autoFocus />
            <Button label="Cancel this document" onPress={cancel} loading={busy === 'cancel'} disabled={busy != null} />
            <Button label="Keep it" variant="secondary" onPress={() => setCancelling(false)} />
          </View>
        ) : (
          <Text style={styles.danger} onPress={() => setCancelling(true)}>Cancel document…</Text>
        )
      ) : null}
    </View>
  );

  const lines = (
    <View style={styles.card}>
      {data.lines.map((l) => (
        <View key={l.line_no + l.description} style={styles.line}>
          <View style={{ flex: 1 }}>
            <Text style={{ color: colors.ink, fontSize: 15 }}>{l.description}</Text>
            <Text style={{ color: colors.muted }}>{l.quantity} {l.unit_of_measure} × {formatPKR(l.unit_price)}</Text>
          </View>
          <Text style={{ color: colors.ink, fontWeight: '700' }}>{formatPKR(l.line_total + l.tax_amount)}</Text>
        </View>
      ))}
    </View>
  );

  // Desktop and web get a live preview of the actual PDF next to the buttons.
  const preview = isWeb ? (
    url ? (
      createElement('iframe', {
        src: `${url}#toolbar=0&view=FitH`,
        title: 'PDF preview',
        style: { width: '100%', height: 'calc(100vh - 140px)', minHeight: 560, border: `1px solid ${colors.line}`, borderRadius: 12, background: '#fff' },
      })
    ) : (
      <Loading />
    )
  ) : (
    lines
  );

  return (
    <Page>
      <Header title={`${docTitles[d.doc_type].toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase())} ${d.doc_number ?? ''}`} />
      <Columns left={preview} right={summary} leftWidth={0.62} />
    </Page>
  );
}

const styles = StyleSheet.create({
  card: { backgroundColor: colors.surface, borderRadius: 16, padding: 16, gap: 4, borderWidth: 1, borderColor: colors.line },
  kicker: { color: colors.apricotDark, fontWeight: '700', fontSize: 12, letterSpacing: 0.6 },
  number: { color: colors.muted, fontSize: 15 },
  total: { color: colors.ink, fontSize: 30, fontWeight: '800' },
  party: { color: colors.ink, fontSize: 17 },
  meta: { color: colors.muted, fontSize: 14 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.line },
  danger: { color: colors.bad, fontWeight: '600', paddingVertical: 8 },
});
