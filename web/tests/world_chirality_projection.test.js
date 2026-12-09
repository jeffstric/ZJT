/**
 * 默认照片 / 180° 对面机位手性：用仓库 Three r128 的 Vector3.project 固化
 * 「柜排在 +X，default 看 +Z 时在画面左，opposite 看 -Z 时在画面右」。
 */
import path from 'node:path';
import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const require = createRequire(import.meta.url);
const THREE = require(path.join(root, 'web/assets/vendor/three.min.js'));

function projectNdcX(eye, target, point, fov = 45, aspect = 16 / 9) {
    const camera = new THREE.PerspectiveCamera(fov, aspect, 0.1, 100);
    camera.position.set(eye.x, eye.y, eye.z);
    camera.lookAt(target.x, target.y, target.z);
    camera.updateMatrixWorld();
    camera.updateProjectionMatrix();
    const projected = new THREE.Vector3(point.x, point.y, point.z).project(camera);
    return projected.x;
}

describe('default / opposite chirality (Three r128 Vector3.project)', () => {
    const cabinet = { x: 1.75, y: 1.1, z: 0 };
    const sink = { x: -1.75, y: 0.9, z: 0 };
    const defaultCam = {
        eye: { x: 0.2, y: 1.6, z: -2.6 },
        target: { x: 0.6, y: 1.3, z: 2.5 },
    };
    const oppositeCam = {
        eye: { x: 0.608, y: 1.6, z: 2.6 },
        target: { x: 0.2, y: 1.6, z: -2.6 },
    };

    it('+X 柜体在 default NDC x < 0，opposite NDC x > 0', () => {
        expect(projectNdcX(defaultCam.eye, defaultCam.target, cabinet)).toBeLessThan(0);
        expect(projectNdcX(oppositeCam.eye, oppositeCam.target, cabinet)).toBeGreaterThan(0);
    });

    it('-X 洗手台与柜体左右对调', () => {
        expect(projectNdcX(defaultCam.eye, defaultCam.target, sink)).toBeGreaterThan(0);
        expect(projectNdcX(oppositeCam.eye, oppositeCam.target, sink)).toBeLessThan(0);
    });
});
