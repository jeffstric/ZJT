/**
 * 3D 预览弹窗「对话模型」下拉回归测试（Vitest，CI 运行）。
 *
 * 背景（2026-12-07 真机案例）：弹窗底部对话条没有任何模型选择入口，模型只能取
 * 故事板「模型配置」里的对话模型；弹窗全屏遮挡时改不了，残留的已下线模型
 * （mimo-v2.5）被原样发给后端 →「模型调用失败，请重试或手动调整」。
 * 现在对话条内置下拉，选项由 chatModelOptionsHtml 生成（纯函数）。
 */
import { beforeEach, describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const { chatModelOptionsHtml } = await import('../js/storyboard/spatial_3d_preview.js');

const readSource = (relativePath) => fs.readFileSync(
    path.resolve(import.meta.dirname, '../..', relativePath),
    'utf8',
);

const MODELS = [
    { name: 'deepseek-v4-flash', model_id: 1005, vendor_id: 9, vendor_name: 'deepseek' },
    { name: 'deepseek-v4-flash', model_id: 1005, vendor_id: 10, vendor_name: 'volcengine' },
    { name: 'mimo-v2.6-pro', model_id: 1022, vendor_id: 11, vendor_name: 'mimo' },
];

beforeEach(() => {
    delete window.ModelCatalog;
});

describe('chatModelOptionsHtml', () => {
    it('目录为空时给出「暂无对话模型」占位项', () => {
        const html = chatModelOptionsHtml([], null, null);
        expect(html).toContain('暂无对话模型');
        expect(html).not.toContain('data-model-id="undefined"');
    });

    it('无 ModelCatalog 时退化为平铺，且全部带 model_id / vendor_id', () => {
        const html = chatModelOptionsHtml(MODELS, null, null);
        expect(html).not.toContain('<optgroup');
        expect(html.match(/<option /g)).toHaveLength(MODELS.length);
        expect(html).toContain('data-model-id="1005"');
        expect(html).toContain('data-vendor-id="10"');
    });

    it('按当前选择标记 selected（model_id + vendor_id 精确匹配）', () => {
        const html = chatModelOptionsHtml(MODELS, { model: 'deepseek-v4-flash', model_id: 1005, vendor_id: 10 }, null);
        const selected = html.match(/<option [^>]*selected[^>]*>/g) || [];
        expect(selected).toHaveLength(1);
        expect(selected[0]).toContain('data-vendor-id="10"');
    });

    it('选择已不在目录（陈旧 mimo-v2.5）时不产生 selected 项', () => {
        const html = chatModelOptionsHtml(MODELS, { model: 'mimo-v2.5', model_id: 1020, vendor_id: 11 }, null);
        expect(html).not.toContain('selected');
        expect(html).toContain('mimo-v2.6-pro');
    });

    it('模型名/供应商名做 HTML 转义（不可信内容红线）', () => {
        const html = chatModelOptionsHtml(
            [{ name: '<img src=x onerror=alert(1)>', model_id: 1, vendor_id: 2, vendor_name: '"quoted"' }],
            null,
            null,
        );
        expect(html).not.toContain('<img');
        expect(html).toContain('&lt;img');
        expect(html).toContain('&quot;quoted&quot;');
    });

    it('有 ModelCatalog 时按 推荐 / 家族 / 换供应商 分组', () => {
        window.ModelCatalog = {
            collapseLlmModels: (models) => [{
                canonical: 'deepseek-v4-flash',
                name: 'deepseek-v4-flash',
                track: 'value',
                family: 'DeepSeek',
                defaultRoute: models[0],
                routes: models.slice(0, 2),
            }, {
                canonical: 'mimo-v2.6-pro',
                name: 'mimo-v2.6-pro',
                track: 'custom',
                family: '其它',
                defaultRoute: models[2],
                routes: [models[2]],
            }],
            findCollapsedByTrack: () => null,
        };
        const html = chatModelOptionsHtml(MODELS, null, null);
        expect(html).toContain('<optgroup label="推荐">');
        expect(html).toContain('deepseek-v4-flash（性价比）');
        expect(html).toContain('<optgroup label="其它">');
        expect(html).toContain('<optgroup label="换供应商">');
        // 同名不同供应商的备用路由只出现在「换供应商」组
        expect(html).toContain('deepseek-v4-flash（volcengine）');
    });
});

describe('弹窗对话条模型下拉接线', () => {
    const source = readSource('web/js/storyboard/spatial_3d_preview.js');

    it('对话条内含模型下拉，且与输入框/发送按钮同处一个容器', () => {
        expect(source).toContain('data-spatial3d-chat-model');
        expect(source).toContain('spatial3d-chatbar-model');
    });

    it('切换下拉写回全局对话模型并记住选择', () => {
        expect(source).toMatch(/chatModel\.addEventListener\('change'/);
        expect(source).toContain("localStorage.setItem('storyboard_lastSelectedLlmModel'");
    });

    it('每次切镜刷新选项，发送前缺失模型时提示在下方选择', () => {
        expect(source).toContain('this._refreshChatModelOptions();');
        expect(source).toContain('请先在下方选择对话模型');
    });

    it('下拉聚焦时方向键/Esc 不触发切镜与关闭', () => {
        expect(source).toContain("tag === 'SELECT'");
    });
});
