/**
 * 角色变体图（reference_images）「打开时有格子才表态」前端契约。
 *
 * 背景（2026-12-14 reference_images 入库覆盖修复）：collectCharacterData 原来
 * 只在页面还有格子时才输出该字段，「删光最后一张」时键消失，发布侧无法与
 * 「没表态」区分。规则：
 * - 编辑器打开时有变体格子，或保存时页面有格子 → 输出 reference_images（删光 = []）；
 * - 打开时没有、保存时也没有 → 不输出该键（不表态）。
 * 不能无条件恒输出：那会让「打开一个本来没有变体的角色、只改文字并保存」
 * 在文件仓写下 []，下次提交把 DB 里（资产库 / 画布直接添加的）变体图清掉。
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/script_writer.js'), 'utf8');

// 切出 showCharacterEditor（到 showCharacterDefaultVoicePreview 为止）
// 与 collectCharacterData（到「触发角色多图片上传」注释为止）两段源码。
const editorStart = source.indexOf('function showCharacterEditor(');
const editorEnd = source.indexOf('function showCharacterDefaultVoicePreview', editorStart);
const collectStart = source.indexOf('function collectCharacterData(');
const collectEnd = source.indexOf('// 触发角色多图片上传', collectStart);
expect(editorStart).toBeGreaterThan(0);
expect(editorEnd).toBeGreaterThan(editorStart);
expect(collectStart).toBeGreaterThan(0);
expect(collectEnd).toBeGreaterThan(collectStart);
const block = source.slice(editorStart, editorEnd) + '\n' + source.slice(collectStart, collectEnd);

function createHarness() {
  document.body.innerHTML = `
    <span id="edit-modal-title"></span>
    <form id="character-edit-form" style="display:none"></form>
    <input id="char-name" /><input id="char-age" /><input id="char-identity" />
    <input id="char-appearance" /><input id="char-personality" /><input id="char-behavior" />
    <input id="char-other" /><input id="char-default-voice" /><input id="char-voice-desc" />
    <input id="char-image" />
    <div id="char-multi-image-list"></div>
  `;
  const stubs = {
    updateVoiceDescButtonState: vi.fn(),
    showCharacterDefaultVoicePreview: vi.fn(),
    showImagePreview: vi.fn(),
    removeImagePreview: vi.fn(),
    applyEditModalSectionFocus: vi.fn(),
    // 与生产 addCharMultiImageItem 同构：元素带 data-multi-char-image 与 label/url/id
    addCharMultiImageItem: (list, label, url, id) => {
      const item = document.createElement('div');
      item.setAttribute('data-multi-char-image', '');
      item.dataset.label = label;
      item.dataset.url = url;
      if (id) item.dataset.id = id;
      list.appendChild(item);
    },
  };

  const factory = new Function(
    'document', 'window', 'JSON',
    'editModalSectionFocus',
    'updateVoiceDescButtonState', 'showCharacterDefaultVoicePreview',
    'showImagePreview', 'removeImagePreview', 'applyEditModalSectionFocus',
    'addCharMultiImageItem',
    `${block};
     return { showCharacterEditor, collectCharacterData };`
  );
  const api = factory(
    document, { t: null }, JSON,
    '',
    stubs.updateVoiceDescButtonState, stubs.showCharacterDefaultVoicePreview,
    stubs.showImagePreview, stubs.removeImagePreview, stubs.applyEditModalSectionFocus,
    stubs.addCharMultiImageItem,
  );
  return { api, stubs };
}

const addCell = (label, url, id) => {
  const list = document.getElementById('char-multi-image-list');
  const item = document.createElement('div');
  item.setAttribute('data-multi-char-image', '');
  item.dataset.label = label;
  item.dataset.url = url;
  if (id) item.dataset.id = id;
  list.appendChild(item);
};

describe('collectCharacterData 变体图表态规则', () => {
  it('打开时有格子 → 保存输出完整列表', () => {
    const { api } = createHarness();
    api.showCharacterEditor('李卫国.json', {
      name: '李卫国',
      reference_images: [
        { label: '便服', url: 'http://x/a.png', id: 'id-1' },
        { label: '礼服', url: 'http://x/b.png' },
      ],
    });

    const data = JSON.parse(api.collectCharacterData());
    expect(data.reference_images).toEqual([
      { label: '便服', url: 'http://x/a.png', id: 'id-1' },
      { label: '礼服', url: 'http://x/b.png' },
    ]);
  });

  it('打开时有格子、保存时全删 → 输出 []（显式清空）', () => {
    const { api } = createHarness();
    api.showCharacterEditor('李卫国.json', {
      name: '李卫国',
      reference_images: [{ label: '便服', url: 'http://x/a.png' }],
    });
    document.getElementById('char-multi-image-list').innerHTML = '';

    const data = JSON.parse(api.collectCharacterData());
    expect(data.reference_images).toEqual([]);
  });

  it('打开时无格子、保存时也无 → 输出不含该键（不表态）', () => {
    const { api } = createHarness();
    api.showCharacterEditor('新角色.json', { name: '新角色' });

    const data = JSON.parse(api.collectCharacterData());
    expect(data).not.toHaveProperty('reference_images');
  });

  it('打开时无格子、保存前新增 1 个 → 输出 1 条', () => {
    const { api } = createHarness();
    api.showCharacterEditor('新角色.json', { name: '新角色' });
    addCell('便服', 'http://x/new.png');

    const data = JSON.parse(api.collectCharacterData());
    expect(data.reference_images).toEqual([{ label: '便服', url: 'http://x/new.png' }]);
  });

  it('重新打开无变体的角色会重置标记（不跨角色残留）', () => {
    const { api } = createHarness();
    api.showCharacterEditor('李卫国.json', {
      name: '李卫国',
      reference_images: [{ label: '便服', url: 'http://x/a.png' }],
    });
    // 换一个没有变体的角色重新打开：格子被重建清空
    api.showCharacterEditor('新角色.json', { name: '新角色' });
    document.getElementById('char-multi-image-list').innerHTML = '';

    const data = JSON.parse(api.collectCharacterData());
    expect(data).not.toHaveProperty('reference_images');
  });
});
