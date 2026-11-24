import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/admin.js'), 'utf8');

function methodSource(name, nextName) {
    const findMethod = (method) => {
        const markers = [`\n        ${method}(`, `\n        async ${method}(`];
        const indexes = markers.map(marker => source.indexOf(marker)).filter(index => index >= 0);
        return indexes.length ? Math.min(...indexes) : -1;
    };
    const start = findMethod(name);
    const end = findMethod(nextName);
    if (start < 0 || end < 0) throw new Error(`method not found: ${name}/${nextName}`);
    return source.slice(start, end);
}

function makeAdmin({ sessionStorage, axios }) {
    const factory = new Function('sessionStorage', 'axios', `
        const XGY_PROVISION_PENDING_KEY = 'xgy-test-pending';
        return {
            xgyProvisionModal: {
                token: 'token', instanceUuid: 'new-instance', force: false,
                phase: 'polling', destroyLoading: false, destroyConfirm: true,
                pollTimer: null, elapsedTimer: null,
            },
            quickConfigModal: {
                providerFormData: { xiangongyun_video: { instance_uuid: 'primary-old' } },
                originalValues: { xiangongyun_video: { instance_uuid: 'primary-old' } },
            },
            boundXgyInstanceUuid: 'primary-old',
            authToken: 'auth',
            t: (key) => key,
            showToast: vi.fn(),
            loadConfigs: vi.fn(),
            ${methodSource('stopXgyProvisionTimers', 'saveXgyProvisionPending')}
            ${methodSource('saveXgyProvisionPending', 'clearXgyProvisionPending')}
            ${methodSource('clearXgyProvisionPending', 'restoreXgyProvisionPending')}
            ${methodSource('restoreXgyProvisionPending', 'startXgyProvision')}
            ${methodSource('finishXgyProvision', 'stopTrackingXgyProvision')}
            ${methodSource('destroyBoundXgyInstance', 'isXgyStepActive')}
        };
    `);
    return factory(sessionStorage, axios);
}

describe('XGY 实例池开通 pending 与表单保护', () => {
    it('pending 保存并在刷新恢复时保留 force', async () => {
        const storage = {
            value: '',
            setItem: vi.fn((_key, value) => { storage.value = value; }),
            getItem: vi.fn(() => storage.value),
            removeItem: vi.fn(),
        };
        const admin = makeAdmin({ sessionStorage: storage });
        admin.xgyProvisionModal.force = true;
        admin.saveXgyProvisionPending();
        expect(JSON.parse(storage.value).force).toBe(true);

        admin.startXgyProvisionPolling = vi.fn();
        await admin.restoreXgyProvisionPending();
        expect(admin.startXgyProvisionPolling).toHaveBeenCalledWith(
            'new-instance', expect.any(Number), true,
        );
    });

    it('扩展槽完成不覆盖主 instance_uuid 表单', async () => {
        const admin = makeAdmin({ sessionStorage: { removeItem: vi.fn() } });
        await admin.finishXgyProvision({ config_key: 'xiangongyun.pool.1.instance_uuid' });
        expect(admin.quickConfigModal.providerFormData.xiangongyun_video.instance_uuid).toBe('primary-old');
        expect(admin.quickConfigModal.providerFormData.xiangongyun_video.api_key).toBe('token');
    });

    it('主槽完成才回填新 instance_uuid', async () => {
        const admin = makeAdmin({ sessionStorage: { removeItem: vi.fn() } });
        await admin.finishXgyProvision({ config_key: 'xiangongyun.instance_uuid' });
        expect(admin.quickConfigModal.providerFormData.xiangongyun_video.instance_uuid).toBe('new-instance');
    });

    it('扩展槽销毁不清空主实例表单', async () => {
        const axios = {
            post: vi.fn().mockResolvedValue({ data: {
                code: 0,
                data: { removed_config_keys: ['xiangongyun.pool.1.instance_uuid'] },
            } }),
        };
        const admin = makeAdmin({ sessionStorage: {}, axios });
        await admin.destroyBoundXgyInstance();
        expect(admin.quickConfigModal.providerFormData.xiangongyun_video.instance_uuid).toBe('primary-old');
    });
});
