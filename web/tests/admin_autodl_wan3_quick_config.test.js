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

describe('Autodl特惠广场 快速配置', () => {
    it('在多媒体分类提供独立选项且使用独立配置键 autodl_cheap.api_key', () => {
        const provider = providerDefinitions.find(p => p.id === 'autodl_wan3_video');
        expect(provider).toBeDefined();
        expect(provider.category).toBe('multimedia');
        expect(provider.baseName).toBe('autodl_cheap');
        expect(provider.configKeyMap).toEqual({ api_key: 'autodl_cheap.api_key' });
        expect(JSON.stringify(provider.configKeyMap)).not.toContain('autodl_pro');

        const admin = makeAdmin();
        const providers = appOptions.computed.providersByCategory.call(admin);
        expect(providers.multimedia.map(p => p.name)).toContain('Autodl特惠广场');
    });

    it('与 AutoDL.Art（H3 工作流）同时选中时拆成两张独立卡片', () => {
        const admin = makeAdmin();
        admin.quickConfigModal.selectedProviderIds = ['autodl_video', 'autodl_wan3_video'];
        const cards = appOptions.computed.selectedProvidersDetail.call(admin);
        expect(cards.map(p => p.id)).toEqual(['autodl_video', 'autodl_wan3_video']);
        const wan3Card = cards.find(p => p.id === 'autodl_wan3_video');
        expect(wan3Card.configKeyMap).toEqual({ api_key: 'autodl_cheap.api_key' });
    });

    it('autodl.api_key 只映射 H3 入口，autodl_cheap.api_key 映射特惠广场入口', () => {
        expect(configKeyMappings['autodl.api_key']).toEqual([
            { providerId: 'autodl_video', fieldId: 'api_key' },
        ]);
        expect(configKeyMappings['autodl_cheap.api_key']).toEqual([
            { providerId: 'autodl_wan3_video', fieldId: 'api_key' },
        ]);
        expect(configKeyMappings['autodl_cheap.api_key']
            .some(({ providerId }) => providerId === 'autodl_pro_video')).toBe(false);
    });

    it('从 Autodl特惠广场 入口保存只写独立的 autodl_cheap.api_key', async () => {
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
            { configs: [{ key: 'autodl_cheap.api_key', value: 'new-token' }] },
            { headers: { Authorization: 'Bearer test-token' } },
        );
    });
});
