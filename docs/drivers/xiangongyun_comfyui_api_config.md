# 仙宫云自托管 ComfyUI 接入配置

## 概述

仙宫云（xiangongyun.com）是按秒计费的 GPU 算力租赁平台。与 AutoDL.Art 的「托管工作流 API」不同，本项目对仙宫云采用**自托管 ComfyUI** 模式：租用固定实例、预装全套环境（ComfyUI 0.43.2 + MiniMax H3 模型 + 节点包），驱动通过 ComfyUI 原生 API（`/upload/image`、`/prompt`、`/history`、`/view`）直接提交工作流。

**核心优势**：出片成本约为 AutoDL.Art API 的 54%（实测 124 帧/640×1152 全片 313.55s ≈ ¥0.0268/视频秒 vs autodl 768p ¥0.05/秒），且支持 AutoDL 参考生系没有的**首帧锁定**（prompt 关键帧声明 + ref_image_0，2026-11-12 v2 实测第 0 帧与输入图几乎像素级一致）。

**生命周期约定**：固定实例模式——`xiangongyun.instance_uuid` 指向常驻实例，驱动按需开机、空闲 10 分钟自动 `shutdown_release_gpu` 关机停费，**不销毁实例**（关机后数据无限保留，随时再开机）。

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
| `xiangongyun.instance_uuid` | 固定实例 UUID | 否 | 是 |
| `xiangongyun.idle_shutdown_minutes` | 空闲关机阈值分钟数（默认 10，热更新） | 否 | 否 |

涉及文件：`config.example.yml`、`config/default_configs.py`、`config_prod.base.yaml`、`config_dev.base.yml`、`config_unit.base.yml`（**三 base 文件必须同步，否则存量部署 init 导入 0 条**）、`web/js/admin.js`（PROVIDER_DEFINITIONS `xiangongyun_video` 卡，displayOrder 24）、`web/i18n/locales/{zh-CN,en}/admin.json`。

配置方式三选一：管理后台快速配置弹窗 / 后台 system_config 搜索 `xiangongyun.` / 本地 config.yml。此外快速配置弹窗仙宫云卡片提供**「一键开通实例」**入口（粘贴自己的 Token 自动 deploy + 自动绑定，见下节）。

## 一键开通（自助部署，2026-11-21）

admin 快速配置弹窗仙宫云卡片「⚡一键开通实例」：用户粘贴**自己的**仙宫云 Token，系统自动
deploy 公开 H3 镜像（fec1c28f，69.91GB）→ 轮询就绪 → 自动写入 `xiangongyun.api_key` +
`xiangongyun.instance_uuid` 两键配置 → 立即可提交 type 37 任务。新用户全程无需手动开实例。

**费用归属核心**：deploy 必须用用户自己的 token——实例与费用都归用户本人；
禁止用运营方 token 代开（`XGY_PROVISION_*` 常量只描述目标卡型/镜像，不含任何凭据）。

### deploy 契约（playground 文档未展开，以实测为准）

- 端点：`POST {base_url}/open/instance/deploy`，异步——响应用户提交并返回实例 id（秒级），
  镜像拉取数分钟，**部署期间不计费**
- 请求体：`{"gpu_model": "NVIDIA GeForce RTX 4090 D", "gpu_count": 1, "data_center_id": 1,
  "image": "fec1c28f-...", "image_type": "community", "name": "zjt-auto-provision-<YYYYMMDD>"}`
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
  ├─ 幂等检查：已绑定 instance_uuid 且未 force → 409 {message, existing_uuid}
  └─ asyncio.to_thread(deploy_instance) → {instance_uuid}（秒级）
前端 15s 轮询 POST /api/admin/xiangongyun/provision/{uuid}/confirm {token}
  └─ asyncio.to_thread(probe_provision_status)
       ├─ 非 running → {status, comfy_ready: false}（前端继续轮询；平台抖动降级为未知状态）
       └─ running → 单次探测 https://{uuid}-8188.container.x-gpu.com/system_stats
            └─ 200 → batch_update_system_configs 写两键（is_sensitive/历史/缓存失效复用批量服务）
                     → register_provisioned_instance（清状态缓存 + 重置空闲计时，防看门狗秒关）
                     → {done: true}（前端回填表单 + toast + 刷新配置表）
```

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

### 实例销毁（一键开通配套）

- 端点：`POST /api/admin/xiangongyun/provision/{uuid}/destroy` → 管理器
  `destroy_instance` → 平台 `POST /open/instance/shutdown_destroy` body `{"id": uuid}`
  （数据全丢、不可恢复）
- 用**当前配置的 api_key**（即实例所属账号 token）调用——与 deploy 同归属口径
- 销毁成功后若 system_config 绑定的正是该实例，**同步清空 `xiangongyun.instance_uuid`**
  （避免驱动指向已销毁实例持续报错）；清实例状态缓存
- 前端：开通弹窗表单区"销毁当前绑定实例…"入口（两段确认：第一段进入确认态，
  第二段显式点击"确认销毁"才触发；未绑定实例时按钮禁用）

### 涉及文件与测试

- `config/constant.py` — `XGY_PROVISION_*` 常量（卡型/镜像/实例名前缀/deploy 超时）
- `task/visual_drivers/xiangongyun_instance_manager.py` — `XiangongyunApiError`、
  `deploy_instance` / `probe_provision_status` / `register_provisioned_instance`
  （fork 安全：register 先 pid 守卫再碰锁，口径同其他公开入口）
- `api/admin.py` — `POST /xiangongyun/provision`、`POST /xiangongyun/provision/{uuid}/confirm`、
  `POST /xiangongyun/provision/{uuid}/destroy`
- `web/admin.html` / `web/js/admin.js` / `web/css/admin.css` — 开通弹窗（三步进度条）与轮询、
  销毁入口（两段确认）
- `web/i18n/locales/{zh-CN,en}/admin.json` — `xgy_provision_*` / `xgy_destroy_*` 文案（admin 命名空间）
- 测试：`tests/api/test_admin_xgy_provision.py`（19 用例）+ 管理器开通/销毁用例 15 条
  （tests/base/test_xiangongyun_instance_manager.py，共 39）

## 已知限制与红线

1. **运行期 ComfyUI 公网无鉴权**：`--enable-cors-header` 启动，实例 running 期间任何人可访问 8188 端口提交任务。空闲 10 分钟自动关机限制了暴露窗口；后续可改用带鉴权的启动命令
2. **24G 显存天花板**：640×1152@124帧 峰值 23.8G 压线；15s/360 帧或 768×1376（1.06MP）必 OOM——实现方已收窄为 4-10s / P480(0.41MP)/P720(0.90MP) 两档。长视频需 48G 卡（¥3.39/时，boot 接口可换卡）
3. **冷启动 ~2.5 分钟**（boot ~90s + ComfyUI 就绪 ~30s + 首次模型加载并入首次生成）
4. **单实例串行队列**：吞吐 ~11.5 条/时，并发需多实例
5. **欠费自动销毁**：调度侧应关注账户余额
6. `/usr/bin/shutdown`、boot 接口 `gpu_model/gpu_count` 传空字符串会 Validate error（省略字段即可）

## 后续待办

- [x] 配置层接入（api_key/base_url/instance_uuid/idle_shutdown_minutes）
- [x] 驱动 `minimax_h3_reference_xiangongyun_v1`（见 minimax_h3_xiangongyun_v1_driver.md）
- [x] 实例生命周期管理器（按需开机 + 空闲 10 分钟自动关机停费）
- [x] 真实任务 E2E 验证（2026-11-19 任务 559 全链路出片 + 空闲 10 分 51 秒自动关机）
- [x] 一键开通实现（2026-11-21，见上文「一键开通」章节；测试 86 用例 + lint 全过）
- [ ] 一键开通真实 deploy E2E（全新 Token 粘贴 → ≤10 分钟就绪 → 出片 → 空闲关机；会真实创建计费实例，执行前单独确认）
- [ ] 长视频/1344×768 在 48G 卡上的显存与时长适配
- [ ] ComfyUI 鉴权启动命令（消除公网暴露窗口）
