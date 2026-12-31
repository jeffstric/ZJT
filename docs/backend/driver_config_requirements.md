# Driver 配置参数要求

本文档说明各视频生成驱动所需的配置参数。

## 配置验证机制

系统在创建 driver 实例时会自动验证必要配置是否存在：
- 如果配置缺失，driver 创建失败，返回 `None`
- 日志中会记录缺失的配置项
- 用户无法使用未配置的 driver

## 配置参数汇总

### Duomi 供应商驱动

**必需配置**: `duomi.token`

适用驱动：
- `sora2_duomi_v1` - Sora2 文生视频/图生视频（任务类型 2, 3）
- `kling_duomi_v1` - 可灵图生视频（任务类型 12）
- `gemini_duomi_v1` - Gemini 图片编辑（任务类型 1, 7, 17, 51）
- `gemini_nano_banana_3_duomi_v1` - Nano Banana 3 图片生成/编辑（任务类型 62）
- `veo3_duomi_v1` - VEO3 图生视频（任务类型 15）

Nano Banana 3 官方依据：[多米模型公告](https://duomiapi.com/blog/top/214.html)、[官网 nano-banana 产品文档](https://duomiapi.com/doc/85)、[官网链接的图生图接口文档](https://s.apifox.cn/b924931e-29c0-4127-b025-d68c90285060/api-346293340)。上游模型 ID 为 `gemini-nano-banana-3`，复用 `POST /api/gemini/nano-banana-edit` 和 `GET /api/gemini/nano-banana/{task_id}`，通过 `Authorization` 请求头使用同一个 `duomi.token`。支持 1K/2K/4K，官方暂不开放 8K。公告价格为 0.1 元/次且 1K/2K/4K 同价，代码默认按 3 算力/张（0.04 元/算力向上取整），可在实现方管理覆盖。

配置示例：
```yaml
duomi:
  token: "your_duomi_api_token_here"
```

### RunningHub 供应商驱动

**必需配置**: 
- `runninghub.api_key`
- `runninghub.host`

适用驱动：
- `ltx2_runninghub_v1` - LTX2.0 图生视频（任务类型 10，**已关闭**）
- `wan22_runninghub_v1` - Wan2.2 图生视频（任务类型 11，**已关闭**）
- `ltx2.3_runninghub_v1` - LTX2.3 图生视频
- `digital_human_runninghub_v1` - 数字人生成（任务类型 13）
- `ltx2_3_with_voice_runninghub_v1` - LTX2.3 数字人（任务类型 32）
- `minimax_h3_runninghub_v1` - MiniMax H3 首尾帧图生视频（任务类型 34）
- `minimax_h3_reference_runninghub_v1` - MiniMax H3 参考生视频（任务类型 37，最多 9 张参考图）
- `minimax_h3_keyframe_ref_runninghub_v1` - MiniMax H3 首帧参考混合生视频（任务类型 50，隐藏任务；参考模式点名首尾帧时提交，最多 3 张图 + 2 路音频）
- `digital_human_minimax_h3_runninghub_v1` - MiniMax H3 数字人（任务类型 35）
- `runninghub_ai_app_moss_v1` - Moss 文生图（任务类型 53，仅文生图；详见 docs/drivers/runninghub_ai_app_moss_v1_driver.md）

配置示例：
```yaml
runninghub:
  api_key: "your_runninghub_api_key"
  host: "https://api.runninghub.com"
```

### Vidu 驱动

**必需配置**: `vidu.token`

适用驱动：
- `vidu_default` - Vidu 图生视频（任务类型 14）
- `vidu_q3_i2v_turbo_v1` / `vidu_q3_i2v_pro_v1` - Vidu Q3 图生视频（首尾帧，任务类型 43）
- `vidu_q3_r2v_turbo_v1` / `vidu_q3_r2v_pro_v1` - Vidu Q3 参考生视频（任务类型 44，1-7 张参考图）
- `vidu_q3_t2v_turbo_v1` / `vidu_q3_t2v_pro_v1` - Vidu Q3 文生视频（任务类型 42）

Vidu Q3 复用 `vidu.token`，turbo 档模型为 `viduq3-turbo`，pro 档为 `viduq3-pro`（reference2video 端点的 pro 档模型名为 `viduq3`）。支持 540P/720P/1080P 分辨率（默认 720P），时长 3-16 秒。

配置示例：
```yaml
vidu:
  token: "your_vidu_api_token"
```

### 可灵官方驱动（Kling 4.5 Preview）

**必需配置**: `kling_official.api_key`

**可选配置**: `kling_official.base_url`，默认 `https://api-singapore.klingai.com`；国内服务可改为 `https://api-beijing.klingai.com`。

- 任务类型：`TaskTypeId.KLING_4_5_PREVIEW = 68`，同时支持文生视频和图生视频。
- 实现方：`kling_4_5_preview_official_v1`，实现方 ID `165`，供应商 `kling_official`。
- 鉴权：`Authorization: Bearer <API Key>`。
- 文生接口：`POST /text-to-video/kling-4.5-preview`，请求使用 `prompt + settings`。
- 图生接口：`POST /image-to-video/kling-4.5-preview`，请求使用 `contents + settings`。
- 首尾帧：`first_frame` 必填、`last_frame` 可选，比例跟随首帧，因此不下发 `aspect_ratio`；首帧/尾帧 ID 分别为 `image_1` / `image_2`，提示词明确写出 `@image_1 是首帧`，有尾帧时同时写出 `@image_2 是尾帧`。
- 多参考图：支持 1-9 张 `refer_image`，素材 ID 按实际上传顺序分配为 `image_1` 至 `image_9`，提示词必须包含每个对应的 `@image_N` 引用，不得引用未上传的编号。提示词采用官方示例的 `【参考素材】` + `【镜头与动作】` 两段结构；参考图只用于提取主体外观与场景风格，不得作为首帧、拼接或分屏展示在视频中。
- 提示词转换：`kling_prompt_optimize` 预处理步骤默认调用 LLM，将原文转换为官方示例风格的镜头提示词，描述视觉风格、主体动作、运镜、光影连续性和物理约束。首尾帧关系和素材编号经过代码强校验；优化关闭、超时、重试失败或编号非法时，驱动使用保留原文的确定性模板。原文引用不存在的 `@image_N` 时按用户参数错误拒绝提交。
- 优化配置：`pipeline.kling_prompt_optimize_enabled`（默认 `true`）、`pipeline.kling_prompt_optimize_model`（默认 `deepseek-v4-flash`）、`pipeline.kling_prompt_optimize_vendor_id`（`0` 表示按模型名路由）。故事板已选对话模型优先，其次使用上述全局配置，最后回退 JIEKOU 在线模型；单次超时 90 秒，最多尝试 2 次。
- 时长支持 3-45 秒整数，系统默认 5 秒；文生、首尾帧和多参考图均支持 480P/1080P，默认 480P。480P 按官方 Draft Mode 直接生成并返回视频 URL，不接入后续 draft-to-video。
- 轮询：`GET /tasks?task_ids=<任务ID>`，从匹配任务的 `outputs` 数组读取 `type=video` 的 `url`。
- 算力按官方 1080p 刊例价 `1.57 Units/s` 换算；480p 刊例价为 `0.42 Units/s`，分辨率倍率为 `0.42 / 1.57`。代码默认值可由实现方管理覆盖。

官方文档：[文生视频](https://kling.ai/document-api/api/video/4-5-preview/text-to-video)、[图生视频](https://kling.ai/document-api/api/video/4-5-preview/image-to-video)、[鉴权](https://kling.ai/document-api/api/get-started/authentication)、[价格](https://kling.ai/dev/pricing)。

配置示例：
```yaml
kling_official:
  api_key: "your_kling_api_key"
  base_url: "https://api-singapore.klingai.com"
```

后台「系统配置 → 快速配置 → 多媒体」提供“可灵官方”卡片。「常量参考」可查看上述供应商、任务类型、业务驱动、实现方及 ID 映射。

### 火山引擎驱动

**必需配置**: `volcengine.api_key`

适用驱动：
- `seedream5_volcengine_v1` - Seedream 文生图/图片编辑
  - Seedream 5.0（任务类型 16）
  - Seedream 4.5（任务类型 18）

配置示例：
```yaml
volcengine:
  api_key: "your_volcengine_api_key"
```

**注意**:
- Seedream 是同步 API，一次请求直接返回图片 URL，无需轮询
- 支持的图片尺寸：2K、3K、4K
- **图片大小限制**: 输入图片不能超过 10 MB，系统会自动压缩超过限制的图片

### 阿里云百炼驱动 (Happy Horse)

**必需配置**: `llm.qwen.api_key`

**可选配置**: `llm.qwen.base_url`（与 Qwen 大模型共用同一个基础地址配置；可直接粘贴阿里云弹窗中的 API Host，不带协议时系统自动使用 HTTPS；多媒体接口自动追加 `/api/v1`，未配置时默认 `https://dashscope.aliyuncs.com/api/v1`。base_url 规范化逻辑见 `config/config_util.py` 的 `normalize_aliyun_bailian_base_url()`）

适用驱动：
- `happy_horse_dashscope_v1` - Happy Horse 图生视频（任务类型 28）
  - 模型: `happyhorse-1.0-i2v`
  - 仅支持单张首帧图片
  - 支持可选驱动音频和视频
  - 异步 API，创建任务后需轮询查询结果
- `happy_horse_dashscope_r2v_v1` - Happy Horse 参考生视频（任务类型 29）
  - 模型: `happyhorse-1.0-r2v`
  - 支持 1-9 张参考图像
  - prompt 中通过 `[Image 1]`、`[Image 2]` 指代参考图像
  - 异步 API，创建任务后需轮询查询结果
- `happy_horse_dashscope_t2v_v1` - Happy Horse 文生视频（任务类型 30）
  - 模型: `happyhorse-1.0-t2v`
  - 仅需文本提示词，无需图片
  - 异步 API，创建任务后需轮询查询结果

配置示例：
```yaml
llm:
  qwen:
    api_key: "sk-your-dashscope-api-key"
```

**注意**:
- Happy Horse 复用 LLM 配置中的阿里云 Qwen API Key，无需单独配置
- Happy Horse 是异步 API，提交后返回 task_id，需轮询查询结果

**图生视频（i2v）限制**:
- 首帧图片限制：JPEG/JPG/PNG/WEBP，宽高不小于300像素，1:2.5 ~ 2.5:1，不超过10MB
- 支持时长：3-15秒，默认5秒
- 支持分辨率：720P、1080P（默认）
- 支持驱动音频（可选）：wav/mp3，2～30秒，不超过15MB，通过 `ai_tool.audio_path` 传入
- 支持驱动视频（可选）：通过 `ai_tool.video_path` 传入
- 可选参数：`resolution` (720P/1080P)、`watermark` (true/false)、`seed` (0-2147483647)、`prompt_extend` (true/false)

**参考生视频（r2v）限制**:
- 参考图像：1-9张，JPEG/JPG/PNG/WEBP，短边不低于400像素，不超过10MB
- 支持时长：3-15秒，默认5秒
- 支持分辨率：720P、1080P（默认）
- 支持比例：16:9(默认)、9:16、3:4、4:3、1:1
- prompt 中通过 `[Image N]` 指代参考图像，需指明参考图中的具体对象
- 不支持驱动音频和视频
- 可选参数：`resolution` (720P/1080P)、`watermark` (true/false)、`seed` (0-2147483647)

**文生视频（t2v）限制**:
- 仅需文本提示词，无需上传任何图片
- prompt 长度不超过5000个非中文字符或2500个中文字符
- 支持时长：3-15秒，默认5秒
- 支持分辨率：720P、1080P（默认）
- 支持比例：16:9(默认)、9:16、1:1、4:3、3:4
- 不支持驱动音频和视频
- 可选参数：`resolution` (720P/1080P)、`watermark` (true/false)、`seed` (0-2147483647)

**通用**:
- 所有驱动在提交任务前，会自动将本地图片/媒体文件上传到CDN图床，确保外部API可访问
- 视频 URL 有效期24小时，获取后会自动下载保存

> **注意**: 图片上传不再受 `server.is_local` 配置影响，所有环境都会自动上传。

### 阿里云百炼驱动 (Wan3.0)

**必需配置**:
- `llm.qwen.api_key`（与 Happy Horse / Qwen LLM 复用同一个 DashScope API Key）
- 业务空间来源（二选一）：
  - `llm.qwen.base_url` 填密钥弹窗中的 API Host（如 `https://llm-xxx.cn-beijing.maas.aliyuncs.com`）——驱动自动解析出业务空间 ID 和地域，**推荐，用户零额外配置**
  - 或显式配置 `wan3.workspace_id`（取 API Host 第一个点号前的部分）

**配置入口**：admin「系统配置 → 快速配置」弹窗中，大模型或生图/生视频分类下的「阿里云百炼（Qwen）」卡片均可配置，两处共享同一份配置。除 API Key / API Host 外还有「业务空间 ID」（一般留空）和「业务空间地域」两个字段；保存时若 DB 中尚无该配置项会自动创建。配置完整后，「实现方管理」页面才会显示 wan3.0 的实现方（页面会实例化驱动校验配置完整性）。

**可选配置**:
- `wan3.workspace_id`（业务空间 ID，优先级高于 base_url 解析，可留空）
- `wan3.endpoint_region`（业务空间地域，默认 `cn-beijing` 或从 base_url 解析，可选 `ap-southeast-1` / `ap-northeast-1` / `eu-central-1` / `us-east-1`）

适用驱动：
- `wan3_video_dashscope_v1` - 万相3.0 图生视频，标准版（任务类型 40），模型 `wan3.0-video`
- `wan3_video_prime_dashscope_v1` - 万相3.0 图生视频，高速版（任务类型 40），模型 `wan3.0-video-prime`
- `wan3_video_dashscope_r2v_v1` - 万相3.0 参考生视频，标准版（任务类型 41），模型 `wan3.0-video`
- `wan3_video_prime_dashscope_r2v_v1` - 万相3.0 参考生视频，高速版（任务类型 41），模型 `wan3.0-video-prime`
- `wan3_video_dashscope_t2v_v1` - 万相3.0 文生视频，标准版（任务类型 39），模型 `wan3.0-video`
- `wan3_video_prime_dashscope_t2v_v1` - 万相3.0 文生视频，高速版（任务类型 39），模型 `wan3.0-video-prime`

配置示例：
```yaml
llm:
  qwen:
    api_key: "sk-your-dashscope-api-key"
wan3:
  workspace_id: "your-bailian-workspace-id"
  endpoint_region: "cn-beijing"
```

**注意**:
- API 域名为 `https://{workspace_id}.{region}.maas.aliyuncs.com/api/v1`，创建任务必须带 `X-DashScope-Async: enable` 头
- 异步 API，提交后返回 task_id，需轮询查询结果（PENDING/RUNNING/SUCCEEDED/FAILED/CANCELED/UNKNOWN）
- prompt 与 media 必填其一

**图生视频（i2v）限制**:
- 首帧图片必选（最多1张），尾帧可选（最多1张），与参考生模式互斥
- 支持时长：2-30秒，默认5秒
- 支持分辨率：480P、720P、1080P（默认）
- 支持比例：adaptive(默认)、16:9、4:3、1:1、3:4、9:16
- 可选参数：`resolution`、`ratio`、`duration`、`audio`（默认true）、`watermark`（默认false）、`prompt_extend`（默认true）、`seed` (0-2147483647)

**参考生视频（r2v）限制**:
- 参考图像：最多10张；参考视频：最多5段且总时长≤15秒；参考音频：最多5段且总时长≤15秒
- 有视频输入时校验：输入视频总时长 + 输出时长 ≤ 30秒，超限返回用户错误
- 分辨率/比例/时长同上

**文生视频（t2v）限制**:
- 仅需文本提示词，无需任何图片/音频/视频
- 分辨率/比例/时长同上

### AutoDL.Art 转发驱动 (Wan3.0)

AutoDL 将阿里云百炼万相3.0 API 透明转发到固定端点（`https://www.autodl.art/api/v1/ali/api/v1`），
协议、参数与响应格式与上方「阿里云百炼驱动」完全一致（`X-DashScope-Async` 异步 + task_id 轮询），
驱动复用 `Wan3Dashscope` 家族实现，仅密钥来源与 base_url 不同，且无需业务空间 ID。

**必需配置**:
- `autodl_cheap.api_key`（Autodl特惠广场通用 Token，当前供万相3.0 转发使用；与 MiniMax H3 ComfyUI 工作流所用的 `autodl.api_key` 是两种不同 Token，不可混用；**非 AutoDL Pro**）。万相驱动与实现方可用性检查均不回落到 `autodl.api_key`

**配置入口**：admin「系统配置 → 供应商快速配置 → 多媒体」中的 **Autodl特惠广场**独立选项。该选项使用 `baseName=autodl_cheap`，与 **AutoDL.Art**（H3 ComfyUI 工作流）拆成两张卡片，分别读写 `autodl_cheap.api_key` 和 `autodl.api_key`，互不影响，也不使用 `autodl_pro.*` 配置。特惠广场密钥为空时，「实现方管理」会过滤对应实现方；6 个 AutoDL 万相实现方的 `required_config_keys` 均只声明 `autodl_cheap.api_key`。填写 Token 并刷新后，万相3.0 文生、首尾帧、参考生三个分组会分别显示 **Autodl特惠广场**。

适用驱动：
- `wan3_video_autodl_v1` - 万相3.0 图生视频，标准版（任务类型 40），模型 `wan3.0-video`
- `wan3_video_autodl_r2v_v1` - 万相3.0 参考生视频，标准版（任务类型 41），模型 `wan3.0-video`
- `wan3_video_autodl_t2v_v1` - 万相3.0 文生视频，标准版（任务类型 39），模型 `wan3.0-video`
- `wan3_video_prime_autodl_v1` - 万相3.0 图生视频，高速版（任务类型 40），模型 `wan3.0-video-prime`
- `wan3_video_prime_autodl_r2v_v1` - 万相3.0 参考生视频，高速版（任务类型 41），模型 `wan3.0-video-prime`
- `wan3_video_prime_autodl_t2v_v1` - 万相3.0 文生视频，高速版（任务类型 39），模型 `wan3.0-video-prime`

标准版与高速版（prime）是两个独立的实现方，`display_name` 均为 **Autodl特惠广场**（通过描述「标准版/高速版」区分），共用同一个 `autodl_cheap.api_key` 与固定转发端点。prime 驱动继承标准版 AutoDL 驱动，仅覆盖 `MODEL = "wan3.0-video-prime"` 与 `driver_name`，与百炼 prime 的扩展方式一致。

能力限制与百炼标准版一致（见上方 i2v/r2v/t2v 限制说明）。

**注意**:
- AutoDL 官网未公开万相转发的加价比例，实现方算力暂按百炼对应档位配置（标准版对齐百炼标准版、prime 对齐百炼 prime）；若 AutoDL 有加价需调整 `default_computing_power`，避免亏损
- 必须填写特惠广场 Token，不能使用 ComfyUI 分组 Token；若提交报 401，优先检查是否填错密钥类型

配置示例：
```yaml
autodl_cheap:
  api_key: "your-autodl-cheap-token"
```

### 阿里云百炼驱动 (HappyWan)

官方文档：[HappyWan 视频生成 API](https://help.aliyun.com/zh/model-studio/happywan-video-generation-api-reference)、[HappyWan 标准版](https://help.aliyun.com/zh/model-studio/happywan)、[HappyWan Prime](https://help.aliyun.com/zh/model-studio/happywan-prime)。

HappyWan 复用 Wan3.0 的全部配置项：`llm.qwen.api_key`、`llm.qwen.base_url`、`wan3.workspace_id` 和 `wan3.endpoint_region`。仅支持业务空间专属域名，不支持 `dashscope.aliyuncs.com`。标准版 HappyWan 与 HappyWan Prime 是独立模型任务和实现方分组，不放在同一模型下切换；配置完整后两组都会显示。

适用任务与实现方：
- HappyWan 图生视频（任务类型 59）：`happywan_dashscope_v1`
- HappyWan 参考生视频（任务类型 60）：`happywan_dashscope_r2v_v1`
- HappyWan 文生视频（任务类型 61）：`happywan_dashscope_t2v_v1`
- HappyWan Prime 图生视频（任务类型 63）：`happywan_prime_dashscope_v1`
- HappyWan Prime 参考生视频（任务类型 64）：`happywan_prime_dashscope_r2v_v1`
- HappyWan Prime 文生视频（任务类型 65）：`happywan_prime_dashscope_t2v_v1`

模型与参数：
- 标准版模型 `happywan`，Prime 模型 `happywan-prime`。
- 创建与查询 Endpoint、异步请求头、任务状态和结果字段均与 Wan3.0 相同。
- 支持 480P、720P、1080P；比例支持 `adaptive`、`21:9`、`16:9`、`4:3`、`1:1`、`3:4`、`9:16`。
- 官方时长范围为 2-45 秒，后台提供 2、3、5、8、10、15、20、25、30、35、40、45 秒档位。
- 参考图最多 50 张；参考视频和参考音频分别最多 10 段，且各自总时长不超过 45 秒。
- 首尾帧使用 `reference_task_type=auto`，参考生使用 `reference`；官方不支持 `prompt_extend`，驱动不会下传该参数或 Wan3.0 的 `seed`。
- 可选 `audio`、`watermark`、`return_last_frame` 和 `output_format`（`mp4`/`mov`）。
- 当前任务配置未开放官方的视频编辑与视频延长模式。

默认算力按 720P 输出价格及既有公式换算：标准版 0.6 元/秒对应 17 算力/秒，Prime 0.9 元/秒对应 25 算力/秒；480P/1080P 倍率为 0.5/2.0。官方也会对输入视频秒数计费，默认算力仅按输出时长计算，可在实现方管理中按实际渠道成本覆盖。

### 贵州数据宝 TopenRouter 驱动 (HappyWan / HappyWan Prime)

**必需配置**：`topenrouter.api_key`。`topenrouter.base_url` 默认 `https://tp-api.chinadatapay.com:8000`，与现有 Seedance 数据宝实现共用配置组和 `TopenRouter` 实现方显示名。

上述 6 个 HappyWan 任务分别追加对应的数据宝实现：标准版 `happywan_topenrouter_v1` / `happywan_topenrouter_r2v_v1` / `happywan_topenrouter_t2v_v1`（ID 159–161），Prime `happywan_prime_topenrouter_v1` / `happywan_prime_topenrouter_r2v_v1` / `happywan_prime_topenrouter_t2v_v1`（ID 162–164）。标准版与 Prime 仍使用各自独立任务，不合并模型分组。

创建接口为 `POST /api/v1/services/aigc/video-generation/video-synthesis`，查询接口为 `GET /api/v1/tasks/{task_id}`。鉴权使用 Bearer Token，创建请求不发送 `X-DashScope-Async`，由网关添加。参数、素材限制、默认算力与对应百炼实现一致。详细说明见 `docs/drivers/happywan_topenrouter_v1_driver.md`。

## 配置检查

### 启动时检查

应用启动时，系统会尝试创建所有 driver 实例：
- 配置完整的 driver 会成功创建
- 配置缺失的 driver 会记录警告日志，但不影响其他 driver

### 运行时检查

当用户提交任务时：
- 如果对应的 driver 未配置，`VideoDriverFactory.create_driver_by_type()` 返回 `None`
- 任务队列处理器应检查返回值，向用户返回友好错误提示

## 实现细节

### 验证逻辑

每个 driver 在 `__init__` 方法末尾调用 `_validate_required()` 验证配置：

```python
# 示例：Duomi 驱动（使用动态配置，数据库优先 + YAML 兜底）
self._token = get_dynamic_config_value("duomi", "token", default="")
self._validate_required({
    "Duomi API Token": self._token,
})

# 示例：RunningHub 驱动
self._api_key = get_config_value("runninghub", "api_key", default="")
self._host = get_config_value("runninghub", "host", default="")
self._validate_required({
    "RunningHub API Key": self._api_key,
    "RunningHub Host": self._host,
})
```

### 异常处理

`VideoDriverFactory` 捕获 `DriverConfigError` 异常：

```python
try:
    return driver_class()
except DriverConfigError as e:
    logger.warning(f"Driver {implementation_driver_name} 配置不完整: {e.message}")
    logger.info(f"缺少配置: {', '.join(e.missing_configs)}")
    return None
```

## 前端界面提示

系统会自动在前端界面中禁用未配置的功能选项：

### 视频模型选择器

未配置的视频模型会显示灰色并标记 "(未配置)"：
```
[Sora2 ▼]
[LTX2.0 (未配置)]  ← 灰色禁用
[Wan2.2 (未配置)]  ← 灰色禁用
[可灵]
```

### 图片模型选择器

未配置的图片模型同样会禁用：
```
[标准版 (未配置)]  ← 灰色禁用
[加强版 (未配置)]  ← 灰色禁用
```

### 受影响的页面

- **index.html**: 图片编辑、文生图、图生视频页面
- **video_workflow.html**: 图生视频节点、图片节点、分镜组节点、剧本节点

## 首次安装配置指南

1. **确定需要使用的功能**
   - 查看 `config/constant.py` 中的 `VIDEO_DRIVER_MAPPING` 了解任务类型
   - 查看 `DRIVER_IMPLEMENTATION_MAPPING` 了解对应的 driver 实现

2. **配置必要参数**
   - 根据上述配置参数汇总，在配置文件中添加对应的 API Token/Key
   - 确保配置值非空

3. **验证配置**
   - 启动应用，查看日志确认 driver 是否成功创建
   - 如有配置缺失，日志会显示具体缺少哪些配置
   - 前端界面中未配置的选项会显示为灰色禁用状态

4. **测试功能**
   - 提交测试任务，验证 driver 是否正常工作
