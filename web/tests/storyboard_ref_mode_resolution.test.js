// 分镜「参考生视频」模式的分辨率必须与「参考生视频槽位模型」能力保持一致。
//
// 背景 BUG：齿轮弹窗（renderVideoModelConfig）与提交前校正
// （ensureVideoGenerationPrefsSupported）的分辨率一律取「图生视频（首帧）槽位模型」
// 的档位。参考模式下实际提交的是「参考生视频槽位模型」（如 minimax_h3_r2v，
// 仅 480P/720P）；首帧模型的高档位（如 seedance 1080P/4K）会被保留并提交给
// 参考模型，被驱动静默回落——成片分辨率与界面选择不一致
// （"选择参考图生视频时分辨率只有 480p/720p，与首帧图生视频选的不一致"）。
//
// 修复：两处都按当前生成模式取模型——参考模式用 getSelectedVideoModel()
// （固定解析参考生视频槽位，与拆分弹窗 getSplitVideoModel / 提交链路同口径），
// 首帧模式保持原图生视频槽位模型（避免无输入图时落到文生视频导致档位为空）。

import state, {
    setModels,
    restoreUiConfig,
    ensureVideoGenerationPrefsSupported,
} from '../js/storyboard/state.js';

// minimax_h3_r2v：参考生视频，仅 480P/720P（上游 MiniMax H3 megapixels 0.4/0.9）
const REF_MODEL = {
    task_id: 9101,
    key: 'minimax_h3_r2v',
    name: 'MiniMax H3 参考生视频',
    supported_image_modes: ['multi_reference'],
    supported_video_resolutions: [
        { value: '480P', label: '480P' },
        { value: '720P', label: '720P' },
    ],
    default_video_resolution: '720P',
};

// seedance_2_0：首帧图生视频，支持 1080P/4K 高档位
const I2V_MODEL = {
    task_id: 9102,
    key: 'seedance_2_0',
    name: 'Seedance 2.0',
    supported_image_modes: ['first_last_frame'],
    supported_video_resolutions: [
        { value: '480P', label: '480P' },
        { value: '720P', label: '720P' },
        { value: '1080P', label: '1080P' },
        { value: '4K', label: '4K' },
    ],
    default_video_resolution: '720P',
};

function setup({ mode, resolution }) {
    setModels({
        image_to_video_models: [I2V_MODEL, REF_MODEL],
        video_models: [I2V_MODEL, REF_MODEL],
    });
    restoreUiConfig({
        videoImageMode: mode,
        videoResolution: resolution,
        selectedImageToVideoTaskId: 9102,
        selectedReferenceToVideoTaskId: 9101,
    });
}

describe('storyboard reference-mode resolution follows the reference model', () => {
    it('drops an i2v-only high tier (1080P) when entering reference mode instead of submitting it', () => {
        // 首帧模式选 1080P（seedance 支持）
        setup({ mode: 'first_last_frame', resolution: '1080P' });
        expect(state.videoResolution).toBe('1080P');
        // 切到参考生视频：minimax_h3_r2v 只有 480P/720P，1080P 必须回落到模型默认 720P
        state.videoImageMode = 'multi_reference';
        ensureVideoGenerationPrefsSupported();
        expect(state.videoResolution).toBe('720P');
    });

    it('keeps the selection when the reference model also supports it', () => {
        setup({ mode: 'first_last_frame', resolution: '480P' });
        state.videoImageMode = 'multi_reference';
        ensureVideoGenerationPrefsSupported();
        expect(state.videoResolution).toBe('480P');
    });

    it('falls back to the reference model default when stored value is unsupported', () => {
        setup({ mode: 'multi_reference', resolution: '4K' });
        ensureVideoGenerationPrefsSupported();
        expect(state.videoResolution).toBe('720P');
    });

    it('first-frame mode still validates against the i2v slot model', () => {
        // 首帧模式：seedance 支持 1080P，选择保留（原行为不回退）
        setup({ mode: 'first_last_frame', resolution: '1080P' });
        ensureVideoGenerationPrefsSupported();
        expect(state.videoResolution).toBe('1080P');
    });
});
