// i18n-core 就绪态测试
//
// 画布节点在渲染期用 t() 求值文案并固化（DOM / 落库的提示词文本），词典未加载时
// t() 会回落成裸 key。events.js 通过 ZJTi18n.whenReady() 在恢复画布前等待词典，
// 这里覆盖 whenReady 在「init 尚未调用 / 已完成 / 超时」三种时序下的行为。

function stubFetch(messages) {
  globalThis.fetch = vi.fn(async () => ({
    ok: true,
    status: 200,
    json: async () => messages
  }));
}

function loadFreshCore() {
  vi.resetModules();
  require('../i18n/i18n-core.js');
  return window.ZJTi18n;
}

describe('ZJTi18n 就绪态', () => {
  test('init 之前 isReady 为 false，whenReady 超时返回 false 且不阻塞', async () => {
    stubFetch({ director_stage_title: '导演台' });
    const i18n = loadFreshCore();

    expect(i18n.isReady()).toBe(false);
    // 未加载时 t() 回落成裸 key（问题现场）
    expect(i18n.t('director_stage_title')).toBe('director_stage_title');

    const started = Date.now();
    await expect(i18n.whenReady(50)).resolves.toBe(false);
    expect(Date.now() - started).toBeLessThan(2000);
    expect(i18n.isReady()).toBe(false);
  });

  test('init 完成后 isReady 为 true，t() 返回真实文案，whenReady 立即返回 true', async () => {
    stubFetch({ director_stage_title: '导演台', video_prompt_scene: '场景：{value}' });
    const i18n = loadFreshCore();

    await i18n.init(['video_workflow']);

    expect(i18n.isReady()).toBe(true);
    expect(i18n.t('director_stage_title')).toBe('导演台');
    expect(i18n.t('video_prompt_scene', { value: '304室' })).toBe('场景：304室');
    await expect(i18n.whenReady()).resolves.toBe(true);
  });

  test('init 之前调用 whenReady：词典加载完成后 resolve 为 true（events.js 的用法）', async () => {
    stubFetch({ director_stage_title: '导演台' });
    const i18n = loadFreshCore();

    // 页面脚本可能先于内联 init 调用 whenReady：必须等 init 完成而不是立刻返回
    const pending = i18n.whenReady(2000);
    await i18n.init(['common', 'video_workflow']);

    await expect(pending).resolves.toBe(true);
    expect(i18n.t('director_stage_title')).toBe('导演台');
  });

  test('setLocale 加载完成后同样进入就绪态', async () => {
    stubFetch({ director_stage_title: 'Director Stage' });
    const i18n = loadFreshCore();

    await i18n.setLocale('en', ['video_workflow']);

    expect(i18n.isReady()).toBe(true);
    expect(i18n.t('director_stage_title')).toBe('Director Stage');
  });
});
