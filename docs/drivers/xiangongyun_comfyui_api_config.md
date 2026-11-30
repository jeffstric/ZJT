# 仙宫云自托管 ComfyUI 接入配置

## 概述

仙宫云（xiangongyun.com）是按秒计费的 GPU 算力租赁平台。与 AutoDL.Art 的「托管工作流 API」不同，本项目对仙宫云采用**自托管 ComfyUI 实例池**模式：预装全套环境的实例（ComfyUI 0.43.2 + MiniMax H3 模型 + 节点包）作为池成员，驱动通过 ComfyUI 原生 API（`/upload/image`、`/prompt`、`/history`、`/view`）直接提交工作流。

**核心优势**：出片成本约为 AutoDL.Art API 的 54%（实测 124 帧/640×1152 全片 313.55s ≈ ¥0.0268/视频秒 vs autodl 768p ¥0.05/秒），且支持 AutoDL 参考生系没有的**首帧锁定**（prompt 关键帧声明 + ref_image_0，2026-11-12 v2 实测第 0 帧与输入图几乎像素级一致）。

**生命周期约定**：`xiangongyun.instance_uuid` 为池成员 0（旧单实例兼容入口），
`xiangongyun.pool.{N}.instance_uuid` 为扩展成员（全池含成员 0 最多 8 台）。调度器
原子分配、按需开机；每台独立空闲 10 分钟自动 `shutdown_release_gpu` 关机停费，
不销毁实例（关机后数据无限保留，随时再开机）。通用池算法与平台接入契约见
[self_hosted_comfyui_instance_pool.md](self_hosted_comfyui_instance_pool.md)。

## API 端点与鉴权

平台管理 API（实例生命周期）：

| 功能 | 方法 | 路径 |
|---|---|---|
| 实例状态 | GET | `{base_url}/open/instance/{uuid}` → `data.status` ∈ running / shutdown / shutdown_backing_up / booting |
| 开机 | POST | `{base_url}/open/instance/boot` body `{"id": uuid}`（gpu_model/gpu_count 省略则沿用关机前型号；**传空字符串会 Validate error**） |
| 关机释放 GPU | POST | `{base_url}/open/instance/shutdown_release_gpu` body `{"id": uuid}`（GPU 停费，磁盘按 ¥0.00003/GB/h 计费，数据保留） |
| 关机保留 GPU | POST | `{base_url}/open/instance/shutdown`（GPU 继续计费，仅重启用） |
| 关机销毁 | POST | `{base_url}/open/instance/shutdown_destroy`（数据全丢，本项目不用） |
| 部署实例 | POST | `{base_url}/open/instance/deploy`（一键开通用，见下文「一键开通」章节；异步：提交即回实例 id，镜像拉取数分钟，部署期间不计费） |

- HOST：`https://api.xiangongyun.com`
- 鉴权：HTTP Header `Authorization: <token>`（裸 token，无 Bearer 前缀）
- Token 获取：登录 www.xiangongyun.com 控制台 → 账号管理 → 访问令牌 → 新增令牌
- 完整 API 文档：https://api-playground.xiangongyun.com （私有镜像 API 只有查/删，创建镜像走实例的 `saveimage`，且**必须先关机**，关机后经历 `shutdown_backing_up` 数据备份期才能操作）

ComfyUI 应用 API（任务执行，实例内自启，无鉴权）：

| 功能 | 方法 | 路径 |
|---|---|---|
| 就绪探测 | GET | `https://{uuid}-8188.container.x-gpu.com/system_stats` |
| 队列检查 | GET | `https://{uuid}-8188.container.x-gpu.com/queue` → `{"queue_running": [], "queue_pending": []}` |
| 素材上传 | POST | `https://{uuid}-8188.container.x-gpu.com/upload/image`（multipart，字段名 `image`，`overwrite=true`，音频同路） |
| 任务提交 | POST | `https://{uuid}-8188.container.x-gpu.com/prompt` body `{"prompt": graph, "client_id": ...}` → `prompt_id` |
| 历史查询 | GET | `https://{uuid}-8188.container.x-gpu.com/history/{prompt_id}`（空 dict = 尚未入历史） |
| 文件下载 | GET | `https://{uuid}-8188.container.x-gpu.com/view?filename=&subfolder=&type=output` |

容器公网地址公式：`https://{uuid}-{port}.container.x-gpu.com`（端口 8188 = ComfyUI）；实例内环境变量 `XGC_INSTANCE_ID`。

## 工作流与镜像

- **镜像**：私有镜像 `fec1c28f-8408-4a4e-bf2a-b943d581a1e6`（70GB）＝ ComfyUI_v0.43.2_纯净版 + KJNodes + rgthree + VideoHelperSuite + sageattention + H3 四模型（ref2va int8 21G / qwen3vl nvfp4 15.7G / video_vae fp16 5.2G / audio_vae fp32 0.6G）
- **工作流图**：`task/visual_drivers/templates/minimax_h3_xiangongyun_ref2v_api.json`（27 节点原生 ref2v 图，源自 RunningHub 工作流「全能参考+首帧+音频｜MiniMax H3声音角色双一致」的去 RunningHub 化转换，2026-11-11 实测）
- **模型再下载**（如需重建环境）：ModelScope `https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/<path>`（实测 324MiB/s，4100Mbps 端口跑满；**不要用 hf-mirror**——夜间限速 + aria2 长任务连接静默死亡）

## 计费

- GPU 按量按秒计费：4090D 24G ¥1.59/时（开机才计费，部署/开机过程不计费）
- 关机释放 GPU 后：磁盘 ¥0.00003/GB/h（约 61GB 已用 ≈ ¥1.6/月），镜像储存 30G 免费、超出同价
- **欠费自动销毁实例（不可恢复）**——注意账户余额
- 收费参考（2026-11-12 实测）：5s/640×1152 单条全流程 ~¥0.14；成本对比 autodl 768p ¥0.25/条

## 智剧通侧配置

| 配置键 | 说明 | 敏感 | 快速配置 |
|---|---|---|---|
| `xiangongyun.api_key` | 开发者 Token（访问令牌页创建） | 是 | 是 |
| `xiangongyun.base_url` | API 基础 URL（默认 https://api.xiangongyun.com） | 否 | 是 |
| `xiangongyun.instance_uuid` | 池成员 0 UUID（旧单实例兼容入口） | 否 | 是 |
| `xiangongyun.pool.strategy` | 实例池分配策略：`least_busy`（默认）或 `round_robin` | 否 | 否 |
| `xiangongyun.pool.{1..7}.instance_uuid` | 池扩展成员 UUID（全池含成员 0 最多 8 台） | 否 | 否 |
| `xiangongyun.pool.{1..7}.note` | 池扩展成员备注（卡型/用途） | 否 | 否 |
| `xiangongyun.idle_shutdown_minutes` | 每台实例独立空闲关机阈值分钟数（默认 10，热更新） | 否 | 否 |
| `xiangongyun.provision.image` | 一键开通部署的镜像 ID（默认 fec1c28f，仅支持参考生/首帧参考） | 否 | 否 |
| `xiangongyun.provision.image_type` | 一键开通镜像类型：`public` / `community` / `private`（默认 community） | 否 | 否 |
| `xiangongyun.provision.gpu_model` | 一键开通 GPU 型号，平台长格式名（默认 NVIDIA GeForce RTX 4090 D） | 否 | 否 |
| `xiangongyun.provision.data_center_id` | 数据中心 ID（默认 1=浙江一区；缺省时平台误报「可用GPU不足」） | 否 | 否 |

涉及文件：`config.example.yml`、`config/default_configs.py`、`config_prod.base.yaml`、`config_dev.base.yml`、`config_unit.base.yml`（**三 base 文件必须同步，否则存量部署 init 导入 0 条**）、`web/js/admin.js`（PROVIDER_DEFINITIONS `xiangongyun_video` 卡，displayOrder 24）、`web/i18n/locales/{zh-CN,en}/admin.json`。新增池槽配置通过 `alembic/versions/no_167_20261123_add_xiangongyun_instance_pool_config.py` 幂等种入；`xiangongyun.provision.*` 四键与 `idle_shutdown_minutes` 同一路径——登记进 `DEFAULT_CONFIGS` 并写进各 base YAML，应用启动时由 `init_default_configs` 按 YAML 值种入（`tests/config/test_xiangongyun_provision_config.py` 守着两边一致），不需要迁移。

配置方式优先使用「管理后台 → 自托管实例池 → 仙宫云」可视化管理页：添加/编辑实例 UUID 与备注、切换策略、查看活跃/熔断/忙碌、重置熔断、从池移除或平台销毁，均无需接触配置键。系统配置搜索 `xiangongyun.` 与本地 config.yml 仅作为兜底。YAML 数字槽位必须写 `"1"` 等字符串。快速配置弹窗仙宫云卡片也提供**「一键开通实例」**入口（粘贴自己的 Token 自动 deploy + 入池，见下节）。

## 一键开通（自助部署并入池，2026-11-23）

admin 快速配置弹窗仙宫云卡片「⚡一键开通实例」：用户粘贴**自己的**仙宫云 Token，系统自动
deploy 配置的镜像（默认公开 H3 镜像 fec1c28f，69.91GB）→ 轮询就绪 → 在实例池中分配最低空槽
（空池写主 `instance_uuid`，非空写 `pool.{N}.instance_uuid`）→ 立即可提交 type 37 任务。
重复 confirm 同一 UUID 幂等完成，不重复占槽。

**费用归属核心**：deploy 必须用用户自己的 token——实例与费用都归用户本人；
禁止用运营方 token 代开（目标机型 / 机房 / 镜像来自 `xiangongyun.provision.*` 配置与
`XGY_PROVISION_*` 常量默认值，都不含任何凭据）。

### 换镜像 / 换机型（后台改配置，不需要改代码）

`deploy_instance` 的机型、机房、镜像、镜像类型读动态配置 `xiangongyun.provision.{gpu_model,
data_center_id,image,image_type}`，热更新；留空或填了非法值（镜像类型不在三个枚举里、机房不是
整数）回落 `config/constant.py` 的 `XGY_PROVISION_*` 默认值，字符串会去掉首尾空格。
卡数 `gpu_count` 固定为常量 `XGY_PROVISION_GPU_COUNT`。后台入口：管理后台 → 系统配置，搜索
`xiangongyun.provision`。

换镜像时注意两点，否则一键开通会直接失败或开出不能用的实例：

- 镜像必须是**终端用户自己的 Token 也能部署的**（社区/公共镜像）。私有镜像只有所有者账号能
  部署，所以自建镜像要先在仙宫云控制台分享为社区镜像，再把 `image_type` 配成 `community`。
- 机型要配得起这个镜像。四工作流镜像 `10dce1bb`（参考生/首帧参考/图生视频/数字人）在默认
  24G 档上跑不了图生视频，且会把实例的 ComfyUI 进程杀掉；要在默认档上用它，需先有图生视频
  的准入保护（见 `docs/video/xiangongyun_h3_workflows.md` 第七节）。

### deploy 契约（playground 文档未展开，以实测为准）

- 端点：`POST {base_url}/open/instance/deploy`，异步——响应用户提交并返回实例 id（秒级），
  镜像拉取数分钟，**部署期间不计费**
- 请求体（默认配置下的取值）：`{"gpu_model": "NVIDIA GeForce RTX 4090 D", "gpu_count": 1,
  "data_center_id": 1, "image": "fec1c28f-...", "image_type": "community",
  "name": "zjt-auto-provision-<YYYYMMDD>"}`
- **`data_center_id` 必传（2026-11-23 实测定位）**：缺省时平台返回误导性
  `"可用GPU不足"`——曾被当成真库存问题挂机两天（544 次 deploy 全被拒）；补上
  dc=1（浙江一区，H3 镜像所在区）立即创建成功。官方 playground 文档
  （api-playground.xiangongyun.com → 部署实例）列明了该参数
- `gpu_model` 白名单（官方文档）：`NVIDIA GeForce RTX 4090` / `4090 D` / `4090 D 48G`
  （其余名字一律"GPU型号暂时不可用"；5090 不在白名单）
- 响应：`{"success": true, "data": {"id": "实例ID"}}`——id 字段已实测确认，管理器仍按
  `id / instance_id / instanceId / uuid` 防御性解析
- 错误：`{"success": false, "code": int, "msg": str}`，可能随 HTTP 200 或 4xx 返回——
  `_parse_platform_error` 从 HTTPError 响应体提取 code/msg 抛 `XiangongyunApiError`
  （RuntimeError 子类，既有 except 兼容）
- 实例部署状态：`GET /open/instance/{id}` → `data.status` 先经历 `deploying`
  （含 `progress` 百分比，镜像拉取）再进 `booting` → `running`

### 时序（前端轮询式状态推进，无服务端后台任务）

```
admin 粘贴 token → POST /api/admin/xiangongyun/provision {token, force?}
  └─ asyncio.to_thread(_xgy_provision_preflight + deploy_instance)
       ├─ 池非空且未 force → 409 {pool_size, max_instances, existing_uuid}（确认新增入池）
       ├─ 池满（8 台）且未 force → 409 pool_full=true（deploy 前拦截，不产生计费实例）
       └─ force 满池：主实例有活跃任务则 409，否则允许替换（旧实例不自动销毁）
前端 15s 轮询 POST /api/admin/xiangongyun/provision/{uuid}/confirm {token, force}
  └─ asyncio.to_thread(probe_provision_status)
       ├─ 非 running → {status, comfy_ready: false}（前端继续轮询；平台抖动降级为未知状态）
       └─ running + ComfyUI /system_stats 200
            └─ 在仙宫云池 DB 命名锁内重新读配置并分配最低空槽：
                 空池 → xiangongyun.instance_uuid
                 非空 → xiangongyun.pool.{N}.instance_uuid
                 满池 force → 仅替换主绑定（主动态检查含池化前无绑定旧任务）
            └─ batch_update_system_configs（api_key + 目标槽；is_sensitive/历史/缓存失效复用批量服务）
            └─ register_provisioned_instance → {done: true, config_key, pool_index, pool_size}
                 （扩展槽只更新 token，不把 UUID 错误回填到主 instance_uuid 表单）
```

- provision/confirm/destroy 的池配置变更、调度器 `acquire_instance` 预留与绑定落库共用
  `services/comfyui_instance_pool_db.py` 的 provider 命名锁，跨 Web Worker/调度进程互斥
- confirm 请求也携带并持久化 force（前端 sessionStorage pending），刷新恢复后不会丢失替换语义

- 规则 1 非阻塞：平台/ComfyUI HTTP 全部 `asyncio.to_thread` 隔离，请求内无 sleep
- 无服务端内存状态：服务重启流程不丢；每次请求只做一步状态推进
- 前端 pending 记录存 sessionStorage（页面刷新恢复续轮询、关标签自动清；**token 不进 localStorage/URL/日志**）
- 无硬超时：预期 5-10 分钟，前端显示已耗时；「停止追踪」仅停 UI 轮询（实例仍会创建完成，
  pending 保留供恢复）；平台状态含 fail/error/destroy/expire 视为终态失败，终止轮询并提示

### 失败文案映射（_translate_xgy_provision_error）

| 平台 msg 关键字 | 用户文案要点 |
|---|---|
| 令牌/token | 访问令牌无效或已过期：控制台 → 账号管理 → 访问令牌 重新生成 |
| 余额/balance | 余额不足：先充值（建议 ≥¥10）后重试 |
| 库存/无货/售罄/资源不足/GPU不足 | 当前 GPU 型号暂时无货：稍后重试或到控制台换卡型 |
| 其他 | 透传平台 msg |

> 2026-11-21 实测：平台 deploy 只认长格式卡名（`NVIDIA GeForce RTX 4090 D` 等，短格式
> `RTX 4090 D` 一律"GPU型号暂时不可用"）；当日 4090 系全线"可用GPU不足"（库存运营态，
> 非代码问题）。实例状态查询返回的 gpu_model 是短格式（`RTX 4090 D`）。

### 实例销毁（一键开通配套，摘池）

- 端点：`POST /api/admin/xiangongyun/provision/{uuid}/destroy`：先获取仙宫云池 DB 命名锁，
  本进程 `suspend_instance` + DB 持久化绑定活跃检查（主槽额外统计池化前无绑定旧任务）；
  通过后调用平台 `POST /open/instance/shutdown_destroy` body `{"id": uuid}`
  （数据全丢、不可恢复），再清除该 UUID 的主槽/全部扩展槽（含 note）并注销运行态。
  任一阶段失败会恢复 suspend 标记。
- 用**当前配置的 api_key**（即实例所属账号 token）调用——与 deploy 同归属口径
- 有活跃任务（含其他调度进程刚预留、绑定已落库的任务）时返回 409，避免在途任务被摘池挂死
- 前端：开通弹窗表单区"销毁当前主实例…"入口（两段确认：第一段进入确认态，
  第二段显式点击"确认销毁"才触发；未绑定主实例时按钮禁用）；扩展槽销毁不覆盖主表单

### 涉及文件与测试

- `config/constant.py` — 池策略/熔断/拥堵及 `XGY_PROVISION_*` 常量
- `task/visual_drivers/comfyui_instance_pool.py` — 通用池基类
- `task/visual_drivers/xiangongyun_instance_manager.py` — 仙宫云平台 hook、
  `deploy_instance` / `probe_provision_status` / `register_provisioned_instance` /
  `destroy_instance`（fork 安全口径同其他公开入口）
- `services/comfyui_instance_pool_db.py` — 跨进程 provider 命名锁
- `api/admin.py` — `POST /xiangongyun/provision`、`POST /xiangongyun/provision/{uuid}/confirm`、
  `POST /xiangongyun/provision/{uuid}/destroy`
- `web/admin.html` / `web/js/admin.js` / `web/css/admin.css` — 开通弹窗（三步进度条）与轮询、
  销毁入口（两段确认）
- `web/i18n/locales/{zh-CN,en}/admin.json` — `xgy_provision_*` / `xgy_destroy_*` 文案（admin 命名空间）
- 测试：`tests/api/test_admin_xgy_provision.py`、`tests/base/test_xiangongyun_instance_manager.py`、
  `tests/base/test_comfyui_instance_pool.py`（实际数量以 `pytest -q` 输出为准）

## 调度与并行（implementation=112 分流）

- `model/tasks.py:list_by_type_and_status` 支持按 `ai_tools.implementation` 过滤/排除；
  原 `generate_video` job 排除 112 且保持 `max_instances=1`，其他供应商节奏不变
- 新增 `generate_video_xgy` job 每 5s 只处理 implementation=112 的提交与轮询，
  `max_instances` 取 scheduler 启动时的去重池大小（至少 1）；存量任务无需迁移
- `implementation=0` 的历史/内部未分配任务仍由原 job 首次选择；若选到 112，后续
  PROCESSING 轮询自动进入 XGY job
- `process_task_with_retry` 增加跨两个 video job 共享的进程内任务认领，重叠 tick
  不会重复下载、转存或重复 release 同一任务

## 状态轮询与判死（2026-11-27，四实现方共用 base 驱动）

背景事故：i2v 落 24G 档 OOM 杀死 ComfyUI 进程（实例仍 running），旧逻辑每轮
`/history` 查询失败后调 `ensure_instance_running` → `_wait_comfyui_ready` 死等 120s →
永远返回 RUNNING「实例短暂不可达」，任务卡到全局 30 次重试上限（数小时），
且同步阻塞拖垮整个 XGY 调度 job。ComfyUI 的 queue 与 history 均为**内存态**，
进程重启即清零——「已提交的 prompt_id 在两处均不存在」即任务必丢的铁证
（出队与写 history 在 `execution.py PromptQueue.task_done` 同锁原子，无竞态窗口）。

现行判定矩阵（`xiangongyun_comfy_base_driver.check_status`）：

| 探测结果 | 判定 |
|---|---|
| history 有条目 `error` | FAILED（既有逻辑） |
| history 有条目未 completed / 在 `/queue`（running/pending） | RUNNING，正常在跑 |
| history 无条目 + `/queue` 也无（连续 `XGY_DEAD_CONFIRM_ROUNDS`=2 轮） | FAILED「生成服务重启，任务已中断」+ `XIANGONGYUN_TASK_LOST_AFTER_RESTART` 告警 |
| `/history` 网关 502/503/504 + 实例 running（连续 2 轮） | FAILED「生成服务异常退出」+ `XIANGONGYUN_COMFYUI_DEAD` 告警（进程死亡不自愈） |
| 网关 5xx + 实例非 running（连续 2 轮） | FAILED「生成实例已关机」+ `XIANGONGYUN_INSTANCE_STOPPED` 告警 |
| 请求超时/建连失败（网络抖动） | RUNNING 温和重试，不判死、不计数 |
| 提交成功后超 `XGY_TASK_MAX_AGE_SECONDS`=1800s 仍未终态 | FAILED「生成超时」+ `XIANGONGYUN_TASK_AGE_TIMEOUT` 告警（未知失败模式兜底） |

- 判死观测计数挂在驱动类级 dict（prompt_id 键），任务确认在跑或进入终态即清零；
  进程重启丢观测 → 退化为温和重试，由全局 `task_queue.max_retry_count` 兜底
- **轮询期不再调 `ensure_instance_running`**：实例 running 时 120s 就绪等待是纯白等
  （ComfyUI 死了不会自愈）；实例关机时在途任务必丢（history 随进程消失），
  拉起也救不回本任务、白烧开机费——开机拉起只发生在提交路径
- 判死 FAILED **不带** `result_uncertain`（任务已确认丢失，非结果未知），
  允许外层换实现方重试，用户更快拿到成片
- 常量统一在 `config/constant.py`：`XGY_DEAD_CONFIRM_ROUNDS`、`XGY_TASK_MAX_AGE_SECONDS`、
  `XGY_QUEUE_POLL_TIMEOUT_SECONDS`
- 测试：`tests/base/test_minimax_h3_xiangongyun_v1_driver.py`「轮询判死」组
  （missing 两轮判死 / 5xx×running 两轮判死 / 5xx×关机判死 / queue 探测失败不判死 /
  超时兜底 / 提交记锚点 / 网络抖动不拉起）

## 已知限制与红线

1. **运行期 ComfyUI 公网无鉴权**：`--enable-cors-header` 启动，实例 running 期间任何人可访问 8188 端口提交任务。空闲 10 分钟自动关机限制了暴露窗口；后续可改用带鉴权的启动命令
2. **24G 显存天花板**：640×1152@124帧 峰值 23.8G 压线；15s/360 帧或 768×1376（1.06MP）必 OOM——实现方已收窄为 4-10s / P480(0.41MP)/P720(0.90MP) 两档。长视频需 48G 卡（¥3.39/时，boot 接口可换卡）
3. **冷启动 ~2.5 分钟**（boot ~90s + ComfyUI 就绪 ~30s + 首次模型加载并入首次生成）
4. **多实例并行**：通用池最多 8 台，least_busy 默认分配；每台空闲计时独立。仅配置一台时保留旧排队行为
5. **调度上限是启动快照**：后台新增/摘除池成员由管理器热读取，但 `generate_video_xgy` 的
   `max_instances` 在 scheduler 重启后才变化
6. **欠费自动销毁**：调度侧应关注账户余额
7. `/usr/bin/shutdown`、boot 接口 `gpu_model/gpu_count` 传空字符串会 Validate error（省略字段即可）

## 后续待办

- [x] 配置层接入（api_key/base_url/instance_uuid/idle_shutdown_minutes + 池成员/策略）
- [x] 驱动 `minimax_h3_reference_xiangongyun_v1`（见 minimax_h3_xiangongyun_v1_driver.md）
- [x] 通用自托管 ComfyUI 实例池与仙宫云 adapter（acquire/release/熔断/看门狗/跨进程锁）
- [x] 独立 `generate_video_xgy` 调度与同一任务防重入
- [x] 真实任务 E2E 验证（2026-11-19 任务 559 全链路出片 + 空闲 10 分 51 秒自动关机）
- [x] 一键开通真实 deploy E2E（2026-11-23：deploy→就绪自动绑定→任务 560 真实出片→GUI 销毁；全程 ¥0.24）
- [x] 一键开通/销毁池化（新增入池、满 8 台拒绝、force 替换主绑定、销毁摘池，含跨进程活跃保护）
- [ ] 两台真实实例并发 E2E（确认费用后执行；验证不同 uuid 并行、failover、独立关机与重启恢复）
- [ ] 长视频/1344×768 在 48G 卡上的显存与时长适配
- [ ] ComfyUI 鉴权启动命令（消除公网暴露窗口）
- [x] 优云智算 CompShare 平台 adapter（2026-11-26 接入：4 hook + SSH 拉起 + 端口自愈 + 一键开通；见 compshare_comfyui_api_config.md）
