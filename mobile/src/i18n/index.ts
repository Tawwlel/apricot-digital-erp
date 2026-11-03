import { getLocales } from 'expo-localization';

export type Language = 'en' | 'ur' | 'roman_ur';

const en = {
  appName: 'Apricot',
  signIn: { title: 'Sign in', phone: 'WhatsApp / mobile number', sendCode: 'Send code', code: '6-digit code', verify: 'Verify', changeNumber: 'Change number', hint: 'We will send a one-time code by SMS.' },
  onboarding: { title: 'Set up your business', name: 'Business name', role: 'What do you do?', industry: 'Industry', create: 'Create business', tryDemo: 'Take a trial first', demoHint: 'Explore with sample data. Your real business stays separate.' },
  roles: { manufacturer: 'Manufacturer', supplier: 'Supplier', customer: 'B2B buyer', hybrid: 'More than one' },
  industries: { general: 'General', steel: 'Steel', textiles: 'Textiles', fmcg: 'FMCG', electronics: 'Electronics' },
  home: { products: 'Products', orders: 'Orders', receipts: 'Receipts', sales: 'Sales', warehouse: 'Warehouse', fixed_costs: 'Fixed costs', voice: 'Speak', verified: 'Verified business', demo: 'Demo data', goLive: 'Go live', switch: 'Switch business', signOut: 'Sign out' },
  common: { retry: 'Try again', loading: 'Loading…', comingSoon: 'This module is being built and will switch on soon.', back: 'Back' },
  update: { title: 'Update required', body: 'A newer version of Apricot is needed to keep your data safe.', cta: 'Open store' },
};

type Strings = typeof en;

const ur: Strings = {
  appName: 'ایپریکوٹ',
  signIn: { title: 'سائن ان', phone: 'واٹس ایپ / موبائل نمبر', sendCode: 'کوڈ بھیجیں', code: '6 ہندسوں کا کوڈ', verify: 'تصدیق کریں', changeNumber: 'نمبر تبدیل کریں', hint: 'ہم SMS کے ذریعے ایک بار کا کوڈ بھیجیں گے۔' },
  onboarding: { title: 'اپنا کاروبار سیٹ اپ کریں', name: 'کاروبار کا نام', role: 'آپ کیا کرتے ہیں؟', industry: 'صنعت', create: 'کاروبار بنائیں', tryDemo: 'پہلے آزمائیں', demoHint: 'نمونہ ڈیٹا کے ساتھ دیکھیں۔ آپ کا اصل کاروبار الگ رہے گا۔' },
  roles: { manufacturer: 'مینوفیکچرر', supplier: 'سپلائر', customer: 'کاروباری خریدار', hybrid: 'ایک سے زیادہ' },
  industries: { general: 'عام', steel: 'اسٹیل', textiles: 'ٹیکسٹائل', fmcg: 'ایف ایم سی جی', electronics: 'الیکٹرانکس' },
  home: { products: 'مصنوعات', orders: 'آرڈرز', receipts: 'رسیدیں', sales: 'سیلز', warehouse: 'گودام', fixed_costs: 'مقررہ اخراجات', voice: 'بولیں', verified: 'تصدیق شدہ کاروبار', demo: 'نمونہ ڈیٹا', goLive: 'اصل کام شروع کریں', switch: 'کاروبار تبدیل کریں', signOut: 'سائن آؤٹ' },
  common: { retry: 'دوبارہ کوشش کریں', loading: 'لوڈ ہو رہا ہے…', comingSoon: 'یہ حصہ تیار ہو رہا ہے اور جلد شروع ہو جائے گا۔', back: 'واپس' },
  update: { title: 'اپ ڈیٹ ضروری ہے', body: 'آپ کے ڈیٹا کی حفاظت کے لیے ایپریکوٹ کا نیا ورژن ضروری ہے۔', cta: 'اسٹور کھولیں' },
};

const roman_ur: Strings = {
  appName: 'Apricot',
  signIn: { title: 'Sign in', phone: 'WhatsApp / mobile number', sendCode: 'Code bhejein', code: '6 digit code', verify: 'Tasdeeq karein', changeNumber: 'Number badlein', hint: 'Hum SMS par ek dafa ka code bhejenge.' },
  onboarding: { title: 'Apna karobar set up karein', name: 'Karobar ka naam', role: 'Aap kya karte hain?', industry: 'Industry', create: 'Karobar banayein', tryDemo: 'Pehle try karein', demoHint: 'Sample data ke sath dekhein. Asal karobar alag rahega.' },
  roles: { manufacturer: 'Manufacturer', supplier: 'Supplier', customer: 'B2B khareedar', hybrid: 'Aik se zyada' },
  industries: en.industries,
  home: { products: 'Products', orders: 'Orders', receipts: 'Raseedein', sales: 'Sales', warehouse: 'Godaam', fixed_costs: 'Fixed kharchay', voice: 'Bolein', verified: 'Verified karobar', demo: 'Sample data', goLive: 'Asal kaam shuru karein', switch: 'Karobar badlein', signOut: 'Sign out' },
  common: { retry: 'Dobara koshish karein', loading: 'Load ho raha hai…', comingSoon: 'Ye hissa tayyar ho raha hai aur jald shuru hoga.', back: 'Wapas' },
  update: { title: 'Update zaroori hai', body: 'Data ki hifazat ke liye naya version zaroori hai.', cta: 'Store kholein' },
};

export const dictionaries: Record<Language, Strings> = { en, ur, roman_ur };

export function deviceLanguage(): Language {
  const code = getLocales()[0]?.languageCode;
  return code === 'ur' ? 'ur' : 'en';
}

export const isRtl = (lang: Language) => lang === 'ur';

export { formatPKR } from '../lib/format';
