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
| `minimax_h3_keyframe_ref_yijiantong_v1` | 153 | 37（混合 KFRef/Ref2VA；**`enabled=False` 硬禁用**） | 5219 | `MinimaxH3KeyframeRefYijiantongV1Driver` |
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
- **153 代码级硬禁用（2026-12-23）**：上游网关本期未实现 `keyframe_reference`（按契约返 `422 / 42202`），
  且该驱动当前无条件下发 `capability=keyframe_reference`（含 `Ref2VA` 变体），上线即必败。
  故将 `ImplementationConfig.enabled` 设为 `False`（不可被 DB 覆盖），前端可选列表与用户偏好均不再返回；
  驱动与静态挂载保留，供历史行解析与后续上游交付后恢复。

## 智剧通侧配置

配置键（`config/default_configs.py` + `config.example.yml` + 三份 base 已同步）：

| 键 | 说明 | 默认 | 快速配置卡片 |
|---|---|---|---|
| `yijiantong.api_key` | 智剧一键通 API Key（is_sensitive，热更新） | — | ✅ 唯一暴露字段 |
| `yijiantong.base_url` | 服务基础 URL（**自建网关**，内网 `http://192.168.10.142:8090`） | 空 | ❌ 不暴露（仅配置文件 /「系统配置」） |
| `yijiantong.realism_lora_strength` | H3 参考生「去油腻 LoRA」强度（float；`0` = 关闭，建议 `0.6`，上限 `1.0` 超出钳制） | `0.6`（`config_unit` 为 `0`） | ❌ 不暴露（「系统配置」可改） |

**base_url 不设兜底域名**：留空时驱动在提交阶段返回明确错误（`error_type=USER`、`retry=False`），
避免静默打到错误地址。实现方可见性门控只依赖 `required_config_keys=['yijiantong.api_key']`，
因此**只填密钥即可在「实现方管理」看到条目**。密钥必须与网关 `deploy/yijiantong-gateway.env`
的 `YJT_API_KEYS` 一致，否则提交 401。

配置方式：管理后台「快速配置 → 智剧一键通」填密钥；base_url 走本地 `config.yml`
或后台「系统配置」搜索 `yijiantong.base_url`。**注意按 env 分别配置**（后端用 `comfyui_env`，
未设默认 `dev`；本地 `start.bat` 默认 `prod`）。

### 去油腻 LoRA（`yijiantong.realism_lora_strength`，2026-12-18）

- **是什么**：`fal/MiniMax-H3-Realism-People-LoRA`，压掉皮肤油光 / 蜡感、增强毛孔与发丝纹理；
  实测零耗时开销（720p/4s/14 步：不带 167s vs 带 0.6 167s）。选型与双机实测见
  `G:/code/system_config/runbooks/h3-degrease-lora-20261218.md`。
- **怎么生效**：驱动在 `build_create_request` 里按**每次提交**读该键（吃 TTL 热更新），
  `> 0` 时在请求体追加契约字段 `realism_lora_strength`；`0` / 空 / 非法 = 关闭（不下发该字段），
  `> 1.0` 钳制为 `1.0` 并告警。LoRA 节点（`LoraLoaderModelOnly`）与触发词（`r34l1sm`）**由网关拼接**，
  平台侧不碰 ComfyUI 图。
- **只对参考生生效**：契约仅 `reference_to_video` 支持该字段（`YIJIANTONG_REALISM_LORA_CAPABILITIES`），
  首尾帧 / 首帧参考混合 / 人物替换即使配置了强度也**不下发、也不读配置**（带了网关会 400）。
- **强度档位**：`0.6` 身份保持最好（人物参考默认档）；`1.0` 质感最强，但脸型略收窄、镜头更偏爱推近特写。
- **未加迁移、未种 DB 行**：取值靠 YAML 兜底直接生效（`config_{env}.base` 与本地 `config_{env}.yml` 深合并，
  本地可覆盖）。想在后台「系统配置」里调，需先点一次「初始化配置」生成该键的 DB 行
  （`GET /api/admin/config` 列表只读 DB）；或直接在 `config.yml` 的 `yijiantong` 段写 `realism_lora_strength`。
- **发布顺序（硬要求）**：网关先升级、平台后开启。旧网关不认该字段会返 `400`，平台先上会让一键通参考生任务
  直接 USER 失败。要临时关掉：把该键设为 `0`。

### 首帧锚定观察（2026-12-18 实测，与 LoRA 无关的既有现象）

冒烟时有一条带 LoRA 的成片**第 0 帧就是大特写**、偏离参考首帧构图（参考图是中景），而生产提示词是锁首帧的
（`<Picture 1> is the EXACT starting key frame at 0.00 seconds.`）。为判定是不是 LoRA 的副作用，用网关同款组图
（14 步、同提示词、同参考图）做了**同 seed 只切 LoRA** 的对照：

| seed | 不带 LoRA 第 0 帧 | 带 0.6 第 0 帧 |
|---|---|---|
| 7955145094457875239 | 锚定参考构图（中景） | 锚定，构图与不带**完全一致** |
| 20261218 | **特写（未锚定）** | **特写（未锚定）**，构图与不带**完全一致** |
| 2787914248297870729 | **特写（未锚定）** | **特写（未锚定）**（冒烟 B2，经网关跑） |
| 2394413791574363199 | 锚定（冒烟 B1，经网关跑） | 锚定，构图与不带一致 |

结论：
- **LoRA 不改变首帧**：4 个 seed 的同 seed 对照全部一致——带 / 不带 LoRA 的第 0 帧构图相同，差异只在皮肤纹理
  （带的一侧毛孔、瑕疵明显更多）。
- **首帧是否锚定由 seed 决定，不带 LoRA 也会出现「首帧即特写」**（本组 4 个 seed：2 锚定 / 2 特写）。根因是 ref2v 为
  条件生成（参考图编码后由模型重绘，非像素直通，见网关验收清单 #15 注 ①），属管线既有行为，不是本次引入；
  对首帧连续性要求高的镜头需要另行处理（如首帧相似度校验 + 换 seed 重试），不在本次范围。
- **推近特写不是 LoRA 独有**：带 / 不带 LoRA 到 2 秒左右都推成特写（提示词本身写的就是 medium close-up），
  A 组两条在 0.5 秒时都还保持参考构图。runbook 记录的「LoRA 镜头更偏爱推近」在本次同 seed 对照的样本里
  没有表现出可分辨的差异。
- 样本量：4 个 seed × 带 / 不带各 1 条，仅作定性结论；灰度期（dev2）建议抽几条真实任务复核首帧。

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

**去油腻 LoRA 追加（2026-12-18，无迁移、无表结构变更）**

| 文件 | 改动 |
|---|---|
| `config/constant.py` | `YIJIANTONG_REALISM_LORA_FIELD` / `_CAPABILITIES` / `_STRENGTH_MAX` |
| `task/visual_drivers/minimax_h3_yijiantong_v1_driver.py` | 基类 `_resolve_realism_lora_strength` / `_apply_realism_lora`；`build_create_request` 在 `_build_payload` 之后统一追加（四个子类零复制）；提交日志带 `realism_lora=` |
| `config/default_configs.py` + `config.example.yml` / `config_prod.base.yaml` / `config_dev.base.yml` / `config_unit.base.yml` | `yijiantong.realism_lora_strength`（float；运行环境默认 `0.6`，单测 `0`） |
| `docs/drivers/对外接口文档-智剧一键通H3视频接口.md` | 契约新增选填字段 `realism_lora_strength`（§3 / §3.2 / §9 #14–17 / §10.4 变更记录） |
| `tests/base/test_yijiantong_drivers.py` / `tests/config/test_yijiantong_config.py` | 驱动 19 例（带 / 关闭 / 钳制 / 非法值 / 其它能力不下发且不读配置 / 契约字段名钉死）+ 配置 2 例 |
| 网关 `aigc/yijiantong`（`app/validation.py` / `graph.py` / `worker.py` / `main.py`） | 字段校验、`LoraLoaderModelOnly` 拼接（节点 9200）、触发词前缀、LoRA 预检、启动自检、日志 |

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
9. **去油腻 LoRA 的四条硬约束**：
   ① **发布顺序**：网关先升级、平台后开启（旧网关对未知字段返 `400` → 任务 USER 失败不重试）；
   ② **只对 `reference_to_video` 下发**，其它能力带了会被网关 `400`，所以驱动按
   `YIJIANTONG_REALISM_LORA_CAPABILITIES` 白名单下发，扩到首尾帧必须先让网关支持、再改该常量与契约；
   ③ **强度参与网关的幂等请求体哈希**：任务重试窗口内改强度 → 同键异体 `409`，被我方当作
   「队列满 / 明确失败」处理（企业版切下一个实现方）。避免在有在途任务时调强度；
   ④ 该配置键**未随迁移种入 DB 行**（develop 迁移图当前双头，本次不新增迁移），靠 YAML 兜底生效，
   后台「系统配置」里看不到就先点一次「初始化配置」。

## 后续待办

- [x] 配置键注册（default_configs + example + 三 base + alembic 迁移）
- [x] 驱动实现（4 能力）+ 工厂注册 + 提示词变体登记
- [x] 管理后台卡片（仅密钥）+ 中英文案
- [x] 单测（驱动 34 例 + 配置 8 例）与回归同步
- [x] 对外接口文档（`docs/drivers/`；已按 32 倍数 / 帧栅格 + `duration_actual` / 409 队列满修订）
- [x] 自建网关交付（jeffNas1:8090，GitLab `aigc/yijiantong`）
- [ ] 按 env 填 `yijiantong.base_url` / `api_key`（本地 prod env 已填；生产库需单独配）
- [x] 去油腻 LoRA：网关侧字段校验 + 拼接 + 预检（jeffNas1 已上线重启）与平台侧透传 + 配置键 + 用例 + 契约文档
- [ ] 去油腻 LoRA 灰度观察：dev2 → 生产，抽帧看鼻梁 / 额头高光与**首帧锚定**（见下方「首帧锚定观察」）
- [ ] 按接口文档 §9 逐条验收（清单见网关仓库 `docs/acceptance_checklist.md`）
- [ ] 按真实成本校准算力档位（`implementation_power`）
- [ ] 评估是否上调 sort_order（i2v 本地已设 0；其余实现方仍在末尾）
