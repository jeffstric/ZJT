/**
 * three_scene_code_edit.js 纯函数测试。
 *
 * 覆盖对话调整站位的代码改写（spatial_3d_preview 对话输入发送后应用）：
 * 本镜已有调用就地改写（actor x/z + facing upsert、保留其余 options）、
 * 本镜无调用插增量 moveActor/moveProp（setCamera 前、保持缩进）、
 * 道具按第一个参数（id/显示名）匹配、y upsert、批量应用与无效 move 跳过。
 */

import { describe, expect, it } from 'vitest';

import {
  applyEntityMove,
  applyEntityMovesToCode,
  fmtCoord,
} from '../js/storyboard/three_scene_code_edit.js';

describe('fmtCoord', () => {
  it('保留两位并去尾零', () => {
    expect(fmtCoord(1.234)).toBe('1.23');
    expect(fmtCoord(-0.5)).toBe('-0.5');
    expect(fmtCoord(2)).toBe('2');
  });
});

describe('applyEntityMove（actor）', () => {
  it('改写本镜已有 moveActor 的坐标并 upsert facing', () => {
    const code = "moveActor('程婉', 1.42, 1.02, {facing: 0});\nsetCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);";
    const next = applyEntityMove(code, { name: '程婉', kind: 'actor', x: 0.18, z: 0.86, facing: 90 });
    expect(next).toContain("moveActor('程婉', 0.18, 0.86, {facing: 90});");
    expect(next).not.toContain('1.42');
  });

  it('facing 缺省时保留原 options 不动坐标以外的字段', () => {
    const code = "makeActor('韩露', 0.75, 0.8, {facing: 57, pose: 0.8});";
    const next = applyEntityMove(code, { name: '韩露', kind: 'actor', x: -0.6, z: 0.5 });
    expect(next).toContain("makeActor('韩露', -0.6, 0.5, {facing: 57, pose: 0.8});");
  });

  it('改写最后一次出现的调用', () => {
    const code = "moveActor('甲', 0, 0);\nmoveActor('甲', 1, 1);\nsetCamera(0, 1, 3, 0, 1, 0, 45);";
    const next = applyEntityMove(code, { name: '甲', kind: 'actor', x: 2, z: 2 });
    expect(next).toContain("moveActor('甲', 0, 0);");
    expect(next).toContain("moveActor('甲', 2, 2);");
  });

  it('本镜无其调用：增量 moveActor 插在 setCamera 前', () => {
    const code = "moveActor('程婉', 0.18, 0.86, {facing: 0});\nsetCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);";
    const next = applyEntityMove(code, { name: '韩露', kind: 'actor', x: -0.6, z: 0.55, facing: 57 });
    const actorIdx = next.indexOf("moveActor('韩露'");
    const camIdx = next.indexOf('setCamera(');
    expect(actorIdx).toBeGreaterThan(-1);
    expect(actorIdx).toBeLessThan(camIdx);
    expect(next).toContain("moveActor('韩露', -0.6, 0.55, {facing: 57});");
    // 原调用不动
    expect(next).toContain("moveActor('程婉', 0.18, 0.86, {facing: 0});");
  });

  it('无 setCamera 时追加到代码末尾', () => {
    const code = "moveActor('甲', 0, 0);";
    const next = applyEntityMove(code, { name: '乙', kind: 'actor', x: 1, z: 1 });
    expect(next).toContain("moveActor('乙', 1, 1);");
  });
});

describe('applyEntityMove（prop）', () => {
  it('按 id 改写本镜 moveProp 并 upsert y', () => {
    const code = "moveProp('prop_001', 0.02, 1.42, {y: 1.62, hold: '程婉', hand: 'right'});";
    const next = applyEntityMove(code, { name: 'prop_001', kind: 'prop', x: 0.18, z: 1.28, y: 1.55 });
    expect(next).toContain("moveProp('prop_001', 0.18, 1.28, {y: 1.55, hold: '程婉', hand: 'right'});");
  });

  it('y 缺省时不改写高度', () => {
    const code = "makeProp('钥匙', 0.03, 1.36, {id: 'prop_011', y: 1.6, hold: '程婉', hand: 'right'});";
    const next = applyEntityMove(code, { name: '钥匙', kind: 'prop', x: 0.1, z: 1.2 });
    expect(next).toContain("{id: 'prop_011', y: 1.6, hold: '程婉', hand: 'right'}");
  });

  it('本镜无该道具调用：增量 moveProp 插在 setCamera 前', () => {
    const code = "moveActor('程婉', 0.18, 0.86, {facing: 0});\nsetCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);";
    const next = applyEntityMove(code, { name: 'prop_001', kind: 'prop', x: 0.18, z: 1.28, y: 1.55 });
    const propIdx = next.indexOf("moveProp('prop_001'");
    expect(propIdx).toBeGreaterThan(-1);
    expect(propIdx).toBeLessThan(next.indexOf('setCamera('));
    expect(next).toContain("moveProp('prop_001', 0.18, 1.28, {y: 1.55});");
  });
});

describe('applyEntityMove（边界）', () => {
  it('同名不同实体不混淆（道具名 vs 角色名）', () => {
    const code = "makeActor('信封', 0, 0);\nsetCamera(0, 1, 3, 0, 1, 0, 45);";
    const next = applyEntityMove(code, { name: '信封', kind: 'prop', x: 1, z: 1, y: 0.8 });
    // kind=prop 不匹配 makeActor，走增量 moveProp
    expect(next).toContain("makeActor('信封', 0, 0);");
    expect(next).toContain("moveProp('信封', 1, 1, {y: 0.8});");
  });

  it('缺坐标或空名的 move 原样跳过', () => {
    const code = "setCamera(0, 1, 3, 0, 1, 0, 45);";
    expect(applyEntityMove(code, { name: '', kind: 'actor', x: 1, z: 1 })).toBe(code);
    expect(applyEntityMove(code, { name: '甲', kind: 'actor' })).toBe(code);
  });
});

describe('applyEntityMovesToCode', () => {
  it('批量应用并报告数量', () => {
    const code = "moveActor('程婉', 1.42, 1.02, {facing: 0});\nsetCamera(1.28, 1.68, 0.86, 0.12, 1.5, 1.1, 45);";
    const { code: next, applied } = applyEntityMovesToCode(code, [
      { name: '程婉', kind: 'actor', x: 0.18, z: 0.86 },
      { name: '韩露', kind: 'actor', x: -0.6, z: 0.55 },
    ]);
    expect(applied).toBe(2);
    expect(next).toContain("moveActor('程婉', 0.18, 0.86, {facing: 0});");
    expect(next).toContain("moveActor('韩露', -0.6, 0.55);");
  });

  it('空 moves 原样返回', () => {
    const code = "setCamera(0, 1, 3, 0, 1, 0, 45);";
    const { code: next, applied } = applyEntityMovesToCode(code, []);
    expect(next).toBe(code);
    expect(applied).toBe(0);
  });
});
