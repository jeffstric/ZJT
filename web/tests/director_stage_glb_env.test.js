/**
 * 导演台 GLB 环境类型（spatial_3d_preview_design.md §29.5）测试。
 *
 * 行为部分：jsdom 下加载 director_stage_from_storyboard.js（IIFE 挂 window），
 * 验证轻量记录器的 loadEnv 注入（GLB 场景首镜代码不再 ReferenceError 断链、
 * startScene 清环境）与 buildGlbEnvironment/buildDirectorData 的环境映射
 * （rotationY→yaw、位移/缩放留 options、无 loadEnv 时 environment=null）。
 * 接线部分：源码断言（editor 的 GLB 装配/变换/dispose 契约/序列化/面板、
 * 节点壳徽标、i18n 键）。
 */

import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, beforeAll } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

const fromSbSrc = readSource('web/js/director_stage_from_storyboard.js');
const editorSrc = readSource('web/js/director_stage_editor.js');
const nodeSrc = readSource('web/js/director_stage_node.js');

describe('故事板→导演台：loadEnv 记录与环境映射（行为）', () => {
  beforeAll(() => {
    window.eval(fromSbSrc);
  });

  it('GLB 首镜代码带 loadEnv 不再断链：环境记录、setCamera 照常执行', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "startScene('夏朋捷府邸门厅');\nloadEnv('夏朋捷府邸门厅');\nmakeActor('夏朋捷', 0.5, -0.5, {facing: 180});\nsetCamera(-1.2, 1.6, 2.4, 0.5, 1.2, -0.5, 45);",
      '分镜1');
    expect(ctx.errors).toEqual([]);
    expect(ctx.env).toEqual({ key: '夏朋捷府邸门厅', options: {} });
    expect(ctx.camera).toEqual({ eye: [-1.2, 1.6, 2.4], target: [0.5, 1.2, -0.5], fov: 45 });
    expect(ctx.actors['夏朋捷']).toBeDefined();
  });

  it('loadEnv 变换 options 原样记录；后写覆盖', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers,
      "startScene('s');\nloadEnv('维多利亚客厅', {x: 1, y: 0, z: -2, rotationY: 90, scale: 1.2});\nloadEnv('/assets/scenes/other.glb');",
      '分镜1');
    expect(ctx.env).toEqual({ key: '/assets/scenes/other.glb', options: {} });
  });

  it('startScene 清空环境（序列隔离，与预览侧重放语义一致）', () => {
    const { createRecorderContext, runRecorderCode } = window.__dsFromSbInternals;
    const { ctx, helpers } = createRecorderContext();
    runRecorderCode(ctx, helpers, "startScene('s');\nloadEnv('甲');", '分镜1');
    expect(ctx.env).not.toBeNull();
    runRecorderCode(ctx, helpers, "startScene('t');\nmakeActor('甲', 0, 0);", '分镜2');
    expect(ctx.env).toBeNull();
  });

  it('buildGlbEnvironment：rotationY→yaw、位移/缩放留 options', () => {
    const { buildGlbEnvironment } = window.__dsFromSbInternals;
    expect(buildGlbEnvironment(null)).toBeNull();
    expect(buildGlbEnvironment({ key: '', options: {} })).toBeNull();
    expect(buildGlbEnvironment({ key: '夏朋捷府邸门厅', options: {} })).toEqual({
      type: 'glb', name: '夏朋捷府邸门厅', yaw: 0,
    });
    expect(buildGlbEnvironment({ key: '维多利亚客厅', options: { x: 1.234, y: 0, z: -2, rotationY: 90, scale: 1.26 } })).toEqual({
      type: 'glb', name: '维多利亚客厅', yaw: 90,
      options: { x: 1.23, y: 0, z: -2, scale: 1.26 },
    });
    // 零位移不落 options；scale=1 不落
    expect(buildGlbEnvironment({ key: 'k', options: { x: 0, y: 0, z: 0, scale: 1 } })).toEqual({
      type: 'glb', name: 'k', yaw: 0,
    });
  });

  it('buildDirectorData：环境进 directorData.environment；无 loadEnv 为 null', () => {
    const { createRecorderContext, runRecorderCode, buildDirectorData } = window.__dsFromSbInternals;
    const plain = createRecorderContext();
    runRecorderCode(plain.ctx, plain.helpers,
      "startScene('s');\nmakeActor('甲', 0, 0);\nsetCamera(0, 1.5, 4, 0, 1, 0, 50);", '分镜1');
    expect(buildDirectorData(plain).environment).toBeNull();

    const rec = createRecorderContext();
    runRecorderCode(rec.ctx, rec.helpers,
      "startScene('s');\nloadEnv('贝克街221B卧室', {rotationY: 45});\nmakeActor('华生', 0.4, 0.2);\nsetCamera(-1, 1.6, 2, 0.4, 1.2, 0.2, 40);", '分镜1');
    const data = buildDirectorData(rec);
    expect(data.environment).toEqual({ type: 'glb', name: '贝克街221B卧室', yaw: 45 });
    expect(data.version).toBe(2);
    expect(data.puppets).toHaveLength(1);
  });
});

describe('导演台编辑器：GLB 环境接线（源码断言）', () => {
  it('setupEnvironment 分发 GLB / 全景两类型', () => {
    expect(editorSrc).toContain("if (env && env.type === 'glb') return this.setupGlbEnvironment(env);");
  });

  it('setupGlbEnvironment：dynamic import 复用 spatial_env_glb.js 加载契约', () => {
    expect(editorSrc).toContain("import('/js/storyboard/spatial_env_glb.js')");
    expect(editorSrc).toContain('mod.resolveEnvUrl(key)');
    expect(editorSrc).toContain('mod.loadEnvGLB(window.THREE, url)');
    // 异步完成校验 _envGlbKey（加载期间被顶替/移除则丢弃）
    expect(editorSrc).toContain('if (self._envGlbKey !== key) return;');
  });

  it('GLB clone 共享模板缓存：移除只摘节点不 dispose', () => {
    const idx = editorSrc.indexOf('DirectorEditor.prototype.removeEnvironment = function');
    expect(idx).toBeGreaterThan(-1);
    const block = editorSrc.slice(idx, idx + 700);
    expect(block).toContain('this.scene.remove(this.envGlb);');
    expect(block).toContain('this.envGlb = null;');
    expect(block).toContain('禁止 dispose');
    expect(block).not.toContain('this.envGlb.geometry.dispose');
  });

  it('序列化：hasEnvData 双口径 + serializeEnvironment GLB 分支', () => {
    expect(editorSrc).toContain('environment: serializeEnvironment(env),');
    expect(editorSrc).toContain("return !!(env && (env.url || (env.type === 'glb' && String(env.name || '').trim())));");
    expect(editorSrc).toContain("type: 'glb',");
    // GLB 分支不落全景专用字段（地平线/智能对齐）
    const idx = editorSrc.indexOf('function serializeEnvironment');
    const glbBlock = editorSrc.slice(idx, editorSrc.indexOf('return out;', idx));
    expect(glbBlock).toContain("out.options = out.options || {};");
    expect(glbBlock).not.toContain('horizonY');
    expect(glbBlock).not.toContain('autoFitDone');
  });

  it('旋转滑杆作用于环境根节点（applyEnvGlbTransforms 双入口接线）', () => {
    expect(editorSrc).toContain('DirectorEditor.prototype.applyEnvGlbTransforms = function');
    expect(editorSrc).toContain('this.envGlb.rotation.y = deg2rad(');
    // yaw 滑杆与数字框两处 input/change 处理都调用
    const count = editorSrc.split('self.applyEnvGlbTransforms();').length - 1;
    expect(count).toBeGreaterThanOrEqual(3); // 2 滑杆 + setup 装配
  });

  it('地面/网格与全景同规则（GLB 房间自带地面）', () => {
    expect(editorSrc).toContain('var hasEnv = !!this.envSphere || !!this.envGlb;');
  });

  it('面板：GLB 分支无地平线/智能对齐/刷新，移除按钮保留', () => {
    expect(editorSrc).toContain("env && env.type === 'glb'");
    expect(editorSrc).toContain('🏠 GLB 环境 · ');
    expect(editorSrc).toContain("'🏠 GLB 环境加载中…'");
    expect(editorSrc).toContain("env && env.type === 'glb' ? '已移除 GLB 环境' : '已移除全景环境'");
  });

  it('打开/撤销/外部同步三入口都认 GLB 环境', () => {
    expect(editorSrc).toContain('if (hasEnvData(d && d.environment)) {');
    expect(editorSrc).toContain('if (snap.environment && snap.environment.type === \'glb\') {');
    expect(editorSrc).toContain('if (env) ed.setupEnvironment(env);');
  });

  it('节点壳环境徽标：GLB 场景名即可显示', () => {
    expect(nodeSrc).toContain("env.type === 'glb' && env.name");
  });
});

describe('i18n 键', () => {
  it('zh-CN / en 都有导演台 GLB 环境迁移提示', () => {
    const zh = readSource('web/i18n/locales/zh-CN/video_workflow.json');
    const en = readSource('web/i18n/locales/en/video_workflow.json');
    expect(zh).toContain('"director_stage_from_sb_env"');
    expect(en).toContain('"director_stage_from_sb_env"');
    expect(fromSbSrc).toContain("tr('director_stage_from_sb_env'");
  });
});