import { beforeEach, describe, expect, it } from 'vitest';

import state from '../js/storyboard/state.js';
import { renderSpatialPreviewButton } from '../js/storyboard/render.js';

function makeScene() {
    return {
        id: 1,
        _fullPrompt: { three_scene_code: 'scene.setCamera({});' },
    };
}

describe('storyboard 3D spatial entry gate', () => {
    beforeEach(() => {
        state.directorStageGenerated = true;
    });

    it('locks and explains the 3D entry when spatial capability is unavailable', () => {
        state.editionInfo = {
            mode: 'community',
            storyboard_spatial_generation: false,
        };

        const html = renderSpatialPreviewButton(makeScene());

        expect(html).toContain('data-action="open-spatial-preview"');
        expect(html).toContain('class="is-spatial-locked"');
        expect(html).toContain('aria-disabled="true"');
        expect(html).toContain('data-spatial-locked="true"');
        expect(html).toContain('社区版/开源版暂不可用');
    });

    it('keeps the 3D entry available when spatial capability is enabled', () => {
        state.editionInfo = {
            mode: 'enterprise',
            storyboard_spatial_generation: true,
        };

        const html = renderSpatialPreviewButton(makeScene());

        expect(html).toContain('data-action="open-spatial-preview"');
        expect(html).not.toContain('is-spatial-locked');
        expect(html).not.toContain('aria-disabled="true"');
        expect(html).toContain('3D 空间布局预览');
    });

    it('keeps hiding the entry when the board was generated without director stage', () => {
        state.directorStageGenerated = false;
        state.editionInfo = {
            mode: 'enterprise',
            storyboard_spatial_generation: true,
        };

        expect(renderSpatialPreviewButton(makeScene())).toBe('');
    });
});
