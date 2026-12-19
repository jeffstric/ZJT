# DeepSeek 多供应商模型名映射

## 背景

2026-09 官方文档（<https://api-docs.deepseek.com/zh-cn/>）公告：

- 旧模型名 `deepseek-v4-flash`、`deepseek-v4-flash-vision-exp` 对应的模型已下线，
  请求将由 **DeepSeek-V4.1-Flash**（model ID：`deepseek-flash`）提供服务，按 Flash 价格计费。
  实测直接以旧名请求官方 endpoint 已返回 `404 InvalidEndpointOrModel.NotFound`。
- `deepseek-v4-pro` 在 2026-09-14 之后继续提供调用服务，计费方式不变，模型 ID 保持 `deepseek-v4-pro`。
- 视觉（VL）请求同样使用 `deepseek-flash`。

## 事故现象

任务执行时 DeepSeek 调用报错：

```
Error code: 404 - {'error': {'code': 'InvalidEndpointOrModel.NotFound',
'message': 'The model or endpoint deepseek-v4-flash does not exist or you do not have access to it. ...'}}
```

原因：`llm/openai_deepseek.py` 的 `_MODEL_NAME_MAP` 此前将内部友好名原样透传
（`deepseek-v4-flash` → `deepseek-v4-flash`），官方下线该模型名后即 404。

## 修复方案

只调整 DeepSeek 官方客户端出口处的映射，数据库 `model` 表、`config/model_catalog.py`
推荐位、计费（`config/default_vendor_model_billing.py`）等全链路继续使用原友好名，不做改动：

| model 表友好名（内部） | 实际 API model ID（出口） | 说明 |
| --- | --- | --- |
| `deepseek-v4-flash` | `deepseek-flash` | 修复点：旧名 404 |
| `deepseek-v4-flash-vision-exp` | `deepseek-flash` | 旧名同批下线，VL 请求统一走 `deepseek-flash` |
| `deepseek-v4-pro` | `deepseek-v4-pro` | 官方继续提供，不变 |
| `deepseek-chat`（旧兼容名） | `deepseek-flash` | 单级映射不链式传递，需直接指向最终 ID |
| `deepseek-reasoner`（旧兼容名） | `deepseek-v4-pro` | 不变 |

注意 `_resolve_model_name` 为单级查表：`deepseek-chat → deepseek-v4-flash` 这类
"先映射到中间名"的写法不会二次映射到 `deepseek-flash`，兼容旧名时必须直接指向最终 API model ID。

## 影响范围

- 仅 `LLMVendor.DEEPSEEK`（官方 `https://api.deepseek.com`）走 `DeepSeekOpenAIClient`，受此映射影响。
- `zjt_api` 等中转供应商有独立客户端（`llm/llm_client_factory.py` 路由），模型名体系不受影响。
- 计费单价、上下文窗口等元数据仍按 `model` 表中友好名对应的记录扣减，行为不变。

## 火山方舟托管 DeepSeek（2026-09-12/13 补充，含 2026-09-13 实测勘误）

线上表现（vendor_model 关联 model 1005 同时挂在 volcengine / zjt_api /
deepseek 三家，2026-08-07 起配置）：

- `vendor=deepseek`（已修映射 → `deepseek-flash`）：正常；
- `vendor=zjt_api`（中转站自有模型名体系）：正常；
- `vendor=volcengine`：**100% 404**，且 PM 智能体循环吞错重试 3 次后任务
  曾被标成 `completed`（error 未落库），用户侧只见 SSE error 事件。

**勘误（2026-09-13 生产 key 实测）**：此前"方舟同步官方下线旧名，映射
`deepseek-flash` 即可修复"的判断是错的。方舟目录（GET /api/v3/models，
131 个模型）中 DeepSeek 共 13 个，**ID 全部带版本后缀，不存在任何裸名**
（`deepseek-v4-flash` / `deepseek-v4-pro` / `deepseek-flash` 均无）——
`deepseek-flash` 是 DeepSeek 官方 API 的命名，方舟从来没有；裸名调用必然
`InvalidEndpointOrModel.NotFound`，与账号开通状态无关（错误码
`ModelNotOpen` 才是未开通）。

实测 200 的方舟 ID（生产 key，2026-09-13）：`deepseek-v4-flash-ga-260731`
（GA 版，实测支持图片输入）、`deepseek-v4-pro-ga-260813`、
`deepseek-v4-pro-260425`；`deepseek-v4-flash-260425` 已 Retiring。

本次修复（`llm/volcengine_openai_client.py`）：

1. `_MODEL_NAME_MAP` 映射到方舟实测可用的带版本 ID：
   `deepseek-v4-flash` / `deepseek-v4-flash-vision-exp` →
   `deepseek-v4-flash-ga-260731`（方舟无 vision 变体，ga 版实测支持图片
   输入，作为 vision-exp 的替代）；`deepseek-v4-pro` →
   `deepseek-v4-pro-ga-260813`。
2. 新增 `_humanize_api_error` 钩子（`llm/openai_base_client.py` 基类提供默认
   不翻译实现）：方舟返回 `InvalidEndpointOrModel.NotFound` 时上抛中文提示
   「火山方舟账号未开通模型/接入点「xxx」……请改用其他供应商，或在火山方舟
   控制台开通该模型」，原始错误保留为 `__cause__`。

教训：跨供应商套用模型名映射（DeepSeek 官方的改名不等于方舟的改名），
mock 测试掩盖了从未真实调用过方舟的事实——映射修复必须用真实 key 实测。

## supports_vl=1（2026-10-29，迁移 no_159_20261029_enable_ds_v4_flash_vl）

`deepseek-flash`（V4.1-Flash，`deepseek-v4-flash` 的出口模型）已并入
vision-exp 的视觉能力，官方视觉接口每张图片 token 有 1024 上限（服务端
自动缩放，2000×2000 与 5000×5000 等价），方舟侧 `deepseek-v4-flash-ga-260731`
也实测支持图片输入。迁移 no_159 把 model 表 `deepseek-v4-flash` 行
`supports_vl` 置 1，使其进入 VL 场景可选列表（画风识别下拉、资产检查专家、
H3 提示词优化参考图注入等）；`deepseek-v4-flash-vision-exp`（vl=1）与
`deepseek-v4-flash` 走同一 API 模型，两者等效，旧名保留兼容。
与 no_132（mimo 误标 vl=1 回退 0）方向相反：本迁移基于 API 实测能力开启。

## 中国移动 DeepSeek-V4.1-Flash-1017（2026-12-18）

中国移动一站式模型服务平台（MoMA）采用 OpenAI 兼容协议，作为 `deepseek-v4-flash` 的
新供应商接入。移动云帮助中心是 JS 渲染页面，WebFetch 等静态抓取只能取到空壳，
需用浏览器渲染后阅读。已核对的官方文档：

- DeepSeek模型API调用文档：<https://ecloud.10086.cn/op-help-center/doc/article/90655>
- DeepSeek系列模型API调用（能力表，2026-12-17）：<https://ecloud.10086.cn/op-help-center/doc/article/103075>
- Token按量计费-自营模型（刊例价）：<https://ecloud.10086.cn/op-help-center/doc/article/91592>
- 使用第三方工具实现API调用（SDK 的 Base URL 规则）：<https://ecloud.10086.cn/op-help-center/doc/article/96834>

### 接入参数（2026-12-19 对照官方文档核实）

- 供应商标识：`china_mobile`，显示名称为“中国移动”；通过 `vendor_id` 精确路由，
  既有 `deepseek` 模型前缀仍默认路由 DeepSeek 官方供应商。
- 配置：`llm.china_mobile.api_key`、`llm.china_mobile.base_url`，均可在后台快速配置。
- 出口模型 ID：`DeepSeek-V4.1-Flash-1017`（官方标准名）。官方声明 `model` 参数
  “仅支持标准模型名称，使用非法或自定义名称将导致请求失败”。需求最初写作
  `deepseek-v4.1Flash-1017`，2026-12-19 经确认改为官方标准名；实测原写法返回
  `400 model_not_found`，模型名严格匹配。若账号购买的是
  TPM 预留 / 模型单元 MU，需改用控制台【订购模型管理】给出的专属模型 code。
- 默认 Base URL：`https://vip.moma.cmecloud.cn/v1`。官方模型表中 1017 这一行的
  调用地址与其余模型的呼和浩特资源池（`zhenze-huhehaote.cmecloud.cn`）不同，
  价格表中该模型标注为“企业版”。实测三个官方网关（vip / zhenze-huhehaote /
  moma.cmecloud.cn）用有效 Key 都能调到该模型。实际以控制台
  【模型广场 → 模型卡片 → API调用】弹窗给出的地址去掉 `chat/completions` 为准。
- 模型形态：官方标注为多模态模型（上下文 1M、最大输出 384K），支持图片输入，与
  `deepseek-v4-flash` 行 `supports_vl=1` 的 VL 场景口径一致；默认限流 1000 万 TPM、300 RPM。
- 思考开关：请求携带 `extra_body.chat_template_kwargs.enable_thinking`，开启和关闭
  分别传 `true` / `false`。实测 1017 忽略该参数：传 `false` 时仍返回
  `reasoning_content`，不报错（官方也只在 `deepseek-v3.1` 下说明该参数）。即该模型
  始终思考，关闭开关不省 token，思考 token 按输出计费。
- `reasoning_content`：官方说明仅 r1-distill-qwen 系列返回，但 1017 实测会返回。

### 计费（官方刊例价，峰谷两档）

高峰时段为北京时间周一至周五 9:00–12:00、14:00–18:00，其余时段及周末为空闲，
与 `PeakValleyBillingConstants` 的窗口一致，因此和 DeepSeek 官方一样建
`peak` / `off_peak` 两档，由 `no_188_20261218_add_china_mobile_deepseek.py` 写入。
单价单位为元/百万 token：

| 时段 | 输入 | 输出 | 缓存命中 | 阈值（输入 / 输出 / 缓存） |
| --- | ---: | ---: | ---: | --- |
| 高峰 `peak` | 2 | 8 | 0.04 | 20000 / 5000 / 1000000 |
| 空闲 `off_peak` | 1 | 4 | 0.02 | 40000 / 10000 / 2000000 |

已知偏差：中国移动把法定节假日全天算作空闲，项目的峰谷判定只区分周末、不含节假日，
节假日落在工作日的时段会按高峰档扣费。

### 数据迁移

`no_188_20261218_add_china_mobile_deepseek.py` 新增 `china_mobile` 供应商及
`vendor_model` 峰谷两档，共用现有模型记录，插入均幂等。

「还原默认档位」同步登记于 `config/default_vendor_model_billing.py`。

### 前端展示

管理后台供应商卡片走 i18n（`provider_china_mobile_*`）；剧本创作模型选择器的供应商
徽标与闭合态后缀取自 `web/js/script_writer.js` 的 `VENDOR_SHORT_LABELS`
（`china_mobile` → “移动”），未登记时会回退显示原始 `vendor_name`，新增供应商时需
同步该映射。

### 线上实测结果（2026-12-19）

配置密钥后，模型下拉框才会显示 `deepseek-v4-flash` 的中国移动条目。以下结论来自
本机 13008 的真实请求（PM Agent 链路和直连网关各一组）：

- 工具调用：带 13 个 `tools` 的请求正常返回 `tool_calls`。官方能力表未列入
  V4.1-Flash 系列，但实际可用。
- 思考开关：见上，参数被忽略、不报错。
- `usage`：返回 `prompt_tokens_details.cached_tokens`、
  `completion_tokens_details.reasoning_tokens`、`prompt_cache_hit_tokens` /
  `prompt_cache_miss_tokens`。`token_log` 记到了 `cache_read=9600`，扣费按调用时的
  空闲档阈值（40000 / 10000 / 2000000）计算，未命中输入 = 输入 − 缓存读取。
- 错误格式：Key 无效返回
  `401 {"error": {"code": "401", "message": "token expired or incorrect"}}`；
  模型名不存在返回 `400 model_not_found`。

## 关联

- 代码：`llm/openai_deepseek.py` `_MODEL_NAME_MAP`、`llm/volcengine_openai_client.py` `_MODEL_NAME_MAP`
- 中国移动：`llm/openai_china_mobile.py`、`tests/llm/test_china_mobile_client.py`、
  `web/tests/admin_china_mobile_quick_config.test.js`、
  `web/tests/script_writer_china_mobile_vendor_label.test.js`
- 测试：`tests/script_writer_core/test_vision_model_registration.py::test_deepseek_client_maps_vision_model`
- 测试：`tests/llm/test_volcengine_humanize_error.py`（映射同步 + 404 翻译）
- 后续事故：2026-10-26 方舟下线 doubao lite 260215 快照致
  `InvalidEndpoint.ClosedEndpoint`（同为本映射机制的快照过期问题），见
  `docs/backend/incidents/2026-10-26-doubao-lite-snapshot-closed-endpoint.md`
