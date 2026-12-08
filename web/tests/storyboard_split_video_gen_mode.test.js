import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

describe('storyboard split video gen mode', () => {
    it('split dialog locks first-frame vs reference and sends video_gen_mode', () => {
        const renderSource = readSource('web/js/storyboard/render.js');
        const eventsSource = readSource('web/js/storyboard/events.js');
        expect(renderSource).toContain('function renderSplitVideoGenMode');
        expect(renderSource).toContain('set-split-video-gen-mode');
        expect(renderSource).toContain('单镜最长时长');
        expect(eventsSource).toContain("video_gen_mode:");
        expect(eventsSource).toContain('max_shot_duration');
        expect(eventsSource).toContain("action === 'set-split-video-gen-mode'");
    });

    it('reference-video chip carries the unified Beta tag', () => {
        const renderSource = readSource('web/js/storyboard/render.js');
        // 拆分弹窗与分镜视频模式下拉共用同一 Beta 标识常量
        expect(renderSource).toContain("const REF_VIDEO_BETA_TAG = '<span class=\"beta-tag\">Beta</span>'");
        // 两处 multi_reference 选项（拆分弹窗 chip、模式下拉）都声明 beta: true
        expect(renderSource.match(/beta: true/g)?.length).toBeGreaterThanOrEqual(2);
        expect(renderSource).toMatch(/value: 'multi_reference',[^}]*beta: true/);
        expect(renderSource).toContain("${opt.beta ? REF_VIDEO_BETA_TAG : ''}");
    });

    it('skips auto first-frame completion in reference mode', () => {
        const source = readSource('web/js/storyboard/auto_missing_images.js');
        // multi_reference（参考生视频）仍须拦住自动补图提交（manual: false 路径）；
        // 已有批次的恢复/失败接续允许先于该门禁执行（恢复不受模式限制）。
        const fn = source.match(/export async function autoGenerateMissingFirstFrames\(\) \{[\s\S]*?\n\}/)?.[0];
        expect(fn).toBeTruthy();
        expect(fn).toMatch(
            /if \(state\.videoImageMode === 'multi_reference'\) return;\s*await submitMissingFirstFrameBatch\(\{ manual: false \}\);/,
        );
    });
});
