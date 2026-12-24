/**
 * 空间方位球可复用模块（three_compass_overlay.js）测试：
 * 叠加相机姿态与主视图同步、按定位元素裁剪渲染区、渲染后还原渲染状态、
 * 自定义底色、资源释放、场景朝向元数据（basis / setBasis）下的轴向重建；
 * 以及宿主接入守卫（分镜 3D 预览接入共享模块；场景 3D 编辑器已改为 iframe 宿主）。
 *
 * 模块不自行加载 three，THREE 与渲染器由宿主注入——这里用最小假实现做行为级断言，
 * 不依赖 WebGL。
 */
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createCompassOverlay } from '../js/storyboard/three_compass_overlay.js';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

// ---------- 最小假 THREE ----------

class Vec3 {
    constructor(x = 0, y = 0, z = 0) {
        this.x = x;
        this.y = y;
        this.z = z;
    }
    set(x, y, z) {
        this.x = x;
        this.y = y;
        this.z = z;
        return this;
    }
    copy(v) {
        return this.set(v.x, v.y, v.z);
    }
    clone() {
        return new Vec3(this.x, this.y, this.z);
    }
    sub(v) {
        this.x -= v.x;
        this.y -= v.y;
        this.z -= v.z;
        return this;
    }
    lengthSq() {
        return this.x * this.x + this.y * this.y + this.z * this.z;
    }
    normalize() {
        const n = Math.sqrt(this.lengthSq()) || 1;
        return this.set(this.x / n, this.y / n, this.z / n);
    }
    multiplyScalar(s) {
        this.x *= s;
        this.y *= s;
        this.z *= s;
        return this;
    }
}

class Vec4 extends Vec3 {
    constructor(x = 0, y = 0, z = 0, w = 1) {
        super(x, y, z);
        this.w = w;
    }
    set(x, y, z, w) {
        super.set(x, y, z);
        this.w = w;
        return this;
    }
    copy(v) {
        return this.set(v.x, v.y, v.z, v.w);
    }
}

class Object3D {
    constructor() {
        this.position = new Vec3();
        this.up = new Vec3();
        this.scale = new Vec3();
        this.quaternion = { setFromUnitVectors: vi.fn() };
        this.children = [];
        this.lookAt = vi.fn();
    }
    add(child) {
        this.children.push(child);
        return this;
    }
    traverse(cb) {
        cb(this);
        for (const child of this.children) child.traverse(cb);
    }
}

const disposed = [];
/** 可释放资源（几何 / 材质 / 贴图）的基类：dispose 记到 disposed 供断言。 */
class Resource {
    constructor(kind) {
        this.kind = kind;
        this.dispose = vi.fn(() => disposed.push(kind));
    }
}

function makeThree() {
    class Scene extends Object3D {}
    class OrthographicCamera extends Object3D {}
    class Geometry extends Resource {
        constructor() {
            super('geometry');
            this.points = null;
        }
        setFromPoints(points) {
            this.points = points;
            return this;
        }
    }
    class Material extends Resource {
        constructor() {
            super('material');
        }
    }
    class SpriteMaterial extends Material {
        constructor(options) {
            super();
            this.map = options.map;
        }
    }
    class CanvasTexture extends Resource {
        constructor() {
            super('texture');
        }
    }
    class MeshLike extends Object3D {
        constructor(geometry, material) {
            super();
            this.geometry = geometry;
            this.material = material;
        }
    }
    class Sprite extends Object3D {
        constructor(material) {
            super();
            this.material = material;
        }
    }
    return {
        Vector3: Vec3,
        Vector4: Vec4,
        Color: class Color {},
        Scene,
        OrthographicCamera,
        BufferGeometry: Geometry,
        ConeGeometry: Geometry,
        LineBasicMaterial: Material,
        MeshBasicMaterial: Material,
        SpriteMaterial,
        CanvasTexture,
        Line: MeshLike,
        Mesh: MeshLike,
        Sprite,
    };
}

/** 假渲染器：带可读写状态并记录调用，对应 three 的 viewport / scissor / clear 接口。 */
function makeRenderer() {
    const state = {
        viewport: [0, 0, 800, 450], scissor: [5, 6, 7, 8], scissorTest: false, clear: [0x123456, 0.5],
    };
    const calls = [];
    const set = (name, key, pick) => (...args) => {
        calls.push([name, ...args]);
        state[key] = pick ? pick(args) : args[0];
    };
    // three 的 setClearColor 既接受颜色数也接受 Color 实例（getClearColor 的返回值）
    const toHex = (color) => (color && typeof color === 'object' ? color.hex : color);
    return {
        state,
        calls,
        names: () => calls.map((call) => call[0]),
        getViewport: (target) => target.set(...state.viewport),
        getScissor: (target) => target.set(...state.scissor),
        getScissorTest: () => state.scissorTest,
        getClearColor: (target) => {
            target.hex = state.clear[0];
            return target;
        },
        getClearAlpha: () => state.clear[1],
        setViewport: set('setViewport', 'viewport', (args) => args),
        setScissor: set('setScissor', 'scissor', (args) => args),
        setScissorTest: set('setScissorTest', 'scissorTest'),
        setClearColor: (color, alpha) => set('setClearColor', 'clear', (args) => args)(toHex(color), alpha),
        clear: (...args) => calls.push(['clear', ...args]),
        render: (...args) => calls.push(['render', ...args]),
    };
}

function makeRect(rect) {
    return { getBoundingClientRect: () => rect };
}

// 画布容器 800×450；罗盘定位元素贴右上角（76×76 圆环）
const VIEWPORT_RECT = { left: 100, top: 50, width: 800, height: 450 };
const ANCHOR_RECT = { left: 814, top: 60, width: 76, height: 76 };
const ORIGIN = { x: 0, y: 0, z: 0 };

let ctx2d;

beforeEach(() => {
    // jsdom 不实现 canvas 2d 上下文（getContext 返回 null），字标绘制需要桩
    disposed.length = 0;
    ctx2d = { font: '', textAlign: '', textBaseline: '', fillStyle: '', fillText: vi.fn() };
    const realCreateElement = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation((tag, ...rest) => {
        if (String(tag).toLowerCase() === 'canvas') {
            return { width: 0, height: 0, getContext: () => ctx2d };
        }
        return realCreateElement(tag, ...rest);
    });
});

afterEach(() => {
    vi.restoreAllMocks();
});

function setup(options = {}, cameraPosition = [3, 4, 0]) {
    const THREE = makeThree();
    const renderer = makeRenderer();
    const compass = createCompassOverlay({
        THREE,
        renderer,
        viewport: makeRect(VIEWPORT_RECT),
        anchor: makeRect(ANCHOR_RECT),
        ...options,
    });
    const camera = { position: new THREE.Vector3(...cameraPosition) };
    const renderedCamera = () => renderer.calls.find((call) => call[0] === 'render')[2];
    return { THREE, renderer, compass, camera, renderedCamera };
}

describe('createCompassOverlay', () => {
    it('首次 render 才建场景，并按定位元素在画布上裁剪出罗盘区域', () => {
        const { renderer, compass, camera } = setup();
        expect(renderer.calls).toEqual([]);

        compass.render(camera, ORIGIN);

        // 画布坐标原点在左下角：left = 814-100，bottom = 450-(60-50+76)
        expect(renderer.calls).toContainEqual(['setViewport', 714, 364, 76, 76]);
        expect(renderer.calls).toContainEqual(['setScissor', 714, 364, 76, 76]);
        expect(renderer.names().indexOf('clear')).toBeLessThan(renderer.names().indexOf('render'));
        // 五根方位轴，每根 = 线 + 锥尖 + 字标
        const scene = renderer.calls.find((call) => call[0] === 'render')[1];
        expect(scene.children).toHaveLength(15);
        expect(ctx2d.fillText.mock.calls.map((call) => call[0])).toEqual(['北', '东', '南', '西', '上']);
    });

    it('叠加相机姿态与主视图同步：从注视点看向相机，距离 4.2，不改动主相机', () => {
        const { compass, camera, renderedCamera } = setup({}, [3, 4, 0]);

        compass.render(camera, ORIGIN);

        // dir = normalize((3,4,0) - (0,0,0)) = (0.6,0.8,0)，×4.2
        const overlayCamera = renderedCamera();
        expect(overlayCamera.position.x).toBeCloseTo(2.52, 10);
        expect(overlayCamera.position.y).toBeCloseTo(3.36, 10);
        expect(overlayCamera.position.z).toBeCloseTo(0, 10);
        expect(overlayCamera.up).toEqual({ x: 0, y: 1, z: 0 });
        expect(overlayCamera.lookAt).toHaveBeenCalledWith(0, 0, 0);
        expect(camera.position).toEqual({ x: 3, y: 4, z: 0 });
    });

    it('主相机与注视点重合时退回从正上方看', () => {
        const { compass, camera, renderedCamera } = setup({}, [2, 1, 3]);

        compass.render(camera, { x: 2, y: 1, z: 3 });

        const overlayCamera = renderedCamera();
        expect(overlayCamera.position.x).toBeCloseTo(0, 10);
        expect(overlayCamera.position.y).toBeCloseTo(4.2, 10);
        expect(overlayCamera.position.z).toBeCloseTo(0, 10);
    });

    it('画完后还原视口 / 裁剪 / 清除色，宿主的下一帧主渲染不必自己重置', () => {
        const { renderer, compass, camera } = setup();
        const before = JSON.stringify(renderer.state);

        compass.render(camera, ORIGIN);

        expect(JSON.stringify(renderer.state)).toBe(before);
        // 罗盘默认清成透明，露出定位元素背后的页面底色
        expect(renderer.calls).toContainEqual(['setClearColor', 0x000000, 0]);
        expect(renderer.calls).toContainEqual(['setClearColor', 0x123456, 0.5]);
    });

    it('画布不透明的宿主可指定罗盘区域底色（场景 3D 编辑器用法）', () => {
        const { renderer, compass, camera } = setup({ clearColor: 0x101826, clearAlpha: 1 });

        compass.render(camera, ORIGIN);

        expect(renderer.calls).toContainEqual(['setClearColor', 0x101826, 1]);
        expect(renderer.state.clear).toEqual([0x123456, 0.5]);
    });

    it('定位元素隐藏（尺寸为 0）时不渲染', () => {
        const { renderer, compass, camera } = setup({ anchor: makeRect({ left: 0, top: 0, width: 0, height: 0 }) });

        compass.render(camera, ORIGIN);

        expect(renderer.calls).toEqual([]);
    });

    it('定位元素不是正方形时取短边并居中', () => {
        const { renderer, compass, camera } = setup({
            anchor: makeRect({ left: 800, top: 60, width: 100, height: 60 }),
        });

        compass.render(camera, ORIGIN);

        // left = 800-100+(100-60)/2，bottom = 450-(60-50+(60+60)/2)
        expect(renderer.calls).toContainEqual(['setViewport', 720, 380, 60, 60]);
    });

    it('dispose 释放全部几何 / 材质 / 字标贴图，之后 render 会重建', () => {
        const { renderer, compass, camera } = setup();
        compass.render(camera, ORIGIN);
        const scene = renderer.calls.find((call) => call[0] === 'render')[1];

        compass.dispose();

        // 每根轴：线几何 + 锥体几何 + 3 个材质 + 1 张字标贴图
        expect(disposed.filter((kind) => kind === 'geometry')).toHaveLength(10);
        expect(disposed.filter((kind) => kind === 'material')).toHaveLength(15);
        expect(disposed.filter((kind) => kind === 'texture')).toHaveLength(5);
        scene.traverse((node) => {
            if (node.geometry) expect(node.geometry.dispose).toHaveBeenCalledTimes(1);
        });

        const renders = () => renderer.calls.filter((call) => call[0] === 'render').length;
        const before = renders();
        compass.render(camera, ORIGIN);
        expect(renders()).toBe(before + 1);
    });

    // 每根轴在场景里占三个子节点：线、锥尖、字标；锥尖落在 轴向 × 1.05
    // （+ 0 把取反产生的 -0 归一，toEqual 区分 ±0）
    const tipOf = (scene, axis) => scene.children[axis * 3 + 1].position;
    const xyz = (vec) => [vec.x + 0, vec.y + 0, vec.z + 0];

    it('默认轴向：北=-Z、东=+X（与对话调整的罗盘约定同口径）', () => {
        const { renderer, compass, camera } = setup();
        compass.render(camera, ORIGIN);

        const scene = renderer.calls.find((call) => call[0] === 'render')[1];
        expect(xyz(tipOf(scene, 0))).toEqual([0, 0, -1.05]);
        expect(xyz(tipOf(scene, 1))).toEqual([1.05, 0, 0]);
        expect(xyz(tipOf(scene, 2))).toEqual([0, 0, 1.05]);
        expect(xyz(tipOf(scene, 3))).toEqual([-1.05, 0, 0]);
        expect(xyz(tipOf(scene, 4))).toEqual([0, 1.05, 0]);
    });

    it('basis 传入场景朝向元数据：水平四轴按北 / 东世界向量重建，字标不变', () => {
        // GLB 墙名解析：北=+X、东=-Z（房间相对默认轴向转了 90°）
        const { renderer, compass, camera } = setup({ basis: { north: [1, 0], east: [0, -1] } });
        compass.render(camera, ORIGIN);

        const scene = renderer.calls.find((call) => call[0] === 'render')[1];
        expect(xyz(tipOf(scene, 0))).toEqual([1.05, 0, 0]);
        expect(xyz(tipOf(scene, 1))).toEqual([0, 0, -1.05]);
        expect(xyz(tipOf(scene, 2))).toEqual([-1.05, 0, 0]);
        expect(xyz(tipOf(scene, 3))).toEqual([0, 0, 1.05]);
        expect(xyz(tipOf(scene, 4))).toEqual([0, 1.05, 0]);
        expect(ctx2d.fillText.mock.calls.map((call) => call[0])).toEqual(['北', '东', '南', '西', '上']);
    });

    it('setBasis：轴向不变不重建；变化后释放旧场景，下一次 render 按新轴向重建', () => {
        const { renderer, compass, camera } = setup();
        compass.render(camera, ORIGIN);
        const renderedScenes = () => renderer.calls.filter((call) => call[0] === 'render').map((call) => call[1]);

        // null 与默认轴向等价：不重建，场景复用
        expect(compass.setBasis(null)).toBe(false);
        compass.render(camera, ORIGIN);
        expect(renderedScenes()[1]).toBe(renderedScenes()[0]);
        expect(disposed).toHaveLength(0);

        // 北=+Z、东=-X：旧场景资源全部释放，换新场景
        expect(compass.setBasis({ north: [0, 1], east: [-1, 0] })).toBe(true);
        expect(disposed.filter((kind) => kind === 'geometry')).toHaveLength(10);
        compass.render(camera, ORIGIN);
        const rebuilt = renderedScenes()[2];
        expect(rebuilt).not.toBe(renderedScenes()[0]);
        expect(xyz(tipOf(rebuilt, 0))).toEqual([0, 0, 1.05]);
        expect(xyz(tipOf(rebuilt, 1))).toEqual([-1.05, 0, 0]);
    });

    it('basis 脏数据（零向量 / 缺侧）整体回退默认轴向', () => {
        const zero = setup({ basis: { north: [0, 0], east: [1, 0] } });
        zero.compass.render(zero.camera, ORIGIN);
        const zeroScene = zero.renderer.calls.find((call) => call[0] === 'render')[1];
        expect(xyz(tipOf(zeroScene, 0))).toEqual([0, 0, -1.05]);

        disposed.length = 0;
        const partial = setup({ basis: { north: [1, 0] } });
        partial.compass.render(partial.camera, ORIGIN);
        const partialScene = partial.renderer.calls.find((call) => call[0] === 'render')[1];
        expect(xyz(tipOf(partialScene, 0))).toEqual([0, 0, -1.05]);
    });
});

describe('宿主接入守卫', () => {
    it('分镜 3D 预览改用可复用函数，不再自建方位球场景，关闭时释放', () => {
        const source = readSource('web/js/storyboard/spatial_3d_preview.js');
        expect(source).toContain("import { createCompassOverlay } from './three_compass_overlay.js';");
        expect(source).not.toContain('_buildCompassScene');
        expect(source).not.toContain('_compassScene');
        expect(source).toMatch(/this\._compass\.dispose\(\);\s*this\._compass = null;/);
        // 方位球必须在主场景 / 画中画之后叠加
        const animate = source.slice(source.indexOf('    _animate() {'), source.indexOf('    _disposeObject(obj) {'));
        expect(animate.indexOf('this.renderer.render(this.scene, this.camera)'))
            .toBeLessThan(animate.indexOf('this._renderCompass(target)'));
        // 场景朝向元数据（GLB 墙名解析的北 / 东向量）经 basis / setBasis 进入共享模块
        expect(source).toContain('basis: this._worldCompassBasis,');
        expect(source).toContain('this._compass.setBasis(this._worldCompassBasis);');
    });

    it('场景 3D 编辑器是 iframe 宿主（网页版编辑器自带方位指示器），页内不再挂罗盘', () => {
        const source = readSource('web/js/storyboard/location_world_editor.js');
        expect(source).not.toContain('three_compass_overlay.js');
        expect(source).not.toContain('<div class="lwe-compass"');
        expect(source).toContain("document.getElementById('lwe-frame')");
        // 网页版编辑器自带方位指示器：+x 东 / -z 北，与共享模块默认轴向同口径
        const editor = readSource('web/editor.html');
        expect(editor).toContain('id="axisGizmo"');
        expect(editor).toContain("{ v: new THREE.Vector3(1, 0, 0), c: '#d9534f', pos: '东', neg: '西' }");
        expect(editor).toContain("{ v: new THREE.Vector3(0, 0, 1), c: '#4a7ab0', pos: '南', neg: '北' }");
    });
});
