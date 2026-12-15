# vLLM 本地推理服务支持

本文档介绍如何配置和使用 vLLM 本地推理服务作为剧本智能体的 LLM 后端。

当前生产主力是 jeffS10 上的 **Qwen4-35B-A3B**（2026-12-15 接入，见下文「Qwen4-35B-A3B（jeffS10）」一节）；
`qwen3.8:27b` 为历史模型，其 vLLM 实例已随 S10 换模型下线。

## 概述

[vLLM](https://github.com/vllm-project/vllm) 是高性能大模型推理框架，对外提供 **OpenAI 兼容 API**（`/v1/chat/completions`）。本系统通过 OpenAI SDK 直接调用 vLLM 服务，与 Ollama 模式同构，但吞吐和长上下文性能更好，适合生产环境本地化部署。

- vLLM 进程由**部署侧外部拉起**（docker / systemd / `vllm serve`），`comfyui_server` 仅做客户端对接，不管理其生命周期
- `qwen3.8:27b` 与 Ollama 供应商**复用同一条 model 记录**，按 vendor 区分：前端模型 ID 分别为 `ollama:qwen3.8:27b` 与 `vllm:qwen3.8:27b`
- 默认**不启用**（`llm.vllm.enabled: false`），需部署好 vLLM 服务后在管理后台开启

## Qwen4-35B-A3B（jeffS10）

2026-12-15 接入，复用既有 `vllm` 供应商与 `VLLMClient`，按模型名自动分支。

### 部署事实（详见 G:/code/system_config/servers/jeffS10.md）

| 项 | 值 |
|----|----|
| 服务地址 | `http://192.168.10.243:8000`（jeffS10，vLLM 0.3.x Docker 栈，容器 `vllm-qwen4-35b`） |
| served-model-name | `Qwen4-35B-A3B-NVFP4`（权重 NVFP4 + DFlash2 投机解码） |
| 上下文 | 262,144（`/v1/models` 的 `max_model_len`），并发槽 3 |
| 能力 | 工具调用（tool-call-parser=qwen4）/ 思考（reasoning parser=qwen4）/ 视觉 |
| 启动要求 | `VLLM_SKIP_MODEL_NAME_VALIDATION=1`、`ENABLE_AUTO_TOOL_CHOICE=1`、`TOOL_CALL_PARSER=qwen4` |

### 与 Qwen3.8 的三处差异（客户端已自动处理）

1. **模型名映射**：model 表友好名 `qwen4-35b-a3b` → 请求 `Qwen4-35B-A3B-NVFP4`
   （`VLLMClient._MODEL_NAME_MAP`，常量 `LLMModel.VLLM_QWEN_4_35B_A3B_SERVED`）
2. **思考强度**：走**顶层** `reasoning_effort`，服务端只接受 `none` / `low` / `high` / `xhigh`；
   `medium` 会被 `normalize_thinking_controls` 拒绝（400），`off` 在 schema 层即 400。
   前端三档映射（`LLMModel.QWEN4_REASONING_EFFORT_MAP`）：

   | 前端 thinking_effort | 下发 reasoning_effort |
   |---|---|
   | low | low |
   | medium | high |
   | high | xhigh |
   | 关闭思考（enable_thinking=false） | none（必须显式下发，不下发参数时服务端仍会思考） |

3. **思考内容字段**：响应在 `message.reasoning`（不是 `reasoning_content`），
   `_extract_reasoning_text()` 两个字段都读，统一回填到 `reasoning_content` 供 Agent 链路透传。

### 上线步骤

1. 执行迁移 `alembic upgrade head`（`no_178_20261215_add_qwen4_35b_a3b.py`：model + vendor_model 计费）
2. 把 `llm.vllm.base_url` 指向 `http://192.168.10.243:8000`
   （**注意**：动态配置以数据库为准，升级代码不会自动改已入库的旧值 `http://192.168.10.191:8001`；
   需在管理后台「模型管理 → 本地推理服务」或 system_config 中改）
3. 开启 `llm.vllm.enabled`（默认 false），模型即出现在 `/api/models` 的 vllm 供应商下
4. `qwen3.8:27b` 在 S10 已无实例，选中会 404 —— 已由 `no_179_20261215_disable_vllm_qwen38.py` 删除
   `vllm × qwen3.8:27b` 关联下架（`model` 记录与 `ollama × qwen3.8:27b` 关联保留）；
   代码默认档位目录同步摘除该条目，避免后台「还原默认档位」把已下架模型重新挂回来

### 计费

与既有本地模型一致（1 点算力 = 0.04 元）：输入 200,000 / 输出 10,000 / 缓存读 100,000 token 每点。

## 前置要求

1. 安装 vLLM（需 GPU 环境，CUDA）：

```bash
pip install vllm
```

2. 准备模型权重：从 HuggingFace 拉取（`Qwen/Qwen3.8-27B`），或指定本地权重目录

3. 显存：27B 全精度约需 54GB+；Q4 量化约 24GB 起步（与 Ollama 版一致）

## 启动 vLLM 服务

### 方式一：vllm serve 命令行

```bash
vllm serve Qwen/Qwen3.8-27B \
  --served-model-name qwen3.8:27b \
  --port 8001 \
  --max-model-len 262144 \
  --gpu-memory-utilization 0.9 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
```

**关键参数说明**：

| 参数 | 说明 |
|------|------|
| `--served-model-name qwen3.8:27b` | **必须**与数据库 `model.model_name` 一致，客户端按此名称请求 |
| `--port 8001` | 主服务默认端口为 8000（`server.port`），vLLM 必须错开，勿用 8000 |
| `--max-model-len 262144` | 对齐模型原生 256K 上下文 |
| `--enable-auto-tool-choice` + `--tool-call-parser qwen3_coder` | **必须**，剧本智能体依赖 Tool Calling |
| `--reasoning-parser qwen3` | **必须**，将 Qwen3 思考内容解析到 `reasoning_content` 字段；缺失时思考内容混入正文，可能耗尽输出 token 预算 |
| `--gpu-memory-utilization` | 按显存余量调整（默认 0.9） |

### 方式二：docker

```bash
docker run --gpus all -p 8001:8000 \
  -v /path/to/models:/models \
  vllm/vllm-openai:latest \
  /models/Qwen3.8-27B \
  --served-model-name qwen3.8:27b \
  --max-model-len 262144 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
```

容器内端口固定为 8000，宿主机侧映射到 8001。

### 健康检查

```bash
curl http://localhost:8001/v1/models
# 应返回 {"data":[{"id":"qwen3.8:27b", ...}]}
```

## 配置步骤

### 1. 启用 vLLM

在 `config.yml` 中配置：

```yaml
llm:
  vllm:
    enabled: true
    base_url: "http://localhost:8001"
    # 模型参数配置（默认值对齐 Qwen3.8 官方思考模式推荐值）
    temperature: 1.0
    top_p: 0.95
    top_k: 20
    min_p: 0.0
    presence_penalty: 0.0
    repetition_penalty: 1.0
    enable_thinking: true
```

或在管理后台的「快速配置」中启用和调整参数：

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `llm.vllm.enabled` | 是否启用 | `false` |
| `llm.vllm.base_url` | vLLM 服务地址 | `http://192.168.10.243:8000`（jeffS10 Qwen4） |
| `llm.vllm.temperature` | 温度参数 (0.0-2.0) | `1.0` |
| `llm.vllm.top_p` | 核采样概率 (0.0-1.0) | `0.95` |
| `llm.vllm.top_k` | Top-K 采样 | `20` |
| `llm.vllm.min_p` | 最小概率阈值 | `0.0` |
| `llm.vllm.presence_penalty` | 存在惩罚 | `0.0` |
| `llm.vllm.repetition_penalty` | 重复惩罚 | `1.0` |
| `llm.vllm.enable_thinking` | 是否启用思维链 | `true` |

### 2. 数据库（已由迁移自动完成）

`alembic/versions/20260825_add_vllm_qwen38_27b.py` 已写入：

- `vendor` 表：`vllm` 供应商
- `vendor_model` 表：`vllm` × `qwen3.8:27b` 计费阈值（input=200000 / out=10000 / cache=100000，与 Ollama 同名模型一致）
- `model` 表：`qwen3.8:27b` 记录由 `20260822_add_ollama_qwen38_27b.py` 写入，两个供应商共用，**无需重复插入**

`alembic/versions/no_178_20261215_add_qwen4_35b_a3b.py` 追加：

- `model` 表：`qwen4-35b-a3b`（262144 上下文 / 131072 最大输出，工具 + 思考 + 视觉）
- `vendor_model` 表：`vllm` × `qwen4-35b-a3b` 计费阈值（input=200000 / out=10000 / cache=100000）
- 默认档位同步登记在 `config/default_vendor_model_billing.py`（后台「还原默认档位」用）

`alembic/versions/no_179_20261215_disable_vllm_qwen38.py` 停用历史关联：

- 删除 `vendor_model` 表中 `vllm` × `qwen3.8:27b` 关联（模型从 `/api/models` 下架，选中不再 404）
- 保留 `model` 记录与 `ollama` × `qwen3.8:27b` 关联（Ollama 侧仍在用）
- `config/default_vendor_model_billing.py` 同步摘除该 (vendor, model) 默认档位，防止「还原默认档位」重建关联

升级数据库：`alembic upgrade head`

## 系统已接入的模型

| 模型 | 上下文窗口 | 最大输出 | 能力 | 备注 |
|------|-----------|---------|------|------|
| `qwen4-35b-a3b` | 262,144（jeffS10 max_model_len） | 131,072 | 工具 / 思考 / 视觉 | 请求名映射为 `Qwen4-35B-A3B-NVFP4`，思考走顶层 `reasoning_effort` |
| `qwen3.8:27b` | 262,144（原生，可扩至 1M） | 131,072 | 工具 / 思考 / 视觉 | 历史模型，S10 实例已下线；vllm 关联已由 `no_179` 下架（ollama 侧保留） |

`qwen3.8:27b` 官方推荐采样（[HuggingFace Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B)）：

| 模式 | temperature | top_p | top_k | min_p | presence_penalty | repetition_penalty |
|------|-------------|-------|-------|-------|------------------|--------------------|
| 思考模式（系统默认） | 1.0 | 0.95 | 20 | 0.0 | 0.0 | 1.0 |
| Instruct / 非思考 | 0.7 | 0.80 | 20 | 0.0 | 1.5 | 1.0 |

客户端通过 `extra_body.chat_template_kwargs.enable_thinking` 下发思考开关（Qwen3 官方 chat template 原生支持），思考内容从响应 `reasoning_content` 字段提取。思考开启时还会下发 `reasoning_effort`（low/medium/xhigh，Qwen 官方模型卡参数名），由前端思考强度 `thinking_effort` 映射而来（前端 "high" 映射为 "xhigh"）。

## 计费说明

与 Ollama 同名模型阈值一致（1 点算力 = 0.04 元）：

- 输入：200,000 token / 点
- 输出：10,000 token / 点
- 缓存读：100,000 token / 点（vLLM 开启 prefix caching 时，缓存命中量从 `usage.prompt_tokens_details.cached_tokens` 提取并计入）

## 注意事项

1. **端口冲突**：主服务默认监听 8000，vLLM 必须使用其他端口（推荐 8001）
2. **served-model-name**：启动 vLLM 时必须设置 `--served-model-name qwen3.8:27b`，否则模型名与数据库不一致导致 404
3. **Tool Calling**：必须启用 `--enable-auto-tool-choice --tool-call-parser qwen3_coder`，否则剧本智能体的工具调用会失败
4. **思考模式解析**：必须启用 `--reasoning-parser qwen3`，否则思考内容混入正文，既污染结果又可能耗尽输出 token 预算
5. **显存要求**：27B 模型 Q4 量化约需 24GB 显存起步；与 Ollama 同时部署时注意显存分配
6. **缓存命中计费**：vLLM 默认开启 prefix caching，长会话缓存命中可显著降低成本
7. **Qwen4 思考参数**：只接受 `none`/`low`/`high`/`xhigh`，`medium`/`off` 会 400；关闭思考必须下发 `none`（见上文 Qwen4 一节）
8. **Qwen4 思考字段**：响应在 `message.reasoning`，客户端统一回填 `reasoning_content`；若自行拼装响应解析需注意字段名差异

## 故障排查

### 模型不显示在列表中

1. 检查 `llm.vllm.enabled` 是否为 `true`
2. 检查 `vendor` 表是否有 `vendor_name='vllm'` 记录（迁移是否执行）
3. 检查 `vendor_model` 表是否有 vllm × `qwen3.8:27b` 关联
4. 检查 `model` 表 `qwen3.8:27b` 的 `supports_tools` 是否为 `1`

### 调用失败（connection error）

1. 确认 vLLM 服务正在运行：`curl http://localhost:8001/v1/models`
2. 检查 `llm.vllm.base_url` 配置是否正确（含端口）
3. 查看日志文件 `logs/llm_api.log` 获取详细错误信息

### 调用返回 404 model not found

`--served-model-name` 与数据库 `model_name` 不一致，重启 vLLM 并修正参数

## 路由与 vendor_id（2026-09-04 修复）

本地模型（vLLM/Ollama）在系统中的模型 ID 为 `vllm:qwen3.8:27b` 这种 `vendor:模型名` 显式前缀格式。路由规则：

1. **会话切换模型时 vendor_id 随链路保存**：前端 `changeModel()` 在 `POST /api/session/{id}/model` 中携带 `vendor_id`；`chat_sessions` 表新增 `vendor_id` 列持久化（迁移 `no_126_20260904_add_vendor_id_to_chat_sessions`），`ChatSession.set_model()` 同步更新运行中 PM Agent 的 `_vendor_id`，下一轮 PM 循环即生效。
2. **PM 循环路由**：`pm_agent` 中所有以 `self.model` 发起的 LLM 调用使用 `getattr(self, '_vendor_id', None) or task.vendor_id`，保证模型字符串与供应商同源。
3. **工厂防御层**：`llm/llm_client_factory.py` 的 `get_client` 中，`vllm:`/`ollama:` 显式前缀优先于 `vendor_id` 路由；若 `vendor_id` 解析出的供应商与前缀冲突，记录 warning 并按前缀路由。云端模型（如 zjt_api 的 `qwen3.5-plus`）仍是 `vendor_id` 优先，不受此前缀规则影响。
4. **任务创建兜底**：`create_agent_task` 在 `vendor_id` 为默认值 1 时，优先使用会话保存的 `vendor_id`，其次才用 `vendor_model` 表反查（反查为 `LIMIT 1` 且关联可能缺失，不可靠）。

历史事故参见 `docs/backend/incidents/2026-09-04-session-vendor-id.md`。

## 拆分链路 model_id 归一化（2026-09-06 修复）

`/api/models` 下发的本地服务模型对象中，`id` 是 `vllm:qwen3.8:27b` 复合串（供工厂按前缀路由），数值库 ID 在同对象的 `model_id` 字段。历史版本剧本节点把复合串当 `model_id` 提交，后端 `int()` 转换抛 `ValueError`，拆分接口整体 500。修复分三层：

1. **前端（根治）**：`web/js/script_node.js` 的 `appendSplitOption` 改为数值库 ID 优先（`model.model_id ?? model.id`），且含 `:` 的值不写入 `data-model-id`；工作流重载按 `option.value`（模型名）恢复选择并重写 `splitModelId`，存量复合串会被自动纠正。
2. **后端（兼容存量请求）**：`llm/llm_client_factory.py` 新增 `resolve_composite_model_ref()`，按首个冒号拆分后经 `vendor` / `model` / `vendor_model` 三表查库还原 `(vendor_id, model_db_id)`（任一缺失即返回 `(None, None)`，拒绝猜测）。
3. **归一化收敛（2026-09-08）**：新增 `normalize_model_selection_refs()` 统一 model_id/vendor_id 归一化（vendor 优先级：显式非默认 vendor > 复合串 vendor > 数值模型反查 > 默认值），接入 `/api/parse-script`、故事板发布拆分、`scene_ai_chat` 全部入口；偏好解析等同步路径用 `coerce_model_id_or_none()` 宽容归一（失败返回 None 走默认模型，不抛异常）。
4. **复合串废弃（2026-09-08 治理）**：`/api/models` 的 `id` 字段对全部供应商（含 Ollama/vLLM）统一为数值库 ID 字符串，不再生成 `vendor:模型名` 复合串——工厂已支持 vendor_id 优先路由（`get_client` 的 vendor_id → vendor_name → 客户端类路径），前缀匹配降级为兜底，复合串失去存在理由（且 vendor_name 无唯一索引，复合串自身有歧义隐患）。调用方未传 vendor_id 且模型名无前缀时，`_get_vendor_by_model` 按 `model_name → vendor_model` 查库反查兜底（替代原前缀路由）。存量复合串由 `resolve_composite_model_ref` 读路径继续兼容（命中打 warning 观察清零），`get_client` 的本地前缀防御层保留（兼容旧客户端在途请求）。相关测试：`tests/llm/test_model_id_numeric_routing.py`。
5. **回归测试**：`tests/llm/test_resolve_composite_model_ref.py`。

事故记录参见 `docs/backend/incidents/2026-09-06-script-split-composite-model-id.md`。

## 相关文件

| 文件 | 说明 |
|------|------|
| `llm/vllm_client.py` | vLLM 客户端实现 |
| `llm/llm_client_factory.py` | LLM 客户端工厂（含本地服务前缀路由） |
| `config/constant.py` | `LLMVendor.VLLM` / `LLMModel.VLLM_QWEN_3_8_27B` 常量 |
| `config/default_configs.py` | vLLM 热更新配置定义 |
| `config/default_vendor_model_billing.py` | vLLM 默认计费阈值 |
| `alembic/versions/20260825_add_vllm_qwen38_27b.py` | vLLM 供应商与计费迁移 |
| `alembic/versions/no_178_20261215_add_qwen4_35b_a3b.py` | Qwen4-35B-A3B 模型与计费迁移 |
| `alembic/versions/no_179_20261215_disable_vllm_qwen38.py` | 停用 vllm × qwen3.8:27b 关联（S10 已换 Qwen4） |
| `tests/llm/test_vllm_qwen4.py` | Qwen4 适配回归测试（模型名映射 / 思考档位 / reasoning 字段） |
| `docs/backend/ollama_local_model.md` | Ollama 本地模型文档（对照参考） |
| `docs/ci/ai_code_review.md` | MR 流水线代码审查（走 jeffS7:4000 路由器，不读 `llm.vllm.base_url`） |

## CI 代码审查用的生产集群

MR Pipeline 的 `ai_code_review` 不读 `llm.vllm.base_url`。它调用 jeffS7 会话路由器 `http://192.168.10.112:4000`，由路由器分流到 jeffS7 `192.168.10.112:8000` 与 jeffS10 `192.168.10.243:8000`，模型名 `qwen3.8:27b`。失败不阻塞合并。细节见 [ci/ai_code_review.md](../ci/ai_code_review.md)。
