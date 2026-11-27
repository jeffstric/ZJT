/**
 * 场景级 3D 空间前端合成重放测试（location_3d_space_design.md §2.3/§5.1）。
 *
 * 覆盖：world ⊕ 段内增量链 == 旧全链重放（对拍）、同 location 切镜
 * worldGroup 从缓存模板克隆（布景代码只重放一次）、克隆隔离（段内
 * moveProp 不污染缓存模板）、setAnchor 记录 + 锚点 gizmo、旧数据
 * （完整序列）走原路径零回归。
 */
import { describe, expect, it, beforeEach } from 'vitest';
import {
    invalidateWorldReplayCache,
    makeAnchorGizmo,
    replayToIndex,
} from '../js/storyboard/spatial_3d_preview.js';

function vec() {
    const v = { x: 0, y: 0, z: 0 };
    v.set = (x, y, z) => { v.x = Number(x) || 0; v.y = Number(y) || 0; v.z = Number(z) || 0; return v; };
    v.copy = (other) => v.set(other.x, other.y, other.z);
    v.clone = () => vec().set(v.x, v.y, v.z);
    v.addScaledVector = (other, s) => v.set(v.x + other.x * s, v.y + other.y * s, v.z + other.z * s);
    return v;
}

function obj3d() {
    const node = {
        children: [],
        userData: {},
        position: vec(),
        rotation: vec(),
        scale: {
            x: 1, y: 1, z: 1,
            set(x, y, z) { this.x = x; this.y = y; this.z = z; },
            multiplyScalar(s) { this.x *= s; this.y *= s; this.z *= s; },
        },
        add(child) { this.children.push(child); child.parent = this; return this; },
        remove(child) { this.children = this.children.filter((item) => item !== child); },
        clear() { this.children = []; },
        traverse(fn) { fn(this); this.children.forEach((c) => c.traverse && c.traverse(fn)); },
        updateMatrixWorld() {},
        worldToLocal(value) { return value; },
        lookAt() {},
        updateProjectionMatrix() {},
        getWorldDirection(target) { target.set(0, 0, -1); return target; },
        // three.js r128 Object3D.clone(true) 语义：递归克隆 children，
        // geometry/material 共享引用（前端合成重放的克隆路径依赖此行为）
        clone() {
            const c = obj3d();
            c.geometry = this.geometry;
            c.material = this.material;
            c.userData = { ...(this.userData || {}) };
            c.position.set(this.position.x, this.position.y, this.position.z);
            c.rotation.set(this.rotation.x, this.rotation.y, this.rotation.z);
            c.scale.set(this.scale.x, this.scale.y, this.scale.z);
            for (const child of this.children) c.add(child.clone());
            return c;
        },
    };
    return node;
}

function fakeThree() {
    return {
        Group: function Group() { return obj3d(); },
        Mesh: function Mesh(geometry, material) {
            const mesh = obj3d();
            mesh.geometry = geometry;
            mesh.material = material;
            return mesh;
        },
        MeshLambertMaterial: function MeshLambertMaterial() { return { dispose() {} }; },
        MeshBasicMaterial: function MeshBasicMaterial() { return { dispose() {} }; },
        SphereGeometry: function SphereGeometry() { return { dispose() {} }; },
        BoxGeometry: function BoxGeometry() { return { dispose() {} }; },
        CylinderGeometry: function CylinderGeometry() { return { dispose() {} }; },
        ConeGeometry: function ConeGeometry() { return { dispose() {} }; },
        CircleGeometry: function CircleGeometry() { return { dispose() {} }; },
        OctahedronGeometry: function OctahedronGeometry() { return { dispose() {} }; },
        TorusGeometry: function TorusGeometry() { return { dispose() {} }; },
        BufferGeometry: function BufferGeometry() { return { setFromPoints() { return this; }, dispose() {} }; },
        Line: function Line(geometry) {
            const l = obj3d();
            l.geometry = geometry;
            l.computeLineDistances = function () {};
            return l;
        },
        LineSegments: function LineSegments(geometry) {
            const l = obj3d();
            l.geometry = geometry;
            l.computeLineDistances = function () {};
            return l;
        },
        LineBasicMaterial: function LineBasicMaterial() { return { dispose() {} }; },
        LineDashedMaterial: function LineDashedMaterial() { return { dispose() {} }; },
        MeshStandardMaterial: function MeshStandardMaterial() { return { dispose() {} }; },
        Color: function Color() { return { multiplyScalar() { return this; } }; },
        CanvasTexture: function CanvasTexture() { return { dispose() {}, needsUpdate: false }; },
        SpriteMaterial: function SpriteMaterial() { return { dispose() {} }; },
        Sprite: function Sprite() { return obj3d(); },
        GridHelper: function GridHelper() { return obj3d(); },
        PerspectiveCamera: function PerspectiveCamera() { return obj3d(); },
        Vector3: vec,
        DoubleSide: 2,
    };
}

function installCanvas() {
    const original = document.createElement.bind(document);
    document.createElement = (tag) => {
        if (String(tag).toLowerCase() !== 'canvas') return original(tag);
        return {
            width: 0, height: 0,
            getContext() {
                return {
                    font: '', fillStyle: '', textBaseline: '',
                    measureText: () => ({ width: 80 }),
                    beginPath() {}, roundRect() {}, rect() {}, fill() {}, fillText() {},
                };
            },
        };
    };
    return () => { document.createElement = original; };
}

const WORLD_CODE = [
    "startScene('更衣室');",
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});",
    "makeProp('南瓜灯', 2, -1.8, {id: 'prop_001', y: 0.6});",
    "setAnchor('default', 0, 1.55, 4, 0, 1, 0, 45);",
    "setAnchor('opposite', 0, 1.55, -4, 0, 1.55, 0, 45);",
].join('\n');

const LEGACY_SHOT_1 = [
    "startScene('更衣室');",
    "makeStage('地板', 6, 4, 0, 0, {h: 0.1});",
    "makeProp('南瓜灯', 2, -1.8, {id: 'prop_001', y: 0.6});",
    "makeActor('李卫国', -1, 1, {facing: 0});",
    "setCamera(0, 1.6, 4, 0, 1, 0, 45);",
].join('\n');

const LEGACY_SHOT_2 = [
    "moveActor('李卫国', 1.5, 1.5, {facing: 90});",
    "setCamera(1.2, 1.6, 4.2, 1.5, 1, 1.5, 45);",
].join('\n');

// 新拆分产物：world 在 location，分镜只有段内增量 + setCamera
const COMPOSED_PREVIEWS = [
    {
        title: '分镜1',
        three_scene: {
            kind: 'three_code',
            world_code: WORLD_CODE,
            location_id: 11,
            is_segment_start: true,
            code: "makeActor('李卫国', -1, 1, {facing: 0});\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);",
        },
    },
    {
        title: '分镜2',
        three_scene: {
            kind: 'three_code',
            world_code: WORLD_CODE,
            location_id: 11,
            is_segment_start: false,
            code: "moveActor('李卫国', 1.5, 1.5, {facing: 90});\nmoveProp('prop_001', 2.2, -1.6, {y: 0.6});\nsetCamera(1.2, 1.6, 4.2, 1.5, 1, 1.5, 45);",
        },
    },
];

const LEGACY_PREVIEWS = [
    { title: '分镜1', three_scene: { kind: 'three_code', code: LEGACY_SHOT_1, is_sequence_start: true } },
    { title: '分镜2', three_scene: { kind: 'three_code', code: LEGACY_SHOT_2, is_sequence_start: false } },
];

describe('scene-level world compose replay', () => {
    let restoreCanvas;
    beforeEach(() => {
        restoreCanvas = installCanvas();
        invalidateWorldReplayCache();
        return () => restoreCanvas && restoreCanvas();
    });

    it('composed chain replay equals legacy full-chain replay (对拍)', () => {
        const THREE = fakeThree();
        const composed = replayToIndex(THREE, COMPOSED_PREVIEWS, 1);
        const legacy = replayToIndex(THREE, LEGACY_PREVIEWS, 1);
        // 演员站位：段内增量链重放（分镜2 moveActor 到 1.5,1.5）
        expect(Object.keys(composed.ctx.actors)).toEqual(Object.keys(legacy.ctx.actors));
        const composedPos = composed.ctx.actors['李卫国'].position;
        expect(composedPos.x).toBe(1.5);
        expect(composedPos.z).toBe(1.5);
        // 布景道具：world 的 makeProp（南瓜灯）+ 段内 moveProp
        expect(composed.ctx.props['prop_001']).toBeTruthy();
        expect(composed.ctx.props['prop_001'].position.x).toBe(2.2);
        expect(composed.ctx.props['prop_001'].position.z).toBe(-1.6);
        // 机位一致
        expect(composed.ctx.cameraInfo.eye).toEqual(legacy.ctx.cameraInfo.eye);
    });

    it('same-location shot switching clones world from cached template (布景代码只重放一次)', () => {
        const THREE = fakeThree();
        const first = replayToIndex(THREE, COMPOSED_PREVIEWS, 0);
        const second = replayToIndex(THREE, COMPOSED_PREVIEWS, 1);
        // 两次重放的布景道具都是独立克隆（模板不被污染），但都有布景内容
        expect(Object.keys(second.ctx.props)).toContain('prop_001');
        // 分镜2 的 moveProp 结果在克隆体上生效
        expect(second.ctx.props['prop_001'].position.x).toBe(2.2);
        // 分镜1（无 moveProp）克隆保持 world 初始位置
        expect(first.ctx.props['prop_001'].position.x).toBe(2);
        // 段首/段长：world 建布景不计入链长，chainStart=0
        expect(second.chainStart).toBe(0);
        expect(second.chainLength).toBe(2);
    });

    it('segment-increment moveProp does not pollute cached world template', () => {
        const THREE = fakeThree();
        replayToIndex(THREE, COMPOSED_PREVIEWS, 1);  // 分镜2 moveProp 布景道具
        const fresh = replayToIndex(THREE, COMPOSED_PREVIEWS, 0);  // 回到分镜1
        // 模板未被污染：分镜1 的克隆仍看到 world 初始位置
        expect(fresh.ctx.props['prop_001'].position.x).toBe(2);
        expect(fresh.ctx.props['prop_001'].position.z).toBe(-1.8);
    });

    it('setAnchor records ctx.anchors without touching render camera', () => {
        const THREE = fakeThree();
        const { ctx } = replayToIndex(THREE, COMPOSED_PREVIEWS, 0);
        expect(ctx.anchors.default).toEqual({
            eye: { x: 0, y: 1.55, z: 4 },
            target: { x: 0, y: 1, z: 0 },
            fov: 45,
        });
        expect(ctx.anchors.opposite).toBeTruthy();
        // setAnchor 不影响渲染相机：本镜机位仍由 setCamera 决定
        expect(ctx.cameraInfo.eye).toEqual({ x: 0, y: 1.6, z: 4 });
    });

    it('legacy full-sequence previews replay via original path (零回归)', () => {
        const THREE = fakeThree();
        const { ctx, chainStart, chainLength } = replayToIndex(THREE, LEGACY_PREVIEWS, 1);
        expect(ctx.actors['李卫国'].position.x).toBe(1.5);
        expect(ctx.cameraInfo.eye).toEqual({ x: 1.2, y: 1.6, z: 4.2 });
        expect(chainStart).toBe(0);
        expect(chainLength).toBe(2);
    });

    it('makeAnchorGizmo builds blue/red markers flagged out of PiP', () => {
        const THREE = fakeThree();
        const blue = makeAnchorGizmo(THREE, 'default', {
            eye: { x: 0, y: 1.55, z: 4 }, target: { x: 0, y: 1, z: 0 },
        });
        const red = makeAnchorGizmo(THREE, 'opposite', {
            eye: { x: 0, y: 1.55, z: -4 }, target: { x: 0, y: 1.55, z: 0 },
        });
        expect(blue).toBeTruthy();
        expect(blue.userData.isCameraGizmo).toBe(true);
        expect(red).toBeTruthy();
        expect(red.userData.isCameraGizmo).toBe(true);
        expect(makeAnchorGizmo(THREE, 'default', null)).toBe(null);
    });
});

describe('mixed legacy/composed previews (形态边界防御)', () => {
    it('composed shot does not absorb preceding legacy shots', () => {
        const restoreCanvas = installCanvas();
        try {
        const THREE = fakeThree();
        const mixed = [
            { title: '旧1', three_scene: { kind: 'three_code', code: LEGACY_SHOT_1, is_sequence_start: true } },
            { title: '旧2', three_scene: { kind: 'three_code', code: LEGACY_SHOT_2, is_sequence_start: false } },
            {
                title: '新1',
                three_scene: {
                    kind: 'three_code',
                    world_code: WORLD_CODE,
                    location_id: 12,
                    is_segment_start: true,
                    code: "makeActor('王五', 0, 2);\nsetCamera(0, 1.5, 3, 0, 1, 2, 45);",
                },
            },
        ];
        // 新1 前面是 legacy 完整序列：不得把旧镜代码并进 composed 段
        const replay = replayToIndex(THREE, mixed, 2);
        expect(Object.keys(replay.ctx.actors)).toEqual(['王五']);
        expect(replay.chainStart).toBe(2);
        } finally {
            restoreCanvas();
        }
    });
});

describe('same-name actor replacement (storyboard18 scene830)', () => {
    it('段首再次 makeActor 只替换旧实例，后续重放不残留两个李卫国', () => {
        const restoreCanvas = installCanvas();
        try {
            const THREE = fakeThree();
            const shot = (title, code, isSegmentStart = false) => ({
                title,
                three_scene: {
                    kind: 'three_code',
                    world_code: WORLD_CODE,
                    location_id: 11,
                    is_segment_start: isSegmentStart,
                    code,
                },
            });
            const previews = [
                shot('分镜1', "makeActor('李卫国', 1.1, -1.2, {facing: 0, pose: 1});\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);", true),
                shot('分镜2', "moveActor('李卫国', 1.3, 1.5, {facing: 90, pose: 1});\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);"),
                shot('分镜3', "moveActor('李卫国', 1.3, 1.5, {facing: 90, pose: 1});\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);"),
                // 原始段首的 startScene 已被发布分解剥离，同 location 链继续重放。
                shot('分镜4', "makeActor('李卫国', 1.5, -1.0, {facing: 0, pose: 1});\nmakeActor('王小胖', 0, -3.6, {facing: 0, pose: 1});\nsetCamera(2.9, 1.65, -2, 0.2, 1.15, -3.6, 45);"),
                shot('分镜5', "moveActor('李卫国', 1.5, -1.0, {facing: 180, pose: 1});\nsetCamera(1.99, 1.55, -2.59, 1.5, 1.5, -1, 40);"),
            ];

            const { ctx } = replayToIndex(THREE, previews, 4);
            const renderedActors = ctx.root.children.filter(
                (child) => child.userData && child.userData.actorColor != null,
            );

            expect(Object.keys(ctx.actors).sort()).toEqual(['李卫国', '王小胖'].sort());
            expect(renderedActors).toHaveLength(2);  // 李卫国 + 王小胖；旧蓝色李卫国已移除
            expect(ctx.actors['李卫国'].position.x).toBe(1.5);
            expect(ctx.actors['李卫国'].position.z).toBe(-1.0);
            expect(ctx.actors['王小胖'].position.z).toBe(-3.6);
            expect(ctx.replayWarnings).toContain(
                'makeActor("李卫国")：同名角色已存在，已替换旧实例',
            );
        } finally {
            restoreCanvas();
        }
    });
});
