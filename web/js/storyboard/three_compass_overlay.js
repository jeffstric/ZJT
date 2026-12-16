/**
 * 空间方位球（类 Blender 导航球）的可复用实现。
 *
 * 独立小场景只画五根方位轴（北 / 东 / 南 / 西 / 上），叠加渲染在主画布上
 * 由宿主提供的定位元素处；叠加相机姿态与主视图同步（从注视点看向相机
 * 方向），拖拽 / 滚轮 / 对话改机位时实时跟转。方位口径与对话调整的罗盘
 * 约定一致（北=+Z、东=+X、上=+Y，见 services/storyboard_spatial/compass.py）。
 *
 * 宿主（分镜 3D 预览、场景 3D 编辑器…）需要做的：
 * 1. 在主画布上方放一个定位元素，圆环底框由宿主的 CSS 提供；
 * 2. 每帧主场景画完后调用 `render(mainCamera, target)`——必须最后画，
 *    否则会被全屏重绘覆盖；
 * 3. 销毁时调用 `dispose()`。
 *
 * THREE 与渲染器由宿主注入，本模块不自行加载 three。默认把罗盘区域清成
 * 透明、露出定位元素背后的页面底色；画布本身不透明（WebGLRenderer 未开
 * alpha）的宿主传 `clearColor` / `clearAlpha` 指定该区域的底色。
 */

// 红=北(+Z)、绿=东(+X)、灰=南/西、蓝=上(+Y)
const AXES = [
    { dir: [0, 0, 1], color: 0xe04b3a, label: '北', labelColor: '#e04b3a' },
    { dir: [1, 0, 0], color: 0x34a46f, label: '东', labelColor: '#2c8a5d' },
    { dir: [0, 0, -1], color: 0x7c8aa0, label: '南', labelColor: '#7c8aa0' },
    { dir: [-1, 0, 0], color: 0x7c8aa0, label: '西', labelColor: '#7c8aa0' },
    { dir: [0, 1, 0], color: 0x4f8ef7, label: '上', labelColor: '#4f8ef7' },
];

/**
 * 创建方位球叠加层。
 *
 * @param {object} options
 * @param {object} options.THREE 宿主已加载的 three 命名空间
 * @param {object} options.renderer 主视图的 WebGLRenderer（与主场景共用）
 * @param {HTMLElement} options.viewport 主画布所在容器，定位元素的位置相对它换算
 * @param {HTMLElement} options.anchor 罗盘定位元素（圆环底框）
 * @param {number} [options.clearColor=0x000000] 罗盘区域底色
 * @param {number} [options.clearAlpha=0] 罗盘区域底色透明度
 * @returns {{ render: Function, dispose: Function }}
 */
export function createCompassOverlay({
    THREE, renderer, viewport, anchor, clearColor = 0x000000, clearAlpha = 0,
}) {
    let scene = null;
    let camera = null;

    /** 字标：画进小 canvas 再做成 Sprite，始终正对叠加相机。 */
    function makeLabel(text, color) {
        const canvas = document.createElement('canvas');
        canvas.width = 64;
        canvas.height = 64;
        const ctx = canvas.getContext('2d');
        ctx.font = 'bold 44px sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillStyle = color;
        ctx.fillText(text, 32, 34);
        const sprite = new THREE.Sprite(new THREE.SpriteMaterial({
            map: new THREE.CanvasTexture(canvas),
            transparent: true,
            depthWrite: false,
        }));
        sprite.scale.set(0.55, 0.55, 1);
        return sprite;
    }

    // 中空透明：不画球壳 / 填充，只有方位线与字标（圆环底由宿主 CSS 提供）
    function build() {
        scene = new THREE.Scene();
        camera = new THREE.OrthographicCamera(-1.75, 1.75, 1.75, -1.75, 0.1, 10);
        const up = new THREE.Vector3(0, 1, 0);
        for (const { dir, color, label, labelColor } of AXES) {
            const v = new THREE.Vector3(dir[0], dir[1], dir[2]);
            scene.add(new THREE.Line(
                new THREE.BufferGeometry().setFromPoints([
                    v.clone().multiplyScalar(-0.35), v.clone().multiplyScalar(1.05),
                ]),
                new THREE.LineBasicMaterial({ color, transparent: true, opacity: 0.95 }),
            ));
            const tip = new THREE.Mesh(
                new THREE.ConeGeometry(0.09, 0.26, 10),
                new THREE.MeshBasicMaterial({ color }),
            );
            tip.position.copy(v.clone().multiplyScalar(1.05));
            tip.quaternion.setFromUnitVectors(up, v);
            scene.add(tip);
            const text = makeLabel(label, labelColor);
            text.position.copy(v.clone().multiplyScalar(1.42));
            scene.add(text);
        }
    }

    /**
     * 把方位球画到定位元素处。每帧主场景渲完后调用。
     *
     * @param {object} mainCamera 主视图相机（读 position）
     * @param {{x:number,y:number,z:number}} target 主视图注视点
     */
    function render(mainCamera, target) {
        if (!anchor || !viewport) return;
        const viewRect = viewport.getBoundingClientRect();
        const rect = anchor.getBoundingClientRect();
        const size = Math.min(rect.width, rect.height);
        // 定位元素隐藏（display:none）时不画
        if (!(size >= 1)) return;
        if (!scene) build();

        // 画布铺满 viewport，定位元素位置换算成画布坐标；WebGL 原点在左下角
        const left = rect.left - viewRect.left + (rect.width - size) / 2;
        const bottom = viewRect.height - (rect.top - viewRect.top + (rect.height + size) / 2);

        // 叠加相机姿态 = 主视图姿态（从注视点看向相机），方位球随之旋转
        const dir = mainCamera.position.clone().sub(target);
        if (dir.lengthSq() < 1e-6) dir.set(0, 1, 0);
        dir.normalize();
        camera.position.copy(dir).multiplyScalar(4.2);
        camera.up.set(0, 1, 0);
        camera.lookAt(0, 0, 0);

        // 保存并在画完后还原渲染状态：宿主的下一帧主渲染不必自己重置视口
        const prevViewport = renderer.getViewport(new THREE.Vector4());
        const prevScissor = renderer.getScissor(new THREE.Vector4());
        const prevScissorTest = renderer.getScissorTest();
        const prevClear = renderer.getClearColor(new THREE.Color());
        const prevClearAlpha = renderer.getClearAlpha();
        renderer.setScissorTest(true);
        renderer.setViewport(left, bottom, size, size);
        renderer.setScissor(left, bottom, size, size);
        renderer.setClearColor(clearColor, clearAlpha);
        renderer.clear(true, true, true);
        renderer.render(scene, camera);
        renderer.setClearColor(prevClear, prevClearAlpha);
        renderer.setScissorTest(prevScissorTest);
        renderer.setScissor(prevScissor.x, prevScissor.y, prevScissor.z, prevScissor.w);
        renderer.setViewport(prevViewport.x, prevViewport.y, prevViewport.z, prevViewport.w);
    }

    /** 释放方位球的几何 / 材质 / 字标贴图；之后可再次 render（会重建）。 */
    function dispose() {
        if (!scene) return;
        scene.traverse((node) => {
            if (node.geometry) node.geometry.dispose();
            const materials = Array.isArray(node.material) ? node.material : [node.material];
            for (const material of materials) {
                if (!material) continue;
                if (material.map) material.map.dispose();
                material.dispose();
            }
        });
        scene = null;
        camera = null;
    }

    return { render, dispose };
}
