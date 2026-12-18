// 回归测试：分镜已生成视频后，故事板播放界面开启字幕应正常显示。
// 用真实 playback.js 播放引擎跑分镜，断言「视频原声模式」「无配音兜底模式」下
// .preview-subtitle 按视频进度显示字幕，与「TTS 配音模式」（对照组）行为一致。
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import state from '../js/storyboard/state.js';
import { startPlayback, stopPlayback, resolveSceneSpan } from '../js/storyboard/playback.js';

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

/** 推进播放时钟后读取当前字幕，避免依赖 CI 的真实定时器调度 */
async function sampleSubtitleDuringPlayback() {
    await vi.advanceTimersByTimeAsync(200);
    expect(state.playback.status).toBe('playing');
    expect(state.playback.buffering).toBe(false);
    const el = subtitleEl();
    return {
        exists: Boolean(el),
        hidden: el ? el.hidden : null,
        text: el ? (el.querySelector('.preview-subtitle-text')?.textContent ?? el.textContent) : null,
    };
}

describe('故事板播放界面字幕实测（真实 playback.js）', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        stubMediaElements();
        setupDom();
        state.scenes = [];
        state.currentSceneId = null;
        state.isPlaying = false;
        state.viewMode = 'timeline';
        state.workflowRatio = '16:9';
        state.subtitleEnabled = true;
        state.subtitleMode = 'smart';
        state.playback.status = 'idle';
    });

    afterEach(async () => {
        stopPlayback();
        await vi.runOnlyPendingTimersAsync();
        vi.useRealTimers();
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
        const firstPage = '视频开始后应当显示这句覆盖两行的首页字幕。';
        const secondPage = '视频进入后半段时应当显示这句后续的末页字幕。';
        state.workflowRatio = '9:16';
        const scene = makeScene({ audioEmbedded: true, duration: 5 });
        scene.dialogues[0].text = firstPage + secondPage;
        state.scenes = [scene];
        state.currentSceneId = 101;
        startPlayback();
        const first = await sampleSubtitleDuringPlayback();
        expect(first.hidden).toBe(false);
        expect(first.text.replaceAll('\n', '')).toBe(firstPage);

        // jsdom 不推进媒体时钟。将视频切到后半段，时间轴仍在本镜的开头。
        document.querySelector('.preview-wrapper video').currentTime = 4;
        const second = await sampleSubtitleDuringPlayback();
        expect(second.hidden).toBe(false);
        expect(second.text.replaceAll('\n', '')).toBe(secondPage);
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

    it('视频原声镜头覆盖完整视频，不在 scene.duration 处提前切镜', async () => {
        const scene = makeScene({ audioEmbedded: true, duration: 2 });
        state.scenes = [scene];
        state.currentSceneId = 101;
        startPlayback();

        await vi.advanceTimersByTimeAsync(2100);
        expect(state.playback.status).toBe('playing');
        expect(resolveSceneSpan(scene)).toBe(5);

        await vi.advanceTimersByTimeAsync(3000);
        expect(state.playback.status).toBe('ended');
    });

    it('TTS 镜头仍按 scene.duration 切镜', async () => {
        const scene = makeScene({ audioEmbedded: false, duration: 2 });
        state.scenes = [scene];
        state.currentSceneId = 101;
        startPlayback();

        await vi.advanceTimersByTimeAsync(2100);
        expect(state.playback.status).toBe('ended');
        expect(resolveSceneSpan(scene)).toBe(2);
    });

    it('上一镜 TTS 延迟收尾时保留当前分镜的视频原声字幕', async () => {
        let finishAudioStart;
        const audioStart = new Promise(resolve => { finishAudioStart = resolve; });
        vi.mocked(window.HTMLMediaElement.prototype.play).mockImplementation(function play() {
            return this instanceof window.HTMLAudioElement ? audioStart : Promise.resolve();
        });
        state.scenes = [
            makeScene(),
            makeScene({ id: 102, audioEmbedded: true }),
        ];
        state.currentSceneId = 101;

        try {
            startPlayback();
            // 镜 101 时长 3s（makeScene 默认，上游稳定性修复从 0.4s 加长）：
            // 推进跨过本镜时长触发切镜，此刻镜 101 的 TTS 音频仍停在 play() pending（延迟收尾）
            await vi.advanceTimersByTimeAsync(3200);
            expect(state.playback.sceneId).toBe(102);
            expect(subtitleEl().hidden).toBe(false);

            finishAudioStart();
            await vi.advanceTimersByTimeAsync(50);
            expect(subtitleEl().hidden).toBe(false);
        } finally {
            finishAudioStart();
        }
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
