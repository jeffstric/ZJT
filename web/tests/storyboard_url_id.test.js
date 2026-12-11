// 所有入口打开故事板后，地址栏都应带上真实故事板 id；
// 从剧本页进入时原始 URL 可能只有 world_id/episode_number/script_id。

import state, { loadStoryboardData } from '../js/storyboard/state.js';

describe('storyboard URL id synchronization', () => {
    it('backfills id after loading a storyboard without changing other query params', () => {
        window.history.replaceState(
            {},
            '',
            '/storyboard?world_id=2&episode_number=1&script_id=4',
        );
        state.storyboardId = null;

        loadStoryboardData({
            storyboard: {
                id: 17,
                world_id: 2,
                episode_number: 1,
                script_id: 4,
            },
            scenes: [],
        });

        const params = new URLSearchParams(window.location.search);
        expect(params.get('id')).toBe('17');
        expect(params.get('world_id')).toBe('2');
        expect(params.get('episode_number')).toBe('1');
        expect(params.get('script_id')).toBe('4');
    });

    it('does not duplicate or replace an already correct id', () => {
        window.history.replaceState({}, '', '/storyboard?id=17&world_id=2');
        state.storyboardId = 17;

        loadStoryboardData({
            storyboard: { id: 17, world_id: 2, episode_number: 1 },
            scenes: [],
        });

        expect(window.location.search).toBe('?id=17&world_id=2');
    });
});
