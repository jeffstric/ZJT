// 参考模式下，故事板时长档位同样必须跟随「参考生视频槽位模型」，
// 不能继续使用首帧图生视频模型的 4-10s / 4-15s 配置。

import state, {
    setModels,
    restoreUiConfig,
    serializeUiConfig,
    ensureVideoGenerationPrefsSupported,
} from '../js/storyboard/state.js';

const REF_MODEL = {
    task_id: 9201,
    key: 'minimax_h3_r2v',
    name: 'MiniMax H3 参考生视频',
    supported_image_modes: ['multi_reference'],
    supported_durations: [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15],
};

const I2V_MODEL = {
    task_id: 9202,
    key: 'seedance_2_0',
    name: 'Seedance 2.0',
    supported_image_modes: ['first_last_frame'],
    supported_durations: [4, 5, 6, 7, 8, 9, 10],
};

function setup({ refDurations = REF_MODEL.supported_durations, i2vDurations = I2V_MODEL.supported_durations, mode = 15 }) {
    const ref = { ...REF_MODEL, supported_durations: refDurations };
    const i2v = { ...I2V_MODEL, supported_durations: i2vDurations };
    setModels({
        image_to_video_models: [i2v, ref],
        video_models: [i2v, ref],
    });
    restoreUiConfig({
        videoImageMode: 'multi_reference',
        videoDurationMode: mode,
        selectedImageToVideoTaskId: 9202,
        selectedReferenceToVideoTaskId: 9201,
    });
}

describe('storyboard clip-to-audio preference', () => {
    it('defaults to unchecked and restores the persisted selection', () => {
        expect(state.clipToAudioDuration).toBe(false);

        restoreUiConfig({ clipToAudioDuration: true });
        expect(state.clipToAudioDuration).toBe(true);
        expect(serializeUiConfig().clipToAudioDuration).toBe(true);

        restoreUiConfig({ clipToAudioDuration: false });
        expect(state.clipToAudioDuration).toBe(false);
    });
});

describe('storyboard reference-mode duration follows the reference model', () => {
    it('keeps 15s when the reference implementation supports it but i2v does not', () => {
        setup({});
        ensureVideoGenerationPrefsSupported();
        expect(state.videoDurationMode).toBe(15);
    });

    it('resets 15s to auto when only the i2v model supports it', () => {
        setup({
            refDurations: [4, 5, 6, 7, 8, 9, 10],
            i2vDurations: [4, 5, 10, 15],
        });
        ensureVideoGenerationPrefsSupported();
        expect(state.videoDurationMode).toBe('auto');
    });
});
