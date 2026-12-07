/**
 * mannequin_landmarks.json × 现役 Manny GLB 实测回归与生成器。
 *
 * 旧 JSON 是按已下线的 male_base_mesh.glb 手工测量的（无头骨、头颈权重在
 * spine005），与现役 web/assets/puppet/manny_mannequin.glb（UE5 Manny，
 * 有 head_0 头骨）不一致。本测试复用真实 r128 GLTFLoader 解析仓库内 GLB、
 * 跑生产 buildGlbMannequin / swingHoldArm（spatial_mannequin_glb.js），
 * 用同一测量函数产出 stand/crouch 的 hip/head/knee/foot/hand/raised hand：
 * - 默认：逐字段比对 enterprise/services/storyboard_spatial/mannequin_landmarks.json
 *   （三位小数），不一致即失败——换模型/改骨骼角度后必须重新生成；
 *   该 JSON 已随 3D 商业实现迁入 enterprise 包（2026-12-05）：社区检出/CI 没有
 *   enterprise 目录时本用例自动跳过（回归用例不读 JSON，仍然执行）；
 * - WRITE_MANNEQUIN_LANDMARKS=1：用同一测量函数重写 JSON（生成器模式）：
 *   WRITE_MANNEQUIN_LANDMARKS=1 npx vitest run web/tests/spatial_mannequin_landmarks.test.js
 * 另含一条独立已知前伸回归（不读 JSON）：持握扬起手必须落在体前 +Z、
 * 腰胸高度、左右侧符号正确，且前伸量明显大于垂臂。
 */

import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

// GLTFLoader 的贴图解码 shim（与 manny_glb_rig.test.js 相同：Node 无图片解码，
// 贴图以占位位图通过——本测试只读骨骼矩阵，不读像素）
globalThis.self = globalThis;
if (typeof globalThis.createImageBitmap !== 'function') {
  globalThis.createImageBitmap = async () => ({ width: 2, height: 2, close() {} });
}
if (typeof URL.createObjectURL !== 'function') URL.createObjectURL = () => 'blob:fake';
if (typeof URL.revokeObjectURL !== 'function') URL.revokeObjectURL = () => {};

const root = path.resolve(import.meta.dirname, '../..');
const require = createRequire(import.meta.url);
const THREE = require(path.join(root, 'web/assets/vendor/three.min.js'));
// three-examples 的 UMD 包装引用裸全局 THREE（vitest 模块作用域下不会自动挂 global）
globalThis.THREE = THREE;
require(path.join(root, 'web/assets/vendor/three-examples/loaders/GLTFLoader.js'));
require(path.join(root, 'web/assets/vendor/three-examples/utils/SkeletonUtils.js'));
// 桩掉 ImageBitmapLoader.load 本体：绕过 blob: URL 的 fetch（Node/vitest 不支持）
THREE.ImageBitmapLoader.prototype.load = function (url, onLoad) {
  setTimeout(() => onLoad({ width: 2, height: 2, close() {} }), 0);
  return {};
};

const { buildGlbMannequin, swingHoldArm } = await import('../js/storyboard/spatial_mannequin_glb.js');

// mannequin_landmarks.json 已随 3D 商业实现迁入 enterprise 包（2026-12-05）：
// 社区检出/CI 没有 enterprise 目录时跳过 JSON 比对用例（ENOENT 会让 CI 全红），
// 显式 WRITE=1（生成器模式）时不跳过。
const LANDMARKS_PATH = path.join(root, 'enterprise/services/storyboard_spatial/mannequin_landmarks.json');
const WRITE = process.env.WRITE_MANNEQUIN_LANDMARKS === '1';
const RUN_JSON_TEST = WRITE || fs.existsSync(LANDMARKS_PATH);

// 测量骨位（Manny 骨骼名，与 spatial_mannequin_glb.MANNY_BONES 同源）：
// 髋=pelvis、头=head_0、膝=小腿骨顶端（calf 骨位置即膝关节）、脚=foot、手=hand。
const MEASURE_BONES = {
  hip: 'pelvis_78',
  head: 'head_0',
  knee_left: 'calf_l_74',
  knee_right: 'calf_r_66',
  foot_left: 'foot_l_71',
  foot_right: 'foot_r_63',
  hand_left: 'hand_l_24',
  hand_right: 'hand_r_51',
};

function parseGlb() {
  const buf = fs.readFileSync(path.join(root, 'web/assets/puppet/manny_mannequin.glb'));
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  return new Promise((resolve, reject) => {
    new THREE.GLTFLoader().parse(ab, '', resolve, reject);
  });
}

/** 骨骼世界坐标转人偶局部坐标（group 无 facing 时即 JSON 的局部口径）。 */
function boneLocal(group, boneName) {
  let bone = null;
  group.traverse((o) => { if (o.isBone && o.name === boneName) bone = o; });
  if (!bone) throw new Error(`manny_mannequin.glb 缺少骨骼 ${boneName}`);
  group.updateMatrixWorld(true);
  const world = new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld);
  return group.worldToLocal(world);
}

const round3 = (v) => {
  const r = Math.round(v * 1000) / 1000;
  return r === 0 ? 0 : r;   // 归一 -0（JSON 落盘为 0，读回 +0 与 -0 toEqual 不等）
};
const point3 = (v) => [round3(v.x), round3(v.y), round3(v.z)];

/**
 * 生产构建函数测量一套姿态的全部 landmarks（JSON 字段顺序即遍历顺序）：
 * 先量垂臂站姿/蹲姿八点，再双臂 swingHoldArm 扬臂量 raised hand
 * （与 three_collision._HOLD_HAND_LOCAL 的持握前伸手掌同语义）。
 */
function measurePose(template, pose) {
  const group = buildGlbMannequin(template, { pose });
  group.updateMatrixWorld(true);
  const points = {};
  for (const [key, boneName] of Object.entries(MEASURE_BONES)) {
    points[key] = point3(boneLocal(group, boneName));
  }
  swingHoldArm(THREE, group, 'left');
  swingHoldArm(THREE, group, 'right');
  group.updateMatrixWorld(true);
  points.hand_left_raised = point3(boneLocal(group, MEASURE_BONES.hand_left));
  points.hand_right_raised = point3(boneLocal(group, MEASURE_BONES.hand_right));
  return points;
}

const NOTE = 'Manny 人台（web/assets/puppet/manny_mannequin.glb），身高 1.75m，脚底 y=0。'
  + '局部坐标：+X 角色左侧，+Z 前方。蹲姿髋 -78°、膝 +88°、躯干 +18° 后，按脚骨与站姿脚骨的高度差贴地。'
  + '头取 head_0 头骨位置（Manny 原生骨骼，替代旧 male_base_mesh 的颈切蒙皮顶点中心）；'
  + '抬起手为 swingHoldArm 扬臂（上臂 -62°、前臂 +35°）后的手骨位置。'
  + '换模型或改骨骼角度后必须重新生成：'
  + 'WRITE_MANNEQUIN_LANDMARKS=1 npx vitest run web/tests/spatial_mannequin_landmarks.test.js';

function renderLandmarksJson(measured) {
  // 数组行内紧凑渲染（与历史文件版式一致，diff 可读；Python 端 json.loads 不敏感）
  const renderPose = (points) => Object.entries(points)
    .map(([key, value]) => `    ${JSON.stringify(key)}: [${value.join(', ')}]`)
    .join(',\n');
  return '{\n'
    + `  "note": ${JSON.stringify(NOTE)},\n`
    + `  "stand": {\n${renderPose(measured.stand)}\n  },\n`
    + `  "crouch": {\n${renderPose(measured.crouch)}\n  }\n`
    + '}\n';
}

describe('mannequin_landmarks.json × 现役 Manny GLB（真实 r128 GLTFLoader + 生产 buildGlbMannequin）', () => {
  it.skipIf(!RUN_JSON_TEST)('stand/crouch 全字段三位小数一致（WRITE_MANNEQUIN_LANDMARKS=1 时重写 JSON）', async () => {
    const gltf = await parseGlb();
    const template = { THREE, gltf };
    const measured = {
      stand: measurePose(template, ''),
      crouch: measurePose(template, 'crouch'),
    };
    if (WRITE) {
      fs.mkdirSync(path.dirname(LANDMARKS_PATH), { recursive: true });
      fs.writeFileSync(LANDMARKS_PATH, renderLandmarksJson(measured), 'utf8');
    }
    const onDisk = JSON.parse(fs.readFileSync(LANDMARKS_PATH, 'utf8'));
    for (const pose of ['stand', 'crouch']) {
      expect(Object.keys(onDisk[pose] || {}), `${pose} 字段集`).toEqual(Object.keys(measured[pose]));
      for (const [key, expected] of Object.entries(measured[pose])) {
        expect(onDisk[pose][key], `${pose}.${key}`).toEqual(expected);
      }
    }
  }, 60000);

  it('独立已知前伸回归：持握扬起手在体前 +Z 腰胸高度、左右符号正确', async () => {
    const gltf = await parseGlb();
    const template = { THREE, gltf };
    const stand = measurePose(template, '');
    for (const side of ['left', 'right']) {
      const raised = stand[`hand_${side}_raised`];
      const hanging = stand[`hand_${side}`];
      // 前伸：扬起手在体前（+Z）且明显超过垂臂位置
      expect(raised[2], `${side} 前伸量`).toBeGreaterThan(0.25);
      expect(raised[2]).toBeGreaterThan(hanging[2] + 0.2);
      // 高度落在腰~胸带（three_collision 站姿手臂带 [0.80,1.30] 同源）
      expect(raised[1], `${side} 扬起高度`).toBeGreaterThan(0.9);
      expect(raised[1]).toBeLessThan(1.4);
    }
    // 局部 +X 为角色左侧：左手 x 为正、右手 x 为负
    expect(stand.hand_left_raised[0]).toBeGreaterThan(0);
    expect(stand.hand_right_raised[0]).toBeLessThan(0);
    // 蹲姿扬起手同样前伸（坐/蹲持握判定输入）
    const crouch = measurePose(template, 'crouch');
    expect(crouch.hand_right_raised[2]).toBeGreaterThan(0.2);
    expect(crouch.hand_right_raised[1]).toBeLessThan(stand.hand_right_raised[1]);
  }, 60000);
});
