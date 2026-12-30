import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8').replace(/\r\n/g, '\n');
const appSource = readSource('web/js/index_app.js');
const htmlSource = readSource('web/index.html');

function loadComputed(name) {
  const match = new RegExp(`^      ${name}\\(\\) \\{[\\s\\S]*?^      \\},?$`, 'm').exec(appSource);
  if (!match) throw new Error(`index_app.js 里找不到计算属性 ${name}`);
  return new Function(`return { ${match[0].trim().replace(/,$/, '')} };`)()[name];
}

function loadMethod(name) {
  const match = new RegExp(`^      (?:async )?${name}\\([^)]*\\) \\{[\\s\\S]*?^      \\},?$`, 'm').exec(appSource);
  if (!match) throw new Error(`index_app.js 里找不到方法 ${name}`);
  return new Function(`return { ${match[0].trim().replace(/,$/, '')} };`)()[name];
}

const retryPriceToleranceExample = loadComputed('retryPriceToleranceExample');
const handleRetryPriceToleranceChange = loadMethod('handleRetryPriceToleranceChange');
const exampleFor = (threshold) => retryPriceToleranceExample.call({ retryPriceToleranceThreshold: threshold });

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('服务商偏好：自动替换算力增幅说明', () => {
  it.each([
    [10, { multiplier: '1.1', maxPower: '11' }],
    [100, { multiplier: '2', maxPower: '20' }],
    [130, { multiplier: '2.3', maxPower: '23' }],
    [135, { multiplier: '2.35', maxPower: '23.5' }],
    [150, { multiplier: '2.5', maxPower: '25' }],
    ['130', { multiplier: '2.3', maxPower: '23' }],
  ])('阈值 %s 显示对应的总倍率和 10 算力示例', (threshold, expected) => {
    expect(exampleFor(threshold)).toEqual(expected);
  });

  it.each([null, '', 0, 9, 130.5])('非法输入 %s 不显示示例', (threshold) => {
    expect(exampleFor(threshold)).toBeNull();
  });

  it('保留百分比输入，展示动态示例和详细规则', () => {
    expect(htmlSource).toContain("$t('user_settings.provider_retry_limit')");
    expect(htmlSource).toContain('v-model.number="retryPriceToleranceThreshold"');
    expect(htmlSource).toContain('min="10"');
    expect(htmlSource).toContain('{{ retryPriceToleranceExample.multiplier }}');
    expect(htmlSource).toContain('power: retryPriceToleranceExample.maxPower');
    expect(htmlSource).toContain("$t('user_settings.provider_details')");
    expect(htmlSource).toContain("$t('user_settings.provider_rule_summary')");
  });

  it('移除容易误解的旧说明', () => {
    expect(htmlSource).not.toContain('100% = 最多贵一倍');
    expect(htmlSource).not.toContain('多轮替换也不会越换越贵');
    expect(htmlSource).not.toContain('替换后的供应商价格最多比原供应商贵');
  });
});

describe('服务商偏好：算力增幅保存校验', () => {
  function makeVm(threshold) {
    return {
      authToken: 'token',
      retryPriceToleranceEnabled: true,
      retryPriceToleranceThreshold: threshold,
      retryPriceToleranceSaving: false,
      userSettingsError: '',
      userSettingsSuccess: '',
      settingsText: loadMethod('settingsText'),
      handleRetryPriceToleranceChange,
    };
  }

  it('接受最小值 10 并保存', async () => {
    const put = vi.fn(async () => ({ data: { code: 0, data: { enabled: true, threshold: 10 } } }));
    vi.stubGlobal('axios', { put });
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(() => 0);
    const vm = makeVm(10);

    await vm.handleRetryPriceToleranceChange();

    expect(vm.userSettingsError).toBe('');
    expect(vm.userSettingsSuccess).toBe('已开启自动替换算力增幅限制（最多高 10%）');
    expect(put).toHaveBeenCalledWith('/api/user/retry-price-tolerance', {
      enabled: true,
      threshold: 10,
    }, expect.anything());
  });

  it('拒绝 9，并提示不小于 10', async () => {
    const put = vi.fn();
    vi.stubGlobal('axios', { put });
    const vm = makeVm(9);

    await vm.handleRetryPriceToleranceChange();

    expect(vm.userSettingsError).toBe('算力增幅百分比必须是不小于 10 的整数');
    expect(put).not.toHaveBeenCalled();
  });
});
