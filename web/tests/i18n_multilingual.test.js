const fs = require('fs');
const path = require('path');

const locales = ['zh-CN', 'en', 'zh-TW', 'ja', 'ko', 'es', 'fr', 'de', 'ar', 'ru', 'pt-BR', 'id', 'vi'];
const namespaces = ['admin', 'common', 'index', 'marketing_agent', 'marketing_inspiration', 'storyboard', 'user_settings', 'video_workflow', 'workflow_list'];
const localeRoot = path.join(__dirname, '../i18n/locales');

function flatten(value, prefix = '', result = {}) {
  for (const [key, child] of Object.entries(value)) {
    const itemKey = prefix ? `${prefix}.${key}` : key;
    if (child && typeof child === 'object') flatten(child, itemKey, result);
    else result[itemKey] = child;
  }
  return result;
}

function tokens(value) {
  const htmlTags = /<\/?(?:a|b|br|button|code|div|em|i|img|input|label|li|ol|p|pre|section|small|span|strong|table|td|th|tr|ul)\b[^>]*>/gi;
  return (String(value).match(/\{\{?\w+\}?\}/g) || []).sort()
    .concat((String(value).match(htmlTags) || []).sort());
}

function urls(value) {
  return String(value).match(/https?:\/\/[\w.-]+(?::\d+)?(?:\/[\w./?%&=+#~-]*)?/g) || [];
}

describe('多语言词典', () => {
  test.each(locales)('%s 的命名空间、键和插值格式与英文基准一致', (locale) => {
    for (const namespace of namespaces) {
      const source = flatten(JSON.parse(fs.readFileSync(path.join(localeRoot, 'en', `${namespace}.json`), 'utf8')));
      const translated = flatten(JSON.parse(fs.readFileSync(path.join(localeRoot, locale, `${namespace}.json`), 'utf8')));
      expect(Object.keys(translated).sort()).toEqual(Object.keys(source).sort());
      for (const [key, value] of Object.entries(source)) {
        expect(translated[key], `${locale}/${namespace}:${key}`).not.toContain('⟪ZJT');
        if (value.trim()) expect(translated[key].trim(), `${locale}/${namespace}:${key}`).not.toBe('');
        expect(tokens(translated[key]), `${locale}/${namespace}:${key}`).toEqual(tokens(value));
        for (const url of urls(value)) {
          expect(translated[key], `${locale}/${namespace}:${key}`).toContain(url);
        }
      }
    }
  });

  test('静态 HTML 的 data-i18n 键均有词条', () => {
    const messages = {};
    for (const namespace of namespaces) {
      Object.assign(messages, flatten(JSON.parse(fs.readFileSync(path.join(localeRoot, 'en', `${namespace}.json`), 'utf8'))));
    }
    const webRoot = path.join(__dirname, '..');
    for (const file of fs.readdirSync(webRoot).filter((name) => name.endsWith('.html'))) {
      const html = fs.readFileSync(path.join(webRoot, file), 'utf8');
      for (const match of html.matchAll(/data-i18n=["']([^"']+)["']/g)) {
        const key = match[1].split(':')[0];
        expect(messages, `${file}: ${key}`).toHaveProperty([key]);
      }
    }
  });

  test('音色选择器按界面语言设置筛选并使用原生语言名称', () => {
    const previousI18n = window.ZJTi18n;
    window.ZJTi18n = { getLocale: () => 'ja' };
    vi.resetModules();
    require('../js/components/voice_picker.js');
    try {
      expect(window.VoicePicker.data().filterLanguage).toBe('ja');
      expect(window.VoicePicker.methods.langOptionLabel('vi')).toBe('Tiếng Việt');
      expect(window.VoicePicker.computed.langLabel()({ language: 'ar' })).toBe('العربية');
    } finally {
      window.ZJTi18n = previousI18n;
    }
  });

  test('页面标题使用当前模块命名空间', async () => {
    vi.resetModules();
    window.history.replaceState({}, '', '/');
    globalThis.fetch = vi.fn(async (url) => ({
      ok: true,
      json: async () => ({ page_title: String(url).includes('/index.json') ? 'Home' : 'Marketing Agent' })
    }));
    require('../i18n/i18n-core.js');
    await window.ZJTi18n.init(['index', 'marketing_agent']);
    expect(window.t('page_title')).toBe('Home');

    window.history.replaceState({}, '', '/marketing_agent.html');
    expect(window.t('page_title')).toBe('Marketing Agent');
    window.history.replaceState({}, '', '/');
  });

  test('剧本页顶栏保留横向裁剪并允许语言菜单纵向溢出', () => {
    const css = fs.readFileSync(path.join(__dirname, '../css/script_writer.css'), 'utf8');
    const headerRule = css.match(/\.top-header\s*\{[^}]*\}/)?.[0];

    expect(headerRule).toContain('overflow-x: clip');
    expect(headerRule).toContain('overflow-y: visible');
  });

  test('语言列表包含全部语言并设置阿拉伯语 RTL', async () => {
    vi.resetModules();
    globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => ({ confirm: 'تأكيد' }) }));
    require('../i18n/i18n-core.js');
    const i18n = window.ZJTi18n;

    expect(i18n.getLanguages().map((lang) => lang.code)).toEqual(locales);
    await i18n.setLocale('ar', ['common']);

    expect(i18n.t('confirm')).toBe('تأكيد');
    expect(document.documentElement.lang).toBe('ar');
    expect(document.documentElement.dir).toBe('rtl');

    await i18n.setLocale('ja', ['common']);
    expect(document.documentElement.dir).toBe('ltr');
  });
});
