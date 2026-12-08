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
        post: vi.fn(),
        put: vi.fn(),
    };
    window.axios = axiosMock;
    globalThis.axios = axiosMock;
});

function makeAdmin() {
    const vm = appOptions.data();
    for (const [name, method] of Object.entries(appOptions.methods)) {
        vm[name] = method.bind(vm);
    }
    vm.t = vi.fn((key) => key);
    vm.showToast = vi.fn();
    vm.loadImplementations = vi.fn().mockResolvedValue(undefined);
    vm.authToken = 'token';
    return vm;
}

function makeGroup(driverKey = 'minimax_h3_reference_to_video') {
    return {
        driver_key: driverKey,
        implementations: [
            { name: 'impl_a', sort_order: 10 },
            { name: 'impl_b', sort_order: 20 },
            { name: 'impl_c', sort_order: 30 },
        ],
    };
}

function makeDragEvent() {
    return {
        preventDefault: vi.fn(),
        dataTransfer: {
            effectAllowed: '',
            dropEffect: '',
            setData: vi.fn(),
        },
    };
}

describe('实现方拖拽排序', () => {
    it('组内拖拽后按新顺序批量保存并刷新', async () => {
        const admin = makeAdmin();
        const group = makeGroup();
        const dragged = group.implementations[1];
        const target = group.implementations[2];
        axiosMock.post.mockResolvedValue({ data: { code: 0 } });

        admin.startImplementationDrag(makeDragEvent(), dragged, group);
        admin.dragOverImplementation(makeDragEvent(), target, group);
        await admin.dropImplementation(makeDragEvent(), target, group);

        expect(group.implementations.map(item => item.name)).toEqual(['impl_a', 'impl_c', 'impl_b']);
        expect(group.implementations.map(item => item.sort_order)).toEqual([0, 1, 2]);
        expect(axiosMock.post).toHaveBeenCalledWith(
            '/api/admin/implementation-configs/sort-order',
            {
                updates: [
                    { implementation_name: 'impl_a', driver_key: group.driver_key, sort_order: 0 },
                    { implementation_name: 'impl_c', driver_key: group.driver_key, sort_order: 1 },
                    { implementation_name: 'impl_b', driver_key: group.driver_key, sort_order: 2 },
                ],
            },
            { headers: { Authorization: 'Bearer token' } },
        );
        expect(admin.loadImplementations).toHaveBeenCalledTimes(1);
        expect(admin.showToast).toHaveBeenCalledWith('toast_sort_updated', 'success');
        expect(admin.implementations.dragSort.saving).toBe(false);
    });

    it('支持向上拖拽到目标行之前', async () => {
        const admin = makeAdmin();
        const group = makeGroup();
        const dragged = group.implementations[2];
        const target = group.implementations[0];
        axiosMock.post.mockResolvedValue({ data: { code: 0 } });

        admin.startImplementationDrag(makeDragEvent(), dragged, group);
        await admin.dropImplementation(makeDragEvent(), target, group);

        expect(group.implementations.map(item => item.name)).toEqual(['impl_c', 'impl_a', 'impl_b']);
        expect(axiosMock.post.mock.calls[0][1].updates.map(update => update.implementation_name))
            .toEqual(['impl_c', 'impl_a', 'impl_b']);
    });

    it('拒绝跨模型分组拖放', async () => {
        const admin = makeAdmin();
        const source = makeGroup('source');
        const target = makeGroup('target');

        admin.startImplementationDrag(makeDragEvent(), source.implementations[0], source);
        const overEvent = makeDragEvent();
        admin.dragOverImplementation(overEvent, target.implementations[1], target);
        await admin.dropImplementation(makeDragEvent(), target.implementations[1], target);

        expect(overEvent.preventDefault).not.toHaveBeenCalled();
        expect(axiosMock.post).not.toHaveBeenCalled();
        expect(target.implementations.map(item => item.name)).toEqual(['impl_a', 'impl_b', 'impl_c']);
    });

    it('保存失败时重新加载服务端顺序并提示错误', async () => {
        const admin = makeAdmin();
        const group = makeGroup();
        const dragged = group.implementations[0];
        const target = group.implementations[2];
        axiosMock.post.mockRejectedValue({ response: { data: { detail: 'save failed' } } });

        admin.startImplementationDrag(makeDragEvent(), dragged, group);
        await admin.dropImplementation(makeDragEvent(), target, group);

        expect(admin.loadImplementations).toHaveBeenCalledTimes(1);
        expect(admin.showToast).toHaveBeenCalledWith('save failed', 'error');
        expect(admin.implementations.dragSort.saving).toBe(false);
    });

    it('页面提供拖拽手柄、放置目标样式和双语文案', () => {
        const html = readSource('web/admin.html');
        expect(html).toContain('class="impl-drag-handle"');
        expect(html).toContain('M3.5 7 8 2.5 12.5 7M3.5 13 8 17.5 12.5 13');
        expect(html).toContain('@dragstart="startImplementationDrag($event, item, group)"');
        expect(html).toContain('@drop="dropImplementation($event, item, group)"');
        expect(html).toContain('implementation-row-drop-target');
        expect(html).toContain('updateSortOrder(item, item.sort_order, group)');

        for (const locale of ['zh-CN', 'en']) {
            const dict = readJson(`web/i18n/locales/${locale}/admin.json`);
            expect(dict.impl_drag_to_reorder).toBeTruthy();
        }
    });
});
