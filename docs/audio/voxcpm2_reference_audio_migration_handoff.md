# 移交文档：角色参考音频生成替换 RunningHub → 自托管 VoxCPM2

> 任务编号建议分支：`develop_f1362`
> 移交日期：2026-12-17
> 目标：把「角色音色参考音频生成」（异步任务实现方 `RUNNINGHUB_AUDIO`）从 RunningHub AI App 替换为自托管 VoxCPM2 TTS 服务，消除该功能的 RunningHub 单点依赖。

---

## 0. 结论

RunningHub 上的音频 App（`2055657238609571841`）底层是 **VoxCPM2 声音设计**模式（`style_prompt` 文字描述→音色，五要素规范见 `docs/audio/reference_audio_guide.md`）。自托管 VoxCPM2 服务（正式对接文档：`G:/code/system_config/apis/voxcpm2-tts-api.md` **v2，2026-12-17**）已实现同语义的 **`control_instruction` 文字音色设计**（§3.5），与 RunningHub 版描述文本完全兼容、无需改造。**同一底座模型 + 同语义音色定向，剩余全部是纯工程工作**：新增异步任务实现方 + 驱动 + 供应商开关，替换 3 个业务入口的实现方选择。

---

## 0.1 实施记录（2026-12-17，分支 `develop_f1362`）

第 4 节方案已落地，下表只列与原计划的差异和补充，后续维护以本节为准：

| 事项 | 实际落地 | 与原计划的差异 |
|------|---------|---------------|
| 实现方 | `AsyncTaskImplementationId.VOXCPM_AUDIO = 4`，`need_runninghub_slot=False` | 一致 |
| 常量 | `config/tts_constants.py` 的 `VoxCpm2Constants` / `ReferenceAudioConstants` | 原计划写 `config/constant.py`，就近放进 TTS 常量文件 |
| 驱动 | `task/async_drivers/voxcpm_audio_driver.py`：`submit_task` 流式接收 → 写 `.part` 临时文件 → 原子改名；`check_status` 按同名约定 `voxcpm_<uid> ↔ upload/character/voice/vox_voice_<uid>.mp3` 判成功 | project_id 自带文件名，不需要另存映射 |
| 音频格式 | 保持 mp3 落盘，不转 wav | 前端 `<audio>` 与 IndexTTS 参考音频上传本就兼容 mp3，省掉转码依赖 |
| X-Seed 存档 | 写入任务 `result_data`（随 `mark_submitted` 一次落库） | 原计划回写 `params`；`result_data` 是输出列，语义更贴 |
| 提交重试 | `async_task_submission.py`「不需要槽位」分支补齐参数过滤与 `retry=True` 指数退避，重试耗尽时保留最后一次真实错误 | 原计划假设该分支已有重试队列；实际是死代码（失败即判 FAILED、参数不按驱动签名过滤） |
| E2E 挡板 | 在 `_submit_task_with_retry` 提交处补 mock 短路，轮询侧判断扩为音频类实现方集合 | 参考音频入口走 `create_and_schedule`，不经过 `BaseAsyncDriver.submit_with_slot_management` 的短路——**此前 mock 模式下该链路会真连 RunningHub**，原计划只扩了轮询侧 |
| 本地路径直通 | `_handle_audio_task_success` 识别 `/upload/...` 本地路径，不再下载 | 一致 |
| 默认通道与 Key | `tts.reference_audio_provider` 缺省 **`voxcpm`**（RunningHub 仅作应急回退）；默认 Key 内置在 `VoxCpm2Constants.DEFAULT_API_KEY`，迁移 `no_182_20261217_seed_voxcpm_api_key` 对已存在的每个 env 把 `tts.voxcpm_api_key` 种入 `system_config`（缺行/空值补齐、管理员改过的值不覆盖；downgrade 只删仍是默认值的行） | 2026-12-17 用户拍板「默认全部走新接口、用户无需额外配置」，推翻本表第 4.1 节「缺省 runninghub」的灰度口径；全新环境无 env 行，由代码内置同一默认值兜底 |
| 管理后台 | `config/default_configs.py` 注册三个 `tts.*` 快速配置项；`web/js/admin.js` 新增供应商条目「VoxCPM2 自托管语音合成」（Key / 地址 / 通道下拉，下拉缺省 VoxCPM2），中英文案齐备 | 有内置默认后 Key/地址均为可选覆盖项，仅在换 Key 或切内网时使用 |
| MCP 前置检查 | 统一走 `check_reference_audio_provider_configured()`：`runninghub` 查 Key；`voxcpm` 不拦 | 未做 `/health` 探活（地址与 Key 有内置默认，401/连通性由任务状态回报） |

**上线步骤**：合并 → `alembic upgrade head`（含 no_182 种 Key）→ 重启 13009 → 角色编辑页「生成参考音频」直接验证：任务 `implementation=4`、`upload/character/voice/vox_voice_*.mp3` 落盘、`result_data` 含 seed、scheduler 日志 `X-Generation-Mode=design`。回退演练：管理后台通道下拉切回 RunningHub（需已配 `runninghub.api_key`）。

**验证状态**：单测（驱动用 `httpx.MockTransport` 模拟流式响应、提交重试、mock 短路、通道选择、三个入口、前端供应商条目）与 CI lint 已通过；迁移逻辑用 sqlite 模拟验证过幂等（种入/重跑不覆盖/选择性回滚）。**真实服务冒烟已通过**（2026-12-17，真实驱动直连公网入口：五要素描述 7.6s 出片、147KB 合法 mp3、`generation_mode=design`、seed 回显、无临时文件残留）；上线后按第 6.3 节在完整业务链路（角色页发起 → default_voice 更新 → 前端播放）再做一次确认即可。

---

## 1. 现状链路（调研结论）

### 1.1 业务入口（3 个，均落 `AsyncTasksModel.create_and_schedule`）

| 入口 | 位置 | 说明 |
|------|------|------|
| REST API | `api/script_writer.py:3772` `POST /script-writer/characters/reference-audio` | 角色编辑页「生成参考音频」按钮（前端 `web/js/script_writer.js:5920`）；先 LLM 音色分析（`analyze_character_voice`）产出 `style_prompt` + `text` + `voice_desc`，写异步任务返回 task_id |
| MCP 工具（角色） | `script_writer_core/mcp_tool.py:4732` `generate_character_reference_audio` | 智能体走角色 JSON（FileManager），有 `runninghub.api_key` 前置检查（替换后要改） |
| MCP 工具（通用） | `script_writer_core/mcp_tool.py:4690` `generate_reference_audio` | 不依赖角色卡（营销数字人口播）；同样有 api_key 前置检查 |
| 状态轮询（共用） | `api/script_writer.py:3850` + `mcp_tool.py` `check_reference_audio_status` | `GET /script-writer/characters/reference-audio-status/{task_id}`，前端每 10s 轮询最长 30 分钟 |

### 1.2 异步任务执行链（scheduler 进程）

```
async_tasks 表 (implementation=1 RUNNINGHUB_AUDIO, params={style_prompt, text, ...})
  ↓ task/async_task_submission.py   提交调度：领 key（runninghub_key_pool）→ 占槽位（slot_task_type=1）→ driver.submit_task() → mark_submitted(external_task_id)
  ↓ task/runninghub_async_task.py   轮询调度：driver.check_status() → SUCCESS 时 _handle_audio_task_success()
                                      ├─ download_and_save_character_voice() 落盘 upload/character/voice/rh_voice_*.wav
                                      ├─ 可选 CDN mapping（label="voice"）
                                      └─ 更新角色 default_voice（character_id 走 DB / character_name 走 FileManager JSON）
  ↓ 释放槽位 RunningHubSlotsModel.release_slot(source=SOURCE_ASYNC)
```

关键文件与常量：

| 事项 | 位置 |
|------|------|
| 驱动（提交/轮询） | `task/async_drivers/runninghub_audio_driver.py`（App `RunningHubAudioConfig.APP_ID="2055657238609571841"`，节点 23=style_prompt、24=text） |
| 实现方注册表 | `config/unified_config.py` `AsyncTaskImplementationId.RUNNINGHUB_AUDIO=1` + `ASYNC_TASK_CONFIGS`（`need_runninghub_slot=True, slot_task_type=1, max_attempts=60`） |
| 提交侧 DRIVER_MAP | `task/async_task_submission.py:30`（字符串路径，延迟导入） |
| 轮询侧 DRIVER_MAP / SUCCESS_HANDLER_MAP | `task/runninghub_async_task.py:24/387`（类引用） |
| E2E mock 短路 | `task/runninghub_async_task.py:444-466`（`is_mock_id` 分支按 `impl_id == RUNNINGHUB_AUDIO` 区分音频/人脸遮盖） |
| 默认音色描述常量 | `RunningHubAudioConfig.AUDIO_STYLE_DEFAULT_PROMPT`，被 `task/audio_task.py:976`、`api/script_writer.py:3822`、`mcp_tool.py:4664` 复用 |
| 下游消费 | 角色 `default_voice` → 对话组/TTS 克隆、H3 数字人音色参考；前端音色列表按 `provider === 'reference_audio'` 过滤（`web/js/script_writer.js:5612`） |

**本轮替换范围仅参考音频生成**；`RUNNINGHUB_FACE_MASK` / `RUNNINGHUB_IMAGE_FACE_MASK` 保持不动（它们仍是单点，另行立项）。

---

## 2. 目标服务：自托管 VoxCPM2（已部署，`control_instruction` 已上线）

> 正式调用方对接文档：**`G:/code/system_config/apis/voxcpm2-tts-api.md`**（**v2**，2026-12-17，新增 `control_instruction`；含 API Key，该文件在仓库外、key 不入仓库不入本移交文档）。部署材料另见 `G:/tmp/voxcpm_patch/`。

| 项 | 值（以 API 文档为准） |
|----|-----|
| 公网入口 | `http://47.98.190.124:6010`（HTTP 无 TLS；与 IndexTTS 的 `tts.api_url` 默认值同一台机器） |
| 内网直连 | `http://192.168.10.101:6010`（免鉴权） |
| 鉴权 | 请求头 `X-API-Key`（公网必带；`/health` `/ready` 免） |
| 生成接口 | `POST /generate`，JSON（UTF-8），**流式返回音频**；`response_format=mp3`（公网必用，192kbps 48kHz）/ `pcm`（s16le mono，仅内网） |
| **文字音色设计** | **`control_instruction`**（API 文档 §3.5）：与 RunningHub 版 `style_prompt` 同语义，五要素描述直传即可；与所有 `prompt_*`/`ref_audio_*` 互斥（同传 400）；描述中的括号会被自动剔除 |
| 克隆三选一 | A `prompt_wav_base64`+`prompt_text`（推荐）；B `ref_audio_wav_base64`；C `/encode_latents` 预编码 latents（固定音色批量场景） |
| 关键参数 | `cfg_value`（相似度/稳定性，建议 1.5~2.0）、`seed`、`max_generate_length`（单次上限约 5 分钟音频） |
| 响应回显头 | `X-Generation-Mode`（design/clone/default）、`X-Seed`（design 模式回显实际种子，用于复现）、`X-Audio-Sample-Rate`、`X-Audio-Encoding` |
| 音色复现 | 同 `control_instruction`+同 `seed` → 同一音色（fp16 ≤0.2% 振幅抖动、听感无差；md5 不等属正常）；固定音色库=满意样本存音频→`/encode_latents` 固化 |
| 探活/辅助 | `GET /health`、`GET /ready`（免鉴权）、`GET /info`、`GET /metrics`、`POST /encode_latents`、`GET /docs`（Swagger） |
| 并发 | 服务端 continuous batching，同时 16 条、超出自动排队不拒绝；16 并发 ≈ 8 倍实时；单条独占 RTF 1.2~1.6（10s 音频约 12~16s 出） |
| 错误码 | 401 key 错 / 400 参数校验 / **503 模型加载中（服务重启后冷启动 60~70s，驱动必须重试）** / 500 服务端 |

### 2.1 原待确认项的结论

1. ~~style_prompt 走什么参数~~ → **已解决（服务端 v2）**：`control_instruction` 与 RunningHub 版同语义直传；需求单 `docs/audio/voxcpm2_server_change_request.md` 的 P0 已落地，P1（`/encode_voice_design` 固化接口）以「`X-Seed` 回显复现 + 满意样本走 `/encode_latents`」的官方建议路径替代，P2（metrics mode 标签）未见——无阻塞。
2. ~~response_format 是否支持标准封装~~ → **已解决**：公网用 `mp3`，前端/角色 `default_voice` 直接可用，无需补 wav 头。
3. ~~网络通路~~ → **已明确**：公网 `47.98.190.124:6010`（生产主服务可直连，与 IndexTTS 同机）或内网 `192.168.10.101:6010`；实施时按部署拓扑二选一写进 `tts.voxcpm_api_url`。

---

## 3. Git 操作步骤

### 3.1 主仓（G:/code/comfyui_server9）

工作区当前在 `develop_f1281`（MR !955 待合并），工作区只有未跟踪草稿文件、无已跟踪文件改动，可安全切换（**禁止 `git checkout -- <file>` 收拾任何失误**）。

```bash
cd G:/code/comfyui_server9
git fetch origin
git checkout -b develop_f1362 origin/develop   # 基于最新 origin/develop 建分支
```

### 3.2 enterprise 嵌套仓（G:/code/comfyui_server9/enterprise）

⚠️ 该仓工作区长期处于 detached HEAD（from origin/develop）。本任务**预计 enterprise 仓零改动**（已核实：enterprise 仓内无 `RUNNINGHUB_AUDIO`/`runninghub_audio_driver` 引用），仅同步基线；若后续确认要动，务必先挂功能分支再改，禁止在游离态直接 commit。

```bash
cd G:/code/comfyui_server9/enterprise
git fetch origin
git checkout -b develop_f1362 origin/develop   # 或 git checkout develop 后 fast-forward，避免继续堆游离态
```

---

## 4. 实施方案（改动点清单）

### 4.1 新增实现方 `VOXCPM_AUDIO`（不动 RUNNINGHUB_AUDIO，保留回退）

**文件 `config/unified_config.py`**：

```python
class AsyncTaskImplementationId:
    ...
    VOXCPM_AUDIO = 4          # _LABELS: 'VoxCPM2 自托管音频生成'

ASYNC_TASK_CONFIGS[AsyncTaskImplementationId.VOXCPM_AUDIO] = AsyncTaskConfig(
    impl_id=4,
    name="VoxCPM2音频",
    need_runninghub_slot=False,   # 关键：不占 RunningHub 槽位、不进 key pool
    slot_task_type=0,
    max_attempts=60,
)
```

> 数字 id 4 需核对当前代码取下一个空闲值；不要写裸数字进驱动/测试（用枚举常量，仓库红线）。
> 无表结构变更，**不需要 alembic 迁移**（async_tasks.implementation 是 int 字段，存量 implementation=1 行继续由旧驱动处理）。

**文件 `config/constant.py`**：新增 VoxCPM2 客户端常量（沿用 `volcengine_tts` 先例的动态配置 key 命名）：

```python
class VoxCpm2Constants:
    DEFAULT_API_URL = "http://47.98.190.124:6010"   # 公网入口；内网可达时用 192.168.10.101:6010
    GENERATE_TIMEOUT_SECONDS = 300          # 流式生成；参考音频短文本实测 12~16s，此值兜底冷启动
    RESPONSE_FORMAT = "mp3"                 # 公网必用 mp3（API 文档 §7）
    CFG_VALUE = 2.0                         # design 模式稳定性权重（API 文档 §3.5 示例同值，建议区间 1.5~2.0）
    REQUEST_RETRY_TIMES = 2                 # 503 冷启动（服务重启后 60~70s）依赖现有重试队列消化
    HEADER_GENERATION_MODE = "X-Generation-Mode"   # design/clone/default，断言与日志用
    HEADER_SEED = "X-Seed"                  # design 模式回显实际种子（音色复现凭证），建议写回任务 params 存档
```

**配置项（动态配置，可热更）**：

- `tts.voxcpm_api_url` —— 服务地址（读取方式参照 `utils/index_tts_util.py` 的 `get_tts_api_url()`，即 config yml `tts` 段；密钥类走 `get_dynamic_config_value("tts", "voxcpm_api_key")`，参照 `volcengine_tts.api_key` 先例进 admin 快速配置）
- `tts.reference_audio_provider` —— **灰度开关**：`voxcpm`（新）/ `runninghub`（回退），上线初期默认 `runninghub`，验证后切 `voxcpm`

### 4.2 新驱动 `task/async_drivers/voxcpm_audio_driver.py`

对齐 `RunningHubAudioDriver` 的对外形状（submit/check_status 签名与返回 dict 结构一致），内部差异：

| 差异点 | 处理 |
|--------|------|
| `/generate` 是**流式返回音频**，不是提交-轮询 | `submit_task()` 内直接调生成（httpx 流式读取）、落盘 `upload/character/voice/vox_voice_*.mp3`，返回 `{'success': True, 'project_id': f"voxcpm_{task局部uuid}"}`；`mark_submitted` 照常走；`check_status(project_id)` 首次即返回 `{'status':'SUCCESS','result_url':'/<本地相对路径>'}`（project_id 与本地路径的映射存在 params 或驱动内存表均可，建议把落盘路径直接写回 params 或用 `AsyncTasksModel.mark_submitted` 前置存储） |
| 不占槽位 | `need_runninghub_slot=False` 后，`async_task_submission.py` 自动走「不需要槽位」分支，无需改提交调度 |
| 槽位释放 | `runninghub_async_task.py` 轮询器对无槽位记录 `release_slot` 是 UPDATE no-op（已核实 `model/runninghub_slots.py:187`），可放心复用现有轮询器 |
| 超时红线 | `httpx.AsyncClient(timeout=VoxCpm2Constants.GENERATE_TIMEOUT_SECONDS)`，全异步非阻塞（AGENTS.md 规则 1）；若任何同步包装，必须显式 timeout（规则 9/10） |
| 503 冷启动 | 服务重启后 60~70s 内 `/generate` 返回 503 → 驱动按「可重试」返回（`retry: True`），由 `async_task_submission` 既有指数退避队列消化；可选：提交前先 `GET /ready` 探活 |
| 音色定向 | **`control_instruction` 直传**（五要素 `style_prompt` 原样透传，与 RunningHub 版语义一致）；响应回显的 `X-Seed` 写回任务 params 存档（音色复现凭证），`X-Generation-Mode` 记日志（design 模式断言）；括号剔除由服务端自动处理，驱动无需预清洗 |
| 鉴权 | `X-API-Key` 从 `tts.voxcpm_api_key` 动态配置读取（key 值见 `G:/code/system_config/apis/voxcpm2-tts-api.md`，**禁止硬编码进代码/仓库**，禁止拼进 URL query——AGENTS.md 规则 14） |

### 4.3 轮询/成功后处理

**文件 `task/runninghub_async_task.py`**：

- `DRIVER_MAP` / `SUCCESS_HANDLER_MAP` 增加 `VOXCPM_AUDIO` 条目（复用 `_handle_audio_task_success`）
- `_handle_audio_task_success` 增加**本地路径直通**分支：`result_url` 已是 `/upload/character/voice/...` 时跳过 `download_and_save_character_voice`（当前实现传本地路径会下载失败→回退用 result_url，功能可用但会留 error 日志；直通更干净）
- E2E mock 短路分支（`:444`）把 `impl_id == RUNNINGHUB_AUDIO` 的判断扩为「音频类实现方集合」（`{RUNNINGHUB_AUDIO, VOXCPM_AUDIO}`）

**提交侧 `task/async_task_submission.py`**：`DRIVER_MAP` 增加 `VOXCPM_AUDIO: 'task.async_drivers.voxcpm_audio_driver.VoxCpm2AudioDriver'`（字符串路径形式，注意两个 DRIVER_MAP 值类型不同的既有陷阱注释）。

### 4.4 业务入口切换（3 处）

`api/script_writer.py:3834`、`mcp_tool.py:4683` 两处 `create_and_schedule` 按开关选择实现方：

```python
provider = get_dynamic_config_value("tts", "reference_audio_provider", default="runninghub")
impl = (AsyncTaskImplementationId.VOXCPM_AUDIO if provider == "voxcpm"
        else AsyncTaskImplementationId.RUNNINGHUB_AUDIO)
```

MCP 两个工具的 `runninghub.api_key` 前置检查（`mcp_tool.py:4705`、`:4757`，含报错文案「依赖 RunningHub 服务」）改为：`voxcpm` 模式检查 `tts.voxcpm_api_url` 配置 + 可选 `/health` 探活，文案同步改。

`RunningHubAudioConfig.AUDIO_STYLE_DEFAULT_PROMPT` 的跨文件复用（audio_task/script_writer/mcp_tool 三处）建议顺手抽到 `config/tts_constants.py`（或新常量类），避免新驱动反向依赖 RunningHub 驱动文件。

### 4.5 文档同步（AGENTS.md 规则 2）

- `docs/audio/reference_audio_guide.md`：第 3/4 步 RunningHub 表述改双通道描述 + 开关说明
- `docs/audio/README.md` 索引补本移交文档

---

## 5. 设计决策点（接手人拍板）

0. **音色定向方案（已定）**：服务端 v2 已落地 `control_instruction`（需求单 P0），迁移采用**直传方案**——五要素 `style_prompt` 原样透传给 `control_instruction`，行为与 RunningHub 版对齐，零改造。音色复现靠响应头 `X-Seed` 存档（写回任务 params）；若后续要做固定音色库/防漂移，按 API 文档 §3.5 官方建议路径：满意样本存音频 → `/encode_latents` 固化后走 latents 通道（本期不做，接口现成）。可选增强：角色已有参考音频的「重新生成」场景改走 `prompt_wav` 克隆，更贴原音色——本期不做，保持与旧版一致。
1. **灰度开关默认值**：建议上线即默认 `voxcpm`（毕竟替换动机就是去单点），留 `runninghub` 应急；若担心 S8 稳定性则反向。开关粒度是全局（无按用户灰度机制）。
2. **失败重试语义变化**：RunningHub 版提交失败有 5 次指数退避（`async_task_submission` 重试队列）；VoxCPM2 同步生成在 submit 阶段完成，submit 失败仍走同一重试队列（标记 FAILED 前），但**生成中途超时**会吃满 HTTP timeout——常量 `GENERATE_TIMEOUT_SECONDS` 要压住（压测 solo latency 数秒~数十秒，300s 已很宽裕）。
3. **音频格式与时长**：参考音频有 20s 自动裁剪规则（前端上传路径）；生成路径原本不受限（LLM sample_text 很短）。VoxCPM2 输出时长由 `text` 决定，无需额外裁剪，但落盘格式必须与前端 `<audio>` 播放兼容（wav 最稳）。
4. **voice_desc 返回值不受影响**：`analyze_character_voice` 的 LLM 音色分析与生成通道无关，接口响应里的 `voice_desc` 逻辑保持不变。

---

## 6. 测试与验证

1. **单测**（参照 `tests/task/` 现有 async task 测试组织）：驱动 submit/check_status/异常分支、开关选择逻辑、mock 短路分支扩展。常量一律用枚举/常量类（仓库红线）。
2. **E2E mock 挡板**：`test_mode.mock_audio` 路径回归——参考 `docs/e2e_testing.md` 与 `zjt-e2e-mock-mode` 套路，验证新 impl id 也被 mock 短路命中（否则 E2E 会真连 VoxCPM2）。
3. **真实联调**（S8 可达时）：测试账号 `15088613226 / Jf2126283`（本地 zjt 库）→ 角色编辑页「生成参考音频」→ 观察任务落库 `implementation=VOXCPM_AUDIO` → 音频落盘 `upload/character/voice/vox_voice_*.mp3` → 角色 `default_voice` 更新 → 前端播放器可播 → 对话组/TTS 克隆链路可用该音色。**design 模式断言**：响应头 `X-Generation-Mode=design`、`X-Seed` 已写回任务 params；同 style_prompt+同 seed 二次生成音色一致（听感即可，fp16 波形抖动属正常，md5 不等不是 bug）。
4. **回退演练**：`tts.reference_audio_provider` 切回 `runninghub`，确认走旧实现方。
5. **回归无关面**：人脸遮盖异步任务（同轮询器）不受影响。

## 7. 上线注意

- 主服务需**重启 13009** 生效（调度器轮询器代码在常驻进程里）。
- admin 快速配置补 `tts.voxcpm_api_url` / `tts.voxcpm_api_key`（key 走密钥管理，禁止进 URL query——AGENTS.md 规则 14）。
- 灰度期间监控 `async_tasks` 中 VOXCPM_AUDIO 的 FAILED/TIMEOUT 率与 S8 `voxcpm2.service` journald 日志。

## 8. 参考资料

- **正式 API 对接文档（含 Key）**：`G:/code/system_config/apis/voxcpm2-tts-api.md`（2026-12-17 版）
- 部署与引擎材料：`G:/tmp/voxcpm_patch/`（run_server.sh、voxcpm2.service、auth.py、stress_concurrent.py、smoke_single.py、patch_turing.py）
- 业务文档：`docs/audio/reference_audio_guide.md`（五要素规范、参考音频优先级）
- 被替换实现：`task/async_drivers/runninghub_audio_driver.py`（保留，作为回退通道与接口形状参照）
- 同类先例：`utils/index_tts_util.py`（自建 TTS HTTP 服务接入模式：config `tts` 段 + httpx 异步）、`docs/audio/volcengine_tts.md`（密钥动态配置先例）
- 单点依赖全景：2026-12-16 排查（12 项 RunningHub 单点，参考音频是其中之一；人脸遮盖两项仍待立项）
