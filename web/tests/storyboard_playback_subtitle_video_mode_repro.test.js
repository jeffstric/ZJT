// 回归测试：分镜已生成视频后，故事板播放界面开启字幕应正常显示。
// 用真实 playback.js 播放引擎跑分镜，断言「视频原声模式」「无配音兜底模式」下
// .preview-subtitle 按视频进度显示字幕，与「TTS 配音模式」（对照组）行为一致。
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import state from '../js/storyboard/state.js';
import { startPlayback, stopPlayback } from '../js/storyboard/playback.js';

/** jsdom 不实现媒体播放：补 readyState/play/pause，让预加载与播放循环可推进 */
function stubMediaElements() {
    Object.defineProperty(window.HTMLMediaElement.prototype, 'readyState', {
        configurable: true,
        get() { return 4; },
    });
    Object.defineProperty(window.HTMLMediaElement.prototype, 'duration', {
        configurable: true,
        get() { return 5; },
    });
    vi.spyOn(window.HTMLMediaElement.prototype, 'play').mockImplementation(function play() {
        return Promise.resolve();
    });
    vi.spyOn(window.HTMLMediaElement.prototype, 'pause').mockImplementation(function pause() {});
    vi.spyOn(window.HTMLMediaElement.prototype, 'load').mockImplementation(function load() {});
}

function setupDom() {
    document.body.innerHTML = `
        <div class="preview-wrapper"></div>
        <div class="timeline-progress-row"><span class="timeline-time"></span></div>
        <ul class="scene-timeline-list"><li class="scene-timeline-playhead" hidden></li></ul>
    `;
}

function makeScene(overrides = {}) {
    return {
        id: 101,
        title: '实测分镜',
        // 时长给足 3s：字幕可见窗口 = 整个镜头时长。CI 满负载时测试侧单次 setTimeout
        // 可能被推迟远超名义值（如 200ms 实跑 1s+），若镜头过短（原 0.4s），采样点会越过
        // 播放收尾（finishPlayback 会 setSubtitle('') 清空字幕）导致 flaky。
        duration: 3,
        videoUrl: 'https://cdn.example.com/scene101.mp4',
        firstFrameUrl: 'https://cdn.example.com/scene101.jpg',
        audioEmbedded: false,
        dialogues: [
            {
                id: 11,
                sortOrder: 1,
                text: '这是一句应当显示在画面上的字幕。',
                audioUrl: 'https://cdn.example.com/scene101_tts.mp3',
                volume: 100,
            },
        ],
        ...overrides,
    };
}

function subtitleEl() {
    return document.querySelector('.preview-subtitle');
}

/**
 * 播放中采样一次字幕状态，等本镜自然播完引擎完全收尾后再返回（避免异步播放引擎跨用例泄漏）。
 * expectVisible=true（显示类用例）：采样若踩空（负载导致固定 sleep 漂移越过显示起点），
 * 在本镜剩余窗口内轮询等待字幕出现后再快照，消除对真实定时器精度的依赖（CI 满 CPU 时 flaky）。
 */
async function sampleSubtitleDuringPlayback({ expectVisible = false } = {}) {
    // 等播放真正进入本镜（字幕层已挂载、时钟已启动）
    await vi.waitFor(() => {
        expect(state.playback.status).toBe('playing');
    }, { timeout: 2000, interval: 20 });
    // 取镜内一拍采样（本镜时长 3s，200ms 远在窗口内）
    await new Promise(resolve => setTimeout(resolve, 200));
    if (expectVisible) {
        // 本镜 3s，此处 200ms 起轮询 + 2500ms 上限，始终收在窗口内
        await vi.waitFor(() => {
            const el = subtitleEl();
            expect(el).toBeTruthy();
            expect(el.hidden).toBe(false);
        }, { timeout: 2500, interval: 20 });
    }
    const el = subtitleEl();
    const sampled = {
        exists: Boolean(el),
        hidden: el ? el.hidden : null,
        text: el ? (el.querySelector('.preview-subtitle-text')?.textContent ?? el.textContent) : null,
    };
    // 等本镜自然播完（状态回到 ended/idle），确保模块级播放引擎不在用例间残留；
    // timeout 按 CI 满负载（每 tick 可能放大数倍）放宽
    await vi.waitFor(() => {
        expect(['ended', 'idle']).toContain(state.playback.status);
    }, { timeout: 12000, interval: 20 });
    return sampled;
}

describe('故事板播放界面字幕实测（真实 playback.js）', () => {
    beforeEach(() => {
        stubMediaElements();
        setupDom();
        state.scenes = [];
        state.currentSceneId = null;
        state.isPlaying = false;
        state.viewMode = 'timeline';
        state.subtitleEnabled = true;
        state.subtitleMode = 'smart';
        state.playback.status = 'idle';
    });

    afterEach(() => {
        stopPlayback();
        vi.restoreAllMocks();
        document.body.innerHTML = '';
    });

    it('对照组：TTS 配音模式下，开启字幕播放时字幕正常显示', async () => {
        state.scenes = [makeScene({ audioEmbedded: false })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback({ expectVisible: true });
        expect(sampled.exists).toBe(true);
        expect(sampled.hidden).toBe(false);
        expect(sampled.text.length).toBeGreaterThan(0);
    });

    it('回归：视频生成后选「视频原声」，开启字幕播放时字幕按视频进度显示', async () => {
        state.scenes = [makeScene({ audioEmbedded: true })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback({ expectVisible: true });
        expect(sampled.exists).toBe(true);
        expect(sampled.hidden).toBe(false);
        expect(sampled.text.length).toBeGreaterThan(0);
    });

    it('回归：视频生成后无 TTS 配音（兜底走视频原声），开启字幕播放时字幕按视频进度显示', async () => {
        state.scenes = [makeScene({ dialogues: [
            { id: 12, sortOrder: 1, text: '没有配音但有台词，字幕也应当显示。', audioUrl: '', volume: 100 },
        ] })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback({ expectVisible: true });
        expect(sampled.exists).toBe(true);
        expect(sampled.hidden).toBe(false);
        expect(sampled.text.length).toBeGreaterThan(0);
    });

    it('边界：视频原声模式下该镜没有任何台词文本，字幕层保持隐藏', async () => {
        state.scenes = [makeScene({ audioEmbedded: true, dialogues: [] })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback();
        expect(sampled.exists).toBe(true);
        expect(sampled.hidden).toBe(true);
        expect(sampled.text).toBe('');
    });

    it('开关：字幕开关关闭时，视频原声模式下播放不显示字幕', async () => {
        state.subtitleEnabled = false;
        state.scenes = [makeScene({ audioEmbedded: true })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback();
        expect(sampled.hidden).toBe(true);
        expect(sampled.text).toBe('');
    });
});
