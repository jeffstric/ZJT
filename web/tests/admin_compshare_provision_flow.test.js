import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/admin.js'), 'utf8');

// 切出优云智算一键开通轻流程方法段（stopTimers/open/submit/poll）
function compshareFlowSource() {
    const start = source.indexOf('        // ==================== 优云智算一键开通（轻流程） ====================');
    const end = source.indexOf('        // 销毁当前绑定实例', start);
    if (start < 0 || end < 0) throw new Error('compshare provision flow methods not found');
    return source.slice(start, end);
}

function makeAdmin(axios, { startedAt }) {
    const factory = new Function('axios', 'COMPSHARE_PROVISION_TIMEOUT_MS', 'XGY_PROVISION_FAILED_STATUS_HINTS', `
        return {
            compshareProvisionFlow: {
                submitting: false,
                instanceId: 'uhost-timeout-case',
                startedAt: ${startedAt},
                confirmLoading: false,
                pollTimer: null,
                failedPolls: 0,
            },
            authToken: 'token',
            t: (key) => key,
            showToast: vi.fn(),
            loadConfigs: vi.fn().mockResolvedValue(undefined),
            quickConfigModal: {
                providerFormData: {},
                originalValues: {},
            },
            axios,
            COMPSHARE_PROVISION_TIMEOUT_MS,
            XGY_PROVISION_FAILED_STATUS_HINTS,
            ${compshareFlowSource()}
        };
    `);
    return factory(axios, 20 * 60 * 1000, ['fail', 'error', 'destroy', 'expire']);
}

function okResponse(data) {
    return Promise.resolve({ data: { code: 0, data } });
}

describe('优云智算一键开通轻流程', () => {
    it('超过总超时仍未就绪：停止轮询并提示可操作文案', async () => {
        const axios = { post: vi.fn(() => okResponse({ done: false, status: 'running' })) };
        const admin = makeAdmin(axios, { startedAt: Date.now() - 21 * 60 * 1000 });
        const stopSpy = vi.spyOn(admin, 'stopCompshareProvisionTimers');
        await admin.pollCompshareProvisionConfirm();
        expect(stopSpy).toHaveBeenCalled();
        expect(admin.showToast).toHaveBeenCalledWith('compshare_provision_timeout', 'error');
    });

    it('未超时且未就绪：继续轮询，不停止不报错', async () => {
        const axios = { post: vi.fn(() => okResponse({ done: false, status: 'running' })) };
        const admin = makeAdmin(axios, { startedAt: Date.now() - 30 * 1000 });
        const stopSpy = vi.spyOn(admin, 'stopCompshareProvisionTimers');
        await admin.pollCompshareProvisionConfirm();
        expect(stopSpy).not.toHaveBeenCalled();
        expect(admin.showToast).not.toHaveBeenCalled();
    });

    it('超时前就绪（done=true）：正常完成并停止轮询（主实例由自托管池页管理，不回填表单）', async () => {
        const axios = { post: vi.fn(() => okResponse({
            done: true, status: 'running', config_key: 'compshare.instance_uuid',
        })) };
        const admin = makeAdmin(axios, { startedAt: Date.now() - 30 * 1000 });
        const stopSpy = vi.spyOn(admin, 'stopCompshareProvisionTimers');
        await admin.pollCompshareProvisionConfirm();
        expect(stopSpy).toHaveBeenCalled();
        expect(admin.showToast).toHaveBeenCalledWith(
            'compshare_provision_done_toast', 'success',
        );
        // 不回填快速配置表单：主实例槽位 0 统一由自托管实例池页管理
        expect(admin.quickConfigModal.providerFormData.compshare_video).toBeUndefined();
    });
});
