/**
 * liftHandheldProps「真实几何相交」判据回归（spatial_3d_preview_design.md §26）。
 *
 * 这里的 THREE 桩带几何：网格有顶点、对象有 world 矩阵、Box3/Matrix4 可用。
 * 判据要把道具与人偶的顶点变换到人偶自身坐标系求包围盒，纯对象桩测不到。
 * 程序化人偶比 GLB 人台瘦，测试里给角色补一块实测 GLB 人台尺寸的盒
 * （0.50×1.75×0.44，脚底 y=0）作为身体范围，让用例坐标与真机一致。
 */
import { describe, expect, it, beforeEach } from 'vitest';
import { invalidateWorldReplayCache, replayToIndex } from '../js/storyboard/spatial_3d_preview.js';

class V3 {
    constructor(x = 0, y = 0, z = 0) {
        this.x = x;
        this.y = y;
        this.z = z;
    }

    set(x, y, z) {
        this.x = Number(x) || 0;
        this.y = Number(y) || 0;
        this.z = Number(z) || 0;
        return this;
    }

    copy(other) { return this.set(other.x, other.y, other.z); }

    clone() { return new V3(this.x, this.y, this.z); }

    add(v) { this.x += v.x; this.y += v.y; this.z += v.z; return this; }

    sub(v) { this.x -= v.x; this.y -= v.y; this.z -= v.z; return this; }

    addVectors(a, b) { return this.set(a.x + b.x, a.y + b.y, a.z + b.z); }

    subVectors(a, b) { return this.set(a.x - b.x, a.y - b.y, a.z - b.z); }

    addScaledVector(v, s) {
        this.x += v.x * s;
        this.y += v.y * s;
        this.z += v.z * s;
        return this;
    }

    multiplyScalar(s) {
        this.x *= s;
        this.y *= s;
        this.z *= s;
        return this;
    }

    applyMatrix4(m) {
        const e = m.elements;
        const { x, y, z } = this;
        this.x = e[0] * x + e[4] * y + e[8] * z + e[12];
        this.y = e[1] * x + e[5] * y + e[9] * z + e[13];
        this.z = e[2] * x + e[6] * y + e[10] * z + e[14];
        return this;
    }

    fromBufferAttribute(attr, index) {
        return this.set(attr.getX(index), attr.getY(index), attr.getZ(index));
    }
}

/** 列主序 4×4，语义同 three.js Matrix4（本模块只用到乘法/求逆/复合）。 */
class Matrix4 {
    constructor() {
        this.elements = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
    }

    clone() {
        const m = new Matrix4();
        m.elements = this.elements.slice();
        return m;
    }

    multiplyMatrices(a, b) {
        const ae = a.elements;
        const be = b.elements;
        const te = new Array(16);
        for (let c = 0; c < 4; c += 1) {
            for (let r = 0; r < 4; r += 1) {
                te[c * 4 + r] = ae[r] * be[c * 4] + ae[4 + r] * be[c * 4 + 1]
                    + ae[8 + r] * be[c * 4 + 2] + ae[12 + r] * be[c * 4 + 3];
            }
        }
        this.elements = te;
        return this;
    }

    multiply(m) { return this.multiplyMatrices(this, m); }

    /** T(position) × R(Euler XYZ) × S(scale)，同 Matrix4.compose。 */
    compose(position, rotation, scale) {
        const a = Math.cos(rotation.x);
        const b = Math.sin(rotation.x);
        const c = Math.cos(rotation.y);
        const d = Math.sin(rotation.y);
        const e = Math.cos(rotation.z);
        const f = Math.sin(rotation.z);
        const ae = a * e;
        const af = a * f;
        const be = b * e;
        const bf = b * f;
        const columns = [
            [c * e, af + be * d, bf - ae * d],
            [-c * f, ae - bf * d, be + af * d],
            [d, -b * c, a * c],
        ];
        const te = [];
        columns.forEach((column, index) => {
            const s = [scale.x, scale.y, scale.z][index];
            te.push(column[0] * s, column[1] * s, column[2] * s, 0);
        });
        te.push(position.x, position.y, position.z, 1);
        this.elements = te;
        return this;
    }

    invert() {
        const src = this.elements;
        // 行主序增广矩阵 [A | I]，高斯-约当消元
        const rows = [];
        for (let r = 0; r < 4; r += 1) {
            rows.push([0, 1, 2, 3].map((c) => src[c * 4 + r]).concat([0, 1, 2, 3].map((c) => (c === r ? 1 : 0))));
        }
        for (let col = 0; col < 4; col += 1) {
            let pivot = col;
            for (let r = col + 1; r < 4; r += 1) {
                if (Math.abs(rows[r][col]) > Math.abs(rows[pivot][col])) pivot = r;
            }
            [rows[col], rows[pivot]] = [rows[pivot], rows[col]];
            const div = rows[col][col];
            rows[col] = rows[col].map((v) => v / div);
            for (let r = 0; r < 4; r += 1) {
                if (r === col) continue;
                const factor = rows[r][col];
                rows[r] = rows[r].map((v, i) => v - factor * rows[col][i]);
            }
        }
        const te = new Array(16).fill(0);
        for (let r = 0; r < 4; r += 1) {
            for (let c = 0; c < 4; c += 1) te[c * 4 + r] = rows[r][c + 4];
        }
        this.elements = te;
        return this;
    }
}

const EMPTY_MIN = () => new V3(Infinity, Infinity, Infinity);
const EMPTY_MAX = () => new V3(-Infinity, -Infinity, -Infinity);

class Box3 {
    constructor(min, max) {
        this.min = min || EMPTY_MIN();
        this.max = max || EMPTY_MAX();
    }

    set(min, max) {
        this.min.copy(min);
        this.max.copy(max);
        return this;
    }

    copy(box) { return this.set(box.min, box.max); }

    clone() { return new Box3(this.min.clone(), this.max.clone()); }

    makeEmpty() { return this.set(EMPTY_MIN(), EMPTY_MAX()); }

    isEmpty() {
        return this.max.x < this.min.x || this.max.y < this.min.y || this.max.z < this.min.z;
    }

    expandByPoint(p) {
        this.min.x = Math.min(this.min.x, p.x);
        this.min.y = Math.min(this.min.y, p.y);
        this.min.z = Math.min(this.min.z, p.z);
        this.max.x = Math.max(this.max.x, p.x);
        this.max.y = Math.max(this.max.y, p.y);
        this.max.z = Math.max(this.max.z, p.z);
        return this;
    }

    union(box) {
        if (box.isEmpty()) return this;
        this.expandByPoint(box.min);
        this.expandByPoint(box.max);
        return this;
    }

    intersectsBox(box) {
        return box.min.x <= this.max.x && box.max.x >= this.min.x
            && box.min.y <= this.max.y && box.max.y >= this.min.y
            && box.min.z <= this.max.z && box.max.z >= this.min.z;
    }

    intersect(box) {
        const out = new Box3(
            new V3(Math.max(this.min.x, box.min.x), Math.max(this.min.y, box.min.y), Math.max(this.min.z, box.min.z)),
            new V3(Math.min(this.max.x, box.max.x), Math.min(this.max.y, box.max.y), Math.min(this.max.z, box.max.z)),
        );
        if (out.isEmpty()) out.makeEmpty();
        return out;
    }

    containsPoint(p) {
        return !(p.x < this.min.x || p.x > this.max.x || p.y < this.min.y || p.y > this.max.y
            || p.z < this.min.z || p.z > this.max.z);
    }

    getCenter(target) {
        return target.set(
            (this.min.x + this.max.x) / 2, (this.min.y + this.max.y) / 2, (this.min.z + this.max.z) / 2,
        );
    }

    getSize(target) {
        return target.set(this.max.x - this.min.x, this.max.y - this.min.y, this.max.z - this.min.z);
    }

    applyMatrix4(m) {
        if (this.isEmpty()) return this.makeEmpty();
        const out = new Box3();
        for (const x of [this.min.x, this.max.x]) {
            for (const y of [this.min.y, this.max.y]) {
                for (const z of [this.min.z, this.max.z]) out.expandByPoint(new V3(x, y, z).applyMatrix4(m));
            }
        }
        return this.copy(out);
    }

    expandByObject(object) {
        object.updateWorldMatrix();
        if (object.geometry) {
            if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
            this.union(object.geometry.boundingBox.clone().applyMatrix4(object.matrixWorld));
        }
        object.children.forEach((child) => this.expandByObject(child));
        return this;
    }

    setFromObject(object) { return this.makeEmpty().expandByObject(object); }
}

class BufferAttribute {
    constructor(array, itemSize) {
        this.array = array;
        this.itemSize = itemSize;
        this.count = array.length / itemSize;
    }

    getX(i) { return this.array[i * this.itemSize]; }

    getY(i) { return this.array[i * this.itemSize + 1]; }

    getZ(i) { return this.array[i * this.itemSize + 2]; }
}

class BufferGeometry {
    constructor() {
        this.attributes = {};
        this.boundingBox = null;
    }

    setAttribute(name, attribute) {
        this.attributes[name] = attribute;
        return this;
    }

    setFromPoints(points) {
        const array = new Float32Array(points.length * 3);
        points.forEach((p, i) => {
            array[i * 3] = p.x;
            array[i * 3 + 1] = p.y;
            array[i * 3 + 2] = p.z;
        });
        return this.setAttribute('position', new BufferAttribute(array, 3));
    }

    computeBoundingBox() {
        const attr = this.attributes.position;
        const box = new Box3();
        if (attr) {
            for (let i = 0; i < attr.count; i += 1) {
                box.expandByPoint(new V3(attr.getX(i), attr.getY(i), attr.getZ(i)));
            }
        }
        this.boundingBox = box;
        return this;
    }

    dispose() {}
}

/** 以原点为中心的长方体 8 个角点：包围盒语义与真实几何一致（球 = 外接立方）。 */
function boxGeometry(sx, sy, sz) {
    const points = [];
    for (const x of [-sx / 2, sx / 2]) {
        for (const y of [-sy / 2, sy / 2]) {
            for (const z of [-sz / 2, sz / 2]) points.push(new V3(x, y, z));
        }
    }
    return new BufferGeometry().setFromPoints(points);
}

class Obj {
    constructor() {
        this.children = [];
        this.userData = {};
        this.parent = null;
        this.position = new V3();
        this.rotation = new V3();
        this.scale = new V3(1, 1, 1);
        this.matrix = new Matrix4();
        this.matrixWorld = new Matrix4();
    }

    /** 同 Object3D.add(...objects)：可变参数，且从原父节点摘除后再挂入。 */
    add(...objects) {
        objects.forEach((child) => {
            if (child.parent) child.parent.remove(child);
            this.children.push(child);
            child.parent = this;
        });
        return this;
    }

    remove(child) {
        this.children = this.children.filter((item) => item !== child);
        return this;
    }

    clear() {
        this.children = [];
    }

    traverse(fn) {
        fn(this);
        this.children.forEach((child) => child.traverse && child.traverse(fn));
    }

    /** 同 Object3D.updateMatrixWorld(force)：祖先最新后，递归刷新自身与全部子孙。 */
    updateMatrixWorld() {
        if (this.parent) this.parent.updateMatrixWorld();
        this.refreshWorld();
        return this;
    }

    /** 同 Object3D.updateWorldMatrix(updateParents, false)：只刷新祖先与自身。 */
    updateWorldMatrix() {
        if (this.parent) this.parent.updateWorldMatrix();
        this.composeWorld();
        return this;
    }

    composeWorld() {
        this.matrix.compose(this.position, this.rotation, this.scale);
        this.matrixWorld = this.parent
            ? this.parent.matrixWorld.clone().multiply(this.matrix)
            : this.matrix.clone();
    }

    refreshWorld() {
        this.composeWorld();
        this.children.forEach((child) => child.refreshWorld());
    }

    worldToLocal(v) { return v.applyMatrix4(this.matrixWorld.clone().invert()); }

    clone() {
        const copy = new Obj();
        copy.userData = { ...this.userData };
        copy.position.copy(this.position);
        copy.rotation.copy(this.rotation);
        copy.scale.copy(this.scale);
        this.children.forEach((child) => copy.add(child.clone()));
        return copy;
    }
}

class Mesh extends Obj {
    constructor(geometry, material) {
        super();
        this.geometry = geometry;
        this.material = material;
        this.isMesh = true;
    }

    clone() {
        const copy = new Mesh(this.geometry, this.material);
        copy.userData = { ...this.userData };
        copy.position.copy(this.position);
        copy.rotation.copy(this.rotation);
        copy.scale.copy(this.scale);
        this.children.forEach((child) => copy.add(child.clone()));
        return copy;
    }
}

class Sprite extends Obj {
    constructor(material) {
        super();
        this.material = material;
        this.isSprite = true;
    }
}

function fakeThree() {
    const material = function Material() { return { dispose() {} }; };
    return {
        Group: Obj,
        Mesh,
        Sprite,
        BufferGeometry,
        Box3,
        Matrix4,
        Vector3: V3,
        SphereGeometry: function SphereGeometry(radius = 1) { return boxGeometry(radius * 2, radius * 2, radius * 2); },
        BoxGeometry: function BoxGeometry(w = 1, h = 1, d = 1) { return boxGeometry(w, h, d); },
        CylinderGeometry: function CylinderGeometry(rTop = 1, rBottom = 1, height = 1) {
            const r = Math.max(rTop, rBottom) * 2;
            return boxGeometry(r, height, r);
        },
        ConeGeometry: function ConeGeometry(radius = 1, height = 1) { return boxGeometry(radius * 2, height, radius * 2); },
        TorusGeometry: function TorusGeometry(radius = 1, tube = 0.4) {
            const d = (radius + tube) * 2;
            return boxGeometry(d, d, tube * 2);
        },
        OctahedronGeometry: function OctahedronGeometry(radius = 1) { return boxGeometry(radius * 2, radius * 2, radius * 2); },
        CircleGeometry: function CircleGeometry(radius = 1) { return boxGeometry(radius * 2, radius * 2, 0); },
        PlaneGeometry: function PlaneGeometry(w = 1, h = 1) { return boxGeometry(w, h, 0); },
        MeshStandardMaterial: material,
        MeshLambertMaterial: material,
        MeshBasicMaterial: material,
        LineBasicMaterial: material,
        LineDashedMaterial: material,
        SpriteMaterial: material,
        Color: function Color() { return { multiplyScalar() { return this; } }; },
        CanvasTexture: function CanvasTexture() { return { dispose() {}, needsUpdate: false }; },
        GridHelper: function GridHelper() { return new Obj(); },
        PerspectiveCamera: function PerspectiveCamera() {
            const camera = new Obj();
            camera.lookAt = () => {};
            camera.updateProjectionMatrix = () => {};
            camera.getWorldDirection = (target) => target.set(0, 0, -1);
            return camera;
        },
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

/** 给角色补一块实测 GLB 人台尺寸的身体盒（程序化人偶整体落在盒内）。 */
const GLB_BODY = "var solid = new THREE.Mesh(new THREE.BoxGeometry(0.5, 1.75, 0.44), new THREE.MeshStandardMaterial({ color: 0x3366ff }));\n"
    + 'solid.position.y = 0.875;\n'
    + "actors['%s'].add(solid);";
const withBody = (name) => GLB_BODY.replace('%s', name);

// 安和里楼道：左墙内表面 x=0.75，两张拆迁通知贴墙（世界布景件）
const CORRIDOR_WORLD = [
    "startScene('安和里楼道');",
    "makeStage('左墙', 0.12, 12.0, 0.81, 4.0, {h: 3.0});",
    "makeProp('拆迁通知旧', 0.72, 2.9, {id: 'prop_103', y: 1.5});",
    "makeProp('拆迁通知新', 0.72, 3.1, {id: 'prop_104', y: 1.5});",
].join('\n');

const shot = (title, code, worldCode = CORRIDOR_WORLD, isSegmentStart = false) => ({
    title,
    three_scene: {
        kind: 'three_code',
        world_code: worldCode,
        location_id: 6925,
        is_segment_start: isSegmentStart,
        code,
    },
});

// 程野站到左墙通知旁（距「拆迁通知新」0.47 米，通知在他右手边）
const CHENG_YE = "makeActor('程野', 0.25, 3.1, {facing: 180});\n" + withBody('程野') + '\n'
    + 'setCamera(0.25, 1.55, 2.15, 0.25, 1.52, 3.1, 45);';

describe('liftHandheldProps 按真实几何相交判定（world300 分镜6「贴纸浮空」回归）', () => {
    let restoreCanvas;
    beforeEach(() => {
        restoreCanvas = installCanvas();
        invalidateWorldReplayCache();
        return () => restoreCanvas && restoreCanvas();
    });

    it('桩自检：角色身体盒 = 补进去的 GLB 人台尺寸（程序化人偶整体落在盒内）', () => {
        // 下面所有用例的坐标都按这块盒推算；程序化人偶若有部位伸出盒外，用例期望就不再成立
        const code = "makeActor('李卫国', 0, 0, {facing: 0});\n" + withBody('李卫国')
            + '\nsetCamera(0, 1.6, 4, 0, 1, 0, 45);';
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, "startScene('客厅');", true)], 0);
        const box = new Box3().setFromObject(ctx.actors['李卫国']);
        expect(box.min.x).toBeCloseTo(-0.25, 5);
        expect(box.max.x).toBeCloseTo(0.25, 5);
        expect(box.min.z).toBeCloseTo(-0.22, 5);
        expect(box.max.z).toBeCloseTo(0.22, 5);
        expect(box.max.y).toBeCloseTo(1.75, 5);
        expect(box.min.y).toBeGreaterThan(-0.01);
        expect(box.min.y).toBeLessThan(0.01);
    });

    it('贴墙的通知与人偶不相交：角色站到旁边也不搬', () => {
        const previews = [
            // 分镜3 在段链上自己建的那张「拆迁通知」同样贴墙
            shot('分镜3', "makeProp('拆迁通知', 0.7, 3.0, {id: 'prop_002', y: 1.5, build: function (group) {\n"
                + "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.02, 0.42, 0.3), new THREE.MeshLambertMaterial({ color: 0xd8cfc4 })));\n"
                + '}});\nsetCamera(0.32, 1.52, 3.0, 0.72, 1.5, 3.0, 45);', CORRIDOR_WORLD, true),
            shot('分镜5', CHENG_YE),
            shot('分镜6', 'setCamera(0.25, 1.55, 2.15, 0.25, 1.52, 3.1, 45);'),
        ];
        const { ctx } = replayToIndex(fakeThree(), previews, 2);
        expect(ctx.replayErrors).toEqual([]);
        expect(ctx.replayWarnings).toEqual([]);
        expect(ctx.props.prop_103.position.x).toBe(0.72);
        expect(ctx.props.prop_103.position.z).toBe(2.9);
        expect(ctx.props.prop_104.position.x).toBe(0.72);
        expect(ctx.props.prop_104.position.z).toBe(3.1);
        expect(ctx.props.prop_002.position.x).toBe(0.7);
        expect(ctx.props.prop_002.position.z).toBe(3.0);
    });

    it('世界布景件即使与角色完全相交也不搬', () => {
        const world = "startScene('安和里楼道');\nmakeProp('吊灯', 0.25, 3.1, {id: 'prop_101', y: 0.9});";
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', CHENG_YE, world, true)], 0);
        expect(ctx.props.prop_101.position.x).toBe(0.25);
        expect(ctx.props.prop_101.position.z).toBe(3.1);
    });

    it('占位球伸进人偶范围（相交 ≥25%、中心在盒外）：推到小腿前方', () => {
        // 没写 build → 渲染成半径 0.16 的占位球；球心在程野右手边 0.30 米，
        // 球体有 11 厘米伸进半肩宽 0.25 的身体范围（34% 体积）
        const code = CHENG_YE + "\nmakeProp('手机', 0.55, 3.1, {id: 'prop_010', y: 0.8});";
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, CORRIDOR_WORLD, true)], 0);
        // 前方 0.34 米（程野朝 -Z）+ 右手侧 0.12 米（横向钳位）
        expect(ctx.props.prop_010.position.x).toBeCloseTo(0.37, 5);
        expect(ctx.props.prop_010.position.z).toBeCloseTo(2.76, 5);
    });

    it('只擦到人偶边缘（相交 <25%、中心在盒外）：留在原处', () => {
        // 球心偏到 0.37 米：只有 4 厘米伸进身体范围（12.5% 体积）
        const code = CHENG_YE + "\nmakeProp('手机', 0.62, 3.1, {id: 'prop_010', y: 0.8});";
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, CORRIDOR_WORLD, true)], 0);
        expect(ctx.props.prop_010.position.x).toBe(0.62);
        expect(ctx.props.prop_010.position.z).toBe(3.1);
    });

    it('道具中心落在人偶盒内即算被挡（即使相交体积不足 25%）', () => {
        // 球心在人偶盒的头顶前侧角上：相交约 19%，但中心在盒内
        const code = CHENG_YE + "\nmakeProp('金钵', 0.03, 2.9, {id: 'prop_011', y: 1.73});";
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, CORRIDOR_WORLD, true)], 0);
        expect(ctx.props.prop_011.position.x).toBeCloseTo(0.13, 5);
        expect(ctx.props.prop_011.position.z).toBeCloseTo(2.76, 5);
    });

    it('已经在身前 0.34 米以外的道具不动，即使相交够多', () => {
        // 0.8 米进深的箱子，中心在程野前方 0.34 米、右手边 0.14 米：相交 27%
        const code = CHENG_YE + "\nmakeProp('木箱', 0.39, 2.76, {id: 'prop_012', y: 0.8, build: function (group) {\n"
            + "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.3, 0.8), new THREE.MeshLambertMaterial({ color: 0x8a6a42 })));\n"
            + '}});';
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, CORRIDOR_WORLD, true)], 0);
        // 若被外推，横向 0.14 会被钳到 0.12（x=0.37）
        expect(ctx.props.prop_012.position.x).toBe(0.39);
        expect(ctx.props.prop_012.position.z).toBe(2.76);
    });

    it('角色朝向任意角度判定不失真：朝 +X 时身侧的占位球同样处理', () => {
        const world = "startScene('客厅');";
        const code = "makeActor('李卫国', 1, 2, {facing: 90});\n" + withBody('李卫国')
            + "\nmakeProp('手机', 1, 1.7, {id: 'prop_010', y: 0.8});\nsetCamera(-2, 1.6, 2, 1, 1, 2, 45);";
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, world, true)], 0);
        // 前方 0.34 米（+X）+ 横向 -0.12（朝 +X 时右手边是 -Z）
        expect(ctx.props.prop_010.position.x).toBeCloseTo(1.34, 5);
        expect(ctx.props.prop_010.position.z).toBeCloseTo(1.88, 5);
    });

    it('以实际相交的角色为准，不是离道具最近的角色', () => {
        // 甲离纸更近（0.27 米）但没碰到；乙在纸后方 0.28 米，纸有 30% 伸进乙的范围
        const world = "startScene('诊馆');";
        const code = "makeActor('甲', 0.64, 0, {facing: 0});\n" + withBody('甲')
            + "\nmakeActor('乙', 0.37, -0.28, {facing: 0});\n" + withBody('乙')
            + "\nmakeProp('诊录册', 0.37, 0, {id: 'prop_020', y: 1.0, build: function (group) {\n"
            + "  group.add(new THREE.Mesh(new THREE.BoxGeometry(0.02, 0.4, 0.3), new THREE.MeshLambertMaterial({ color: 0xd8cfc4 })));\n"
            + '}});\nsetCamera(-2, 1.6, 2, 0.4, 1, 0, 45);';
        const { ctx } = replayToIndex(fakeThree(), [shot('分镜1', code, world, true)], 0);
        // 乙朝 +Z：推到乙身前 0.34 米 = z 0.06；若按「最近角色甲」处理会落到 (0.52, 0.34)
        expect(ctx.props.prop_020.position.x).toBeCloseTo(0.37, 5);
        expect(ctx.props.prop_020.position.z).toBeCloseTo(0.06, 5);
    });
});
