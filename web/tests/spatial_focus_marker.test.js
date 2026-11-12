/**
 * 机位焦点是中空十字，不是实心黄球。视线两端用 setCamera 的 eye / target。
 */
import { describe, expect, it } from 'vitest';
import { makeCameraGizmoFromInfo } from '../js/storyboard/spatial_3d_preview.js';

function vec(x = 0, y = 0, z = 0) {
    const v = { x: Number(x) || 0, y: Number(y) || 0, z: Number(z) || 0 };
    v.set = (a, b, c) => {
        v.x = Number(a) || 0;
        v.y = Number(b) || 0;
        v.z = Number(c) || 0;
        return v;
    };
    v.copy = (other) => v.set(other.x, other.y, other.z);
    v.clone = () => vec(v.x, v.y, v.z);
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
        },
        add(child) {
            this.children.push(child);
            child.parent = this;
            return this;
        },
        lookAt() {},
        localToWorld(value) { return value.clone(); },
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
        Sprite: function Sprite(material) {
            const sprite = obj3d();
            sprite.isSprite = true;
            sprite.material = material;
            return sprite;
        },
        Line: function Line(geometry, material) {
            const line = obj3d();
            line.geometry = geometry;
            line.material = material;
            line.computeLineDistances = () => { line.distancesReady = true; };
            return line;
        },
        LineSegments: function LineSegments(geometry, material) {
            const line = obj3d();
            line.geometry = geometry;
            line.material = material;
            return line;
        },
        BufferGeometry: function BufferGeometry() {
            return {
                dispose() {},
                setFromPoints(points) {
                    this.points = points.map((p) => ({ x: p.x, y: p.y, z: p.z }));
                    return this;
                },
            };
        },
        Vector3: function Vector3(x, y, z) { return vec(x, y, z); },
        SphereGeometry: function SphereGeometry(radius) {
            return { dispose() {}, kind: 'sphere', radius };
        },
        BoxGeometry: function BoxGeometry() { return { dispose() {}, kind: 'box' }; },
        PlaneGeometry: function PlaneGeometry() { return { dispose() {}, kind: 'plane' }; },
        MeshLambertMaterial: function MeshLambertMaterial(params) {
            return { dispose() {}, kind: 'lambert', ...(params || {}) };
        },
        MeshBasicMaterial: function MeshBasicMaterial(params) {
            return { dispose() {}, kind: 'basic', ...(params || {}) };
        },
        LineBasicMaterial: function LineBasicMaterial(params) {
            return { dispose() {}, kind: 'line', ...(params || {}) };
        },
        LineDashedMaterial: function LineDashedMaterial(params) {
            return { dispose() {}, kind: 'dashed', ...(params || {}) };
        },
        CanvasTexture: function CanvasTexture() { return { dispose() {}, needsUpdate: false }; },
        SpriteMaterial: function SpriteMaterial(params) {
            return { dispose() {}, ...(params || {}) };
        },
    };
}

function installCanvas() {
    const original = document.createElement.bind(document);
    const ctx = {
        font: '',
        fillStyle: '',
        strokeStyle: '',
        lineWidth: 0,
        lineCap: '',
        textBaseline: '',
        measureText: () => ({ width: 40 }),
        beginPath() {},
        arc() {},
        stroke() {},
        moveTo() {},
        lineTo() {},
        fill() {},
        fillText() {},
        roundRect() {},
        rect() {},
    };
    document.createElement = (tag) => {
        if (String(tag).toLowerCase() !== 'canvas') return original(tag);
        return { width: 0, height: 0, getContext: () => ctx };
    };
    return () => { document.createElement = original; };
}

function walk(node, visit) {
    visit(node);
    (node.children || []).forEach((child) => walk(child, visit));
}

const EYE = { x: 0.6, y: 1.6, z: 2.2 };
const TARGET = { x: -1, y: 0.85, z: -3.2 };

describe('机位焦点标记', () => {
    it('用对焦十字和视线，不用实心黄球', () => {
        const restore = installCanvas();
        try {
            const group = makeCameraGizmoFromInfo(fakeThree(), { eye: EYE, target: TARGET, fov: 45 });
            const nodes = [];
            walk(group, (node) => nodes.push(node));

            const lambertSpheres = nodes.filter((node) => (
                node.geometry && node.geometry.kind === 'sphere' && node.material && node.material.kind === 'lambert'
            ));
            expect(lambertSpheres).toEqual([]);

            const marker = nodes.find((node) => node.userData && node.userData.isFocusMarker);
            expect(marker.isSprite).toBe(true);
            expect(marker.userData.dragKind).toBe('focus');
            expect(marker.material.depthTest).toBe(false);
            expect(marker.material.color).toBe(0xfbbf24);
            expect(marker.scale.x).toBeCloseTo(0.28, 5);
            expect(marker.position.x).toBe(TARGET.x);
            expect(marker.position.y).toBe(TARGET.y);
            expect(marker.position.z).toBe(TARGET.z);

            const pick = nodes.find((node) => (
                node.geometry && node.geometry.kind === 'sphere' && node.material && node.material.visible === false
            ));
            expect(pick.userData.dragKind).toBe('focus');
            expect(pick.geometry.radius).toBe(0.18);
            expect(pick.visible).not.toBe(false);
            expect(pick.position.x).toBe(TARGET.x);
            expect(pick.position.y).toBe(TARGET.y);
            expect(pick.position.z).toBe(TARGET.z);

            const sight = nodes.find((node) => node.material && node.material.kind === 'dashed');
            expect(sight.distancesReady).toBe(true);
            expect(sight.material.color).toBe(0xfbbf24);
            expect(sight.material.dashSize).toBe(0.12);
            expect(sight.material.gapSize).toBe(0.08);
            expect(sight.geometry.points).toEqual([
                { x: EYE.x, y: EYE.y, z: EYE.z },
                { x: TARGET.x, y: TARGET.y, z: TARGET.z },
            ]);

            const camera = nodes.find((node) => node.userData && node.userData.dragKind === 'camera');
            expect(camera.position.x).toBe(EYE.x);
            expect(camera.position.y).toBe(EYE.y);
            expect(camera.position.z).toBe(EYE.z);
        } finally {
            restore();
        }
    });
});
