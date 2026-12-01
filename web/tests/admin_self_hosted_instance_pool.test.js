import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = path.resolve(import.meta.dirname, '../..');
const source = fs.readFileSync(path.join(root, 'web/js/admin.js'), 'utf8');

function poolMethodsSource() {
    const start = source.indexOf('\n        async loadSelfHostedPoolProviders()');
    const end = source.indexOf('\n        // 弹框显示敏感配置值', start);
    if (start < 0 || end < 0) throw new Error('self-hosted pool methods not found');
    return source.slice(start, end);
}

function runtime(overrides = {}) {
    return {
        active_tasks: 0,
        fail_count: 0,
        circuit_open_until: 0,
        busy_until: 0,
        half_open_in_flight: false,
        status_cache: 'running',
        comfyui_base: '',
        last_activity: 1700000000,
        shutdown_in_progress: false,
        ...overrides,
    };
}

function makeAdmin(axios) {
    const factory = new Function('axios', `
        return {
            selfHostedPools: {
                providers: [],
                providersLoading: false,
                currentProvider: '',
                label: '',
                list: [],
                loading: false,
                saving: false,
                strategy: 'least_busy',
                idleShutdownEnabled: true,
                idleShutdownMinutes: 10,
                apiKeyConfigured: false,
                poolMax: 8,
                capabilities: {},
                activeTasksTotal: 0,
                editModal: { show: false, slot: null, instanceId: '', note: '', disabled: false, loading: false },
                destroyConfirm: { show: false, slot: null, instanceId: '', loading: false },
            },
            quickConfigModal: {
                providerFormData: { xiangongyun_video: { instance_uuid: '' } },
                originalValues: { xiangongyun_video: { instance_uuid: '' } },
            },
            authToken: 'token',
            t: (key) => key,
            showToast: vi.fn(),
            formatDate: () => 'formatted-time',
            openXgyProvisionModal: vi.fn(),
            axios,
            ${poolMethodsSource()}
        };
    `);
    return factory(axios);
}

function silenceReload(admin) {
    admin.loadSelfHostedPool = vi.fn().mockResolvedValue(undefined);
    admin.loadSelfHostedPoolProviders = vi.fn().mockResolvedValue(undefined);
}

describe('通用自托管实例池管理页', () => {
    it('加载 provider 列表后自动选择首个平台并加载槽位', async () => {
        const axios = {
            get: vi.fn()
                .mockResolvedValueOnce({ data: { code: 0, data: { providers: [{
                    provider: 'fake', label: 'Fake', pool_size: 1, pool_max: 8,
                    api_key_configured: true, capabilities: { destroy: false },
                }] } } })
                .mockResolvedValueOnce({ data: { code: 0, data: {
                    provider: 'fake', label: 'Fake', strategy: 'round_robin',
                    api_key_configured: true, pool_max: 8,
                    capabilities: { destroy: false },
                    members: [
                        { slot: 0, primary: true, configured: true, instance_id: 'inst-a', note: '', runtime: runtime(), state: 'enabled' },
                        { slot: 1, primary: false, configured: false, instance_id: '', note: '', runtime: runtime(), state: 'empty' },
                    ],
                } } }),
        };
        const admin = makeAdmin(axios);

        await admin.loadSelfHostedPoolProviders();

        expect(admin.selfHostedPools.currentProvider).toBe('fake');
        expect(admin.selfHostedPools.strategy).toBe('round_robin');
        expect(admin.selfHostedPools.list).toHaveLength(2);
        expect(axios.get).toHaveBeenNthCalledWith(1, '/api/admin/comfyui-instance-pools', {
            headers: { Authorization: 'Bearer token' },
        });
    });

    it('保存槽位提交实例 ID、备注、禁用标记与 force', async () => {
        const axios = {
            put: vi.fn().mockResolvedValue({ data: { code: 0, message: 'ok' } }),
        };
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';
        admin.openSelfHostedPoolEditModal({ slot: 3, configured: false });
        admin.selfHostedPools.editModal.instanceId = 'inst-new';
        admin.selfHostedPools.editModal.note = 'GPU A';

        await admin.submitSelfHostedPoolEdit();

        expect(axios.put).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/members/3',
            { instance_id: 'inst-new', note: 'GPU A', disabled: false, force: false },
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('409 时二次确认后带 force 重试（强制解绑）', async () => {
        const conflict = {
            response: {
                status: 409,
                data: { detail: '实例 inst-a 仍有 1 个活跃任务（#569）' },
            },
        };
        const axios = {
            put: vi.fn()
                .mockRejectedValueOnce(conflict)
                .mockResolvedValueOnce({ data: { code: 0, message: 'ok' } }),
        };
        globalThis.confirm = vi.fn(() => true);
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';
        admin.openSelfHostedPoolEditModal({ slot: 0, configured: true, instance_id: 'inst-a' });
        admin.selfHostedPools.editModal.instanceId = 'inst-b';

        await admin.submitSelfHostedPoolEdit();

        expect(globalThis.confirm).toHaveBeenCalledTimes(1);
        expect(axios.put).toHaveBeenCalledTimes(2);
        const secondBody = axios.put.mock.calls[1][1];
        expect(secondBody.force).toBe(true);
    });

    it('摘池遇到 409 时带 force 发 DELETE 重试', async () => {
        const axios = {
            delete: vi.fn()
                .mockRejectedValueOnce({
                    response: { status: 409, data: { detail: '仍有活跃任务' } },
                })
                .mockResolvedValueOnce({ data: { code: 0, message: 'removed' } }),
        };
        globalThis.confirm = vi.fn(() => true);
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';
        const item = { slot: 0, configured: true, instance_id: 'inst-a' };

        await admin.removeSelfHostedPoolMember(item);

        expect(axios.delete).toHaveBeenCalledTimes(2);
        expect(axios.delete.mock.calls[1][1].params).toEqual({ force: true });
    });

    it('并发任务数不为 0 时拒绝手动关机', async () => {
        const axios = { post: vi.fn() };
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';

        await admin.shutdownSelfHostedPoolMember({
            slot: 0, configured: true, instance_id: 'inst-a', active_tasks_db: 2,
        });

        expect(axios.post).not.toHaveBeenCalled();
        expect(admin.showToast).toHaveBeenCalledWith('shp_shutdown_busy', 'error');
    });

    it('并发任务数为 0 时调用手动关机端点', async () => {
        const axios = {
            post: vi.fn().mockResolvedValue({ data: { code: 0, message: '已关机' } }),
        };
        globalThis.confirm = vi.fn(() => true);
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';

        await admin.shutdownSelfHostedPoolMember({
            slot: 1, configured: true, instance_id: 'inst-a', active_tasks_db: 0,
        });

        expect(axios.post).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/members/1/shutdown',
            {},
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('禁用/启用实例提交 disabled 字段', async () => {
        const axios = {
            put: vi.fn().mockResolvedValue({ data: { code: 0, message: 'ok' } }),
        };
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';

        await admin.toggleSelfHostedPoolMemberDisabled({
            slot: 2, configured: true, instance_id: 'inst-2', note: 'N', disabled: false,
        });

        expect(axios.put).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/members/2',
            { instance_id: 'inst-2', note: 'N', disabled: true },
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('切换 provider 会重新拉取该平台的槽位', async () => {
        const axios = {
            get: vi.fn().mockResolvedValue({ data: { code: 0, data: {
                provider: 'other', label: 'Other', strategy: 'least_busy',
                api_key_configured: true, pool_max: 8, active_tasks_total: 3,
                capabilities: { destroy: false },
                members: [],
            } } }),
        };
        const admin = makeAdmin(axios);
        admin.selfHostedPools.currentProvider = 'fake';

        await admin.switchSelfHostedPool('other');

        expect(admin.selfHostedPools.currentProvider).toBe('other');
        expect(axios.get).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/other',
            { headers: { Authorization: 'Bearer token' } },
        );
        expect(admin.selfHostedPools.activeTasksTotal).toBe(3);
    });

    it('摘池与平台销毁调用不同端点', async () => {
        const axios = {
            delete: vi.fn().mockResolvedValue({ data: { code: 0, message: 'removed' } }),
            post: vi.fn().mockResolvedValue({ data: { code: 0, message: 'destroyed' } }),
        };
        globalThis.confirm = vi.fn(() => true);
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';
        admin.selfHostedPools.capabilities = {
            destroy: true,
            destroy_url_template: '/api/admin/fake/instances/{instance_id}/destroy',
        };
        const item = { slot: 2, configured: true, instance_id: 'inst-2' };

        await admin.removeSelfHostedPoolMember(item);
        expect(axios.delete).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/members/2',
            { headers: { Authorization: 'Bearer token' } },
        );

        admin.openSelfHostedPoolDestroyConfirm(item);
        await admin.confirmSelfHostedPoolDestroy();
        expect(axios.post).toHaveBeenCalledWith(
            '/api/admin/fake/instances/inst-2/destroy',
            {},
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('保存策略调用通用 settings 端点', async () => {
        const axios = {
            put: vi.fn().mockResolvedValue({ data: { code: 0, message: 'ok' } }),
        };
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'fake';
        admin.selfHostedPools.strategy = 'round_robin';
        admin.selfHostedPools.idleShutdownEnabled = true;
        admin.selfHostedPools.idleShutdownMinutes = 10;

        await admin.saveSelfHostedPoolStrategy();

        expect(axios.put).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/settings',
            { strategy: 'round_robin', idle_shutdown_enabled: true, idle_shutdown_minutes: 10 },
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('关闭空闲自动关机后保存，settings 端点收到 enabled=false', async () => {
        const axios = {
            put: vi.fn().mockResolvedValue({ data: { code: 0, message: 'ok' } }),
        };
        const admin = makeAdmin(axios);
        silenceReload(admin);
        admin.selfHostedPools.currentProvider = 'autodl_pro';
        admin.selfHostedPools.strategy = 'least_busy';
        admin.selfHostedPools.idleShutdownEnabled = false;
        admin.selfHostedPools.idleShutdownMinutes = 30;

        await admin.saveSelfHostedPoolStrategy();

        expect(axios.put).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/autodl_pro/settings',
            { strategy: 'least_busy', idle_shutdown_enabled: false, idle_shutdown_minutes: 30 },
            { headers: { Authorization: 'Bearer token' } },
        );
    });

    it('加载槽位时回填空闲自动关机设置（缺省启用/10 分钟）', async () => {
        const axios = {
            get: vi.fn().mockResolvedValue({ data: { code: 0, data: {
                provider: 'fake', label: 'Fake', strategy: 'least_busy',
                idle_shutdown_enabled: false, idle_shutdown_minutes: 25,
                api_key_configured: true, pool_max: 8, capabilities: {},
                active_tasks_total: 0, members: [],
            } } }),
        };
        const admin = makeAdmin(axios);
        admin.selfHostedPools.currentProvider = 'fake';
        await admin.loadSelfHostedPool();
        expect(admin.selfHostedPools.idleShutdownEnabled).toBe(false);
        expect(admin.selfHostedPools.idleShutdownMinutes).toBe(25);
    });

    it('仙宫云一键开通复用现有弹窗，未知 provider 给出提示', async () => {
        const admin = makeAdmin({});
        admin.selfHostedPools.currentProvider = 'xiangongyun';
        admin.selfHostedPools.capabilities = { provision: true, provision_action: 'xgy_provision_modal' };
        admin.openSelfHostedPoolProvision();
        expect(admin.openXgyProvisionModal).toHaveBeenCalledTimes(1);

        admin.selfHostedPools.currentProvider = 'unknown';
        admin.selfHostedPools.capabilities = {};
        admin.openSelfHostedPoolProvision();
        expect(admin.showToast).toHaveBeenCalledWith('shp_provision_not_supported', 'error');
    });
});
