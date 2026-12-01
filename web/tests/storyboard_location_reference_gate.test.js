import { beforeEach, describe, expect, it } from 'vitest';

import state from '../js/storyboard/state.js';
import {
    applyLocationReferencePreflight,
    getAutoCompleteButtonViewModel,
    getFirstFrameDisplayStatus,
    resetAutoImageBatchState,
    setAutoImageBatchSubmitting,
} from '../js/storyboard/auto_missing_images_state.js';

describe('quality location reference preflight state', () => {
    beforeEach(() => {
        state.scenes = [{ id: 101, firstFrameUrl: '' }, { id: 102, firstFrameUrl: '' }];
        resetAutoImageBatchState();
    });

    it('marks affected scenes and exposes a recover button for manual blockers', () => {
        applyLocationReferencePreflight({
            error_code: 'quality_parent_reference_missing',
            error: '父场景缺少参考图',
            blockers: [{ affected_scene_ids: [101], parent_location_name: '城南酒店' }],
        });

        expect(getFirstFrameDisplayStatus(state.scenes[0])).toBe('blocked_location');
        expect(getFirstFrameDisplayStatus(state.scenes[1])).toBe('missing');
        expect(getAutoCompleteButtonViewModel().label).toBe('重新检查并生成');
    });

    it('keeps waiting preflight separate from batch state', () => {
        applyLocationReferencePreflight({
            error_code: 'waiting_location_references',
            error: '场景参考图生成中',
            affected_scene_ids: [102],
            retry_after_ms: 3000,
        });

        expect(state.autoImageBatch.batchId).toBeNull();
        expect(state.autoImageLocationGate.status).toBe('waiting');
        expect(getFirstFrameDisplayStatus(state.scenes[1])).toBe('waiting_location');
    });
});

describe('submitting 阶段进度文案（提交前置：3D 场景覆盖检测与补建）', () => {
    beforeEach(() => {
        state.scenes = [];
        resetAutoImageBatchState();
    });

    it('submitting 带阶段文案时按钮直接展示该文案并锁定', () => {
        setAutoImageBatchSubmitting(true, 'skip', '正在为 3/25 个分镜补充 3D 场景');
        const vm = getAutoCompleteButtonViewModel();
        expect(vm.label).toBe('正在为 3/25 个分镜补充 3D 场景');
        expect(vm.busy).toBe(true);
        expect(vm.locked).toBe(true);
        expect(state.autoImageBatch.status).toBe('submitting');
    });

    it('无阶段文案时回退默认提交文案', () => {
        setAutoImageBatchSubmitting(true);
        expect(getAutoCompleteButtonViewModel().label).toBe('正在提交补全任务');
    });

    it('regenerate 策略无阶段文案时回退重新生成文案', () => {
        setAutoImageBatchSubmitting(true, 'regenerate');
        expect(getAutoCompleteButtonViewModel().label).toBe('正在提交重新生成任务');
    });

    it('取消 submitting 清空阶段文案并解除锁定', () => {
        setAutoImageBatchSubmitting(true, 'skip', '正在为 5/25 个分镜补充 3D 场景');
        setAutoImageBatchSubmitting(false);
        expect(state.autoImageBatch.message).toBe('');
        const vm = getAutoCompleteButtonViewModel();
        expect(vm.locked).toBe(false);
        expect(vm.busy).toBe(false);
    });
});
