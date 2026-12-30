/**
 * video_workflow 剧本拆分请求体：与故事板 sequence_mode / 质检参数对齐。
 */
require('../js/script_split_task.js');

const { buildSplitRequestBody, normalizeSequenceMode } = window.ScriptSplitTask;

describe('ScriptSplitTask.normalizeSequenceMode', () => {
  test('合法模式原样返回', () => {
    expect(normalizeSequenceMode('speed')).toBe('speed');
    expect(normalizeSequenceMode('balanced')).toBe('balanced');
    expect(normalizeSequenceMode('quality')).toBe('quality');
  });

  test('非法或空值回落 balanced', () => {
    expect(normalizeSequenceMode('')).toBe('balanced');
    expect(normalizeSequenceMode(null)).toBe('balanced');
    expect(normalizeSequenceMode('cinema')).toBe('balanced');
  });
});

describe('ScriptSplitTask.buildSplitRequestBody', () => {
  test('透传 sequence_mode 与质检参数', () => {
    const body = buildSplitRequestBody(
      {
        scriptContent: 'hello',
        maxGroupDuration: 15,
        forceMediumShot: true,
        noBgMusic: true,
        splitMultiDialogue: false,
        sequenceMode: 'quality',
        enableScriptSplitQc: true,
        scriptSplitQcMaxRounds: 3,
        splitModel: 'gemini-3-flash-preview',
        splitModelId: '1',
        splitModelVendorId: '2',
        enableThinking: false,
        thinkingEffort: 'medium',
      },
      99
    );
    expect(body.sequence_mode).toBe('quality');
    expect(body.enable_script_split_qc).toBe(true);
    expect(body.script_split_qc_max_rounds).toBe(3);
    expect(body.world_id).toBe(99);
  });

  test('缺省时使用 balanced 且关闭质检', () => {
    const body = buildSplitRequestBody({ scriptContent: 'x' }, null);
    expect(body.sequence_mode).toBe('balanced');
    expect(body.enable_script_split_qc).toBe(false);
    expect(body.script_split_qc_max_rounds).toBe(2);
  });

  test('enable_director_stage 仅显式 true 才开启（默认关闭）', () => {
    const on = buildSplitRequestBody(
      { scriptContent: 'x', sequenceMode: 'quality', enableDirectorStage: true },
      null
    );
    expect(on.enable_director_stage).toBe(true);
    const off = buildSplitRequestBody(
      { scriptContent: 'x', sequenceMode: 'quality', enableDirectorStage: false },
      null
    );
    expect(off.enable_director_stage).toBe(false);
    const legacy = buildSplitRequestBody({ scriptContent: 'x', sequenceMode: 'quality' }, null);
    expect(legacy.enable_director_stage).toBe(false);
  });

  test('开启 3D 导演台时携带画布画幅（3D 取景守卫按画幅换算）；未开启不带该键', () => {
    const on = buildSplitRequestBody(
      { scriptContent: 'x', sequenceMode: 'quality', enableDirectorStage: true }, null, '16:9');
    expect(on.workflow_ratio).toBe('16:9');
    // 未开 3D：请求体保持原样，不改变进行中/暂停任务恢复时的幂等匹配
    const off = buildSplitRequestBody(
      { scriptContent: 'x', sequenceMode: 'quality', enableDirectorStage: false }, null, '16:9');
    expect('workflow_ratio' in off).toBe(false);
    // 开启但调用方没给画幅：不写空值
    const noRatio = buildSplitRequestBody(
      { scriptContent: 'x', sequenceMode: 'quality', enableDirectorStage: true }, null, '');
    expect('workflow_ratio' in noRatio).toBe(false);
  });

  test('三处提交调用点都把画布画幅 state.ratio 传给提交函数', () => {
    const fs = require('fs');
    const path = require('path');
    for (const p of ['web/js/script_node.js', 'web/js/workflow.js']) {
      const src = fs.readFileSync(path.join(__dirname, '../..', p), 'utf8');
      expect(src).toContain('submitSplitTask(node.data, state.defaultWorldId, state.ratio)');
      expect(src).not.toContain('submitSplitTask(node.data, state.defaultWorldId)');
    }
  });
});
