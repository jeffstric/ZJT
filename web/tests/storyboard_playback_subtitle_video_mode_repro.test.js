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
        duration: 0.4,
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

/** 播放中采样一次字幕状态，等本镜自然播完引擎完全收尾后再返回（避免异步播放引擎跨用例泄漏） */
async function sampleSubtitleDuringPlayback() {
    // 等播放真正进入本镜（字幕层已挂载、时钟已启动）
    await vi.waitFor(() => {
        expect(state.playback.status).toBe('playing');
    }, { timeout: 2000, interval: 20 });
    // 取镜中间时刻采样（本镜时长 0.4s）
    await new Promise(resolve => setTimeout(resolve, 200));
    const el = subtitleEl();
    const sampled = {
        exists: Boolean(el),
        hidden: el ? el.hidden : null,
        text: el ? (el.querySelector('.preview-subtitle-text')?.textContent ?? el.textContent) : null,
    };
    // 等本镜自然播完（状态回到 ended/idle），确保模块级播放引擎不在用例间残留
    await vi.waitFor(() => {
        expect(['ended', 'idle']).toContain(state.playback.status);
    }, { timeout: 3000, interval: 20 });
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
        const sampled = await sampleSubtitleDuringPlayback();
        expect(sampled.exists).toBe(true);
        expect(sampled.hidden).toBe(false);
        expect(sampled.text.length).toBeGreaterThan(0);
    });

    it('回归：视频生成后选「视频原声」，开启字幕播放时字幕按视频进度显示', async () => {
        state.scenes = [makeScene({ audioEmbedded: true })];
        state.currentSceneId = 101;
        startPlayback();
        const sampled = await sampleSubtitleDuringPlayback();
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
        const sampled = await sampleSubtitleDuringPlayback();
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
