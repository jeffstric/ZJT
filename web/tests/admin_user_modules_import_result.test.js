import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const readSource = (relativePath) => fs.readFileSync(path.join(root, relativePath), 'utf8');

// 提取 presentUserModuleImportResult 源码做行为级测试（闭包函数 new Function 模式）。
// 背景：导入整体级错误（预算用尽）此前只按失败项数播报，整体错误被吞，
// 管理员误以为「什么都没导入」而重复提交。
function makePresenter() {
    const source = readSource('web/js/admin/user_modules.js');
    // 从方法名整体切片（含参数表），按具名函数表达式编译——
    // 行尾无关（CRLF/LF 均可），也不经过外层模板字面量（避免 fnSrc 内
    // 模板字符串被二次插值打碎）。
    const start = source.indexOf('presentUserModuleImportResult(payload) {');
    expect(start).toBeGreaterThan(0);
    const end = source.indexOf('async activateUserModuleRelease', start);
    expect(end).toBeGreaterThan(start);
    const raw = source.slice(start, end);
    const fnSrc = raw.slice(0, raw.lastIndexOf('}') + 1);
    const makeFn = new Function('return (function ' + fnSrc + ');');
    const factory = new Function('makeFn', `
        const calls = { toasts: [], modal: null };
        const self = {
            userModuleImportModal: { resultItems: [], resultError: 'stale' },
            t: (key, params) => {
                if (key === 'um_import_result_summary') {
                    return 'summary(created=' + params.created + ',ready=' + params.ready
                        + ',existed=' + params.existed + ',failed=' + params.failed + ')';
                }
                if (key === 'um_import_activated') return 'activated(' + params.count + ')';
                if (key === 'um_import_has_failures') return 'hasFailures(' + params.count + ')';
                return key;
            },
            showToast: (message, kind) => calls.toasts.push({ message, kind }),
        };
        self.presentUserModuleImportResult = makeFn();
        calls.modal = self.userModuleImportModal;
        calls.self = self;
        return calls;
    `);
    return factory(makeFn);
}

describe('presentUserModuleImportResult 整体级错误展示', () => {
    it('payload.error 存在时：toast 追加整体错误文案，resultError 显示整体错误（优先于失败项计数）', () => {
        const calls = makePresenter();
        calls.self.presentUserModuleImportResult({
            items: [{ action: 'marked_ready', status: 'valid' }],
            truncated: true,
            activated: [],
            activation_errors: [],
            error: '模块导入处理超时，请缩小导入范围后重试',
        });
        expect(calls.modal.resultError).toBe('模块导入处理超时，请缩小导入范围后重试');
        expect(calls.toasts[0].kind).toBe('warning');
        expect(calls.toasts[0].message).toContain('模块导入处理超时');
        expect(calls.toasts[0].message).toContain('summary');
    });

    it('无整体错误时维持原行为：仅失败项出 warning，resultError 用失败计数文案', () => {
        const calls = makePresenter();
        calls.self.presentUserModuleImportResult({
            items: [
                { action: 'marked_ready', status: 'valid' },
                { action: 'failed', status: 'invalid' },
            ],
            truncated: false,
            activated: [{ module_id: 'm' }],
            activation_errors: [],
        });
        expect(calls.modal.resultError).toBe('hasFailures(1)');
        expect(calls.toasts[0].kind).toBe('warning');
        expect(calls.toasts[0].message).toContain('activated(1)');
        expect(calls.toasts[0].message).not.toContain('超时');
    });

    it('全部成功时不出 warning，resultError 清空', () => {
        const calls = makePresenter();
        calls.self.presentUserModuleImportResult({
            items: [{ action: 'marked_ready', status: 'valid' }],
            truncated: false,
            activated: [],
            activation_errors: [],
        });
        expect(calls.modal.resultError).toBe('');
        expect(calls.toasts[0].kind).toBe('success');
    });
});

describe('导入接口超时语义（前后端契约）', () => {
    it('API 层超时响应用 module_import_timeout 且文案禁止报「导入失败」', () => {
        const source = readSource('api/user_module_admin.py');
        expect(source).toContain('"error_code": "module_import_timeout"');
        expect(source).toContain('不要重复提交');
        // 外层预算 = 内层预算 + 余量，余量常量必须存在且被使用
        expect(source).toContain('USER_MODULE_IMPORT_OUTER_GRACE_SECONDS');
        expect(source).toContain(
            'timeout=USER_MODULE_IMPORT_TIMEOUT_SECONDS + USER_MODULE_IMPORT_OUTER_GRACE_SECONDS',
        );
    });

    it('内层预算用尽异常不继承 TimeoutError（防 3.11+ asyncio.TimeoutError 别名误判）', () => {
        const source = readSource('services/user_module_import_service.py');
        expect(source).toMatch(/class _ImportDeadlineExceeded\(Exception\)/);
    });

    it('报告 payload 透出整体错误 data.error，前端读取 payload.error', () => {
        const api = readSource('api/user_module_admin.py');
        expect(api).toContain('payload["error"] = report_error');
        const js = readSource('web/js/admin/user_modules.js');
        expect(js).toContain('payload.error');
    });
});
