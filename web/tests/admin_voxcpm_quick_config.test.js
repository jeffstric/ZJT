// @vitest-environment jsdom

import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const zhMessages = JSON.parse(readSource('web/i18n/locales/zh-CN/admin.json'));
const enMessages = JSON.parse(readSource('web/i18n/locales/en/admin.json'));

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
    vm.t = vi.fn((key) => zhMessages[key] || key);
    vm.showToast = vi.fn();
    vm.loadConfigs = vi.fn();
    vm.confirmRunninghubGlobalKeySave = vi.fn(() => true);
    vm.authToken = 'test-token';
    return vm;
}

describe('VoxCPM2 自托管语音合成快速配置', () => {
    const findProvider = () => providerDefinitions.find(p => p.id === 'voxcpm_audio');

    it('在多媒体分类提供入口，三个字段映射到 tts.* 配置键', () => {
        const provider = findProvider();

        expect(provider).toBeDefined();
        expect(provider.category).toBe('multimedia');
        expect(provider.configKeyMap).toEqual({
            api_key: 'tts.voxcpm_api_key',
            api_url: 'tts.voxcpm_api_url',
            reference_audio_provider: 'tts.reference_audio_provider',
        });
    });

    it('通道下拉缺省 VoxCPM2，RunningHub 仅作回退选项；密钥非必填', () => {
        const provider = findProvider();
        const field = (id) => provider.fields.find(f => f.id === id);

        expect(field('api_key').required).toBe(false);
        expect(field('reference_audio_provider').type).toBe('select');
        expect(field('reference_audio_provider').options.map(opt => opt.value)).toEqual(['voxcpm', 'runninghub']);
    });

    it('名称、描述、字段文案在中英文语言包里都有定义', () => {
        const provider = findProvider();
        const keys = [
            provider.nameKey,
            provider.descKey,
            provider.impactsKey,
            ...provider.fields.flatMap((field) => [
                field.labelKey,
                field.helpTextKey,
                field.placeholderKey,
                ...(field.options || []).map((opt) => opt.labelKey),
            ].filter(Boolean)),
        ];

        for (const key of keys) {
            expect(zhMessages[key], `zh-CN 缺少 ${key}`).toBeTruthy();
            expect(enMessages[key], `en 缺少 ${key}`).toBeTruthy();
        }
    });

    it('三个配置键都能反查到该供应商的字段', () => {
        expect(configKeyMappings['tts.voxcpm_api_key']).toEqual([
            { providerId: 'voxcpm_audio', fieldId: 'api_key' },
        ]);
        expect(configKeyMappings['tts.voxcpm_api_url']).toEqual([
            { providerId: 'voxcpm_audio', fieldId: 'api_url' },
        ]);
        expect(configKeyMappings['tts.reference_audio_provider']).toEqual([
            { providerId: 'voxcpm_audio', fieldId: 'reference_audio_provider' },
        ]);
    });

    it('已配置 voxcpm 通道时保存不产生多余写入', async () => {
        const admin = makeAdmin();
        admin.quickConfigModal.selectedProviderIds = ['voxcpm_audio'];
        admin.quickConfigModal.providerFormData.voxcpm_audio = {
            api_key: '', api_url: '', reference_audio_provider: 'voxcpm',
        };
        admin.quickConfigModal.originalValues.voxcpm_audio = {
            api_key: '', api_url: '', reference_audio_provider: '',
        };
        const put = vi.fn().mockResolvedValue({
            data: { code: 0, data: { results: [{ status: 'updated' }] } },
        });
        window.axios = { put };
        globalThis.axios = window.axios;

        await admin.saveProviderConfig('voxcpm_audio');

        expect(put).toHaveBeenCalledWith(
            '/api/admin/config/batch',
            { configs: [{ key: 'tts.reference_audio_provider', value: 'voxcpm' }] },
            { headers: { Authorization: 'Bearer test-token' } },
        );
    });
});
