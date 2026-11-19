/**
 * Manny 人台（manny_mannequin.glb）真实资产 × 真实 three r128 GLTFLoader 集成测试。
 *
 * 不做假骨架：Node 里直接解析仓库内的 GLB（贴图解码走 shim 占位），提取导演台
 * PUPPET_GEOMETRY 块跑真 buildGlbPuppetRig，验证交接文档的实测结论固化成回归：
 * - GLTFLoader r128 加载后 Manny 骨骼名原样保留（80 骨，含 head_0/pelvis_78）；
 * - 模型原生面向 +Z（无需 -90° 旋正）、rest 为 A-pose（立正旋臂后肘低于肩）；
 * - 保留贴图 + 克隆材质换色、蒙皮开关、共享 geometry 不复制；
 * - 16 关节组全部创建、head_0 attach 到头部关节组；
 * - 头部无附加网格（用户否决五官小件，保持 Manny 原生五官）；
 * - 归一化 1.75m、脚底贴地、无 NaN 矩阵；双人偶材质独立、几何共享。
 */

import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

// GLTFLoader 的贴图解码 shim（Node 无图片解码且 vitest 下 fetch 不支持 blob:）：
// createImageBitmap 存在会让 GLTFLoader 选择 ImageBitmapLoader 分支，再桩掉其
// load() 让贴图以占位位图通过——本测试只验证骨骼/蒙皮/材质链路，material.map
// 是否挂上由属性断言覆盖。
globalThis.self = globalThis;
if (typeof globalThis.createImageBitmap !== 'function') {
  globalThis.createImageBitmap = async () => ({ width: 2, height: 2, close() {} });
}
// GLTFLoader 给内嵌贴图建 blob: URL 时会调用（URL 仅作传参，不再触发网络）
if (typeof URL.createObjectURL !== 'function') URL.createObjectURL = () => 'blob:fake';
if (typeof URL.revokeObjectURL !== 'function') URL.revokeObjectURL = () => {};

const root = path.resolve(import.meta.dirname, '../..');
const require = createRequire(import.meta.url);
const THREE = require(path.join(root, 'web/assets/vendor/three.min.js'));
// three-examples 的 UMD 包装引用裸全局 THREE（vitest 模块作用域下不会自动挂 global）
globalThis.THREE = THREE;
require(path.join(root, 'web/assets/vendor/three-examples/loaders/GLTFLoader.js'));
require(path.join(root, 'web/assets/vendor/three-examples/utils/SkeletonUtils.js'));
// 桩掉 ImageBitmapLoader.load 本体：绕过 blob: URL 的 fetch（Node/vitest 不支持），
// 任何贴图 URL 都直接回调占位位图。
THREE.ImageBitmapLoader.prototype.load = function (url, onLoad) {
  setTimeout(() => onLoad({ width: 2, height: 2, close() {} }), 0);
  return {};
};

const src = fs.readFileSync(path.join(root, 'web/js/director_stage_editor.js'), 'utf8');
const block = src.match(/\/\/ ==== PUPPET_GEOMETRY_BEGIN ====([\s\S]*?)\/\/ ==== PUPPET_GEOMETRY_END ====/)[1];

function extractConst(name) {
  const m = src.match(new RegExp(`var ${name} = \\{[\\s\\S]*?\\};`));
  expect(m, `${name} 定义存在`).not.toBeNull();
  return new Function(`${m[0]}; return ${name};`)();
}

/** 每个沙箱绑定一份 gltf 与状态机（buildGlbPuppetRig 读注入的 maleBaseMeshGltf 单例）。 */
function makeSandbox(gltf, state = 'ready') {
  return new Function('THREE', 'MALE_BASE_MESH_STATE', 'maleBaseMeshGltf', 'GLB_JOINT_BONES', 'GLB_JOINT_PARENTS',
    `${block}\nreturn { BODY_TYPES, buildPuppetRig, buildGlbPuppetRig };`)(
    THREE, state, gltf, extractConst('GLB_JOINT_BONES'), extractConst('GLB_JOINT_PARENTS'));
}

function parseGlb() {
  const buf = fs.readFileSync(path.join(root, 'web/assets/puppet/manny_mannequin.glb'));
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  return new Promise((resolve, reject) => {
    new THREE.GLTFLoader().parse(ab, '', resolve, reject);
  });
}

const wpos = (o) => new THREE.Vector3().setFromMatrixPosition(o.matrixWorld);

describe('Manny GLB 真实资产集成（r128 GLTFLoader + buildGlbPuppetRig）', () => {
  it('资产可解析：80 骨、骨骼名原样保留、原生 +Z 面向、A-pose rest', async () => {
    const gltf = await parseGlb();
    expect(gltf.scene).toBeDefined();
    const names = [];
    let skinned = null;
    gltf.scene.traverse((o) => { if (o.isBone) names.push(o.name); if (o.isSkinnedMesh) skinned = o; });
    expect(names).toHaveLength(80);
    for (const n of ['head_0', 'pelvis_78', 'neck_01_2', 'spine_01_61', 'spine_03_59',
      'upperarm_l_28', 'upperarm_r_55', 'lowerarm_l_25', 'lowerarm_r_52',
      'hand_l_24', 'hand_r_51', 'thigh_l_77', 'thigh_r_69', 'calf_l_74', 'calf_r_66',
      'foot_l_71', 'foot_r_63']) {
      expect(names).toContain(n);
    }
    expect(skinned).not.toBeNull();
    expect(skinned.skeleton.bones).toHaveLength(80);
    // 1 段 TPose 动画（rest 是 A-pose，该 clip 把四肢驱动到 T-pose；项目不播动画）
    expect(gltf.animations.map((a) => a.name)).toEqual(['TPose']);
    gltf.scene.updateMatrixWorld(true);
    // 原生面向 +Z：左脚趾骨（foot→ball）方向 ≈ +Z
    const foot = skinned.skeleton.bones.find((b) => b.name === 'foot_l_71');
    const ball = skinned.skeleton.bones.find((b) => b.name === 'ball_l_70');
    const toe = wpos(ball).sub(wpos(foot)).normalize();
    expect(toe.z).toBeGreaterThan(0.8);
    // A-pose：左上臂方向明显下垂（非 T-pose 的纯 ±X）
    const ua = skinned.skeleton.bones.find((b) => b.name === 'upperarm_l_28');
    const la = skinned.skeleton.bones.find((b) => b.name === 'lowerarm_l_25');
    const armDir = wpos(la).sub(wpos(ua)).normalize();
    expect(armDir.y).toBeLessThan(-0.6);
  }, 60000);

  it('buildGlbPuppetRig：16 关节组 + head_0 attach + 立正 + 贴图材质', async () => {
    const gltf = await parseGlb();
    const geoms = makeSandbox(gltf);
    const rig = geoms.buildGlbPuppetRig('#34c38f', geoms.BODY_TYPES.man);
    rig.root.updateMatrixWorld(true);

    // 16 个关节组全部就位（含 head，走 GLB_JOINT_BONES.head = head_0）
    expect(Object.keys(rig.joints).sort()).toEqual([
      'ankleL', 'ankleR', 'chest', 'elbowL', 'elbowR', 'head', 'hipL', 'hipR',
      'kneeL', 'kneeR', 'neck', 'shoulderL', 'shoulderR', 'spine', 'wristL', 'wristR',
    ].sort());

    // head_0 已 attach 到头部关节组下（转头关节带动头骨）
    let headBone = null;
    rig.root.traverse((o) => { if (o.isBone && o.name === 'head_0') headBone = o; });
    expect(headBone).not.toBeNull();
    expect(headBone.parent).toBe(rig.joints.head);

    // 立正：肘低于肩、腕低于肘、左腕微外张（A-pose 起始的最小旋转结果）
    const shY = wpos(rig.joints.shoulderL).y;
    const elY = wpos(rig.joints.elbowL).y;
    const wr = wpos(rig.joints.wristL);
    expect(elY).toBeLessThan(shY - 0.05);
    expect(wr.y).toBeLessThan(elY - 0.05);
    expect(wr.x).toBeGreaterThan(0.02);

    // 贴图保留 + 克隆材质换色 + 蒙皮开关；模板材质不被污染
    const skinned = rig.bodyMeshes[0];
    let templateSkinned = null;
    gltf.scene.traverse((o) => { if (o.isSkinnedMesh) templateSkinned = o; });
    expect(skinned.material.map).toBeTruthy();
    expect(skinned.material).not.toBe(templateSkinned.material);
    expect(skinned.material.skinning).toBe(true);
    // 换色 tint 生效（convertSRGBToLinear 后不再是模板白色的任意默认色）
    expect(skinned.material.color.getHex()).not.toBe(0xffffff);
    // 共享 geometry：不再做独立副本（dispose 走 _sharedTemplateGeometry 豁免）
    expect(skinned.geometry).toBe(templateSkinned.geometry);
    expect(skinned.userData._sharedTemplateGeometry).toBe(true);

    // 归一化：身高 1.75m、脚底贴地、面向 +Z（脸/胸在前方）
    const bbox = new THREE.Box3().setFromObject(rig.root);
    expect(bbox.max.y).toBeGreaterThan(1.68);
    expect(bbox.max.y).toBeLessThan(1.80);
    expect(bbox.min.y).toBeGreaterThan(-0.02);
    expect(bbox.min.y).toBeLessThan(0.05);
    const container = rig.root.children[0];
    expect(container.rotation.y).toBe(0);
    expect(bbox.max.z).toBeGreaterThan(0.08);

    // 头部保持 Manny 原生五官：head_0 下不允许挂任何附加网格
    const attachedMeshes = headBone.children.filter((o) => o.isMesh);
    expect(attachedMeshes).toHaveLength(0);

    // 全树矩阵无 NaN（历史坑：骨骼手术 NaN 会静默炸黑整个 WebGL 帧）
    rig.root.traverse((o) => {
      for (const v of o.matrixWorld.elements) expect(Number.isFinite(v)).toBe(true);
    });

    // 双人偶：材质独立（换色互不影响）、几何共享（模板不可被销毁）
    const rig2 = geoms.buildGlbPuppetRig('#f76f5e', geoms.BODY_TYPES.man);
    expect(rig2.materials[0]).not.toBe(rig.materials[0]);
    expect(rig2.bodyMeshes[0].geometry).toBe(rig.bodyMeshes[0].geometry);
    expect(rig2.materials[0].color.getHex()).not.toBe(rig.materials[0].color.getHex());
  }, 60000);

  it('程序化回退路径不受影响（GLB 未就绪时 buildPuppetRig 走程序化人偶）', async () => {
    const geoms = makeSandbox(null, 'idle');
    const rig = geoms.buildPuppetRig('#34c38f', 'man');
    expect(rig.bodyType).toBe('man');
    let hasSkinned = false;
    rig.root.traverse((o) => { if (o.isSkinnedMesh) hasSkinned = true; });
    expect(hasSkinned).toBe(false);
  }, 60000);
});
