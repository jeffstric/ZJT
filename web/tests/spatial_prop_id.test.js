/**
 * 道具按 options.id 登记。两件同名道具不能互相覆盖，旧代码仍按显示名。
 */
import { describe, expect, it } from 'vitest';
import { orbitPoseFromCamera, placeHeldProps, replayToIndex, resolvePose } from '../js/storyboard/spatial_3d_preview.js';
import { applyEntityMovesToCode } from '../js/storyboard/three_scene_code_edit.js';

function vec() {
    const v = { x: 0, y: 0, z: 0 };
    v.set = (x, y, z) => {
        v.x = Number(x) || 0;
        v.y = Number(y) || 0;
        v.z = Number(z) || 0;
        return v;
    };
    v.copy = (other) => v.set(other.x, other.y, other.z);
    v.clone = () => vec().copy(v);
    v.sub = (other) => {
        v.x -= other.x;
        v.y -= other.y;
        v.z -= other.z;
        return v;
    };
    return v;
}

function obj3d() {
    const node = {
        children: [],
        userData: {},
        position: vec(),
        rotation: vec(),
        scale: {
            x: 1,
            y: 1,
            z: 1,
            set(x, y, z) { this.x = x; this.y = y; this.z = z; },
            multiplyScalar(s) { this.x *= s; this.y *= s; this.z *= s; },
        },
        add(child) {
            this.children.push(child);
            child.parent = this;
            return this;
        },
        remove(child) {
            this.children = this.children.filter((item) => item !== child);
        },
        clear() { this.children = []; },
        traverse(fn) {
            fn(this);
            this.children.forEach((child) => child.traverse && child.traverse(fn));
        },
        updateMatrixWorld() {},
        worldToLocal(value) { return value; },
        lookAt() {},
        updateProjectionMatrix() {},
        getWorldDirection(target) {
            target.set(0, 0, -1);
            return target;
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
        SphereGeometry: function SphereGeometry() { return { dispose() {} }; },
        BoxGeometry: function BoxGeometry() { return { dispose() {} }; },
        CylinderGeometry: function CylinderGeometry() { return { dispose() {} }; },
        TorusGeometry: function TorusGeometry() { return { dispose() {} }; },
        MeshStandardMaterial: function MeshStandardMaterial() { return { dispose() {} }; },
        Color: function Color() {
            return { multiplyScalar() { return this; } };
        },
        CanvasTexture: function CanvasTexture() { return { dispose() {}, needsUpdate: false }; },
        SpriteMaterial: function SpriteMaterial() { return { dispose() {} }; },
        Sprite: function Sprite() { return obj3d(); },
        GridHelper: function GridHelper() { return obj3d(); },
        PerspectiveCamera: function PerspectiveCamera() { return obj3d(); },
        Vector3: vec,
    };
}

function installCanvas() {
    const original = document.createElement.bind(document);
    document.createElement = (tag) => {
        if (String(tag).toLowerCase() !== 'canvas') return original(tag);
        return {
            width: 0,
            height: 0,
            getContext() {
                return {
                    font: '',
                    fillStyle: '',
                    textBaseline: '',
                    measureText: () => ({ width: 80 }),
                    beginPath() {},
                    roundRect() {},
                    rect() {},
                    fill() {},
                    fillText() {},
                };
            },
        };
    };
    return () => {
        document.createElement = original;
    };
}

function preview(code, start) {
    return {
        title: '镜',
        three_scene: {
            kind: 'three_code',
            code,
            is_sequence_start: !!start,
        },
    };
}

describe('切镜后的机位', () => {
    it('后续镜的 setCamera 覆盖首镜，主视图能对准这个焦点', () => {
        const restore = installCanvas();
        try {
        const previews = [
            preview(
                "startScene('走廊');\n"
                + "makeActor('哈利·波特', 0.8, 0, {facing: 0, pose: 0.62});\n"
                + "makeProp('被踩瘪的南瓜灯', 0.8, 0.45, {id: 'prop_001', y: 0.45});\n"
                + "setCamera(-1.3, 1.2, 2.1, 0.8, 0.8, 0, 42);",
                true,
            ),
            preview("setCamera(0.3, 0.8, 0.95, 0.8, 0.45, 0.45, 38);", false),
        ];
        const { ctx } = replayToIndex(fakeThree(), previews, 1);
        expect(ctx.replayErrors).toEqual([]);
        expect(ctx.cameraInfo.eye).toEqual({ x: 0.3, y: 0.8, z: 0.95 });
        expect(ctx.cameraInfo.target).toEqual({ x: 0.8, y: 0.45, z: 0.45 });
        expect(ctx.cameraInfo.fov).toBe(38);
        const pose = orbitPoseFromCamera(ctx.cameraInfo.eye, ctx.cameraInfo.target);
        const dx = 0.3 - 0.8;
        const dy = 0.8 - 0.45;
        const dz = 0.95 - 0.45;
        expect(pose.radius).toBeCloseTo(Math.hypot(dx, dy, dz), 5);
        const backX = 0.8 + pose.radius * Math.sin(pose.phi) * Math.sin(pose.theta);
        const backY = 0.45 + pose.radius * Math.cos(pose.phi);
        const backZ = 0.45 + pose.radius * Math.sin(pose.phi) * Math.cos(pose.theta);
        expect(backX).toBeCloseTo(0.3, 5);
        expect(backY).toBeCloseTo(0.8, 5);
        expect(backZ).toBeCloseTo(0.95, 5);
        } finally {
            restore();
        }
    });
});

describe('3D 预览道具 id', () => {
    it('同名道具按 id 分开，后续镜按 id 移动', () => {
        const previews = [
            preview(
                "startScene('走廊');\n"
                + "makeProp('糖果', 1, 2, {id: 'prop_002', y: 0.4});\n"
                + "makeProp('糖果', 1.5, 2, {id: 'prop_003', y: 0.5});\n"
                + "setCamera(0, 1.5, 4, 1, 0.5, 2, 45);",
                true,
            ),
            preview("moveProp('prop_003', 3, 4, {y: 0.6});\nsetCamera(0, 1.5, 4, 1, 0.5, 2, 45);", false),
        ];
        const { ctx } = replayToIndex(fakeThree(), previews, 1);
        expect(ctx.replayErrors).toEqual([]);
        expect(Object.keys(ctx.props).sort()).toEqual(['prop_002', 'prop_003']);
        expect(ctx.props.prop_002.userData.propName).toBe('糖果');
        expect(ctx.props.prop_003.userData.propName).toBe('糖果');
        expect(ctx.props.prop_002.position.x).toBe(1);
        expect(ctx.props.prop_003.position.x).toBe(3);
        expect(ctx.props.prop_003.position.z).toBe(4);
    });

    it('没有 id 的旧代码仍按显示名移动', () => {
        const previews = [
            preview(
                "startScene('走廊');\nmakeProp('魔杖', 0.5, 0.6, {y: 0.55});\nsetCamera(0, 1.5, 4, 0.5, 0.5, 0.6, 45);",
                true,
            ),
            preview("moveProp('魔杖', 1.2, 0.4);\nsetCamera(0, 1.5, 4, 0.5, 0.5, 0.6, 45);", false),
        ];
        const { ctx } = replayToIndex(fakeThree(), previews, 1);
        expect(ctx.replayErrors).toEqual([]);
        expect(Object.keys(ctx.props)).toEqual(['魔杖']);
        expect(ctx.props['魔杖'].position.x).toBe(1.2);
        expect(ctx.props['魔杖'].position.z).toBe(0.4);
        expect(ctx.props['魔杖'].userData.propName).toBe('魔杖');
    });
});

describe('对话调整站位：复合名 move 移动真实道具（2026-12-04）', () => {
    const CHAIN_HEAD =
        "startScene('走廊');\n"
        + "makeProp('糖果', 1, 2, {id: 'prop_002', y: 0.4});\n"
        + "makeProp('糖果', 1.5, 2, {id: 'prop_003', y: 0.5});\n"
        + "setCamera(0, 1.5, 4, 1, 0.5, 2, 45);";

    it('结构化 id 的 move 改写真实道具调用，replay 无占位球', () => {
        // 服务端 _parse_moves 白名单（显示名「糖果 (prop_003)」）通过后写入
        // canonical id；前端应用到本镜代码（本镜无调用 → 插 moveProp(id)）
        const applied = applyEntityMovesToCode(
            "setCamera(0, 1.5, 4, 1, 0.5, 2, 45);",
            [{ name: '糖果 (prop_003)', id: 'prop_003', kind: 'prop', x: 3, z: 4, y: 0.6 }],
        );
        expect(applied.applied).toBe(1);
        expect(applied.code).toContain("moveProp('prop_003', 3, 4, {y: 0.6});");
        expect(applied.code).not.toContain('糖果');
        const previews = [preview(CHAIN_HEAD, true), preview(applied.code, false)];
        const { ctx } = replayToIndex(fakeThree(), previews, 1);
        expect(ctx.replayErrors).toEqual([]);
        // 注册表仍是链上两件道具：没有「糖果 (prop_003)」占位球
        expect(Object.keys(ctx.props).sort()).toEqual(['prop_002', 'prop_003']);
        expect(ctx.props.prop_003.position.x).toBe(3);
        expect(ctx.props.prop_003.position.z).toBe(4);
        expect(ctx.props.prop_002.position.x).toBe(1);
        // 无隐式创建（占位球）警告
        expect(ctx.replayWarnings.filter((w) => w.includes('占位球'))).toEqual([]);
    });

    it('复合名无结构化 id（旧服务端）同样移动真实道具', () => {
        const applied = applyEntityMovesToCode(
            "setCamera(0, 1.5, 4, 1, 0.5, 2, 45);",
            [{ name: '糖果 (prop_002)', kind: 'prop', x: 5, z: 6 }],
        );
        expect(applied.applied).toBe(1);
        const previews = [preview(CHAIN_HEAD, true), preview(applied.code, false)];
        const { ctx } = replayToIndex(fakeThree(), previews, 1);
        expect(ctx.replayErrors).toEqual([]);
        expect(Object.keys(ctx.props).sort()).toEqual(['prop_002', 'prop_003']);
        expect(ctx.props.prop_002.position.x).toBe(5);
        expect(ctx.props.prop_002.position.z).toBe(6);
        expect(ctx.replayWarnings.filter((w) => w.includes('占位球'))).toEqual([]);
    });

    it('裸显示名对应多个不同 id：不猜不造占位球（代码不动、道具不动）', () => {
        // 用户在链头镜（本镜代码含两件同名 makeProp）发裸显示名 move：
        // 本镜可见两个不同注册 id → 不猜，原样返回
        const applied = applyEntityMovesToCode(
            CHAIN_HEAD,
            [{ name: '糖果', kind: 'prop', x: 9, z: 9 }],
        );
        expect(applied.applied).toBe(0);
        expect(applied.code).toBe(CHAIN_HEAD);
        const previews = [preview(applied.code, true)];
        const { ctx } = replayToIndex(fakeThree(), previews, 0);
        expect(ctx.replayErrors).toEqual([]);
        expect(Object.keys(ctx.props).sort()).toEqual(['prop_002', 'prop_003']);
        expect(ctx.props.prop_002.position.x).toBe(1);
        expect(ctx.props.prop_003.position.x).toBe(1.5);
        expect(ctx.replayWarnings.filter((w) => w.includes('占位球'))).toEqual([]);
    });
});

const SHOT_TEXT = '【【哈利·波特】】单膝蹲在石阶边的地面上，低头看着膝头的被踩瘪的南瓜灯，右手握着哈利的魔杖，杖尖悬在灯壳凹陷上方';

describe('手里的道具放到掌心', () => {
    it('画面里写握着也不会自动交到手上', () => {
        const restore = installCanvas();
        try {
            const code = [
                "startScene('走廊');",
                "makeActor('哈利·波特', -1.2, 0, {facing: 120, pose: 0.62});",
                "makeProp('哈利的魔杖', -0.75, 0.22, {id: 'prop_004', y: 0.5});",
                'setCamera(0.9, 1.25, 3.2, -1.0, 0.55, 0, 45);',
            ].join('\n');
            const { ctx } = replayToIndex(fakeThree(), [{
                title: '分镜1',
                scene_desc: SHOT_TEXT,
                three_scene: { kind: 'three_code', code, is_sequence_start: true },
            }], 0);
            expect(ctx.replayErrors).toEqual([]);
            expect(ctx.props.prop_004.userData.holdActor || '').toBe('');
            expect(ctx.props.prop_004.position.x).toBeCloseTo(-0.75, 2);
            expect(ctx.actors['哈利·波特'].scale.y).toBeCloseTo(0.62, 2);
            expect(resolvePose('蹲').bend).toBe(true);
            expect(resolvePose(0.62).bend).toBe(true);
            expect(resolvePose(0.55).bend).toBe(false);
        } finally {
            restore();
        }
    });

    it('蹲姿回退掌心高于地面，膝上的南瓜留在原处', () => {
        const restore = installCanvas();
        try {
            const code = [
                "startScene('走廊');",
                "makeActor('哈利·波特', -1.2, 0, {facing: 120, pose: '蹲'});",
                "makeProp('被踩瘪的南瓜灯', 3, 3, {id: 'prop_001', y: 0.45});",
                "makeProp('哈利的魔杖', -0.75, 0.22, {id: 'prop_004', y: 0.5, hold: '哈利·波特', hand: 'right'});",
                'setCamera(0.9, 1.25, 3.2, -1.0, 0.55, 0, 45);',
            ].join('\n');
            const { ctx } = replayToIndex(fakeThree(), [{
                title: '分镜1',
                scene_desc: '【【哈利·波特】】单膝蹲在石阶边的地面上，低头看着膝头的被踩瘪的南瓜灯，右手握着哈利的魔杖',
                three_scene: { kind: 'three_code', code, is_sequence_start: true },
            }], 0);
            expect(ctx.replayErrors).toEqual([]);
            const wand = ctx.props.prop_004;
            const pumpkin = ctx.props.prop_001;
            expect(wand.userData.holdActor).toBe('哈利·波特');
            expect(wand.userData.hand).toBe('right');
            expect(wand.position.y).toBeCloseTo(0.73, 2);
            expect(wand.children[0].position.y).toBe(0);
            expect(wand.position.x).not.toBeCloseTo(-0.75, 2);
            expect(pumpkin.position.x).toBe(3);
            expect(pumpkin.position.y).toBe(0);
            expect(pumpkin.children[0].position.y).toBeCloseTo(0.45, 2);
            expect(pumpkin.userData.holdActor || '').toBe('');
        } finally {
            restore();
        }
    });

    it('代码里写了 hold 时同样放到掌心', () => {
        const actor = obj3d();
        actor.position.set(-1.2, 0, 0);
        actor.rotation.y = 120 * Math.PI / 180;
        const wand = obj3d();
        const holder = obj3d();
        holder.position.y = 0.5;
        wand.add(holder);
        wand.position.set(-0.75, 0, 0.22);
        wand.userData.holdActor = '哈利·波特';
        wand.userData.hand = 'right';
        placeHeldProps({
            actors: { '哈利·波特': actor },
            actorPoses: { '哈利·波特': '蹲' },
            props: { prop_004: wand },
        });
        expect(wand.position.y).toBeCloseTo(0.73, 2);
        expect(holder.position.y).toBe(0);
        expect(wand.rotation.y).toBeCloseTo(actor.rotation.y, 5);
        const yaw = 120 * Math.PI / 180;
        const expectedX = -1.2 + (-0.16) * Math.cos(yaw) + 0.44 * Math.sin(yaw);
        expect(wand.position.x).toBeCloseTo(expectedX, 2);
    });

    it('后续镜不再写 hold，魔杖回到放下的坐标', () => {
        const restore = installCanvas();
        try {
            const first = [
                "startScene('走廊');",
                "makeActor('哈利·波特', -1.2, 0, {facing: 120, pose: '蹲'});",
                "makeProp('哈利的魔杖', -0.75, 0.22, {id: 'prop_004', y: 0.5, hold: '哈利·波特', hand: 'right'});",
                'setCamera(0.9, 1.25, 3.2, -1, 0.5, 0, 45);',
            ].join('\n');
            const second = "moveProp('prop_004', 2, 3);\nsetCamera(0.9, 1.25, 3.2, -1, 0.5, 0, 45);";
            const { ctx } = replayToIndex(fakeThree(), [
                { title: '分镜1', scene_desc: SHOT_TEXT, three_scene: { kind: 'three_code', code: first, is_sequence_start: true } },
                { title: '分镜2', scene_desc: '哈利把魔杖放在石阶上', three_scene: { kind: 'three_code', code: second, is_sequence_start: false } },
            ], 1);
            expect(ctx.replayErrors).toEqual([]);
            expect(ctx.props.prop_004.userData.holdActor || '').toBe('');
            expect(ctx.props.prop_004.position.x).toBe(2);
            expect(ctx.props.prop_004.position.z).toBe(3);
            expect(ctx.props.prop_004.position.y).toBe(0);
        } finally {
            restore();
        }
    });
});

function quatRotate(q, v) {
    const tx = 2 * (q.y * v.z - q.z * v.y);
    const ty = 2 * (q.z * v.x - q.x * v.z);
    const tz = 2 * (q.x * v.y - q.y * v.x);
    return {
        x: v.x + q.w * tx + (q.y * tz - q.z * ty),
        y: v.y + q.w * ty + (q.z * tx - q.x * tz),
        z: v.z + q.w * tz + (q.x * ty - q.y * tx),
    };
}

describe('杖尖贴到另一件道具', () => {
    it('画面里怎么写都不自动转向，只有 aim 的 id 才指向', () => {
        const restore = installCanvas();
        try {
            const code = [
                "startScene('走廊');",
                "makeActor('哈利', 0, 0, {facing: 0, pose: '蹲'});",
                "makeProp('南瓜灯', 0, 0.45, {id: 'prop_001', y: 0.45});",
                "makeProp('魔杖', -0.25, 0.22, {id: 'prop_004', y: 0.55, hold: '哈利', hand: 'right'});",
                'setCamera(-2.6, 1.5, 4.2, 0, 0.9, 0.3, 45);',
            ].join('\n');
            const { ctx } = replayToIndex(fakeThree(), [{
                title: '分镜1',
                scene_desc: '哈利蹲着，视线落在膝头那盏南瓜灯上，右手握着魔杖，杖尖抵着壳面',
                three_scene: { kind: 'three_code', code, is_sequence_start: true },
            }], 0);
            expect(ctx.replayErrors).toEqual([]);
            expect(ctx.props.prop_001.position.z).toBeCloseTo(0.45, 2);
            expect(ctx.props.prop_004.userData.aimProp || '').toBe('');
        } finally {
            restore();
        }
    });

    it('尖端落在南瓜表面，杆身从手指向南瓜', () => {
        const restore = installCanvas();
        try {
            const code = [
                "startScene('走廊');",
                "makeActor('哈利·波特', 0, 0, {facing: 0, pose: '蹲'});",
                "makeProp('被踩瘪的南瓜灯', 0.25, 0.35, {id: 'prop_001', y: 0.45});",
                "makeProp('魔杖', -0.2, 0.2, {id: 'prop_002', y: 0.5, hold: '哈利·波特', hand: 'right', aim: 'prop_001'});",
                'setCamera(1, 1.4, 2, 0, 0.6, 0, 45);',
            ].join('\n');
            const { ctx } = replayToIndex(fakeThree(), [{
                title: '分镜1',
                scene_desc: '哈利·波特蹲着，膝头搁着被踩瘪的南瓜灯，右手握着魔杖，杖尖抵在凹进去的瓜壳上',
                three_scene: { kind: 'three_code', code, is_sequence_start: true },
            }], 0);
            expect(ctx.replayErrors).toEqual([]);
            const wand = ctx.props.prop_002;
            const pumpkin = ctx.props.prop_001;
            expect(wand.userData.aimProp).toBe('prop_001');
            expect(wand.userData.holdActor).toBe('哈利·波特');
            const center = {
                x: pumpkin.position.x,
                y: pumpkin.position.y + pumpkin.children[0].position.y,
                z: pumpkin.position.z,
            };
            const half = 0.36 / 2;
            const tipLocal = quatRotate(wand.quaternion, { x: 0, y: 0, z: half });
            const tip = {
                x: wand.position.x + tipLocal.x,
                y: wand.position.y + tipLocal.y,
                z: wand.position.z + tipLocal.z,
            };
            const dist = Math.hypot(tip.x - center.x, tip.y - center.y, tip.z - center.z);
            expect(dist).toBeCloseTo(0.13, 2);
            const handToTip = Math.hypot(tip.x - (-0.16), tip.y - 0.73, tip.z - 0.44);
            const handToCenter = Math.hypot(center.x - (-0.16), center.y - 0.73, center.z - 0.44);
            expect(handToTip).toBeLessThan(handToCenter);
        } finally {
            restore();
        }
    });
});
