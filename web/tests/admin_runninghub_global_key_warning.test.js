// @vitest-environment jsdom

import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const readJson = (relativePath) => JSON.parse(readSource(relativePath));

let appOptions;
let axiosMock;

beforeAll(() => {
    const storage = {
        getItem: vi.fn(() => 'zh-CN'),
        setItem: vi.fn(),
        removeItem: vi.fn(),
        clear: vi.fn(),
    };
    Object.defineProperty(window, 'localStorage', { configurable: true, value: storage });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage });
    window.UserModulesAdminMixin = undefined;
    window.UserGroupsAdminMixin = undefined;
    window.ReportsAdminMixin = undefined;
    window.Vue = {
        createApp(options) {
            appOptions = options;
            return { mount: vi.fn() };
        },
    };
    window.eval(readSource('web/js/admin.js'));
    if (!appOptions) throw new Error('AdminApp 未通过 Vue.createApp 注册');
});

beforeEach(() => {
    axiosMock = {
        get: vi.fn(),
        put: vi.fn(),
    };
    window.axios = axiosMock;
    globalThis.axios = axiosMock;
    globalThis.confirm = vi.fn(() => false);
});

function makeAdmin() {
    const vm = appOptions.data();
    for (const [name, method] of Object.entries(appOptions.methods)) {
        vm[name] = method.bind(vm);
    }
    vm.t = vi.fn((key, params = {}) => `${key}${params.count === undefined ? '' : `:${params.count}`}`);
    vm.showToast = vi.fn();
    vm.loadConfigs = vi.fn();
    vm.closeQuickConfigModal = vi.fn();
    vm.closeConfigEditModal = vi.fn();
    vm.switchPage = vi.fn();
    vm.authToken = 'token';
    vm.runninghubKeyPoolAvailable = true;
    vm.runninghubKeyPool.list = [{ index: 1, api_key_configured: true, enabled: true }];
    return vm;
}

describe('RunningHub 全局 Key 的密钥池提醒', () => {
    it('仅在商业版、目标配置且池中存在已保存 Key 时提示', () => {
        const admin = makeAdmin();

        expect(admin.shouldWarnRunninghubGlobalKey()).toBe(true);
        expect(admin.shouldWarnRunninghubGlobalKey('runninghub.api_key')).toBe(true);
        expect(admin.shouldWarnRunninghubGlobalKey('runninghub.other')).toBe(false);

        admin.runninghubKeyPoolAvailable = false;
        expect(admin.shouldWarnRunninghubGlobalKey()).toBe(false);

        admin.runninghubKeyPoolAvailable = true;
        admin.runninghubKeyPool.list = [{ index: 1, api_key_configured: false }];
        expect(admin.shouldWarnRunninghubGlobalKey()).toBe(false);
    });

    it('加载密钥池后按 api_key_configured 计数', async () => {
        const admin = makeAdmin();
        admin.runninghubKeyPool.list = [];
        axiosMock.get.mockResolvedValue({
            data: {
                code: 0,
                data: {
                    pool: [
                        { index: 1, api_key_configured: true },
                        { index: 2, api_key_configured: false },
                        { index: 3, api_key_configured: true, enabled: false },
                    ],
                    global_api_key_configured: true,
                },
            },
        });

        await admin.loadRunninghubKeyPool();

        expect(admin.getRunninghubPoolConfiguredCount()).toBe(2);
        expect(admin.runninghubKeyPool.loaded).toBe(true);
    });

    it('实际修改全局 Key 并保存时确认；取消后不发保存请求', async () => {
        const admin = makeAdmin();
        admin.quickConfigModal.providerFormData.runninghub = { api_key: 'new-key' };
        admin.quickConfigModal.originalValues.runninghub = { api_key: 'old-key' };
        admin.quickConfigModal.selectedProviderIds = ['runninghub'];

        await admin.saveProviderConfig('runninghub');

        expect(globalThis.confirm).toHaveBeenCalledTimes(1);
        expect(admin.t).toHaveBeenCalledWith('rh_global_key_save_confirm', { count: 1 });
        expect(axiosMock.put).not.toHaveBeenCalled();
        expect(admin.quickConfigModal.saveLoading.runninghub).toBeFalsy();
    });

    it('确认继续后保存全局 Key；池为空或未修改时不弹确认', async () => {
        const admin = makeAdmin();
        admin.quickConfigModal.providerFormData.runninghub = { api_key: 'new-key' };
        admin.quickConfigModal.originalValues.runninghub = { api_key: 'old-key' };
        admin.quickConfigModal.selectedProviderIds = ['runninghub'];
        globalThis.confirm.mockReturnValue(true);
        axiosMock.put.mockResolvedValue({
            data: { code: 0, data: { results: [{ status: 'updated' }] } },
        });

        await admin.saveProviderConfig('runninghub');

        expect(axiosMock.put).toHaveBeenCalledWith(
            '/api/admin/config/batch',
            { configs: [{ key: 'runninghub.api_key', value: 'new-key' }] },
            { headers: { Authorization: 'Bearer token' } },
        );

        const emptyPoolAdmin = makeAdmin();
        globalThis.confirm.mockClear();
        emptyPoolAdmin.runninghubKeyPool.list = [];
        emptyPoolAdmin.quickConfigModal.providerFormData.runninghub = { api_key: 'new-key' };
        emptyPoolAdmin.quickConfigModal.originalValues.runninghub = { api_key: 'old-key' };
        emptyPoolAdmin.quickConfigModal.selectedProviderIds = ['runninghub'];
        axiosMock.put.mockClear();

        await emptyPoolAdmin.saveProviderConfig('runninghub');

        expect(globalThis.confirm).not.toHaveBeenCalled();
        expect(axiosMock.put).toHaveBeenCalledTimes(1);
    });

    it('完整系统配置弹窗仅在 RH Key 变更时确认，取消不调用更新接口', async () => {
        const admin = makeAdmin();
        admin.configEditModal.configKey = 'runninghub.api_key';
        admin.configEditModal.valueType = 'string';
        admin.configEditModal.value = 'new-key';
        admin.configEditModal.originalValue = 'old-key';

        await admin.submitConfigEdit();

        expect(globalThis.confirm).toHaveBeenCalledTimes(1);
        expect(axiosMock.put).not.toHaveBeenCalled();
    });

    it('打开 RH 配置入口时刷新密钥池，并记录原始值用于变更判断', () => {
        const admin = makeAdmin();
        admin.ensureRunninghubKeyPoolWarningData = vi.fn();

        admin.openConfigEditModal({
            id: 1,
            config_key: 'runninghub.api_key',
            value_type: 'string',
            config_value: 'old-key',
            is_sensitive: true,
        });

        expect(admin.ensureRunninghubKeyPoolWarningData).toHaveBeenCalledWith(true);
        expect(admin.configEditModal.show).toBe(true);
        expect(admin.configEditModal.originalValue).toBe('old-key');
    });

    it('打开快速配置时刷新密钥池状态，跳转入口会关闭弹窗并切到密钥池页', async () => {
        const admin = makeAdmin();
        admin.ensureRunninghubKeyPoolWarningData = vi.fn();
        axiosMock.get.mockResolvedValue({ data: { code: 0, data: { configs: [] } } });

        await admin.openQuickConfigModal();
        expect(admin.ensureRunninghubKeyPoolWarningData).toHaveBeenCalledWith(true);

        admin.goToRunninghubKeyPool();
        expect(admin.closeQuickConfigModal).toHaveBeenCalledTimes(1);
        expect(admin.closeConfigEditModal).toHaveBeenCalledTimes(1);
        expect(admin.switchPage).toHaveBeenCalledWith('runninghubKeyPool');
    });
});

describe('RH 全局 Key 提示的页面接线与双语文案', () => {
    it('快速配置和完整配置弹窗都渲染提示及密钥池跳转按钮', () => {
        const html = readSource('web/admin.html');
        expect(html.match(/rh_global_key_pool_warning/g)).toHaveLength(2);
        expect(html.match(/goToRunninghubKeyPool/g)).toHaveLength(2);
        expect(html).toContain("isRunninghubGlobalKeyProvider(provider)");
        expect(html).toContain("shouldWarnRunninghubGlobalKey(configEditModal.configKey)");
    });

    it('zh-CN/en 均包含提示、跳转和保存确认文案', () => {
        for (const locale of ['zh-CN', 'en']) {
            const dict = readJson(`web/i18n/locales/${locale}/admin.json`);
            expect(dict.rh_global_key_pool_warning).toContain('{count}');
            expect(dict.rh_go_to_key_pool).toBeTruthy();
            expect(dict.rh_global_key_save_confirm).toContain('{count}');
        }
    });

    it('同步更新 RH 并发/密钥池文档', () => {
        const docs = readSource('docs/backend/runninghub_concurrency_control.md');
        expect(docs).toContain('全局 API Key 与 RH 密钥池入口提示');
        expect(docs).toContain('不会同步修改密钥池');
    });
});
