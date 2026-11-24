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
                apiKeyConfigured: false,
                poolMax: 8,
                capabilities: {},
                editModal: { show: false, slot: null, instanceId: '', note: '', loading: false },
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

    it('保存槽位只提交实例 ID 与备注', async () => {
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
            { instance_id: 'inst-new', note: 'GPU A' },
            { headers: { Authorization: 'Bearer token' } },
        );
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

        await admin.saveSelfHostedPoolStrategy();

        expect(axios.put).toHaveBeenCalledWith(
            '/api/admin/comfyui-instance-pools/fake/settings',
            { strategy: 'round_robin' },
            { headers: { Authorization: 'Bearer token' } },
        );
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
