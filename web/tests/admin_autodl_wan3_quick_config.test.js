// @vitest-environment jsdom

import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const messages = JSON.parse(readSource('web/i18n/locales/zh-CN/admin.json'));

let appOptions;
let providerDefinitions;
let configKeyMappings;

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
    window.eval(`${readSource('web/js/admin.js')}\n`
        + 'window.__testProviderDefinitions = PROVIDER_DEFINITIONS;\n'
        + 'window.__testConfigKeyMappings = CONFIG_KEY_TO_PROVIDER_FIELD;');
    providerDefinitions = window.__testProviderDefinitions;
    configKeyMappings = window.__testConfigKeyMappings;
    if (!appOptions) throw new Error('AdminApp 未通过 Vue.createApp 注册');
});

function makeAdmin() {
    const vm = appOptions.data();
    for (const [name, method] of Object.entries(appOptions.methods)) {
        vm[name] = method.bind(vm);
    }
    vm.t = vi.fn((key) => messages[key] || key);
    vm.showToast = vi.fn();
    vm.loadConfigs = vi.fn();
    vm.confirmRunninghubGlobalKeySave = vi.fn(() => true);
    vm.authToken = 'test-token';
    return vm;
}

describe('Autodl.Wan3.0 快速配置', () => {
    it('在多媒体分类提供独立选项且复用 autodl.api_key', () => {
        const provider = providerDefinitions.find(p => p.id === 'autodl_wan3_video');
        expect(provider).toBeDefined();
        expect(provider.category).toBe('multimedia');
        expect(provider.baseName).toBe('autodl');
        expect(provider.configKeyMap).toEqual({ api_key: 'autodl.api_key' });
        expect(JSON.stringify(provider.configKeyMap)).not.toContain('autodl_pro');

        const admin = makeAdmin();
        const providers = appOptions.computed.providersByCategory.call(admin);
        expect(providers.multimedia.map(p => p.name)).toContain('模型广场特惠');
    });

    it('已有 AutoDL Token 会同时映射到 H3 与 Wan3.0 两个入口', () => {
        const mappings = configKeyMappings['autodl.api_key'];
        expect(mappings).toEqual(expect.arrayContaining([
            { providerId: 'autodl_video', fieldId: 'api_key' },
            { providerId: 'autodl_wan3_video', fieldId: 'api_key' },
        ]));
        expect(mappings.some(({ providerId }) => providerId === 'autodl_pro_video')).toBe(false);
    });

    it('从 Wan3.0 入口保存只写共享的 autodl.api_key', async () => {
        const admin = makeAdmin();
        admin.quickConfigModal.selectedProviderIds = ['autodl_wan3_video'];
        admin.quickConfigModal.providerFormData.autodl_wan3_video = { api_key: 'new-token' };
        admin.quickConfigModal.originalValues.autodl_wan3_video = { api_key: 'old-token' };
        const put = vi.fn().mockResolvedValue({
            data: { code: 0, data: { results: [{ status: 'updated' }] } },
        });
        window.axios = { put };
        globalThis.axios = window.axios;

        await admin.saveProviderConfig('autodl_wan3_video');

        expect(put).toHaveBeenCalledWith(
            '/api/admin/config/batch',
            { configs: [{ key: 'autodl.api_key', value: 'new-token' }] },
            { headers: { Authorization: 'Bearer test-token' } },
        );
    });
});
