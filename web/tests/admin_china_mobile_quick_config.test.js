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
});

describe('中国移动快速配置', () => {
    it('提供中国移动大模型入口并映射独立配置键', () => {
        const provider = providerDefinitions.find(p => p.id === 'china_mobile');
        expect(provider).toBeDefined();
        expect(provider.category).toBe('llm');
        expect(provider.configKeyMap).toEqual({
            api_key: 'llm.china_mobile.api_key',
            base_url: 'llm.china_mobile.base_url',
        });
        expect(messages[provider.nameKey]).toBe('中国移动');
        // 输入框占位符与官方模型表给 DeepSeek-V4.1-Flash-1017 的调用地址一致
        const baseUrlField = provider.fields.find(f => f.id === 'base_url');
        expect(baseUrlField.placeholder).toBe('https://vip.moma.cmecloud.cn/v1');
        expect(configKeyMappings['llm.china_mobile.api_key']).toEqual([
            { providerId: 'china_mobile', fieldId: 'api_key' },
        ]);

        const admin = appOptions.data();
        admin.t = (key) => messages[key] || key;
        const providers = appOptions.computed.providersByCategory.call(admin);
        expect(providers.llm.map(p => p.name)).toContain('中国移动');
    });
});
