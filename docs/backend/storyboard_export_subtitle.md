# 故事板一键转视频：字幕逐句显示 + 边距设置 + 部分分镜无字幕调查

> 分支：develop_f784　日期：2026-09-06
> 关联代码：`services/storyboard_subtitle.py`、`services/storyboard_export_service.py`、`services/asr_sentence_client.py`、`api/storyboard.py`、`web/js/storyboard/*`

## 一、字幕显示方式（问题 1：文字太多换行好几行）

### 旧行为
导出时把**整条对白**折行（每行 ~16 字，竖屏更窄）并按最多 3 行/页分页，一条 60 字对白
会在同一时间窗内堆出 3 行大段文字，竖屏下一口气换好几行，观感差。

### 新行为：smart 逐句字幕（默认）
- 一键转视频时，对每条对白 wav 调 l3 SenseVoice ASR 的句级转写，得到该音频内
  每句话的真实时间轴 `[{start, end, text}]`；
- 字幕按句显示：同一时刻最多一句（超行宽才折行），随语音推进逐句切换；
- **字幕文本仍显示对白原文**（避免 ASR 同音字错字），ASR 只提供时间轴与切句点；
  原文按各句"去标点字符占比"找切点，切点向就近标点吸附
  （`split_text_by_asr_sentences`，窗口内找不到标点则按占比硬切）；
- ASR 识别出的时间轴与对白 audio.duration 按 `window_dur / ASR末句end` 等比缩放，
  比例超出 [0.5, 2.0] 视为不可信，该条对白回退旧 block 模式；
- 每条对白 ASR 失败/超时/服务关闭 → 该条回退 block 整段分页，**不影响导出**；
- 全片 ASR 总预算 `SENTENCES_TOTAL_BUDGET_SECONDS=300s`，超预算后剩余对白直接
  回退 block，避免导出被 ASR 拖死。

### block 模式
保留旧行为（整条折行分页），字幕设置面板可切换。

### smart 长句二级细分（2026-09-07 补充）
- 实测问题：SenseVoice 可能把句末感叹号转写成逗号（如"不可行！"→"不可行，"），
  句末标点丢失导致 ASR 句粒度过粗——一句 30+ 字在竖屏（每行 16 字）折 3 行
  同屏 6 秒+，观感回到 block 整段堆积（分镜 5 / 对白 204 实例）；
- 修复：smart 分支中单条 ASR 句折行超过 `SMART_CUE_MAX_LINES=2` 行时，
  按可断标点（句末+句中）切成原子片段、贪心合并到 ≤2 行的多条 cue，
  时长按去标点字符占比内插（`split_long_seg_by_inner_punct`）；
- 标点太稀（存在单片段自身超 2 行）时细分失败，沿用原单 cue/多页分页逻辑；
- block 模式行为不变；`MAX_LINES=3` 仍为硬烧版式的单页行数上限。

## 二、字幕左右边距可视化调整（问题 2）

- 预览控制条"字幕"复选框旁新增 **齿轮按钮**，点开字幕设置小面板：
  - 显示方式：逐句（smart）/ 整段（block）；
  - 左右边距滑杆：0~18%（步进 1%，默认 7%）；
- 滑杆拖动时预览画面实时显示示例字幕（非播放态），所见即所得；
- 边距随 UI 配置持久化（`serializeUiConfig/restoreUiConfig`：
  `subtitleMode`、`subtitleSideMarginRatio`）；
- 一键转视频时透传 `subtitle_mode`、`subtitle_side_margin` 到后端，
  写入 ASS `MarginL/MarginR`（`write_ass_file(side_margin_ratio=)`，夹取 0~0.18）；
- 面板开合走预览控制条局部刷新（`patchTimelineChrome` 重挂 `.subtitle-settings`）。
  曾因该局部刷新不重建此区域导致"点击齿轮无反应"（state 已翻转但 DOM 不变），
  已修复，回归测试 `web/tests/storyboard_subtitle_settings_panel.test.js`。

## 三、l3 ASR 服务（新增句级端点）

- 位置：`jeffS3(l3)` GPU1，`/content/SenseVoice/asr_server.py`（7861 端口，内网），
  启动脚本 `start_asr.sh`（systemd 外的 nohup 常驻）；
- **公网入口**：`http://47.98.190.124:60000`，任何网络环境可达。将
  `asr.api_url` 配置为该地址即可（客户端会自动拼 `/api/v1/asr_sentences`）。
  注意该入口无鉴权，仅作直连地址不可达环境的回退通道，自建部署优先用私有地址；
- **新增端点** `POST /api/v1/asr_sentences`：`file`(音频) + `lang`(默认 auto)，返回
  `{"result": [{start, end, text}...], "count": n}`（秒，相对音频起点）；
- 实现：FunASR VAD 切段 → 每段 SenseVoice 推理带 `output_timestamp=True`
  （字级时间戳 `[token, t0, t1]`，与文本一一对应）→ 段内按句末标点切句、
  超 24 字在句中标点断句、48 字硬断；已有 `.bak_sentences` 备份；
- 主服务配置：`config.yml` 顶层 `asr.api_url`（未配置时兜底
  `StoryboardAsrConstants.DEFAULT_API_URL` = `http://192.168.10.108:7861`）、
  `asr.enabled`（代码缺省 **opt-in false**，未知环境不对外发音频；
  `config_prod.base.yaml` 与 `config_dev.base.yml` 均已预置公网地址
  `http://47.98.190.124:60000` 且 `enabled: true`——随基线合并后
  **用户零配置即用**；私有化部署可按需覆盖 `api_url`）；
- 客户端 `services/asr_sentence_client.py`：同步 urllib（仅导出后台线程调用），
  失败一律返回 `[]`。

## 四、接口变更

`POST /api/storyboard/{id}/export-full-video` body 新增可选字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `subtitle_mode` | str | `smart`（默认）/ `block` |
| `subtitle_side_margin` | float | 0~0.18，缺省 0.07 |

## 五、部分分镜字幕查看不到：根因调查（问题 3，**待确认，未实施**）

### 根因 1：字幕与视频的"分镜时长"口径不一致 → 后续字幕整体错位（已于 2026-12-08 修复）
- 旧行为：视频合成 `build_merged_video` 使用 `max(sc.duration, 2.0)`，而字幕轴
  `build_subtitle_cues` 只在 duration 为空/≤0 时用 2s；duration=0.5s 的分镜只排 0.5s，
  导致其后所有字幕 cue 提前。
- 修复：字幕轴统一使用 `max(scene.duration, 2.0)`；视频导出还会把
  `clip_to_audio_duration=false` 时解析出的实际 span 回写 plan，供字幕直接复用。

### 根因 2：对白超出分镜时长被静默丢弃 → 该对白完全没字幕
`build_subtitle_cues` 逐条对白推进 `t_local`，`remaining = span - t_local` 用尽即
`break`。以下场景后面的对白**直接没有字幕**（配音声音仍在播）：
- 用户在分镜编辑弹框手动改小 `duration`；
- `recalc_scene_duration_if_all_completed` 是 best-effort：LLM 估算值未刷新
  （估算 < 实际配音总长）时按估算值排字幕；
- `storyboard_dialogue_audio.duration` 与实际 wav 不符（旧数据/手动替换配音），
  累计偏移把后面的对白挤出窗口。

### 根因 3：超长对白 + 超短窗口 → 只显示第一页 + "…"
`fit_pages_to_duration` 在窗口 < 0.8s×页数 时只保留第一页并加省略号，观感为
"字幕只有半句/看不到全文"。

### 修复方案与状态
1. **统一口径（已修复，2026-12-08）**：`build_subtitle_cues` 的每镜 span 改为
   `max(duration, 2.0)`；`build_merged_video` 同时把实际使用的 per-scene span
   回写 plan，字幕构建直接复用，避免两处各算各的。
2. **对白超出 span 不再静默丢弃（待处理）**：本镜所有对白按音频实际总时长延伸
   字幕窗口（字幕窗口以"音频总长"为准，而不是 scene.duration），即声音播到哪、
   字幕跟到哪；同时保留 video span 补齐逻辑不变。
3. **smart 模式缓解（已随本次上线）**：ASR 直接量测 wav 真实时间轴，
   DB `duration` 漂移不再影响字幕窗口；但方案 1/2 仍需做，smart 回退 block 时
   同样受根因 1/2 影响。
4. **建议**：导出 job 增加诊断字段（哪些镜字幕被截断/无字幕），前端在导出完成后
   提示；分镜编辑保存时若 `duration` 与已完成配音总长偏差 > 1s 给出提示。

> 确认后按 1 → 2 顺序实施（1 是几十行的低风险修改，2 涉及 cue 构建重构约 100 行）。

## 六、预览播放：视频原声/静音模式下字幕按视频进度显示（2026-11-26）

**问题**：分镜生成视频后（音频模式为「视频原声」或无配音兜底走视频原声），
播放界面即使勾选"字幕"也不显示任何字幕。

**根因**：预览字幕同步（`setSubtitle`）原本只挂在 TTS 配音队列里
（`runAudioQueue` → `playOneAudio` 按 `<audio>.currentTime` 翻页，
`playback.js`）；视频原声模式跳过整个配音队列，`runVideoVisual` 只播画面，
全程没有字幕驱动。

**修复**（`web/js/storyboard/playback.js`）：

- `buildScenePlan()` 新增 `subtitleText`：取该镜全部对白文本
  （按 `sortOrder` 排序拼接，**不依赖 `audioUrl`**，兼容只写台词未生成配音的场景）；
- `runVideoVisual()` 非 TTS 模式且 `subtitleText` 非空时，用同一套
  `createSubtitlePager`（smart/block、折行、边距与 TTS 模式及导出 ASS 完全一致）
  按 `videoEl.currentTime` 翻页，时长基准优先 `video.duration`、兜底本镜 span；
  视频播完定格末帧时清除末页字幕；TTS 模式仍由配音队列驱动，视频侧不重复驱动；
- `playOneScene()` 按 `audioMode` 传参：TTS 传空 `subtitleText`，
  VIDEO/SILENCE 传 `plan.subtitleText`。
- 播放引擎在切镜或停播时使当前分镜的会话失效。字幕只接受当前会话的更新，
  上一镜的 TTS 队列即使延迟收尾，也不会清空当前镜的视频字幕。

**回归测试**：`web/tests/storyboard_playback_subtitle_video_mode_repro.test.js`
使用真实 `playback.js` 引擎和可控的定时器，覆盖 TTS、视频原声按媒体时钟翻页、
无配音兜底、上一镜 TTS 延迟收尾、无台词和关闭字幕共 6 例。

**浏览器实测（2026-11-26 闭环验证）**：无头 Chrome 加载真实 `playback.js` 模块 +
ffmpeg 生成的带音轨测试视频（`<video>.currentTime` 自然推进），5 场景全部符合预期：
视频原声模式下字幕可见、长文本按视频进度翻页（0.9s 首页 → 1.7s 末页）、
无配音兜底可见、定格末帧后字幕清除、开关关闭时不显示。

## 七、测试

- `tests/storyboard/test_storyboard_subtitle_smart.py`：占比切分/标点吸附/时间缩放/
  smart 与 block 模式/ASR 缺失回退/边距透传；
- `tests/storyboard/test_asr_sentence_client.py`：成功解析/禁用回退/请求失败回退/
  非法项过滤（mock 网络，不发真实请求）；
- 存量 `test_storyboard_subtitle.py` 全部保持通过。
- `web/tests/storyboard_playback_subtitle_video_mode_repro.test.js`：预览播放字幕
  三种音频模式（TTS/视频原声/无配音兜底）+ 无台词边界 + 开关关闭（见第六节）。
