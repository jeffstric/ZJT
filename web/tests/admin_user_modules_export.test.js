import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/admin/user_modules.js'), 'utf8');

function makeContext({ response, error } = {}) {
    const axios = {
        get: vi.fn(async () => {
            if (error) throw error;
            return response;
        }),
    };
    const link = { click: vi.fn(), style: {} };
    const document = {
        body: { appendChild: vi.fn(), removeChild: vi.fn() },
        createElement: vi.fn(() => link),
    };
    const url = {
        createObjectURL: vi.fn(() => 'blob:module-export'),
        revokeObjectURL: vi.fn(),
    };
    const window = {};
    const loadMixin = new Function(
        'window', 'axios', 'document', 'URL', 'Blob', 'setTimeout',
        `${source}\nreturn window.UserModulesAdminMixin;`,
    );
    const mixin = loadMixin(window, axios, document, url, Blob, (callback) => callback());
    const self = {
        ...mixin.methods,
        authToken: 'secret-token',
        locale: 'zh-CN',
        userModuleDetailModal: {
            module: { module_id: 'vendor.demo' },
            exportingReleaseId: 0,
            error: '',
        },
        userModules: {
            exportFormat: '7z',
            exportingModuleId: '',
        },
        t: (key) => key,
        showToast: vi.fn(),
        handleAuthError: vi.fn(),
    };
    return { self, axios, document, link, url };
}

describe('接口模块 Release 导出', () => {
    it('使用所选格式和 Authorization 头下载压缩包', async () => {
        const context = makeContext({ response: { data: new Blob(['archive']) } });
        await context.self.exportUserModuleRelease({ id: 7, version: '1.0.0' });

        expect(context.axios.get).toHaveBeenCalledWith(
            '/api/admin/user-modules/vendor.demo/releases/7/export',
            {
                params: { format: '7z' },
                headers: { Authorization: 'Bearer secret-token' },
                responseType: 'blob',
            },
        );
        expect(context.link.download).toBe('vendor.demo-1.0.0.7z');
        expect(context.link.click).toHaveBeenCalledOnce();
        expect(context.url.revokeObjectURL).toHaveBeenCalledWith('blob:module-export');
        expect(context.self.showToast).toHaveBeenCalledWith('um_export_success', 'success');
        expect(context.self.userModuleDetailModal.exportingReleaseId).toBe(0);
    });

    it('操作栏按所选格式导出当前实现', async () => {
        const context = makeContext({ response: { data: new Blob(['archive']) } });
        context.self.userModules.exportFormat = 'rar';
        await context.self.exportUserModule({
            module_id: 'vendor.demo',
            active_release_id: 9,
            active_version: '2.1.0',
        });

        expect(context.axios.get).toHaveBeenCalledWith(
            '/api/admin/user-modules/vendor.demo/releases/9/export',
            expect.objectContaining({
                params: { format: 'rar' },
                responseType: 'blob',
            }),
        );
        expect(context.link.download).toBe('vendor.demo-2.1.0.rar');
        expect(context.self.userModules.exportingModuleId).toBe('');
        expect(context.self.showToast).toHaveBeenCalledWith('um_export_success', 'success');
    });

    it('解析 Blob JSON 错误并恢复导出状态', async () => {
        const errorBlob = new Blob([JSON.stringify({ error: 'Release 文件摘要不一致' })]);
        errorBlob.text = async () => JSON.stringify({ error: 'Release 文件摘要不一致' });
        const error = {
            response: {
                status: 400,
                data: errorBlob,
            },
        };
        const context = makeContext({ error });
        await context.self.exportUserModuleRelease({ id: 8, version: '2.0.0' });

        expect(context.self.userModuleDetailModal.error)
            .toBe('um_export_failed: Release 文件摘要不一致');
        expect(context.self.userModuleDetailModal.exportingReleaseId).toBe(0);
        expect(context.link.click).not.toHaveBeenCalled();
    });
});
