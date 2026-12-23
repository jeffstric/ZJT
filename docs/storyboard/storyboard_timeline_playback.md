# 故事板时间轴预览播放

## 概述

`web/storyboard.html` 时间轴控制条上的播放按钮支持**类剪影的分镜连续预览**：按分镜顺序播放选中画面（视频优先，否则定格分镜图），并按分镜「音频来源」播放视频原声或串行播放对话配音。音轨选择与完整视频导出保持一致，视频原声和 TTS 不会同时播放。

实现模块：`web/js/storyboard/playback.js`。

## 媒体规则

| 资源 | 字段 | 行为 |
|------|------|------|
| 视频 | `scene.videoUrl` | 优先播放；选择「视频原声」时保留音轨，选择「对话配音」时静音；`loop=false` |
| 分镜图 | `scene.firstFrameUrl` | 无视频时定格展示 |
| 配音 | `scene.dialogues[].audioUrl` | 按 `sortOrder` **串行**；音量用 `volume`（0–100 或 0–1） |
| 音频来源偏好 | `scene.audioEmbedded` | 用户/数字人选择；与「是否有对话配音」一起解析为有效音源（见下） |
| 分镜时长 | `scene.duration` | 本镜基准时长；配音全部完成后由后端同步为选中配音时长之和。视频原声模式在元数据就绪后取 `max(scene.duration, video.duration)`，并作为播放头分母 |

### 单镜音轨决策

`playback_audio.js` 的 `resolveSceneAudioMode` 将每个分镜解析为互斥的三种模式（导出同语义）：

| 条件 | `audioMode` | 视频 | TTS |
|------|-------------|------|-----|
| 有视频且偏好「视频原声」 | `video` | 有声 | 不创建、不预载、不播放 |
| 未选视频原声且有可用配音 | `tts` | 静音 | 按顺序播放 |
| **未选视频原声、无可用配音、有视频** | **`video`** | **有声（自动）** | **不播放** |
| 无可用音源 | `silence` | 静音 | 不播放 |
| 偏好视频原声但当前没有视频 | `tts` / `silence` | 无 | 有配音则降级 TTS，否则静音 |

- 前端 UI 按**有效音源**高亮；存量自动兜底时「视频原声」旁显示「自动」标记。后端持久化字段仍为 `storyboard_scene.audio_embedded`。

### 音源口径（2026-10-19 起：视频原声优先）

**不变式：`audio_embedded=0` 当且仅当「分镜有配音 且 用户显式选了 TTS」。** 由以下规则共同维持：

| 规则 | 触发时机 | 行为 | 实现位置 |
|------|----------|------|----------|
| 默认值 | 新建/剧本拆分建分镜 | `audio_embedded=1`（视频原声；数字人同此） | `model/storyboard.py` 默认推导 + `api/storyboard.py`、`services/storyboard_agent_cli_service.py` 拆分两处显式 `True` |
| R1 锁定 | 首条配音落地（分镜此前**无任何**配音资产，资产总数==1） | `0 → 1`：配音生成后**保持视频原声**，不自动切 TTS。重新生成配音（旧资产记录仍在、总数≥2）不翻转，保留用户显式 TTS 选择 | `task/audio_task.py::_lock_scene_video_audio_on_first_voiceover`（正常链路与 E2E mock 短路两处调用；单测 `tests/task/test_audio_source_lock_rules.py`） |
| R2 归位 | 删除对话后分镜已无落地配音（选中且有 URL 的配音数==0） | `0 → 1`：TTS 已不可选，音频来源归位视频原声 | `api/storyboard.py::delete_dialogue` |
| UI 禁选 | 分镜无配音 | 「对话配音（TTS）」按钮 `disabled`（`renderDialogueAudioSource`），配音落地瞬间由 `updateDialogueAudioSourcePanel` 局部刷新解除禁用 | `web/js/storyboard/render.js` |

配套：

- 拆分后的**自动配音流程**（`storyboard_auto_voiceover_after_split_design.md`）生成的配音同样不自动生效（分镜保持视频原声），需用户手动切换 TTS。
- 轮询接口 `GET /scene/{id}/task-status` 返回 `audio_embedded`，前端 `polling.applyTaskStatus` 即时同步 `scene.audioEmbedded`（R1 锁定后播放口径立刻一致）。
- `resolveSceneAudioMode` 的「未选视频原声、无配音、有视频 → `video`（自动）」分支保留，覆盖存量 `0` 值分镜的过渡态；这类分镜在首条配音落地时由 R1 收敛为 `1`。
- 导出侧 `resolve_scene_keep_video_audio`（`services/storyboard_export_service.py`）逻辑未动，口径自动跟随：`audio_embedded=1` 保留视频音轨；视频文件实际无音轨时仍降级混 TTS/静音（ffprobe 实探测）。

### 单镜占用时长（权威）

```
configuredSpan = scene.duration > 0 ? scene.duration : EMPTY_HOLD_FALLBACK(2s)
sceneSpan = audioMode === 'video' && 视频元数据已就绪
  ? Math.max(configuredSpan, video.duration)
  : configuredSpan
```

- **视频原声模式必须使用**视频 `duration` 作为本镜时长下限，确保人物台词不会在预览时被切断；其他模式仍按 `configuredSpan` 切镜
- 视频预加载完成后、播放时钟启动前确定最终 `sceneSpan`；有效的时长与视频 URL 缓存在当前分镜，供播放头和总时长共同使用
- 镜内播放头比例：`sceneLocalTime / sceneSpan`（再映射到该卡片宽度）
- 全局 `currentTime`：已完成镜的实际 `sceneSpan` 累加 + 镜内本地时间；尚未加载元数据的原声镜头先显示基准时长，加载后自动校正

### 起播前预加载

进入本镜后、**开时钟之前**：

1. 挂载 video / img  
2. 并行预载：视频 `readyState >= HAVE_FUTURE_DATA`、图片 load；仅 `tts` 模式预载**全部**对白 `Audio` canplay
3. 预览显示「加载中…」遮罩；`sceneLocalTime` 保持 0  
4. 就绪（或单资源超时 20s best-effort）后：关遮罩 → `startClock` → 同步播视频 + 预载好的配音队列  

避免「时间轴已走、媒体仍在缓冲」。

### 音画与切镜

本镜**唯一结束条件**：媒体就绪后墙钟走到 `sceneSpan` → 进入下一镜（`runLoop` 递增）。

| 情况 | 行为 |
|------|------|
| 视频原声 + 视频 | 只播放视频自身音轨；`sceneSpan` 至少覆盖完整视频，播完后才切下一镜 |
| 对话配音 + 视频 | 视频静音、对白串行；到 `sceneSpan` 截断音画并切下一镜 |
| 视频短于 `sceneSpan` | 视频 `ended` 后定格末帧，等到 span 结束再切镜 |
| 非原声模式的视频长于 `sceneSpan` | **截断视频**，不卡在本镜等 `video.ended` |
| 仅图 | 定格至 `sceneSpan` 结束 |
| 无配音且有视频音轨 | 自动兜底视频原声，同样完整保留视频 |
| 无配音且无可用视频音轨 | 按 `scene.duration`（或 2s fallback）推进 |

> 配音齐后 `scene.duration` ≈ 对白时长和，故进度与听感对齐。未齐时以当前库内 `duration` 为准。

## 交互

1. **起点**：点击分镜选中后点播放 → **从该分镜**播到最后；`ended` 后再点播放仍跟**当前选中镜**，不强制回片头。  
2. **选中分镜**：`stopPlayback` + `syncSelectionToTimeline`（`currentTime` = 该镜起点，`status=idle`）。  
3. **暂停 / 继续**：同一按钮；冻结 video + 当前 audio。  
4. **字幕**：勾选「字幕」时显示当前对白文本。时间轴 `.subtitle-toggle` 的 checkbox 由原生 `change` 同步 `state.subtitleEnabled`（全局 click 委托不对 `input[type=checkbox]` 调用 `preventDefault`，否则勾选会被锁死无法撤销）。字幕层与导出 ASS 硬烧逐项对齐：字体（Noto Sans SC，经 `/files/fonts/` @font-face）、字号/底部边距/描边/投影（CSS 变量按比例折算）、折行与分页（`subtitle_wrap.js` 移植后端算法，随音频进度翻页）；逐句（smart，默认，设置面板带「限免」徽章）预览 ≤2 行/页；整段（block，≤3 行/页）因展示效果不佳已在设置面板禁用（存量 block 配置加载时归一为 smart，仅后端保留兼容）。smart 的句界/时机在预览侧为标点切分近似（ASR 句级时间轴仅导出期可得）。  
5. **停播**：点其他分镜、键盘左右切镜、切 grid、全量 `renderApp`、页面隐藏/卸载。  
6. **播放头**：`.scene-timeline-playhead` 按 **当前分镜索引 + 镜内 `sceneLocalTime/sceneSpan` 比例** 定位到对应卡片；水平坐标用 `getBoundingClientRect` 相对 list 换算（不可用 thumb.offsetLeft，因 item/thumb 为 `position:relative` 会导致恒为 0 而钉在第一镜）；播放中/选中时自动滚入视口。  

## 架构约束

- 播放路径**不**用全量 `rerender()` 驱动时钟。  
- 视频任务**不**进入切镜的 `await` 关键路径；`waitMs(sceneSpan)` 是唯一 await 的进度条件。  
- **分区刷新**：业务默认 `refresh(regions)`（见 `storyboard_ui_refresh.md`），禁止无脑全量 `renderApp`。  
- **`refresh` / `renderApp('all')` 播放门禁**：若 `isPreviewMediaBusy()`（时间轴试看或原生 `video.controls` 播放中），自动剔除 `preview`/`center`，`all` 时降级 soft 补丁，不 `onDomWillRerender`。  
- **`patchPreview`**：busy 时只改 caption；否则优先改 media `src`。  
- Agent SSE → `Region.AGENT_LOG`；算力 → `headerPower`；弹窗 → `modal`。  
- 用户主动切分镜：`stopPlayback` + `REGIONS_ON_SCENE_CHANGE` + `forcePreview`。  
- 非 busy 的真正全量 `renderAppFull` 仍会 `onDomWillRerender()` 停播，避免幽灵声音。  

## 关键文件

| 文件 | 职责 |
|------|------|
| `web/js/storyboard/playback.js` | 播放状态机、音画编排、playhead |
| `web/js/storyboard/subtitle_wrap.js` | 预览字幕折行/分页（移植后端 storyboard_subtitle.py 算法） |
| `web/js/storyboard/playback_audio.js` | 单镜音轨来源纯函数（video / tts / silence） |
| `web/js/storyboard/state.js` | `isPlaying` / `currentTime` / `playback.*` |
| `web/js/storyboard/events.js` | `toggle-play`、选镜/切视图停播与时间对齐 |
| `web/js/storyboard/render.js` | 字幕层、playhead DOM、`onDomWillRerender` |
| `web/js/storyboard/bootstrap.js` | visibility / pagehide / resize |
| `web/css/storyboard.css` | `.preview-subtitle`、`.scene-timeline-playhead` |

## 状态字段

```js
state.isPlaying
state.currentTime
state.subtitleEnabled
state.playback = {
  sceneId,
  sceneLocalTime,
  audioDialogueId,
  status,       // idle | playing | paused | ended
  generation,
}
```

## 后续可选

- 拖拽 playhead seek  
- 进度条 scrub  
- TTS 模式关闭「裁到配音」时的预览与导出时长对齐
