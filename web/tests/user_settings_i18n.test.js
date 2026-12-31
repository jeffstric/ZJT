import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');
const appSource = readSource('web/js/index_app.js');
const htmlSource = readSource('web/index.html');
const locales = ['zh-CN', 'en', 'zh-TW', 'ja', 'ko', 'es', 'fr', 'de', 'ar', 'ru', 'pt-BR', 'id', 'vi'];
const dictionaries = Object.fromEntries(locales.map((locale) => [
  locale,
  JSON.parse(readSource(`web/i18n/locales/${locale}/user_settings.json`)).user_settings,
]));

function loadMethod(name) {
  const match = new RegExp(`^      (?:async )?${name}\\([^)]*\\) \\{[\\s\\S]*?^      \\},?$`, 'm').exec(appSource);
  if (!match) throw new Error(`index_app.js 里找不到方法 ${name}`);
  return new Function(`return { ${match[0].trim().replace(/,$/, '')} };`)()[name];
}

function resolve(messages, key) {
  return key.split('.').reduce((value, part) => value && value[part], messages);
}

function makeVm(locale) {
  const vm = {
    $t(key, params = {}) {
      const value = resolve(dictionaries[locale], key.replace(/^user_settings\./, ''));
      if (typeof value !== 'string') return key;
      return value.replace(/\{\{?(\w+)\}?}/g, (token, name) => params[name] ?? token);
    },
  };
  for (const name of [
    'settingsText', 'settingsTaskName', 'settingsProviderName', 'formatDuration',
    'getDemoAvgTime', 'getRealSuccessRate', 'getRealAvgTime',
  ]) {
    vm[name] = loadMethod(name);
  }
  return vm;
}

describe('用户设置多语言', () => {
  it('模板中的可见文本均通过词条渲染，且引用键存在', () => {
    const settings = htmlSource.split('<!-- User Settings Modal -->')[1].split('<!-- Login/Register Modal')[0];
    expect(settings.replace(/<!--[\s\S]*?-->/g, '')).not.toMatch(/\p{Script=Han}/u);
    const messages = {
      ...JSON.parse(readSource('web/i18n/locales/en/common.json')),
      ...JSON.parse(readSource('web/i18n/locales/en/index.json')),
      ...JSON.parse(readSource('web/i18n/locales/en/user_settings.json')),
    };
    for (const match of settings.matchAll(/\$t\('([^']+)'/g)) {
      expect(resolve(messages, match[1]), match[1]).toEqual(expect.any(String));
    }
  });

  it.each(locales)('%s 的任务、供应商和统计时长使用对应语言', (locale) => {
    const vm = makeVm(locale);
    expect(vm.settingsTaskName('minimax_h3_reference_to_video', 'fallback')).toBe(dictionaries[locale].task_names.minimax_h3_reference_to_video);
    expect(vm.settingsTaskName('gpt-image-2.5-sunburst-edit', 'fallback')).toBe(dictionaries[locale].task_names['gpt-image-2_5-sunburst-edit']);
    expect(vm.settingsProviderName('智剧一键通')).toBe(dictionaries[locale].provider_names.yijiantong);
    expect(vm.settingsProviderName('RunningHub (加速版)')).toBe(dictionaries[locale].provider_names.runninghub_turbo);
    expect(vm.settingsProviderName('聚合站点2')).toBe(dictionaries[locale].provider_names.aggregator_site.replace('{number}', '2'));
    expect(vm.formatDuration(72000)).toBe(dictionaries[locale].duration_minutes_seconds.replace('{minutes}', '1').replace('{seconds}', '12'));
    expect(vm.formatDuration(60000)).toBe(dictionaries[locale].duration_minutes.replace('{minutes}', '1'));
    expect(vm.formatDuration(0)).toBe(dictionaries[locale].duration_seconds.replace('{seconds}', '0'));
  });

  it('未知任务和自定义供应商名称保持原值', () => {
    const vm = makeVm('en');
    expect(vm.settingsTaskName('future_task', 'Future Model')).toBe('Future Model');
    expect(vm.settingsProviderName('Custom Provider')).toBe('Custom Provider');
  });

  it('演示与真实统计数据共用本地化时长和无数据提示', () => {
    const vm = makeVm('en');
    expect(vm.getDemoAvgTime(1)).toBe('1 min 12s');
    expect(vm.getRealAvgTime({ stats: { total_count: 0 } })).toBe('No data');
    expect(vm.getRealSuccessRate({ stats: null })).toBe('No data');
    expect(vm.getRealAvgTime({ stats: { total_count: 1, avg_duration_ms: 45000 } })).toBe('45s');
  });
});
