/**
 * 分镜 3D 空间预览的 GLB 人偶（与工作流导演台同款形象）。
 *
 * 导演台（director_stage_editor.js buildGlbPuppetRig）用 manny_mannequin.glb
 * （UE5 Manny 人台，CC-BY 4.0 © sketchpunk）蒙皮人台替换了程序化人偶；
 * 本模块把同一形象移植到故事板 3D 预览：
 * SkeletonUtils.clone 共享模板 → 克隆贴图材质按角色色 tint（r128 需显式 skinning）→
 * 归一化（模型原生面向 +Z、身高 1.75m、脚底贴地、水平居中）→ 上臂从 A-pose 旋成
 * 立正垂臂（与导演台同一目标向量）。头部保持 Manny 原生浅浮雕五官，不附加小件。
 * 预览人偶是纯静态站姿（可选蹲姿），不需要导演台的关节组重挂。
 *
 * 模板加载幂等且自管理依赖脚本（three.min.js → GLTFLoader/SkeletonUtils
 * → GLB），失败返回 null，调用方回退程序化人偶（buildMannequin）。
 *
 * dispose 契约：克隆实例共享模板 geometry 与贴图（userData.isGlbMannequin 标记），
 * 销毁时只 dispose 每偶独立的材质，禁止 dispose 共享 geometry/贴图。
 */
import { loadThree } from './spatial_3d_preview.js';

const GLB_URL = '/assets/puppet/manny_mannequin.glb';
const GLTF_LOADER_SRC = `/assets/vendor/three-examples/loaders/GLTFLoader.js${window.__STATIC_VERSION ? `?v=${window.__STATIC_VERSION}` : ''}`;
const SKELETON_UTILS_SRC = `/assets/vendor/three-examples/utils/SkeletonUtils.js${window.__STATIC_VERSION ? `?v=${window.__STATIC_VERSION}` : ''}`;

// 与导演台 buildGlbPuppetRig 一致：身高 1.75m，标签挂在头顶上方
export const GLB_MANNEQUIN_HEIGHT = 1.75;
export const GLB_MANNEQUIN_LABEL_Y = GLB_MANNEQUIN_HEIGHT + 0.12;
// 导演台立正姿态的目标方向：垂直向下微外张（面向 +Z 时左臂外侧为 +X）
const ARM_TARGET_Z_OUT = 0.07;

// Manny 骨骼名（UE 命名；左右后缀数字不对称——upperarm_l_28 vs upperarm_r_55——
// 禁止后缀拼接，必须显式映射。GLTFLoader r128 加载后原样保留，已实测核验。
// 导演台 GLB_JOINT_BONES 是同一份映射的 16 关节超集，改动需双边同步）
const MANNY_BONES = {
    head: 'head_0',
    upperArmL: 'upperarm_l_28', upperArmR: 'upperarm_r_55',
    lowerArmL: 'lowerarm_l_25', lowerArmR: 'lowerarm_r_52',
    handL: 'hand_l_24', handR: 'hand_r_51',
    footL: 'foot_l_71', footR: 'foot_r_63',
    thighL: 'thigh_l_77', thighR: 'thigh_r_69',
    calfL: 'calf_l_74', calfR: 'calf_r_66',
    spine1: 'spine_01_61',
};

// ============ 模板加载（幂等单例） ============

let templatePromise = null;
let readyTemplate = null;   // 就绪后同步可读（沙箱 makeActor 无法 await）

/**
 * 同步获取已就绪模板；未就绪/失败返回 null。
 * 必须先调用过 ensureMannequinTemplate()（弹窗/快照链路入口都会调）。
 */
export function getReadyMannequinTemplate() {
    return readyTemplate;
}

function injectScript(src) {
    return new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = src;
        script.onload = () => resolve();
        script.onerror = () => reject(new Error(`脚本加载失败: ${src}`));
        document.head.appendChild(script);
    });
}

async function loadTemplateOnce() {
    try {
        const THREE = await loadThree();
        if (!window.THREE.GLTFLoader) await injectScript(GLTF_LOADER_SRC);
        if (!window.THREE.SkeletonUtils) await injectScript(SKELETON_UTILS_SRC);
        if (!window.THREE.GLTFLoader || !window.THREE.SkeletonUtils) return null;
        const gltf = await new Promise((resolve, reject) => {
            new window.THREE.GLTFLoader().load(GLB_URL, resolve, undefined, reject);
        });
        if (!gltf || !gltf.scene) return null;
        readyTemplate = { THREE, gltf };
        return readyTemplate;
    } catch (error) {
        console.warn('[spatial-mannequin] GLB 人偶模板加载失败，回退程序化人偶:', error);
        return null;
    }
}

/**
 * 确保人偶模板就绪，返回 { THREE, gltf }；任何一环失败返回 null
 * （调用方回退程序化人偶，不阻塞预览）。多次调用共享同一次加载；
 * 失败后允许下次调用重新加载（临时文件缺失等场景可自愈）。
 */
export function ensureMannequinTemplate() {
    if (!templatePromise) {
        templatePromise = loadTemplateOnce().then((result) => {
            // 失败（null）不永久缓存：清空单例让下一次调用重试
            if (!result) templatePromise = null;
            return result;
        });
    }
    return templatePromise;
}

// ============ 人偶构建（静态立正） ============

/**
 * 用 GLB 模板构建一个静态立正人偶 Group。
 * 返回带 userData.isGlbMannequin=true 的 Group（脚底 y=0，label 挂头顶上方）。
 * 模板未就绪时抛错（调用方负责回退）。
 */
export function buildGlbMannequin(template, { color = 0x4f8ef7, name = '', facing = 0, makeLabel = null, pose = '' } = {}) {
    const { THREE, gltf } = template;
    if (!THREE.SkeletonUtils || !gltf.scene) throw new Error('GLB 人偶模板不完整');

    const model = THREE.SkeletonUtils.clone(gltf.scene);
    model.updateMatrixWorld(true);
    let skinned = null;
    model.traverse((o) => { if (o.isSkinnedMesh) skinned = o; });
    if (!skinned) throw new Error('manny_mannequin.glb 缺少 SkinnedMesh');
    // 保留 Manny 贴图：克隆模板材质避免跨人偶共享染色，color 乘贴图实现角色区分。
    // r128 当前预览/截图渲染器保持默认 Linear 输出，且其他材质直接使用 sRGB 色值；
    // 这里不得额外 convertSRGBToLinear()，否则蓝/天蓝会被压成相近深蓝。
    const mat = skinned.material.clone();
    mat.color = new THREE.Color(color);
    mat.skinning = true;
    mat.envMapIntensity = 0.65;   // 与导演台树脂材质的环境反射强度一致
    skinned.material = mat;
    skinned.frustumCulled = false;
    skinned.castShadow = true;
    skinned.receiveShadow = true;

    // —— 归一化：模型原生面向 +Z（左臂 +X 侧，实测左脚趾骨 ≈ +Z）、1.75m、脚底贴地、水平居中 ——
    const container = new THREE.Group();
    container.add(model);
    const b1 = new THREE.Box3().setFromObject(container);
    const rawH = b1.max.y - b1.min.y;
    const s = GLB_MANNEQUIN_HEIGHT / rawH;
    container.scale.set(s, s, s);
    container.updateMatrixWorld(true);
    const b2 = new THREE.Box3().setFromObject(container);
    container.position.set(
        -(b2.min.x + b2.max.x) / 2,
        -b2.min.y,
        -(b2.min.z + b2.max.z) / 2,
    );
    // position.set 后整树 matrixWorld 已过期：立正旋臂要读 forearm.matrixWorld
    // 算方向向量，必须先刷新（否则用上一步缩放前/平移前的旧矩阵）
    container.updateMatrixWorld(true);

    const findBone = (boneName) => {
        let found = null;
        model.traverse((o) => { if (o.isBone && o.name === boneName) found = o; });
        return found;
    };
    // —— 立正姿态：上臂从 A-pose（下垂约 55°）旋到体侧下垂（与导演台同一目标向量与算法） ——
    // Manny 骨骼名左右不对称，必须显式映射（MANNY_BONES），不能后缀拼接。
    for (const [armName, outSign] of [[MANNY_BONES.upperArmL, 1], [MANNY_BONES.upperArmR, -1]]) {
        const ua = findBone(armName);
        if (!ua) continue;
        ua.updateWorldMatrix(true, false);
        const pivot = new THREE.Vector3().setFromMatrixPosition(ua.matrixWorld);
        const forearm = ua.children[0];   // Manny 上臂首子即 lowerarm（twist 骨排在后面，已实测）
        if (!forearm) continue;
        const dir = new THREE.Vector3().setFromMatrixPosition(forearm.matrixWorld).sub(pivot).normalize();
        const target = new THREE.Vector3(0, -1, ARM_TARGET_Z_OUT * outSign).normalize();
        const axis = new THREE.Vector3().crossVectors(dir, target);
        const axisLen = axis.length();
        const angle = Math.atan2(axisLen, dir.dot(target));
        if (axisLen > 1e-6 && angle > 1e-4) {
            axis.normalize();
            const world = new THREE.Matrix4()
                .makeTranslation(pivot.x, pivot.y, pivot.z)
                .multiply(new THREE.Matrix4().makeRotationAxis(axis, angle))
                .multiply(new THREE.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z))
                .multiply(ua.matrixWorld);
            const local = new THREE.Matrix4().copy(ua.parent.matrixWorld).invert().multiply(world);
            local.decompose(ua.position, ua.quaternion, ua.scale);
        }
    }

    const lowestFootBoneY = () => {
        let lowest = null;
        container.updateMatrixWorld(true);
        for (const footName of [MANNY_BONES.footL, MANNY_BONES.footR]) {
            const bone = findBone(footName);
            if (!bone) continue;
            bone.updateWorldMatrix(true, false);
            const y = new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld).y;
            if (lowest === null || y < lowest) lowest = y;
        }
        return lowest;
    };
    const standingFootY = lowestFootBoneY();

    // —— 蹲/坐预设：大腿前抬 + 小腿折回（与立正姿势同款 pivot 旋转法）——
    // pose='蹲'/'crouch' 或 '坐'/'sit' 时应用；随后整体重新贴地（脚底 y=0）。
    const poseKey = (pose === '蹲' || pose === '蹲姿' || pose === 'crouch')
        ? 'crouch'
        : (pose === '坐' || pose === '坐姿' || pose === 'sit' ? 'sit' : '');
    if (poseKey) {
        const isSit = poseKey === 'sit';
        const hipAngle = (isSit ? -88 : -78) * Math.PI / 180;   // 大腿前抬（坐姿接近水平）
        const kneeAngle = (isSit ? 92 : 88) * Math.PI / 180;    // 小腿折回
        const spineAngle = (isSit ? 4 : 18) * Math.PI / 180;    // 蹲姿躯干前倾更多
        const rotateBoneAtPivot = (boneName, angle) => {
            const bone = findBone(boneName);
            if (!bone) return false;
            bone.updateWorldMatrix(true, false);
            const pivot = new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld);
            const axis = new THREE.Vector3(1, 0, 0); // 世界 X 轴（模型面向 +Z）
            const world = new THREE.Matrix4()
                .makeTranslation(pivot.x, pivot.y, pivot.z)
                .multiply(new THREE.Matrix4().makeRotationAxis(axis, angle))
                .multiply(new THREE.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z))
                .multiply(bone.matrixWorld);
            const local = new THREE.Matrix4().copy(bone.parent.matrixWorld).invert().multiply(world);
            local.decompose(bone.position, bone.quaternion, bone.scale);
            return true;
        };
        let applied = 0;
        for (const thighName of [MANNY_BONES.thighL, MANNY_BONES.thighR]) {
            if (rotateBoneAtPivot(thighName, hipAngle)) applied++;
        }
        for (const calfName of [MANNY_BONES.calfL, MANNY_BONES.calfR]) {
            if (rotateBoneAtPivot(calfName, kneeAngle)) applied++;
        }
        rotateBoneAtPivot(MANNY_BONES.spine1, spineAngle);
        container.updateMatrixWorld(true);
        // 蒙皮形变后 Box3 仍是站姿盒子，不能用来贴地。
        // 站姿已经把鞋底放在 y=0，脚骨离地就是鞋底厚度。蹲姿把脚骨降回同一高度。
        const crouchedFootY = lowestFootBoneY();
        if (standingFootY != null && crouchedFootY != null) {
            container.position.y -= crouchedFootY - standingFootY;
        } else {
            const b3 = new THREE.Box3().setFromObject(container);
            container.position.y -= b3.min.y;
        }
        if (applied === 0) {
            console.warn(`[mannequin] ${isSit ? '坐姿' : '蹲姿'}骨骼未命中（thigh/calf 缺失），回退站姿`);
        }
    }

    const group = new THREE.Group();
    group.add(container);
    group.rotation.y = (Number(facing) || 0) * Math.PI / 180;
    // 整棵子树打标记：预览销毁时 traverse 逐节点判断，共享模板 geometry/贴图
    // 一律不 dispose（只回收每偶独立克隆的材质）
    group.traverse((o) => { o.userData.isGlbMannequin = true; });
    group.userData.mannequinMaterial = mat;

    if (typeof makeLabel === 'function') {
        const label = makeLabel(name);
        if (label) {
            label.position.y = GLB_MANNEQUIN_LABEL_Y;
            group.add(label);
        }
    }
    group.userData.swingHoldArm = (hand) => swingHoldArm(THREE, group, hand);
    rememberHandLocal(THREE, group);
    return group;
}

/**
 * 把指定侧手臂从体侧摆到身前，供手持道具对到掌心。
 * 绕人偶自身的左轴（局部 +X）负向转：下垂的手臂朝角色前方（局部 +Z）抬起。
 * 构建期的蹲姿用的是世界 X，那时人偶还没套上 facing；这里必须用人偶自己的轴，
 * 否则 facing 不是 0 时手臂会朝世界前方而不是角色前方摆。
 */
export function swingHoldArm(THREE, actorGroup, hand) {
    if (!actorGroup || !actorGroup.userData || !actorGroup.userData.isGlbMannequin) return false;
    const which = hand === 'left' ? 'left' : 'right';
    const swung = actorGroup.userData.holdArmSwung || {};
    if (swung[which]) return true;
    // Manny 骨骼名左右不对称，用显式映射（MANNY_BONES），不能后缀拼接
    const armBones = which === 'left'
        ? { upper: MANNY_BONES.upperArmL, lower: MANNY_BONES.lowerArmL }
        : { upper: MANNY_BONES.upperArmR, lower: MANNY_BONES.lowerArmR };
    actorGroup.updateMatrixWorld(true);
    const axis = new THREE.Vector3(1, 0, 0);
    if (typeof axis.applyQuaternion === 'function' && actorGroup.quaternion) {
        axis.applyQuaternion(actorGroup.quaternion);
    }
    if (typeof axis.normalize === 'function') axis.normalize();
    const findBone = (boneName) => {
        let found = null;
        actorGroup.traverse((node) => {
            if (node.isBone && node.name === boneName) found = node;
        });
        return found;
    };
    const swing = (boneName, angle) => {
        const bone = findBone(boneName);
        if (!bone || !bone.parent) return false;
        bone.updateWorldMatrix(true, false);
        const pivot = new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld);
        const world = new THREE.Matrix4()
            .makeTranslation(pivot.x, pivot.y, pivot.z)
            .multiply(new THREE.Matrix4().makeRotationAxis(axis, angle))
            .multiply(new THREE.Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z))
            .multiply(bone.matrixWorld);
        const local = new THREE.Matrix4().copy(bone.parent.matrixWorld).invert().multiply(world);
        local.decompose(bone.position, bone.quaternion, bone.scale);
        return true;
    };
    // 上臂前伸，前臂略折，手落到身前膝/腰的高度，而不是继续贴着大腿。
    const raised = swing(armBones.upper, -62 * Math.PI / 180);
    swing(armBones.lower, 35 * Math.PI / 180);
    swung[which] = true;
    actorGroup.userData.holdArmSwung = swung;
    actorGroup.updateMatrixWorld(true);
    rememberHandLocal(THREE, actorGroup);
    return raised;
}

/** 记录手骨在人偶局部坐标里的位置（不含 facing）。没有 worldToLocal 的测试桩直接跳过。 */
function rememberHandLocal(THREE, actorGroup) {
    if (!actorGroup || typeof actorGroup.worldToLocal !== 'function') return;
    actorGroup.updateMatrixWorld(true);
    const hands = {};
    const world = new THREE.Vector3();
    actorGroup.traverse((node) => {
        if (!node.isBone) return;
        const which = node.name === MANNY_BONES.handR ? 'right' : (node.name === MANNY_BONES.handL ? 'left' : '');
        if (!which || !node.matrixWorld) return;
        world.setFromMatrixPosition(node.matrixWorld);
        const local = actorGroup.worldToLocal(world.clone());
        hands[which] = { x: local.x, y: local.y, z: local.z };
    });
    if (hands.right || hands.left) actorGroup.userData.handLocal = hands;
}
