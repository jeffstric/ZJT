# 剧本提取节点（视频 → 文字剧本）

## 概述

剧本提取节点用于把一段输入视频转成文字剧本：后端把**视频关键帧**（图像理解）、
**镜头切换时间点列表**（ffmpeg 场景检测，float 秒精度）、**逐镜头运动信号表**
（帧间差/亮度/位移程序化实测）与**语音转写稿**（ASR）打包交给多模态 VL 智能体，
由智能体一次性生成分镜级结构化的中文 Markdown 剧本。
结果在节点内展示、可编辑，可一键写入画布的"剧本节点"接入下游拆分链路（拆幕 / 分镜）。

同一提取服务也由剧本智能体复用：用户在 `/script-writer` 上传视频后，先提取文字稿，再进入 `sop-rewrite-script` 多轮改写流程。剧本智能体侧的接口、权限和使用方法见 `docs/script/script_writer_video_rewrite.md`。

## 功能特点

1. **双输入方式**：连接视频节点，或节点内上传本地视频（上传走 `/api/video-workflow/upload`
   拿永久 URL，刷新/重试后仍可用）；已引用的视频可点"移除"清空，重新上传或连线
2. **横向两栏布局**：节点加宽为左右两栏——左栏（源视频 + 提取模型/帧分辨率/最大帧数），
   右栏（提取操作 + 剧本结果），压缩纵向占用。节点固定宽 620px，由 CSS 按
   `[data-type="script_extract"]` 覆盖全局 `.node` 的 300px（不随工作流持久化）；
   本地上传为整卡可点击的虚线上传卡片（原生 file input 隐藏于卡内），视频就绪后
   卡片自动隐藏、显示预览与"移除"按钮
3. **多模态智能体**：关键帧截图（按时间序、带 0.1s 精度时间标签）+ **镜头切换时间点列表** +
   **逐镜头运动信号表**（`services/video_motion_analysis_service.py`：帧间差/亮度/位移实测）+
   带时间戳的语音转写稿同时送入 VL 模型，画面、镜头边界、运动事实与声音互相印证
4. **分镜级结构化输出**：场景分组 + 场景内逐分镜输出 `[景别][机位][运镜][站位][背景][画面][对白][音效]`，
   分镜边界对齐镜头切换点、时长精确到 0.1s，对白逐句归属到具体说话角色
   （依据口型/朝向/上下文推断，仅完全无法推断才用 voice 占位）；
   **表演/运镜/光线描述强制与运动信号一致**（全片最静的镜头禁止编大动作、
   有位移必须写对应摇镜、峰值"镜尾动作"必须如实记录被切点打断的效果）
5. **异步任务 + 轮询**：链路分钟级耗时，创建任务立即返回 task_id，前端 3s 轮询
   阶段进度（关键帧 → 音轨 → 转写 → 撰写剧本）
6. **结果可编辑 + 一键写入剧本节点**：textarea 直接编辑并随工作流保存；
   "写入剧本节点"按钮新建画布 `script` 节点并填入内容
7. **工作流重载复原**：源视频、剧本文本、任务进度随工作流保存；刷新后未完成的
   任务自动接续轮询

## 使用方法

1. 左侧菜单点击"剧本提取"创建节点
2. 输入视频（连接视频节点 或 上传本地视频，上限 15 分钟）
3. 按需调整**提取参数**（节点内可调，随工作流保存）：
   - **提取模型**：默认"自动（后端推荐）"，可切换任意已配置密钥的 VL 视觉模型
     （与提示词反推节点同一模型列表）；选中的模型下架/改配时自动回落自动模式
   - **帧分辨率**：720P（默认，清晰，可读画面字幕）/ 480P（均衡）/ 360P（省量，
     token 与体积按面积下降，可支持更多帧）
   - **最大帧数**：4~200（默认 24），按镜头切换自动取帧，超出均匀抽稀（保留首尾）
4. 点击"提取剧本"，状态行依次显示：正在提取关键帧… → 正在提取音轨… →
   正在转写语音 (n/m)... → 智能体正在撰写剧本...
5. 完成后剧本显示在结果区，可编辑、复制，或点"写入剧本节点"

## 后端链路（services/video_script_extract_service.py）

```
POST /api/video-workflow/extract-script        创建任务（video_url / max_frames / frame_height / model / model_id / vendor_id）
GET  /api/video-workflow/extract-script/status/{task_id}   轮询状态/结果
```

Pipeline 各阶段（全部异步，不阻塞事件循环）：

| 阶段 | 实现 |
| --- | --- |
| frames | `probe_stream_duration` 时长校验（≤15 分钟）→ 全片场景检测（超过单次解码上限 600s 时**分段检测合并**，长视频不再退化）→ `build_extract_sample_points` 采样计划（场景切换点为主、不足 max_frames 时按时间均匀补点、min_gap 去重、超量抽稀保首尾）→ 逐点 `extract_frame_at` / 尾点走尾帧链；**切换点列表（float 秒）随 frames 一并返回**供 LLM 阶段注入。同阶段内跑**运动信号分析**（`analyze_motion_signals`：ffmpeg rawvideo pipe 抽 128×72 灰度帧（8fps，总帧数 ≤1500 自动降 fps）→ numpy 逐镜头帧间差均值/全片排名/峰值时刻 + 亮度均值/排名/斜率 + 首尾帧投影互相关位移 + 平行镜头标注；切点 ±0.2s 保护带剔除转场尖峰；失败降级为空表） |
| audio | `voice_replace/ffmpeg_util.extract_audio` 提取 PCM wav；无音轨时跳过 ASR（画面推断继续） |
| asr | `build_slice_ranges` 按 60s 切段 → `slice_audio` 切片 → `SenseVoiceAsrDriver.transcribe_segments` 并发转写（≤3 并发）→ `merge_asr_slice_results` 段偏移还原全片时间戳 → `[MM:SS.d] 文本` 转写稿（0.1s 精度）；单段失败跳过 |
| llm | 模型挑选 `vl_gateway.pick_vl_model`（用户在节点指定的模型优先；未指定时按偏好 volcengine/doubao-seed-2-0-pro）→ 帧图 `compress_local_image_to_base64`（按用户选档位的像素/MB 预算压缩）→ 多模态消息（system 分镜级提取提示词 + user 文本（任务说明+镜头切换点列表+运动信号表+转写稿）+ 逐帧 [text 标签 + image_url]）→ `get_llm_client().call_api`（`asyncio.to_thread` + `wait_for` 超时保护，超时按镜头切换点数动态放宽：`min(LLM_TIMEOUT + 镜数 × LLM_TIMEOUT_PER_SCENE_SECOND, LLM_TIMEOUT_MAX)`，见 `estimate_llm_timeout`）→ `clean_script_text` 清洗截断 |

任务状态落 **`script_extract_task` 表**（跨 gunicorn worker 共享，迁移脚本
`no_154_20261021_add_script_extract_task`；租约列见
`no_172_20261208_add_script_extract_task_lease`）：POST 创建记录后由创建请求的 worker
在进程内起 asyncio 后台任务执行 pipeline，各阶段更新写库，任意 worker 的状态
查询接口读库。每用户同时只允许 1 个活跃 running 任务（重复提交返回 409）；
**执行进程是否存活由租约判定**（见下节「执行进程租约」）：租约过期的 running
记录判**执行进程失联**（worker 重启/崩溃），创建新任务时自动标记失败并释放
占用，状态查询按过期处理（404，前端提示重新提取）。历史记录惰性清理（创建任务
时顺带删除超 TTL 行）。单飞槽和状态查询按登录用户。`X-User-Id` 可省略；
若携带则必须与登录身份一致，否则 403。LLM 计费 token 取 `Authorization`，
为空时用 `?auth_token=`。

### 执行进程租约

任务记录带 `worker_id`（`{主机名}-{pid}-{uuid}`）和 `lease_until`（DB 的 `NOW()` +
`LEASE_SECONDS`）。执行进程运行期间由**心跳协程**每 `HEARTBEAT_INTERVAL_SECONDS`
续租一次，占用判定只看租约是否过期，与 pipeline 阶段推进无关。

改用租约之前的判定是「`updated_at` 超过 `TASK_TTL_SECONDS`（30 分钟）未更新即失联」，
有两个问题：

1. **重启后单飞锁被占死**：重启打断了进程内的提取任务，DB 的 running 记录却还在，
   用户提交新视频被 409「已有剧本提取任务进行中」挡住，要等满 30 分钟。
2. **长任务被误判失联而双跑**：LLM 阶段（最长 `LLM_TIMEOUT_MAX` = 3600s）期间没有
   任何状态写入，`updated_at` 是冻结的；长视频任务跑到一半被判失联、释放占用，
   用户再提交就形成两个任务并行、烧双份 LLM 算力。

对应的两项修复：

- **心跳续租**：只要执行进程还在跑，租约就不会过期，占用判定与「多久没写状态」解耦。
- **启动清理**：服务启动时（`server.py` startup → `release_orphan_tasks_on_startup`）
  释放执行进程已不存在的 running 任务，重启后立即可用。只释放能确认的记录——
  无有效租约的，或租约仍有效但按 `worker_id` 探测到进程已不存在的（重启瞬间被打断
  的任务租约还没到期，只等租约过期的话最长仍会被挡 `LEASE_SECONDS`）。无法确认的
  一律不动、交给租约过期兜底：gunicorn 多 worker 部署下其他 worker 的任务
  （各 worker 独立启动，启动钩子会多次执行）、多主机共用一个库时别的主机的进程。

进程探测按 `worker_id` 还原 pid：POSIX 用 `os.kill(pid, 0)`；Windows 必须走
`OpenProcess`——Windows 上 `os.kill(pid, 0)` 不是探测，会无条件终止目标进程。
主机名不是本机、或格式不符时返回「无法判定」。租约是否过期由 DB 用自己的时钟
计算（`get_by_task_id` 带出 `lease_expired` 列），避免 App 与 DB 主机的时钟偏差
吃掉判定余量（租约只有 2 分钟）。

租约列上线前写入的 running 记录没有租约，仍按旧的 `updated_at` 超 TTL 口径判定；
服务启动清理对这类无租约记录加同样的年龄门槛（`updated_at` 冻结超 `TASK_TTL_SECONDS` 才释放，2026-12-09 修复）——「启动时不可能有进程还持有它们」
只对**全量重启**成立；滚动发布/多主机混跑窗口内，旧版本代码的 worker 还在跑且
不写租约，无条件判死 NULL 租约会把它们的在跑任务标 failed，旧 pipeline 跑完还会
把 failed 行覆盖回 success。代价是全量重启打断的旧代码任务要等 updated_at 老过
TTL（30 分钟）才自然释放，仅升级部署当次存在；新代码任务不受影响（走租约 + pid
探测路径）。

### 多模态消息形态

与 `services/vl_gateway.call_vl`（单图）同源，但一次携带多帧：

```json
{"role": "user", "content": [
  {"type": "text", "text": "任务说明 + 视频时长(0.1s 精度) + 镜头切换时间点列表 + 逐镜头运动信号表 + [MM:SS.d] 转写稿"},
  {"type": "text", "text": "关键帧1（时间点 00:00.0）"},
  {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}},
  {"type": "text", "text": "关键帧2（时间点 00:35.4）"},
  {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}}
]}
```

运动信号表每镜一行（实测值，非模型推断）：

```
镜1（00:00.0-00:01.5）｜帧间差 0.61，全片最静｜亮度 142.3，全片最暗｜位移 无（固定机位）｜峰值 无（无显著动作突增）
镜2（00:01.5-00:03.6）｜帧间差 2.09，运动中等｜亮度 150.6，全片最亮｜位移 无（固定机位）｜峰值 00:03.4（镜尾动作，随后切镜）｜与镜1构图高度相似（疑似平行镜头）
镜5（00:06.1-00:07.8）｜帧间差 4.77，运动中等｜亮度 138.2，亮度中等，渐亮 1.2/秒｜位移：内容下移8px（相机上摇）｜峰值 00:06.3（镜首动作）
```

LLM 调用带 `auth_token` + `model_id` + `vendor_id`，token 用量经 `BaseLLMClient._log_token_usage`
自动上报计费，欠费熔断自动生效。

### 输出剧本格式（system prompt 约定：场景分组 + 分镜级结构化）

```
# 剧本标题
## 场景1（时间 00:00.0-00:10.0｜卧室/昏暗暧昧）
### 分镜1（时长 1.0s｜00:00.0-00:01.0）
- [景别] 近景｜浅景深
- [机位] 位于侧面平视
- [运镜] 固定镜头
- [背景] 散焦的灰蓝色落地窗帘与微弱冷光环绕，幽暗暧昧的私密卧室基调
- [站位] 女主在左搂男方脖颈，男方在右搂女主腰
- [画面] 女主双手指腹轻贴男方胸口，双眼微闭仰头凑近，随后两人微微分开互相对视…
- [对白] 无
- [音效/配乐] 轻柔暧昧背景音乐
### 分镜2（时长 2.5s｜00:01.0-00:03.5）
- [景别] 近景｜极浅景深
- [机位] 越过男方右肩平视拍摄
- [运镜] 固定镜头
- [背景] 模糊的卧室场景背景，男方右肩失焦形成前景
- [站位] 女主居画面正中，男方仅右肩局部出镜遮挡前景
- [画面] 女主左手指腹缓缓滑抚男方肩膀，眼帘略垂，神情柔和带着一抹思索之意，随后抬眸凝望男方…
- [对白] 女主：（低声），"第一次"
- [音效/配乐] 背景音乐延续
## 角色表
- 女主：…，红丝睡袍…
```

硬规则：
- 分镜边界优先对齐镜头切换时间点、全部分镜时长总和≈视频总时长
- [背景] 每分镜必写（光线/色调/虚化程度，场景首分镜含整体视觉基调）
- [画面] 为导演视角细致扩写：动作到身体部位级、用「随后/紧接着」串 2~4 个连续
  动作或表情节拍、情绪具象到具体神态词；只允许推补镜头内变化，不得虚构新人物/道具/场景
- 台词权威来源：画面硬字幕 > 语音转写稿（BGM 下 ASR 常见听错），台词逐字取自其中之一，
  严禁写出来源中不存在的词句；画面字幕台词默认归属画内角色、禁止写成旁白；
  相邻不同说话人的台词禁止合并；仅完全无法推断说话人才用「 voice 」占位

## 配置常量（config/constant.py :: VideoScriptExtractConstants）

| 常量 | 默认值 | 说明 |
| --- | --- | --- |
| `MAX_VIDEO_DURATION_SECONDS` | 900 | 视频时长上限（秒），超出拒绝创建任务 |
| `DEFAULT_MAX_FRAMES` / `MIN_FRAMES_LIMIT` / `MAX_FRAMES_LIMIT` | 24 / 4 / 200 | 帧数节点参数的默认值与防呆边界（官方单请求 ≤600 图，payload 与提帧耗时随帧数线性涨） |
| `DEFAULT_FRAME_HEIGHT` / `FRAME_HEIGHT_ALLOWED` | 720 / (720, 480, 360) | 帧分辨率档位（短边高度），节点参数 |
| `FRAME_BUDGET_BY_HEIGHT` | 720→(92万, 0.5) 480→(41万, 0.25) 360→(23万, 0.15) | 各档位帧图压缩预算（像素/MB）。对齐模型视觉规格：token 与 payload 随面积线性下降（720p≈1000 / 480p≈520 / 360p≈290 token/图） |
| `ASR_SLICE_SECONDS` | 60 | 音频分段转写每段时长（SenseVoice 单次读超时 60s） |
| `ASR_CONCURRENCY` | 3 | 分段转写并发上限 |
| `FRAME_COMPRESS_TIMEOUT` | 20 | 单帧压缩外层超时（秒） |
| `LLM_TIMEOUT` / `LLM_TIMEOUT_PER_SCENE_SECOND` / `LLM_TIMEOUT_MAX` | 360 / 12.0 / 3600 | 剧本生成超时按镜头切换点数动态放宽：`min(360 + 镜数×12, 3600)` 秒（`estimate_llm_timeout`；外层 `wait_for` 在此基础上 +15s）。实测依据：① 84.2s 视频 57 镜 pro 档生成耗时 336s（含模型默认思考），固定 180s 时长视频必然超时失败（2026-11-12 事故复盘）；② 2026-11-20 起 `doubao-seed-2-0-pro` 映射到 `doubao-seed-2-1-pro-260915`（默认深度思考），35.2s 视频 9 个切换点按旧公式仅 234s，单次请求 234s 未返回即失败（2026-12-01 workflow 292 事故）。③ 2026-12-10 上限 960→3600：max_tokens 6 倍放宽到 48000 后最坏生成速率 2400s + 思考余量（workflow 剧本只覆盖开头 1 分半事故） |
| `LLM_MAX_TOKENS` / `LLM_TEMPERATURE` | 48000 / 0.4 | 剧本生成输出 token 上限与温度。2026-12-10 从 8000 六倍放宽：2.1-pro 默认深度思考（无法关闭）挤占输出预算，8000 时 253s/76 镜视频正文被 `finish_reason=length` 截断到约 1.5 分钟且静默入库；调用方已配合 `is_truncated` 截断检测，截断即显式失败不落库 |
| `MAX_SCRIPT_CHARS` | 180000 | 剧本文本截断上限（与前端 textarea maxlength 一致）。2026-12-10 与 `LLM_MAX_TOKENS` 同步六倍放宽（30000→180000），避免输出 token 放开后在字符层二次静默截断 |
| `TASK_TTL_SECONDS` | 1800 | 任务记录保留时长（历史记录惰性清理）；running 记录的失联判定只在无租约（租约列上线前的历史记录）时回退到「超期未更新」 |
| `LEASE_SECONDS` | 120 | 执行进程租约时长：创建任务时写入 `lease_until`，心跳续租；租约过期即判执行进程失联（释放并发占用 / 状态查询 404） |
| `HEARTBEAT_INTERVAL_SECONDS` | 40 | 心跳续租间隔，取租约时长的 1/3——单次续租失败仍有 2 次重试机会 |
| `PREFERRED_VENDOR` / `PREFERRED_MODEL` | volcengine / doubao-seed-2-0-pro | VL 模型偏好（须已在模型表配置密钥且 supports_vl）。分镜级提取需识别景别/机位/站位等镜头语言并推断说话人，pro 档显著优于 lite 档；节点上仍可手动切换，成本敏感场景可选回 lite |
| `MOTION_SAMPLE_FPS` / `MOTION_MAX_FRAMES` | 8.0 / 1500 | 运动信号灰度采样帧率与总帧数上限（长视频自动降 fps，900s 降到 ~1.7） |
| `MOTION_FRAME_WIDTH` / `MOTION_FRAME_HEIGHT` | 128 / 72 | 运动采样分辨率（rawvideo pipe 单帧字节数 = 宽×高） |
| `MOTION_CUT_GUARD_SECONDS` | 0.2 | 切点保护带：切点 ± 此范围的帧间差视为转场尖峰，剔出镜内统计 |
| `MOTION_PARALLEL_DIFF_THRESHOLD` / `MOTION_PARALLEL_LOOKBACK` | 6.0 / 3 | 平行镜头判定：首帧灰度平均绝对差阈值与向前回看镜数 |
| `MOTION_SHIFT_REPORT_PX` / `MOTION_SHIFT_MAX_LAG_PX` | 3 / 16 | 位移报告阈值与投影互相关最大搜索位移（px，采样分辨率基准） |
| `MOTION_ANALYSIS_TIMEOUT` | 60 | 运动分析 ffmpeg 子进程与整体外层超时；失败降级为空表不阻塞主链路 |

## 设计取舍：为什么不走 PM/ExpertAgent 重栈

"视频→剧本"的提取阶段是一次性多模态生成：无 ask_user 交互、无工具循环、无多轮改稿，走
`script_writer_core` 的 PM/Expert 体系（SSE、任务表、ToolExecutor）收益为零。因此
采用与 `llm/script_parser.py`、`services/image_describe.py` 相同的**纯 LLM 提取模块**
模式：pipeline 编排在 service 层，"智能体"由 system prompt（剧本提取专家角色）+
多模态消息构成。剧本智能体现在复用该模块完成提取后，再将提取稿交给
`sop-rewrite-script` 和 PM/Expert 完成多轮改稿、用户确认与资产同步。

## 边界与限制

1. 视频时长 ≤15 分钟；帧数上限（默认 24，最高 200）由用户按视频内容自行调整，
   长视频画面覆盖依赖转写稿补充叙事。上下文不是瓶颈：2026-09-27 官方 API 实测
   deepseek-flash 每图约 1000 token（文档上限 1024/图，随分辨率按面积线性下降），
   24 帧 720p ≈ 2.4 万 token；帧多时建议搭配 480P/360P 档位控制 payload 与 token。
2. SenseVoice ASR 不区分说话人且在 BGM 下可能听错词：台词文本以**画面硬字幕为权威**
   （> 转写稿），说话人由智能体按口型开合、人物朝向、表情与上下文综合推断
   （system prompt 硬规则：逐字引用、禁止合并相邻不同说话人的台词、画面字幕台词
   禁止写成旁白）；仅完全无法推断时用「 voice 」占位
3. 运动信号为程序化实测（帧间差/亮度/位移/平行镜头），system prompt 强制表演/
   运镜/光线描述与其一致；ffmpeg 抽帧失败或视频无法解码时降级为空表
   （user prompt 提示模型自行判断），不阻塞主链路；长视频 fps 自动下降后
   峰值时刻定位精度约 ±0.3s
4. 眼部/嘴部 ROI 像素级表演节拍（眨眼/口型实测）为二期规划，当前未实现
5. 任务执行绑定创建时所在 worker 的进程内 asyncio 任务：该进程重启后进行中任务
   失联（租约过期判过期；服务启动时会立即释放，需重新提取）；已成功/失败的结果
   已落库，不受重启影响
6. 外部视频 URL 不支持（与 extract-frame 一致），必须先上传到本站
7. 帧图与 wav 为临时文件（`upload/temp/`），任务结束即清理；源视频不动

## 测试

- 单元测试：`tests/services/test_video_script_extract_service.py`（切片计划、ASR 分段
  合并、转写稿格式化、帧抽稀、多模态消息构造（切换点/运动信号注入）、剧本清洗、
  LLM 动态超时估算（`estimate_llm_timeout`：保底/线性放宽/封顶/负数回退）、
  DB 任务状态表并发限制、执行进程租约（续租 / 租约过期释放 / 长阶段持有效租约不
  被误判）、启动清理（无租约 / 进程已死立即释放，存活或无法判定的不动）、按
  worker_id 探测进程存活；DB 层用同接口内存假模型替代，不依赖真实数据库）
- 单元测试：`tests/services/test_video_motion_analysis_service.py`（合成灰度帧覆盖
  纯函数：采样 fps 降档、静止帧间差排名、峰值时刻定位、相机上摇位移、平行镜头
  标注、切点保护带剔除转场尖峰、信号行格式化；ffmpeg 抽帧链路不在此覆盖）
- 集成验证：浏览器实测（上传视频 → 提取 → 写入剧本节点 → 刷新复原）
