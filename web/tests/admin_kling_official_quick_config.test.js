// @vitest-environment jsdom

import fs from 'node:fs';
import path from 'node:path';
import { beforeAll, describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');
const messages = JSON.parse(readSource('web/i18n/locales/zh-CN/admin.json'));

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
        createApp() {
            return { mount: vi.fn() };
        },
    };
    window.eval(`${readSource('web/js/admin.js')}\n`
        + 'window.__testProviderDefinitions = PROVIDER_DEFINITIONS;\n'
        + 'window.__testConfigKeyMappings = CONFIG_KEY_TO_PROVIDER_FIELD;');
    providerDefinitions = window.__testProviderDefinitions;
    configKeyMappings = window.__testConfigKeyMappings;
});

describe('可灵官方快速配置', () => {
    it('提供多媒体入口并映射独立配置键', () => {
        const provider = providerDefinitions.find(item => item.id === 'kling_official');
        expect(provider).toBeDefined();
        expect(provider.category).toBe('multimedia');
        expect(provider.configKeyMap).toEqual({
            api_key: 'kling_official.api_key',
            base_url: 'kling_official.base_url',
        });
        expect(messages[provider.nameKey]).toBe('可灵官方');
        expect(configKeyMappings['kling_official.api_key']).toEqual([
            { providerId: 'kling_official', fieldId: 'api_key' },
        ]);
        expect(configKeyMappings['kling_official.base_url']).toEqual([
            { providerId: 'kling_official', fieldId: 'base_url' },
        ]);
        expect(provider.fields.find(field => field.id === 'base_url').defaultValue)
            .toBe('https://api-singapore.klingai.com');
    });
});
