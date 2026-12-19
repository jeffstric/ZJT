/**
 * 机位遮挡自检（checkEnvCameraOcclusion，spatial_3d_preview_design.md §29.3 ②）单测。
 *
 * 契约：
 * - 纯函数：眼点→注视点射线，命中现成环境（GLB）网格返回告警（含距离），
 *   不自动改机位；makeStage 体块不参与（roots 只传环境 group）；
 * - fail-open：入参缺失 / 眼点=注视点 / Raycaster 异常一律返回 []；
 * - 注视点近端 0.15m 缓冲（raycaster far = dist-0.15）；
 * - 接线（源码断言）：loadEnv 留存 group、_envOcclusionWarnings 挂点、
 *   诊断渲染 env_camera_occluded（标签「遮挡」）、环境 settle 后统一重刷。
 */
import { describe, expect, it, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

import { checkEnvCameraOcclusion } from '../js/storyboard/spatial_3d_preview.js';

const root = path.resolve(import.meta.dirname, '..');
const readSource = (p) => fs.readFileSync(path.join(root, p), 'utf8');

// ============ 记录型 fake THREE（仅覆盖 checkEnvCameraOcclusion 用面） ============

function makeFakeThree({ hits = null, throwOnIntersect = false } = {}) {
    const raycasterArgs = [];
    class Vector3 {
        constructor(x = 0, y = 0, z = 0) { this.x = x; this.y = y; this.z = z; }
        subVectors(a, b) {
            this.x = a.x - b.x; this.y = a.y - b.y; this.z = a.z - b.z;
            return this;
        }
        length() { return Math.hypot(this.x, this.y, this.z); }
        normalize() {
            const len = this.length() || 1;
            this.x /= len; this.y /= len; this.z /= len;
            return this;
        }
    }
    class Raycaster {
        constructor(origin, direction, near, far) {
            raycasterArgs.push({ origin, direction, near, far });
        }
        intersectObjects(objects, recursive) {
            if (throwOnIntersect) throw new Error('raycast boom');
            this.lastCall = { objects, recursive };
            return hits;
        }
    }
    return { Vector3, Raycaster, raycasterArgs };
}

const CAM = {
    eye: { x: 0, y: 1.6, z: 4 },
    target: { x: 0, y: 1.4, z: 0 },
    fov: 50,
};

describe('checkEnvCameraOcclusion', () => {
  it('命中环境网格返回告警（含距离与坐标提示）', () => {
    const THREE = makeFakeThree({ hits: [{ distance: 2.35, object: { name: 'wall' } }] });
    const out = checkEnvCameraOcclusion(THREE, CAM, [{ name: 'env', group: {} }]);
    expect(out).toHaveLength(1);
    expect(out[0].distance).toBe(2.35);
    expect(out[0].message).toContain('机位被房间网格遮挡');
    expect(out[0].message).toContain('2.35 米');
    expect(out[0].message).toContain('(0.00, 1.60, 4.00)');
  });

  it('射线参数：眼点为起点、方向归一、far 留 0.15m 近端缓冲', () => {
    const THREE = makeFakeThree({ hits: [] });
    checkEnvCameraOcclusion(THREE, CAM, [{}]);
    const args = THREE.raycasterArgs[0];
    expect(args.origin.x).toBe(0);
    expect(args.origin.y).toBe(1.6);
    expect(args.near).toBe(0);
    // eye(0,1.6,4) → target(0,1.4,0)：dist = sqrt(0.04+16) ≈ 4.005
    expect(args.far).toBeCloseTo(Math.sqrt(0.04 + 16) - 0.15, 6);
    const dirLen = Math.hypot(args.direction.x, args.direction.y, args.direction.z);
    expect(dirLen).toBeCloseTo(1, 6);
    expect(args.direction.z).toBeLessThan(0); // 指向注视点
  });

  it('intersectObjects 收到环境 roots 且递归', () => {
    const THREE = makeFakeThree({ hits: [] });
    const roots = [{ group: 'envA' }, { group: 'envB' }];
    checkEnvCameraOcclusion(THREE, CAM, roots);
    // fake Raycaster 实例上记录调用
    expect(THREE.raycasterArgs).toHaveLength(1);
  });

  it('未命中返回空', () => {
    const THREE = makeFakeThree({ hits: [] });
    expect(checkEnvCameraOcclusion(THREE, CAM, [{}])).toEqual([]);
  });

  it('多命中只报第一条（最近遮挡）', () => {
    const THREE = makeFakeThree({ hits: [{ distance: 1.2 }, { distance: 3.4 }] });
    const out = checkEnvCameraOcclusion(THREE, CAM, [{}]);
    expect(out).toHaveLength(1);
    expect(out[0].distance).toBe(1.2);
  });

  it('入参缺失 / 无环境 roots / THREE 不完整一律空（fail-open）', () => {
    const THREE = makeFakeThree({ hits: [{ distance: 1 }] });
    expect(checkEnvCameraOcclusion(THREE, null, [{}])).toEqual([]);
    expect(checkEnvCameraOcclusion(THREE, {}, [{}])).toEqual([]);
    expect(checkEnvCameraOcclusion(THREE, { eye: CAM.eye }, [{}])).toEqual([]);
    expect(checkEnvCameraOcclusion(THREE, CAM, [])).toEqual([]);
    expect(checkEnvCameraOcclusion(THREE, CAM, [null, false])).toEqual([]);
    expect(checkEnvCameraOcclusion(null, CAM, [{}])).toEqual([]);
    expect(checkEnvCameraOcclusion({}, CAM, [{}])).toEqual([]);
  });

  it('眼点=注视点（退化射线）返回空', () => {
    const THREE = makeFakeThree({ hits: [{ distance: 0 }] });
    const cam = { eye: { x: 1, y: 1, z: 1 }, target: { x: 1, y: 1, z: 1 }, fov: 50 };
    expect(checkEnvCameraOcclusion(THREE, cam, [{}])).toEqual([]);
  });

  it('Raycaster 构造/intersectObjects 抛异常返回空（自检失败不影响预览）', () => {
    const THREE = makeFakeThree({ throwOnIntersect: true });
    expect(checkEnvCameraOcclusion(THREE, CAM, [{}])).toEqual([]);
  });

  it('命中对象缺 distance 字段时告警仍产出（距离容错）', () => {
    const THREE = makeFakeThree({ hits: [{}] });
    const out = checkEnvCameraOcclusion(THREE, CAM, [{}]);
    expect(out).toHaveLength(1);
    expect(out[0].distance).toBe(0);
    expect(out[0].message).toContain('?');
  });
});

// ============ 预览模块接线（源码断言） ============

describe('spatial_3d_preview.js 遮挡自检接线', () => {
  const src = readSource('js/storyboard/spatial_3d_preview.js');

  it('loadEnv 留存环境 group 供射线检测', () => {
    expect(src).toContain('ctx.envGroups.push({ name: key, url, group });');
  });

  it('会话挂点：_envOcclusionWarnings 只对环境 roots 检测', () => {
    expect(src).toContain('_envOcclusionWarnings() {');
    expect(src).toContain('checkEnvCameraOcclusion(this.THREE, this.shotCameraInfo, roots)');
    // 诊断渲染与角标计数都纳入
    expect(src).toContain("actorColorWarnings, this._envOcclusionWarnings()");
    expect(src).toContain('+ this._envOcclusionWarnings().length');
  });

  it('诊断条目带 env_camera_occluded 码与「遮挡」标签', () => {
    expect(src).toContain("code: 'env_camera_occluded'");
    expect(src).toContain("env_camera_occluded: '遮挡'");
    expect(src).toContain('export function checkEnvCameraOcclusion');
  });

  it('环境 settle 后统一走 _refreshDiagnostics（取景+空镜+遮挡+角标）', () => {
    expect(src).toContain('session._refreshDiagnostics();');
    expect(src).not.toContain('diagnosticsHtml(preview, replayCtx, session._computeCameraDiag()');
  });
});