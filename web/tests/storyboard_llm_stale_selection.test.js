/**
 * 故事板对话模型「陈旧选择」回归测试（Vitest，CI 运行）。
 *
 * 背景（2026-12-07 真机案例）：3D 预览弹窗发「对话调整站位/机位」指令时，
 * 后端报「模型调用失败，请重试或手动调整」。原因是 localStorage / config_json
 * 里残留的 mimo-v2.5 已不在 /api/models 目录（只剩 mimo-v2.6-*），而
 * resolveLlmModelSelection 对匹配不到目录的选择原样透传，死模型被发给后端。
 *
 * 口径：
 * - 目录已加载（非空）且选择匹配不到 ⇒ 判失效：清空并回落到目录默认，
 *   不留 null 窗口（null 会被 serializeUiConfig 写回服务端覆盖用户原选择）；
 * - 目录为空（请求失败/超时/未返回）⇒ 保持透传，不误伤本来可用的模型。
 */
import { beforeEach, describe, expect, it } from 'vitest';

import state, {
    pickDefaultLlmModel,
    resolveSelectedLlmModel,
    resolveSelectedScriptSplitLlmModel,
    serializeUiConfig,
    setModels,
} from '../js/storyboard/state.js';

const CATALOG = [
    { name: 'deepseek-v4-flash', model_id: 1005, vendor_id: 9, vendor_name: 'deepseek' },
    { name: 'deepseek-v4-pro', model_id: 1006, vendor_id: 9, vendor_name: 'deepseek' },
    { name: 'qwen-plus', model_id: 1001, vendor_id: 5, vendor_name: 'aliyun' },
];

const STALE = { model: 'mimo-v2.5', model_id: 1020, vendor_id: 11 };

beforeEach(() => {
    state.llmModels = [];
    state.llmCatalog = null;
    state.selectedLlmModel = null;
    state.selectedScriptSplitLlmModel = null;
    localStorage.clear();
});

describe('陈旧对话模型选择', () => {
    it('目录已加载时不再透传目录外的选择，并清空 state', () => {
        setModels({ llm_models: CATALOG });
        state.selectedLlmModel = { ...STALE };

        expect(resolveSelectedLlmModel()).toBeNull();
        expect(state.selectedLlmModel).toBeNull();
    });

    it('目录为空（未加载/加载失败）时保持透传，不误伤', () => {
        state.llmModels = [];
        state.selectedLlmModel = { ...STALE };

        const resolved = resolveSelectedLlmModel();
        expect(resolved).toEqual(STALE);
        expect(state.selectedLlmModel).toEqual(STALE);
    });

    it('目录到位后立即回落到目录默认，不留 null 窗口', () => {
        state.selectedLlmModel = { ...STALE };
        state.selectedScriptSplitLlmModel = { ...STALE };

        setModels({ llm_models: CATALOG });

        expect(state.selectedLlmModel).toEqual({
            model: 'deepseek-v4-flash',
            model_id: 1005,
            vendor_id: 9,
            name: 'deepseek-v4-flash',
        });
        // 拆分模型同样不能停在死模型上
        expect(state.selectedScriptSplitLlmModel).toEqual({
            model: 'deepseek-v4-flash',
            model_id: 1005,
            vendor_id: 9,
            name: 'deepseek-v4-flash',
        });
        // 回落结果可被持久化（不会把 null 写回服务端 config_json）
        expect(serializeUiConfig().selectedLlmModel).toEqual(state.selectedLlmModel);
        expect(JSON.parse(localStorage.getItem('storyboard_lastSelectedLlmModel'))).toEqual(
            state.selectedLlmModel,
        );
    });

    it('仍然有效的选择保持不变（写回归一化对象）', () => {
        setModels({ llm_models: CATALOG });
        state.selectedLlmModel = 'qwen-plus';

        const resolved = resolveSelectedLlmModel();
        expect(resolved).toEqual({
            model: 'qwen-plus',
            model_id: 1001,
            vendor_id: 5,
            name: 'qwen-plus',
        });
        expect(state.selectedLlmModel).toEqual(resolved);
    });

    it('拆分模型失效时回落对话模型', () => {
        setModels({ llm_models: CATALOG });
        state.selectedLlmModel = { model: 'qwen-plus', model_id: 1001, vendor_id: 5 };
        state.selectedScriptSplitLlmModel = { ...STALE };

        expect(resolveSelectedScriptSplitLlmModel()).toBeNull();
        expect(state.selectedScriptSplitLlmModel).toBeNull();
    });
});

describe('pickDefaultLlmModel', () => {
    it('优先 deepseek-v4-flash（无目录标注时的兜底口径）', () => {
        expect(pickDefaultLlmModel(CATALOG)).toEqual(CATALOG[0]);
    });

    it('目录为空返回 null（调用方不覆盖现有选择）', () => {
        expect(pickDefaultLlmModel([])).toBeNull();
        expect(pickDefaultLlmModel(null)).toBeNull();
    });

    it('没有 deepseek 时退到 qwen3.5-plus，再退到首个', () => {
        const qwen = [{ name: 'qwen3.5-plus', model_id: 4, vendor_id: 5, vendor_name: 'aliyun' }];
        expect(pickDefaultLlmModel(qwen)).toEqual(qwen[0]);
        const other = [{ name: 'glm-5.3-flash', model_id: 1018, vendor_id: 3, vendor_name: 'volcengine' }];
        expect(pickDefaultLlmModel(other)).toEqual(other[0]);
    });
});
