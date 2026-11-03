import { useState } from 'react';
import { Button, ErrorText, Field, Muted, Screen, Title } from '../../components/ui';
import { toE164 } from '../../lib/phone';
import { supabase } from '../../lib/supabase';
import { useStrings } from '../../stores/session';

export default function SignIn() {
  const t = useStrings();
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function sendCode() {
    const e164 = toE164(phone);
    if (!e164) return setError('Enter a Pakistani mobile number, e.g. 0300 1234567');
    setBusy(true);
    setError(null);
    const { error } = await supabase.auth.signInWithOtp({ phone: e164 });
    setBusy(false);
    if (error) return setError(error.message);
    setSentTo(e164);
  }

  async function verify() {
    if (!sentTo) return;
    setBusy(true);
    setError(null);
    const { error } = await supabase.auth.verifyOtp({ phone: sentTo, token: code.trim(), type: 'sms' });
    setBusy(false);
    if (error) setError(error.message);
    // On success the session store sees the new session and routes onward.
  }

  return (
    <Screen>
      <Title>{t.appName}</Title>
      <Muted>{t.signIn.hint}</Muted>
      {sentTo == null ? (
        <>
          <Field label={t.signIn.phone} keyboardType="phone-pad" value={phone} onChangeText={setPhone} placeholder="0300 1234567" autoComplete="tel" />
          <Button label={t.signIn.sendCode} onPress={sendCode} loading={busy} />
        </>
      ) : (
        <>
          <Field label={t.signIn.code} keyboardType="number-pad" value={code} onChangeText={setCode} maxLength={6} autoComplete="sms-otp" textContentType="oneTimeCode" />
          <Button label={t.signIn.verify} onPress={verify} loading={busy} disabled={code.trim().length < 6} />
          <Button label={t.signIn.changeNumber} variant="secondary" onPress={() => setSentTo(null)} />
        </>
      )}
      {error ? <ErrorText>{error}</ErrorText> : null}
    </Screen>
  );
}
