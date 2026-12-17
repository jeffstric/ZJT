# 时间轴 v2 多轨（剪映式）与垃圾桶（回收站）

> 涉及页面：`web/video_workflow.html`
> 实施分支：`develop_timeline_v2`（2026-11-19）

## 一、功能总览

| 功能 | 说明 |
|---|---|
| 垃圾桶（回收站） | 画布删除的节点可恢复（连带其连线与时间轴片段），随 workflow_data 持久化。时间轴片段删除只是移除引用**不进垃圾桶**（误删走 Ctrl+Z / 时间轴撤销按钮回滚），同一视频的多引用互不影响 |
| 时间轴 v2 多轨 | 视频/音频各最多 6 轨，片段绝对定位（秒），支持拖拽移动、跨轨、边缘裁剪、播放头分割、Ctrl 多选、缩放 |
| 撤销 | 时间轴工具栏「↩ 撤销」按钮（Ctrl+Z 同效）：暂停播放后回滚到上一份工作流快照 |
| 面板高度可调 | 时间轴顶部边缘拖拉把手（上下拖调高度 200~视口上限，双击恢复默认 340）；高度存 localStorage（本机 UI 偏好，不进 workflow_data）；画布让位/小地图/缩放控件经 CSS 变量 `--tt-panel-h` 与面板高度联动 |
| 音频磁吸 | 音频片段拖拽时对视频/音频片段边缘、播放头、0 点磁吸（阈值 12px，比视频 8px 更宽），命中时显示橙色磁吸指示线，方便对齐视频分段口 |
| 播放预览 | 时间轴内嵌预览窗，播放头（定时器驱动）+ 视频取最上层活跃片段 + 音频多轨并行 |
| 插入素材 | 仅经画布：节点「加入时间轴」按钮（落播放头处第一个空闲轨）。时间轴不提供直接导入媒体入口（素材必须先进画布节点） |
| 导出所见即所得 | 「导出剪影草稿」按时间轴绝对布局生成（片段带 `timeline_start` 时走后端绝对模式） |
| 导出成品视频 | 时间轴一键烧录 mp4（24fps）：服务端 ffmpeg 合成，异步 job + 轮询（见下「导出成品视频」章节） |

## 二、数据结构（`state.timeline` / `state.trash`）

时间轴 clip 新增字段（视频 `state.timeline.clips` / 音频 `audioClips` 同构）：

```js
{
  id, nodeId, url, name, duration,
  startTime: 0,      // 源内剪切起点（秒）
  endTime: duration, // 源内剪切终点（秒）
  order, pillarId,   // 柱子（分镜分区）归属，保留作背景色带与旧导出兼容
  start: 0,          // v2 新增：时间轴绝对位置（秒）
  track: 0,          // v2 新增：轨号（视频 0~5 / 音频 0~5）
}
```

`state.timeline` 新增：`version`（当前为 6）、`videoTrackCount`、`audioTrackCount`、`zoom`（pxPerSec，10~200）、`playhead`（秒）、`selectedClipIds`（多选）、`playing`（运行态）。

### v3：分镜柱时间槽与顺序归位（2026-12-08）

- 所有分镜柱（包括尚无视频/音频的空柱）都按 `scriptId + shotNumber` 排序并显示色带；v3 初版有片段时取 `max(defaultDuration, 各轨顺序总长)`，v5 起改为以真实媒体总长为准（见下）。
- 柱起点由前面所有柱子的时长连续累加得到（`computePillarLayout`）。新视频/音频加入时间轴时优先使用所属柱的起点，再做碰撞检测，不再一律从 `playhead=0` 吸附。
- v2 旧工作流首次渲染时执行一次 `reflowClipsToPillarLayout`：柱内同轨片段按 `order` 顺序拼接，不同轨可同时从柱首开始，修复“后生成的镜头先加入 → 占据片头/错误顺序”。结果写入 `timeline.version=3` 并随工作流持久化；刷新不会重复重排用户后续手动调整。
- 滚动区域包含空柱；播放头总时长仍只按实际片段计算，避免尾部空柱被当成黑场正片。
- 点击柱子色带，或双击片段，会定位到对应 `shot_frame`，滚动并高亮图片/视频提示词。节点查找复用 `resolveShotGroupPillarScriptId`，兼容剧本 id、`shotGroup.data.scriptNodeId` 和无剧本时的分镜组 id。
- 时间轴展开时，左下角「节点管理 / 失物找回」与 minimap 一起上移：入口按钮 `bottom = --tt-panel-h + 152px`，避免被时间轴遮住；面板最大高度为 `viewportHeight - 320px`，防止按钮被顶出视口。
- `autoMigratePillars` 遇到已有部分柱子时不再整体跳过，而是保留旧柱并补齐缺失分镜。

### v4：拖拽 ripple 插入与旧片段时长恢复（2026-12-08）

- 同轨拖拽发生重叠时，不再调用只会向右推的 `nudgeUntilFree`。`placeDraggedClipWithRipple` 按落点相对目标片段中点的位置决定插前/插后，并将插入点后的同轨片段整体顺延；落在无重叠空隙时仍保留用户自由落点。
- 旧 clip 的 `duration/endTime` 可能是整数秒或生成档位，导致完整视频被截断。首次加载 v4 时以 4 路并发探测“右端未手动剪短”的视频：仅当真实时长更长时延长 `duration/endTime`，随后按分镜柱顺序重排一次；不会自动缩短，也不会改动手动剪短过的片段。
- 加入新视频时记录 `节点缓存时长 → 探测真实时长` 的差异日志，便于区分“源视频实际较短”和“旧 endTime 截断”。

### v5/v6：蓝色分镜边界随真实视频时长动态调整（2026-12-09）

- 空柱仍用 `defaultDuration` 占位；柱内一旦加入视频/音频，柱宽改为各轨真实顺序总长的最大值，不再与默认时长取 max。4.5s 视频会把该镜边界收紧到 4.5s，后续镜头起点同步前移。
- 新视频/音频加入并归属柱子后立即执行一次 `reflowClipsToPillarLayout`，无需刷新即可看到蓝线与片段一起调整。
- 旧 v3/v4 工作流首次加载到 v5 时按真实时长重新归位一次；v6 作为旧视频元数据探测完成标记，避免 v5 迁移后时长校正被跳过或版本号回退。

### 预览区宽度随面板高度/画幅联动（2026-12-08）

- `ttUpdatePreviewWidth` 读取预览屏实际高度和当前 `state.ratio`（回退 `#ratioSelect` / `16:9`），按 `高度 × 宽高比` 计算预览Pane宽度。
- 宽度限制为 **140px ~ 680px**，且不超过视口宽度的 **46%**，避免竖屏过宽黑边或横屏预览挤没轨道区。
- 面板高度拖拽、双击恢复、窗口 resize、时间轴重渲染及全局画幅切换都会刷新宽度；CSS 使用 `--tt-preview-w` 统一设置 `.tt-preview-pane` 的 `width/min-width`。

> 时长精度（2026-12-08）：新加入时间轴的视频通过 `loadedmetadata` 保留毫秒级真实时长，不再 `Math.round` 到整秒；节点上缓存的旧 `duration`（可能是整数或生成档位）不会直接作为裁剪终点，添加时会重新探测。已保存的旧 clip 若仍带整数 `endTime`，需重新加入或在裁剪弹窗中重置到片尾，才能恢复被取整截掉的尾部。

`state.trash`：`{ items: [{id, kind, title, thumbUrl, deletedAt, payload}], nextItemId }`，上限 50 条 FIFO。`kind`: `node`（整节点快照）/ `timeline-clips` / `timeline-clear`。节点快照 payload 含：节点序列化数据、7 类连线子集、被连带删除的时间轴片段、分组归属、**邻居节点字段补丁**（删除时被清掉的首尾帧/参考图/音色/水印输入原值，恢复时回填）。

## 三、文件清单

| 文件 | 角色 |
|---|---|
| `web/js/timeline.js` | 数据层：v2 迁移 `migrateTimelineToV2()`、放置算法（`resolveClipPlacement`/`nudgeUntilFree`/`placeClipAtTimelineEnd`）、渲染入口分支、导出收集带 `timeline_start` |
| `web/js/timeline_tracks.js` | 渲染与交互模块（`window.TimelineTracks`）：多轨渲染、拖拽 ghost、裁剪热区、分割、右键菜单、播放头、播放引擎（定时器 + 音频池）、磁吸指示线、分镜归属跟随落点、缩放、撤销入口、快捷键（S/空格/Delete/Esc） |
| `web/js/timeline_trash.js` | 垃圾桶模块：入桶/恢复/彻底删除/弹窗/角标/撤销浮条、序列化与恢复 |
| `web/css/timeline_tracks.css` | v2 时间轴 + 垃圾桶样式（`tt-` 前缀，主题变量与旧版一致） |
| `web/video_workflow.html` | 时间轴面板改为预览窗+多轨容器；垃圾桶入口（时间轴 header + 节点管理旁 `trashEntryBtn`） |
| `web/js/state.js` | `state.trash` 与 timeline v2 字段默认值 |
| `web/js/workflow.js` | `serializeWorkflow` 输出 `timeline.version/trackCount/zoom` + `trash`；`restoreWorkflow` 恢复两者并执行 v2 迁移 |
| `web/js/canvas.js` | `removeNode` 首行调用 `pushNodeDeletionToTrash` |
| `web/js/events.js` | 时间轴新工具栏按钮绑定；Delete 键优先走 v2 多选删除；清空时间轴先入垃圾桶 |
| `server.py` | `_export_timeline_absolute_mode()`：`timeline_start` 绝对布局导出分支 |

## 四、关键行为

### 旧数据自动迁移
加载工作流（`restoreWorkflow`）时，若 clip 缺 `start` 字段，`migrateTimelineToV2()` 按旧柱子渲染完全相同的算法（柱子按 自由柱→scriptId→shotNumber 排序累加，柱内按 order）一次性换算绝对位置，全部落到 track 0。迁移幂等，已迁移则直接返回。

### 放置与防重叠
- 「加入时间轴」：从播放头起找第一个空闲轨道；全忙回退 track 0 向右平移（`nudgeUntilFree`）。
- 拖拽落点：磁吸（视频 8px / 音频 12px 阈值，候选=0/播放头/所有片段起止，命中显示 `.tt-snap-indicator` 指示线）→ 目标轨防重叠平移；拖到「＋添加轨道」存根自动加轨（≤6，存根点击也可直接加轨）。
- **分镜柱子归属跟随落点时间**：拖拽落位后按落点意图时间（nudge 防重叠平移之前）判定覆盖该位置的分镜柱子，自动把片段划入该柱（同步 pillarId 与柱内成员/order）；无柱子覆盖时保留原归属。跨柱拖拽无需再走旧的拖到柱子 drop 协议。
- 剪切对话框（✂）：左端裁剪确认后 `clip.start` 随 `startTime` 差值右移。

### 分镜柱子（剧本/幕/分镜场景）兼容性
- 剧本→分镜组→分镜链路下 `getPillarForNode` 追溯逻辑未动，「加入时间轴」仍按节点连接自动落入对应镜头柱；无连线的素材落自由柱。
- 柱子色带在每条轨道内按片段聚合渲染（同一柱子跨轨分别画带），点击色带跳转分镜节点保留。
- v2 布局下柱子只是视觉分区与导出兼容元数据，片段的实际时间位置由 `start` 决定，跨柱移动即改 `start`（归属自动跟随）。
- 导出：payload 同时携带 `timeline_start`（绝对模式生效）与 `pillarId`（旧数据回退路径兼容）。

### 播放预览
预览 `<video>` 单元素复用：活跃片段取轨号最大者，跨片段边界切源（同 url 不重复加载只 seek）；音频用 `<audio>` 池并行调度（漂移 >0.35s 重定位）。播放结束自动停在末尾。任何编辑操作（拖拽/裁剪/删除/分割）先暂停。

### 垃圾桶恢复语义
- 节点：走 `restoreNode` 注册表链重建 + 回放快照连线（端点缺失的连线丢弃）+ 重映射 id 恢复时间轴片段 + 回填邻居补丁 + 计数器对齐。恢复后自动聚焦节点。
- 片段：id 重映射防碰撞；原柱子已清则落 `__free__` 并追加时间轴末尾。
- 删除 toast 带「撤销」浮条（6s）；垃圾桶按钮带数量角标（时间轴 header + 画布右下角）。

### 导出兼容
`collectTimelineExportClips` 每片段携带 `timeline_start`（及 `track`）；后端 `export_timeline_draft` 检测到全部视频片段有 `timeline_start` → 绝对模式（`_export_timeline_absolute_mode`，同源多段各取自身 payload 时长，规避旧柱子分支按 url 首条匹配的串段问题）；否则旧柱子/经典逻辑零改动。

## 五、边界与已知限制

- 垃圾桶不覆盖「工作流列表页删除工作流」（`video_workflow` 表仍是硬删除）。
- 快照不含 File 对象（如 TTS 的 refAudioFile），恢复后引擎字段保留、需重新应用音色一次。
- 删除节点时若邻居节点在删除后又被编辑，恢复的邻居补丁会覆盖这些字段（以快照为准）。
- 视频轨/音频轨上限各 6；音频拖进视频轨（或反之）会被拒绝。
- 撤销按钮走工作流级快照回滚（与 Ctrl+Z 同一机制），会整体回退最近一步（画布+时间轴一起），非时间轴专属 undo 栈。
- 导出素材包（`/api/export_timeline_assets`）不涉及位置，未改动。

## 六、导出成品视频（`/api/export_timeline_video`）

时间轴工具栏「导出视频」→ 确认弹窗 → POST 建 job 立即返回 job_id → 前端 2s 轮询
`GET /api/export_timeline_video/job/{id}`（阶段：下载素材→渲染中→上传→完成/失败）→ 自动下载。
弹窗仅保留底部「关闭」按钮，导出开始前、进行中及结束后均可关闭；任务提交后关闭弹窗不会取消后台导出与进度轮询。

- **服务**：`services/timeline_video_service.py`（同步函数纪律：API 层 `asyncio.to_thread` + `wait_for(TimelineVideoExportConstants.FFMPEG_TIMEOUT_SECONDS=1800)`）
- **合成模型**：一条 24fps 黑底画布（`TimelineVideoExportConstants.OUTPUT_FPS`），每段视频
  `trim(start/end 裁剪)→setpts 重定位到 timeline_start→scale/pad 等比铺满→逐层 overlay`；
  跨轨重叠区后叠的（轨号高）覆盖先叠的（与预览"最上层活跃片段"一致）；段间空洞黑底；
  音频 = 视频内嵌音轨（ffprobe 探测存在才纳入）+ 音频轨片段，`atrim→adelay 到绝对位置
  →aresample 44100/立体声→amix(normalize=0)`，全无音频源挂 `anullsrc` 静音兜底；
  输出 `-t TOTAL` 时长钳制、libx264 crf20 veryfast、aac 192k、faststart
- **分辨率**：`JIANYING_RATIO_RESOLUTION[state.ratio]`（与剪映草稿导出一致）
- **交付**：`server.is_local=true` → 本地 `/upload/timeline_video_export/{日期}/xxx.mp4`
  （绝对地址含 `localhost`）。前端 `downloadWithAuth` 再请求 `/api/download`；
  无 CDN 映射时后端直接读该 mp4，不把环回地址交给代理。
  云环境 `upload_local_file_to_cdn` 上 CDN 后删本地
- **job 状态**：内存 dict + `upload/timeline_video_export/jobs/{id}.json` 落盘（仿故事板 export-full-video）
- **边界**：多轨重叠取高轨；不扣算力（本地渲染能力，与导出草稿一致）；AIGC 隐码本期不打
  （与故事板 export-full-video 先例一致）；片段总数上限 `MAX_CLIPS=100`；job 轮询对
  `JOB_RETENTION_SECONDS` 之外的旧任务按不存在处理（状态文件天然留存，清理靠人工/后续任务）

## 七、轨道选取与轨道管理（2026-11-20 反馈修复）

- **按下即选中**：点击片段在 pointerdown 瞬间生效（剪映同款），不再等松手——误点邻轨立刻可见；Ctrl 多选同样在按下时生效。
- **轨道视觉分层增强**：视频轨 64px / 音频轨 46px，轨间 border 分隔线，片段加投影，降低相邻轨道片段的误点率。
- **删除轨道**：hover 轨道标签出现「×」按钮（≥2 轨时渲染）；**仅空轨可删**（非空轨 toast 提示先移走片段）；删除后更高轨号的片段 track 自动下移补位，`videoTrackCount/audioTrackCount` 下限 1。

## 八、垃圾桶职责边界（2026-11-20 调整）

时间轴片段的删除（单删/多选删/清空时间轴）**只是移除引用，不入垃圾桶**——垃圾桶只存放画布删除的节点。理由：片段是节点的引用而非素材本体（服务端媒体文件永不删除），画布节点还在就能随时重新加入时间轴；片段误删的恢复走工作流级撤销（Ctrl+Z / 时间轴撤销按钮）。

- 节点快照 payload 中的时间轴片段仍随节点入桶：恢复节点时其连线与时间轴片段一并还原（保持此行为）。
- 兼容：TRASH_KIND_CLIPS/TRASH_KIND_CLEAR 常量与恢复分支保留，旧工作流里已存的片段类垃圾桶条目仍可正常恢复；pushTimelineClipsToTrash 函数已删（无调用方）。
