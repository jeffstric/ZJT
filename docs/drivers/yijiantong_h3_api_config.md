# 智剧一键通 H3 接入配置（任务式托管 API）

> **服务形态**：智剧一键通是**独立项目**，由第三方供应商按我方契约实现；我方只调用
> 「提交任务 + 查询结果」两个 REST 接口，**不涉及实例池 / 实例生命周期 / ComfyUI 细节**。
> 契约全文见同目录《对外接口文档-智剧一键通H3视频接口.md》（发给供应商的那份）。
>
> **平台区分**：本段配置前缀 `yijiantong.*`，与 `autodl.*`（AutoDL.Art 托管工作流）、
> `autodl_pro.*`（AutoDL.com 容器实例 Pro 自托管）、`api_aggregator.site_0.*`（智剧通API）
> 都是彼此独立的供应商，严禁混用端点与密钥语义。

## 概述

- **驱动**：`task/visual_drivers/minimax_h3_yijiantong_v1_driver.py`（1 个传输基类 + 4 个能力子类）
- **能力与实现方**（ID 151–154，接 Wan3.0 AutoDL 138–150 之后）：

| 实现方 | ID | 挂载任务 | sort | 驱动类 |
|---|---|---|---|---|
| `minimax_h3_reference_yijiantong_v1` | 151 | 37 参考生视频 | 5217 | `MinimaxH3ReferenceYijiantongV1Driver` |
| `minimax_h3_i2v_yijiantong_v1` | 152 | 34 首尾帧 | 5218 | `MinimaxH3I2vYijiantongV1Driver` |
| `minimax_h3_keyframe_ref_yijiantong_v1` | 153 | 37（混合 KFRef/Ref2VA） | 5219 | `MinimaxH3KeyframeRefYijiantongV1Driver` |
| `minimax_h3_character_replace_yijiantong_v1` | 154 | 54 视频人物替换 | 5220 | `MinimaxH3CharReplaceYijiantongV1Driver` |

- **实现方式与 AutoDL Pro 同构**：前三个能力用多重继承复用仙宫云子类的素材钩子
  （`_prepare_materials` / `validate_input_compatibility` / 时长钳制 / 宽高表），只换传输层；
  人物替换无自托管模板可复用，按 AutoDL.Art `minimax_h3_zm_titim` 的槽位语义独立实现。
  与 AutoDL Pro 的唯一差异：AutoDL Pro 走「实例池 + ComfyUI 原生 API」，本驱动走任务式 REST，
  因此**不进** `SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS`、不接「自托管实例池」页面，任务走普通视频队列。

## API 契约摘要

| 操作 | 方法 | URL | 说明 |
|---|---|---|---|
| 提交 | POST | `{base}/v1/h3/tasks` | 头 `Authorization: Bearer <key>` + `Idempotency-Key: zjt-<ai_tool.id>`；成功返回 `data.task_id` |
| 查询 | GET | `{base}/v1/h3/tasks/{task_id}` | `data.status` ∈ QUEUED/RUNNING/SUCCEEDED/FAILED/CANCELED；成功取 `data.video_url` |

- 素材一律转公网 URL（`compress_and_upload_image_sync` / `upload_media_to_cdn_sync`，七牛 CDN）。
- 成片 URL 短时效：`SUCCEEDED` 后返回 `result_url`，由既有 `download_queue` 立即下载转存。
- 错误分类：400/401/403/404/409/422 → USER 不重试；429 → 拥堵回队（`UPSTREAM_CONGESTED`，**同一实现方**稍后重试）；
  5xx / 网络超时 → 提交可重试（幂等键保证不重复建单）、查询保持 RUNNING；响应格式异常 → SYSTEM + Sentry。
- **409 队列满**（网关 `code=40902`，排队中+运行中达上限）：按「明确提交失败」处理 → 企业版 `before_finish`
  **切换下一个实现方**（不是重试本实现方）；社区版直接失败 + 退费。
- 绝对时限：提交成功后记录锚点，超过 `YIJIANTONG_TASK_MAX_AGE_SECONDS`（1800s）判 FAILED。
- 提示词变体分派：`minimax_h3_keyframe_ref_yijiantong_v1` 已登记
  `h3_prompt_optimize_util._HYBRID_KEYFRAME_REF_IMPLEMENTATIONS`（点名首尾帧 → KFRef，否则 Ref2VA）。

## 智剧通侧配置

配置键（`config/default_configs.py` + `config.example.yml` + 三份 base 已同步）：

| 键 | 说明 | 默认 | 快速配置卡片 |
|---|---|---|---|
| `yijiantong.api_key` | 智剧一键通 API Key（is_sensitive，热更新） | — | ✅ 唯一暴露字段 |
| `yijiantong.base_url` | 服务基础 URL（**自建网关**，内网 `http://192.168.10.142:8090`） | 空 | ❌ 不暴露（仅配置文件 /「系统配置」） |

**base_url 不设兜底域名**：留空时驱动在提交阶段返回明确错误（`error_type=USER`、`retry=False`），
避免静默打到错误地址。实现方可见性门控只依赖 `required_config_keys=['yijiantong.api_key']`，
因此**只填密钥即可在「实现方管理」看到条目**。密钥必须与网关 `deploy/yijiantong-gateway.env`
的 `YJT_API_KEYS` 一致，否则提交 401。

配置方式：管理后台「快速配置 → 智剧一键通」填密钥；base_url 走本地 `config.yml`
或后台「系统配置」搜索 `yijiantong.base_url`。**注意按 env 分别配置**（后端用 `comfyui_env`，
未设默认 `dev`；本地 `start.bat` 默认 `prod`）。

### 算力口径（沿用 AutoDL）

| 能力 | 算力表 | 480P 倍率 | 时长档 | 分辨率档 |
|---|---|---|---|---|
| 参考生 / 首尾帧 / 首帧参考 | `MINIMAX_H3_AUTODL_768P_COMPUTING_POWER` | `MINIMAX_H3_AUTODL_480P_PRICE_MULTIPLIER`(0.8) | 4–10s | P480 / P720 |
| 视频人物替换 | `VIDEO_CHARACTER_REPLACE_COMPUTING_POWER` | — | 5–25s | 仅 P720 |

DB `implementation_power_config` 可覆盖；供应商真实成本出来后在此调整。

## 涉及文件

| 文件 | 改动 |
|---|---|
| `config/unified_config.py` | `TaskProvider.YIJIANTONG`；4 个 `DriverImplementation` / `DriverImplementationId`(151–154) / `IMPLEMENTATION_TO_ID`；4 个 `ImplementationConfig`；任务 34 / 37 / 54 挂载 |
| `config/constant.py` | `DRIVER_IMPLEMENTATION_MAPPING` 追加（漏改则管理页不显示）；`YIJIANTONG_*` 常量段（路径/超时/绝对时限/槽位上限/人物替换分辨率） |
| `task/pipeline_drivers/h3_prompt_optimize_util.py` | `_HYBRID_KEYFRAME_REF_IMPLEMENTATIONS` 登记 kfref 实现方 |
| `task/visual_drivers/minimax_h3_yijiantong_v1_driver.py` | 新增驱动（基类 + 4 子类） |
| `task/visual_drivers/driver_factory.py` | try/except 注册 4 个驱动 |
| `config/default_configs.py` | `yijiantong.api_key`（敏感 + 快速配置）、`yijiantong.base_url`（可编辑、非快速配置） |
| `config.example.yml` / `config_prod.base.yaml` / `config_dev.base.yml` / `config_unit.base.yml` | `yijiantong` 配置段（四文件同步） |
| `alembic/versions/no_182_20261217_add_yijiantong_config.py` | 幂等种入两个配置键（挂在 `20261215_disable_vllm_qwen38` 之后） |
| `web/js/admin.js` + `web/i18n/locales/{zh-CN,en}/admin.json` | 快速配置卡片（仅密钥）+ 文案 |
| `tests/base/test_yijiantong_drivers.py` / `tests/config/test_yijiantong_config.py` | 驱动与配置层测试 |
| `tests/base/test_autodl_pro_drivers.py` / `tests/config/test_h3_kfr_implementation_config.py` | 回归同步：智剧一键通接在 AutoDL Pro 之后成为新的重试链末端 |

## 已知限制与红线

1. **服务端是我方自建网关**（2026-12-17 起，jeffNas1:8090，GitLab `aigc/yijiantong`）：
   base_url / api_key 留空时任务会在提交阶段明确失败（不产生费用），所以上线前必须按 env 配好。
2. **排序**：`sort_order` 小的优先，`0` 就是最高优先级（曾因 `or 999999` 把 0 当未设置排到最后，
   已修 `40fa02a0`，**需重启后端生效**）；代码默认 5217–5220 仍在各组末尾。
3. **幂等**：`Idempotency-Key` 由网关侧去重（同键同体返回同一 `task_id`、同键异体 409），
   提交超时后我方重试不会重复建单（验收用例 #8）。
4. **成片 URL**：网关返回七牛 CDN 私有桶**签名地址（24h）**，我方 `SUCCEEDED` 后立即下载转存。
5. **密钥是敏感凭据**：is_sensitive 存储、日志脱敏、不进 URL；仅「快速配置」暴露该字段。
6. **轮询不判死**：429 / 404 / 5xx / 网络异常一律保持 RUNNING，由 1800s 绝对时限兜底终态。
7. **网络异常必须捕内置异常**：基类 `BaseVideoDriver._request` 会把 requests 的超时/连接异常转成
   **内置** `TimeoutError` / `ConnectionError` 再抛；驱动若只捕 `requests.exceptions.*` 永远匹配不上，
   会落到外层 `except` —— 提交变 SYSTEM + 不重试、查询直接判死退款。提交/查询两处统一用
   `_NETWORK_ERRORS`（内置 + requests 两类都捕），并由两条走真实转换链路的单测兜底
   （`test_*_after_base_conversion_*`）。
8. **不收参考视频**：契约只有参考图/音频槽（ref2v）与首/尾帧槽（i2v），所以这两个子类**有意覆盖**
   `validate_input_compatibility` 叠加「带参考视频 → 不兼容」（先 `super()` 走仙宫云钩子，不遮蔽它的校验）；
   kfref 的仙宫云钩子本来就拒视频，保持零复制。覆盖后带视频的任务不会再被路由到本实现方
   （否则网关会 400 拒、或视频被静默丢弃）。

## 后续待办

- [x] 配置键注册（default_configs + example + 三 base + alembic 迁移）
- [x] 驱动实现（4 能力）+ 工厂注册 + 提示词变体登记
- [x] 管理后台卡片（仅密钥）+ 中英文案
- [x] 单测（驱动 34 例 + 配置 8 例）与回归同步
- [x] 对外接口文档（`docs/drivers/`；已按 32 倍数 / 帧栅格 + `duration_actual` / 409 队列满修订）
- [x] 自建网关交付（jeffNas1:8090，GitLab `aigc/yijiantong`）
- [ ] 按 env 填 `yijiantong.base_url` / `api_key`（本地 prod env 已填；生产库需单独配）
- [ ] 按接口文档 §9 逐条验收（清单见网关仓库 `docs/acceptance_checklist.md`）
- [ ] 按真实成本校准算力档位（`implementation_power`）
- [ ] 评估是否上调 sort_order（i2v 本地已设 0；其余实现方仍在末尾）
