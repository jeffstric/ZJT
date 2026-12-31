import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
    updateScene: vi.fn(),
}));

vi.mock('../js/storyboard/api.js', async (importOriginal) => ({
    ...await importOriginal(),
    updateScene: mocks.updateScene,
}));

import state from '../js/storyboard/state.js';
import { bindEvents, saveSceneDuration } from '../js/storyboard/events.js';
import { renderScenePanel, updateSceneDurationInput } from '../js/storyboard/render.js';
import {
    formatSceneDurationInput,
    parseSceneDuration,
    SCENE_DURATION_PRESETS,
} from '../js/storyboard/scene_duration.js';

function makeScene(overrides = {}) {
    return {
        id: 7,
        duration: 2.5,
        durationLabel: '00:02.5',
        title: '分镜1',
        videoType: 'video',
        promptJson: {},
        dialogues: [],
        location: null,
        raw: { duration: 2.5 },
        ...overrides,
    };
}

/** MiniMax H3 图生视频：默认实现方（RunningHub 等）只有 4–10 秒 */
function makeModel(overrides = {}) {
    return {
        task_id: 34,
        key: 'minimax_h3_image_to_video',
        name: 'MiniMax H3',
        supported_durations: [4, 5, 6, 7, 8, 9, 10],
        supported_image_modes: ['first_last_frame'],
        ...overrides,
    };
}

function useModels(models) {
    state.imageToVideoModels = models;
    state.videoModels = models;
}

function durationOptionValues() {
    return [...document.querySelectorAll('[data-scene-duration]')]
        .map(option => Number(option.dataset.sceneDuration));
}

function mountInput(scene = state.scenes[0]) {
    const input = document.createElement('input');
    input.type = 'number';
    input.dataset.sceneDurationInput = '';
    input.dataset.sceneId = String(scene.id);
    input.value = formatSceneDurationInput(scene.duration);
    document.body.appendChild(input);
    return input;
}

beforeAll(() => {
    bindEvents();
});

beforeEach(() => {
    mocks.updateScene.mockReset();
    mocks.updateScene.mockResolvedValue({ success: true });
    document.body.innerHTML = '';
    Object.assign(state, {
        scenes: [makeScene()],
        currentSceneId: 7,
        characters: [],
        locations: [],
        props: [],
        videoTypeSwitch: { saving: false },
        lastPowerSpend: 4,
        showModelConfigModal: false,
        ratioGateActive: false,
        // 模型相关状态逐例重置，避免档位断言互相串味
        imageToVideoModels: [],
        videoModels: [],
        textToVideoModels: [],
        selectedImageToVideoTaskId: null,
        selectedReferenceToVideoTaskId: null,
        selectedTextToVideoTaskId: null,
        videoImageMode: 'first_last_frame',
        clipToAudioDuration: true,
    });
});

describe('storyboard scene duration editor', () => {
    it('renders presets beside the location and restores another scene duration', () => {
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const input = document.querySelector('[data-scene-duration-input]');
        const options = [...document.querySelectorAll('[data-scene-duration]')]
            .map(option => Number(option.dataset.sceneDuration));

        expect(input.closest('.assets-row')).not.toBeNull();
        expect(input.value).toBe('2.5');
        expect(input.step).toBe('0.001');
        expect(input.getAttribute('list')).toBeNull();
        expect(document.querySelector('[data-scene-duration-menu]').hidden).toBe(true);
        expect(document.querySelector('[data-action="toggle-scene-duration-menu"]')).not.toBeNull();
        // 无模型数据（模型列表未就绪 / 对口型分镜）时回退常用档位，不设上限
        expect(options).toEqual(SCENE_DURATION_PRESETS);
        expect(input.getAttribute('max')).toBeNull();
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(true);

        document.body.innerHTML = renderScenePanel(makeScene({ id: 8, duration: 6.75 }));
        expect(document.querySelector('[data-scene-duration-input]').value).toBe('6.75');
    });

    it('offers only the selected model tiers and rejects durations above the model limit', async () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 9.439, raw: { duration: 9.439 } })];

        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const input = document.querySelector('[data-scene-duration-input]');

        expect(durationOptionValues()).toEqual([4, 5, 6, 7, 8, 9, 10]);
        expect(durationOptionValues()).not.toContain(15);
        expect(input.getAttribute('max')).toBe('10');
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(true);

        input.value = '15';
        await expect(saveSceneDuration(input)).resolves.toBe(false);
        expect(mocks.updateScene).not.toHaveBeenCalled();
        expect(input.value).toBe('9.439');
        expect(state.scenes[0].duration).toBe(9.439);

        input.value = '10';
        await expect(saveSceneDuration(input)).resolves.toBe(true);
        expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 10 });
    });

    it('warns instead of rewriting when the stored duration already exceeds the model limit', async () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 12.5, raw: { duration: 12.5 } })];

        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const hint = document.querySelector('[data-scene-duration-hint]');
        expect(hint.hidden).toBe(false);
        expect(hint.textContent).toContain('10');
        expect(document.querySelector('[data-scene-duration-input]').value).toBe('12.5');

        const input = document.querySelector('[data-scene-duration-input]');
        input.value = '8';
        input.dispatchEvent(new Event('change', { bubbles: true }));

        await vi.waitFor(() => {
            expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 8 });
            expect(input.disabled).toBe(false);
        });
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(true);
    });

    it('warns below the model minimum, still saves, and offers a one-click snap', async () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 3, raw: { duration: 3 } })];

        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const hint = document.querySelector('[data-scene-duration-hint]');
        const snap = document.querySelector('[data-scene-duration-snap]');
        const input = document.querySelector('[data-scene-duration-input]');

        expect(hint.hidden).toBe(false);
        expect(hint.textContent).toContain('4');
        expect(snap.hidden).toBe(false);
        expect(input.getAttribute('max')).toBe('10');

        // 低于最小档不拦截：按最小档生成并计费，代价已在提示里说明
        input.value = '2.5';
        await expect(saveSceneDuration(input)).resolves.toBe(true);
        expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 2.5 });
        await vi.waitFor(() => expect(input.disabled).toBe(false));
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(false);

        // 一键吸附到最小档位后提示消失
        document.querySelector('[data-scene-duration-snap]').click();
        await vi.waitFor(() => {
            expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 4 });
            expect(input.disabled).toBe(false);
        });
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(true);
        expect(document.querySelector('[data-scene-duration-snap]').hidden).toBe(true);
    });

    it('switches the below-minimum hint with the clip-to-audio setting', () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 3 })];

        state.clipToAudioDuration = true;
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const clipped = document.querySelector('[data-scene-duration-hint-text]').textContent;

        state.clipToAudioDuration = false;
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const full = document.querySelector('[data-scene-duration-hint-text]').textContent;

        expect(clipped).toContain('4');
        expect(full).toContain('4');
        expect(clipped).not.toBe(full);
    });

    it('stays silent when re-entering the stored value above the model limit', async () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 12.5, raw: { duration: 12.5 } })];
        document.body.innerHTML = renderScenePanel(state.scenes[0]);

        const input = document.querySelector('[data-scene-duration-input]');
        input.value = '12.5';
        await expect(saveSceneDuration(input)).resolves.toBe(true);
        expect(mocks.updateScene).not.toHaveBeenCalled();
        expect(input.value).toBe('12.5');
    });

    it('follows the reference slot model in reference mode and leaves lip-sync scenes uncapped', () => {
        useModels([
            makeModel(),
            makeModel({
                task_id: 37,
                key: 'minimax_h3_reference_to_video',
                supported_durations: [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
                supported_image_modes: ['multi_reference'],
            }),
        ]);
        state.selectedImageToVideoTaskId = 34;
        state.selectedReferenceToVideoTaskId = 37;
        state.videoImageMode = 'multi_reference';

        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        expect(durationOptionValues()).toEqual([4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]);
        expect(document.querySelector('[data-scene-duration-input]').getAttribute('max')).toBe('15');

        // 对口型分镜走后端固定 clamp（4–10 秒），与 /models 下发档位不一致 → 不做模型限制
        document.body.innerHTML = renderScenePanel(makeScene({ videoType: 'digital_human' }));
        expect(durationOptionValues()).toEqual(SCENE_DURATION_PRESETS);
        expect(document.querySelector('[data-scene-duration-input]').getAttribute('max')).toBeNull();
    });

    it('syncs the model limit hint when the backend rewrites the duration', () => {
        useModels([makeModel()]);
        state.selectedImageToVideoTaskId = 34;
        state.scenes = [makeScene({ duration: 8 })];
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        expect(document.querySelector('[data-scene-duration-hint]').hidden).toBe(true);

        state.scenes[0].duration = 12.5;
        expect(updateSceneDurationInput(state.scenes[0])).toBe(true);
        const hint = document.querySelector('[data-scene-duration-hint]');
        expect(hint.hidden).toBe(false);
        expect(hint.textContent).toContain('10');
    });

    it('opens and closes the explicit dropdown from its toggle and outside clicks', () => {
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const input = document.querySelector('[data-scene-duration-input]');
        const toggle = document.querySelector('[data-action="toggle-scene-duration-menu"]');
        const menu = document.querySelector('[data-scene-duration-menu]');

        toggle.click();
        expect(menu.hidden).toBe(false);
        expect(input.getAttribute('aria-expanded')).toBe('true');
        expect(toggle.getAttribute('aria-expanded')).toBe('true');

        toggle.click();
        expect(menu.hidden).toBe(true);
        toggle.click();
        document.body.click();
        expect(menu.hidden).toBe(true);
        expect(input.getAttribute('aria-expanded')).toBe('false');
    });

    it('selects a preset, closes the menu, and saves exactly once', async () => {
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const input = document.querySelector('[data-scene-duration-input]');
        document.querySelector('[data-action="toggle-scene-duration-menu"]').click();
        const option = [...document.querySelectorAll('[data-scene-duration]')]
            .find(item => item.dataset.sceneDuration === '5');
        option.click();

        await vi.waitFor(() => {
            expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 5 });
            expect(input.disabled).toBe(false);
        });
        expect(mocks.updateScene).toHaveBeenCalledTimes(1);
        expect(input.value).toBe('5');
        expect(state.scenes[0].duration).toBe(5);
        expect(document.querySelector('[data-scene-duration-menu]').hidden).toBe(true);
        expect(option.getAttribute('aria-selected')).toBe('true');
        expect(option.classList.contains('active')).toBe(true);
    });

    it('supports arrow-key navigation and Escape returns focus to the input', () => {
        document.body.innerHTML = renderScenePanel(state.scenes[0]);
        const input = document.querySelector('[data-scene-duration-input]');
        const menu = document.querySelector('[data-scene-duration-menu]');
        input.focus();
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));

        const options = [...document.querySelectorAll('[data-scene-duration]')];
        expect(menu.hidden).toBe(false);
        expect(document.activeElement).toBe(options[0]);
        options[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
        expect(document.activeElement).toBe(options[1]);
        options[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        expect(menu.hidden).toBe(true);
        expect(document.activeElement).toBe(input);
    });

    it('syncs backend duration changes without overwriting an active edit', () => {
        const input = mountInput();
        state.scenes[0].duration = 8.125;

        input.focus();
        expect(updateSceneDurationInput(state.scenes[0])).toBe(false);
        expect(input.value).toBe('2.5');

        input.blur();
        expect(updateSceneDurationInput(state.scenes[0])).toBe(true);
        expect(input.value).toBe('8.125');
    });

    it('normalizes custom values to millisecond precision and rejects invalid values', () => {
        expect(parseSceneDuration('3.4567')).toBe(3.457);
        expect(formatSceneDurationInput(4)).toBe('4');
        expect(parseSceneDuration('')).toBeNull();
        expect(parseSceneDuration('-1')).toBeNull();
        expect(parseSceneDuration('abc')).toBeNull();
    });

    it('saves a custom duration on change and synchronizes scene display state', async () => {
        const input = mountInput();
        input.value = '7.25';
        input.dispatchEvent(new Event('change', { bubbles: true }));

        await vi.waitFor(() => {
            expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 7.25 });
        });
        await vi.waitFor(() => expect(input.disabled).toBe(false));

        expect(state.scenes[0].duration).toBe(7.25);
        expect(state.scenes[0].durationLabel).toBe('00:07.3');
        expect(state.scenes[0].raw.duration).toBe(7.25);
        expect(state.lastPowerSpend).toBeNull();
        expect(input.value).toBe('7.25');
    });

    it('saves on Enter', async () => {
        const input = mountInput();
        input.focus();
        input.value = '4.125';
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        input.dispatchEvent(event);

        await vi.waitFor(() => {
            expect(mocks.updateScene).toHaveBeenCalledWith(7, { duration: 4.125 });
        });
        await vi.waitFor(() => expect(input.disabled).toBe(false));
        expect(event.defaultPrevented).toBe(true);
        expect(document.activeElement).not.toBe(input);
    });

    it('restores the previous value without requesting on invalid input', async () => {
        const input = mountInput();
        input.value = '-2';

        await expect(saveSceneDuration(input)).resolves.toBe(false);
        expect(mocks.updateScene).not.toHaveBeenCalled();
        expect(input.value).toBe('2.5');
        expect(state.scenes[0].duration).toBe(2.5);
    });

    it('restores the previous value when the update request fails', async () => {
        mocks.updateScene.mockRejectedValueOnce(new Error('network failed'));
        const input = mountInput();
        input.value = '9';

        await expect(saveSceneDuration(input)).resolves.toBe(false);
        expect(input.value).toBe('2.5');
        expect(input.disabled).toBe(false);
        expect(state.scenes[0].duration).toBe(2.5);
        expect(state.scenes[0].durationLabel).toBe('00:02.5');
    });

    it('keeps duration out of the grid edit dialog', () => {
        const root = path.resolve(import.meta.dirname, '../..');
        const source = fs.readFileSync(path.join(root, 'web/js/storyboard/render.js'), 'utf8');
        const dialog = source.match(/function renderSceneEditDialog\(\) \{[\s\S]*?\n\}/)?.[0];
        expect(dialog).toBeTruthy();
        expect(dialog).not.toContain('data-scene-edit-field="duration"');
    });
});
