# AutoDL Pro 自托管 ComfyUI 接入配置（H3 参考生视频）

> **平台区分**：本文档的 `autodl_pro.*` 指 **AutoDL.com 开放 API**（容器实例 Pro，HOST
> `api.autodl.com`）——自托管 ComfyUI 实例，与仙宫云同类。**AutoDL.Art 托管工作流 API**
> （`autodl.art`，impl 108/109，见 `autodl_comfyui_api_config.md`）是另一套平台，前缀
> `autodl.*`，两者账号同源（视拓云）但端点/语义严禁混用。

## 概述

固定实例模式（与仙宫云同架构）：`autodl_pro.instance_uuid` 指向常驻**容器实例 Pro**
（普通容器实例无开放 API，一键开通/程序化开关机只有 Pro 支持），实例内预装
ComfyUI（**6006 端口**，平台仅 6006/6008 有公网域名映射）+ MiniMax H3 四模型 +
KJNodes/rgthree/VHS + sageattention。驱动按需开机、空闲自动关机停费，不销毁实例。
池化：成员 0 为 `autodl_pro.instance_uuid`，扩展成员配 `autodl_pro.pool.N.instance_uuid`
/ `note`（N=1..7，全池上限 8 台），策略 `autodl_pro.pool.strategy`
（least_busy/round_robin）；与仙宫云/优云智算共用同一个「自托管实例池」管理页面。

- **平台 API 契约**：https://www.autodl.com/docs/instance_pro_api/（2026-11-22 调研
  核实，完整能力矩阵与仙宫云对照见 `docs/autodl_provision_feasibility_20261122.md`）
- **管理器**：`task/visual_drivers/autodl_pro_instance_manager.py`（继承通用池基类
  `BaseComfyUIInstanceManager` 的平台 adapter，通用层零改动，套路同 compshare；
  2026-11-30 起注册进实例池 provider 注册表，label「AutoDL Pro」）
- **镜像构建工具包**：`temp/autodl_build_image.py`（不入仓；一次性构建 H3 环境并
  `image/save` 固化）

## API 端点与鉴权

HOST `https://api.autodl.com`；鉴权 `Authorization: <裸 token>`（无 Bearer 前缀）。
**Token 获取**：登录 www.autodl.com 控制台 → 账号 → 设置 → 开发者 Token（**需个人实名
认证**，Pro API 硬性前提；Token 长期有效）。

| 操作 | 方法 | URL（`{base}=https://api.autodl.com`） | 说明 |
|---|---|---|---|
| 开机 | POST | `{base}/api/v1/dev/instance/pro/power_on` | body `{"instance_uuid","payload":"gpu","start_command"}`；API 暂不支持无卡开机；start_command 开机后执行、失败不关机、**会覆盖创建时设置** |
| 关机 | POST | `{base}/api/v1/dev/instance/pro/power_off` | body `{"instance_uuid"}`；关机即停 GPU 计费（按秒计费以开关机时间为准） |
| 释放 | POST | `{base}/api/v1/dev/instance/pro/release` | body `{"instance_uuid"}`；**须先 power_off**；数据全丢不可恢复 |
| 状态 | GET | `{base}/api/v1/dev/instance/pro/status?instance_uuid=...` | 官方为 GET+JSON body 设计，第三方实测 Go 后端同时接受 query string；响应 `data` 为状态字符串（官方仅示例 `"running"`，完整枚举未公布） |
| 详情 | GET | `{base}/api/v1/dev/instance/pro/snapshot?instance_uuid=...` | 含 ssh/root_password、payg_price、pull_image_progress、**`service_6006_domain`**（6006 公网地址，样例 `u1-xxx.xxx.autodl.com:8443`） |
| 余额 | POST | `{base}/api/v1/dev/wallet/balance` | 无参数；`data.assets / 1000 = 元` |
| 保存镜像 | POST | `{base}/api/v1/dev/instance/pro/image/save` | body `{"instance_uuid","image_name"}`，须关机状态；返回 `image_uuid` |
| 私有镜像列表 | POST | `{base}/api/v1/dev/instance/pro/image/private/list` | 分页；含 `status`（finished/failed）/`image_size` |

响应统一封装 `{"code": "Success", "data": ..., "msg": "", "request_id": ...}`；
`code != "Success"` 为业务失败（错误响应形态官方未展开，管理器防御性解析并保留原文）。

### 与仙宫云的关键差异（实现必须吸收）

1. **欠费不停机**：余额到 0 实例继续计费，欠超 ¥50 平台才保留删除数据权利（仙宫云欠费
   自动销毁）→ 管理器内置**开机前余额闸门**（`autodl_pro.min_balance_yuan`，低于阈值
   拒绝开机）+ 看门狗运行期**余额告警**（节流 5 分钟）
2. **无平台级"GPU 闲置自动关机"**（定时关机仅控制台单次入口、无 API）→ 自动关机**只由
   本系统空闲看门狗负责**（`autodl_pro.idle_shutdown_minutes`，默认 10 分钟，最小 1 分钟）。
   **2026-12-01 起镜像不做实例内自动关机**：旧版 `/root/autodl_idle_shutdown.py`（queue 空
   + GPU 低利用率 15 分钟 → `/usr/bin/shutdown`）会与看门狗形成双重关机语义、且实例自行
   关机后平台侧与管理页无法解释，已改为**停用存根**（启动即退出）。代价：智剧通进程死亡
   时实例不会自行关机——靠余额告警 + 控制台手动/单次定时关机兜底。
3. **ComfyUI 地址非公式**：仙宫云是 `https://{uuid}-8188.container.x-gpu.com` 可计算，
   AutoDL 必须查 snapshot 的 `service_6006_domain`（开机后缓存；每次开机刷新规避地址
   跨开关机漂移——该稳定性未实测）；协议未实测，管理器 https 探活失败自动降级 http
4. **关机语义**：power_off 期间不收 GPU 费也不收磁盘费（磁盘费按日结算、与开关机无关），
   数据保留 **60 天**后释放（仙宫云 shutdown_release_gpu 收微量磁盘费但数据无限保留）
5. **Pro 系统盘**：30GB 基础 ¥0.1/日起 + 扩容按日付费且**不可缩容**——H3 环境 ~110GB
   系统盘关机闲置约 ¥0.6-0.9/日（≈¥20/月，显著高于仙宫云 ~¥2.3/月）；长期不用可销毁
   实例（镜像保留，镜像费 (70-30)×¥0.01 ≈ ¥0.4/日）

## 智剧通侧配置

配置键（`config/default_configs.py` + `config.example.yml` + 三 base 文件已同步）：

| 键 | 说明 | 默认 |
|---|---|---|
| `autodl_pro.api_key` | AutoDL 开发者 Token（is_sensitive，热更新） | — |
| `autodl_pro.base_url` | 开放 API 基础 URL | `https://api.autodl.com` |
| `autodl_pro.instance_uuid` | 固定实例 UUID（`pro-` 开头） | — |
| `autodl_pro.idle_shutdown_minutes` | 空闲自动关机阈值（分钟） | 10 |
| `autodl_pro.idle_shutdown_enabled` | 自动关机总开关：`1` 启用 / `0` 关闭（关/off/false/no 同义）；关闭后空闲不关机、持续计费，余额告警照常。管理页「自托管实例池」设置行可直接勾选（与阈值一起保存） | 1 |
| `autodl_pro.min_balance_yuan` | 余额防护阈值（元）：开机前低于拒绝开机、运行期低于持续告警；≤0 禁用闸门 | 2.0 |
| `autodl_pro.pool.strategy` | 池调度策略：`least_busy`（默认）/ `round_robin` | least_busy |
| `autodl_pro.pool.N.instance_uuid` / `note` | 扩展池成员（N=1..7，全池上限 8 台含成员 0；成员 0 即 `instance_uuid`） | — |

成员编辑/摘池/重置熔断走管理后台「自托管实例池」页面（provider 选 AutoDL Pro）；
一键开通/销毁端点尚未实现（capabilities 全 False，见文末「后续待办」）。

任务侧实现方 `minimax_h3_reference_autodl_pro_v1`（ID 120，sort 5215）已挂进类型 37
参考生视频（重试链末端，仙宫云之后）：驱动 `MinimaxH3ReferenceAutodlProV1Driver`
多重继承复用仙宫云 ref2v 子类（同一模板 `minimax_h3_xiangongyun_ref2v_api.json`，
ComfyUI API 同构），仅实例池归属 AutoDL Pro。配置 `autodl_pro.api_key` + 池成员后，
实现方管理页「MiniMax H3 参考生视频」组内显示「AutoDL Pro」条目（管理页会真实
实例化驱动做配置校验：Token 或实例缺失时条目隐藏，与仙宫云同口径）。

任务 34 的「MiniMax H3 首尾帧」组新增 `minimax_h3_i2v_autodl_pro_v1`（ID 121，sort 5216）。
驱动 `MinimaxH3I2vAutodlProV1Driver` 使用 AutoDL Pro 实例池，复用仙宫云 FL2VA 模板
`minimax_h3_xiangongyun_i2v_api.json` 和素材处理逻辑。支持 4–10 秒、P480 / P720，
首帧必填、尾帧可选。配置 `autodl_pro.api_key` 和池成员后，该组显示「AutoDL Pro」条目。

配置方式：管理后台「系统配置」搜索 `autodl_pro.` / 本地 config.yml；快速配置弹窗卡片
「AutoDL Pro」（2026-11-30 接入，填开发者 Token + base_url）与仙宫云/优云智算同入口。
一键开通端点尚未实现，见文末"后续待办"。

池化生命周期（通用层语义与仙宫云/优云智算一致，驱动按 acquire/release 接入）：

```
任务到达 → acquire_instance(task_key)（DB 锁内原子预留 + on_reserved 落库绑定）
  → ensure_instance_running：缓存 running+地址 → 直接返回 ComfyUI 地址
  → 开机前余额闸门：assets/1000 < min_balance_yuan → RuntimeError 拒绝开机
  → 平台已 running（控制台开机/平台重启）→ _ensure_service_started：/system_stats 探活失败
     → SSH（snapshot.ssh_command/root_password）执行 bash /root/autodl_start.sh（幂等，60s 冷却）
  → 平台原本关机 → power_on(payload=gpu, start_command="bash /root/autodl_start.sh")
     → 轮询 status → running → snapshot.service_6006_domain → /system_stats 就绪
任务终态 → release_instance(task_key)（按 task_key 释放自己的预留，幂等）
空闲看门狗（通用层 daemon 线程，60s/tick）：计数=0 且 /queue 空 且超阈值 → power_off
  （失败 Sentry 告警下一轮重试；运行期余额 < 阈值 → 节流告警）
  /queue 连续 3 次探不通 → 判定服务死亡 → Sentry 告警 + 直接关机（不刷新空闲计时）
智剧通进程死亡 → **实例不会自行关机**（镜像内自杀守护已于 2026-12-01 停用）：
  需靠余额告警 + AutoDL 控制台手动/单次定时关机兜底
```

### 镜像内不再自动关机（2026-12-01 调整）

旧版镜像预置 `/root/autodl_idle_shutdown.py`：ComfyUI 队列空 + GPU 低利用率持续 15 分钟
→ `bash /usr/bin/shutdown` 关机，作为「智剧通进程死亡」时的第二道防线。实测存在的问题：

- 与智剧通看门狗（10 分钟）形成**双重关机语义**，谁先触发不确定，实例自行关机后平台侧
  与「自托管实例池」页面无法解释（状态停在旧值）；
- 关机边界难以与出片/填充流程对齐（每次都要靠 pidfile/标记人为避让）。

现策略：**镜像不做实例内自动关机**，关机只由智剧通空闲看门狗执行。新镜像写入的是
**停用存根**（启动打印一行 `[idle-guard] disabled by design` 后退出），存量实例可手工
替换（备份为 `/root/autodl_idle_shutdown.py.bak.<日期>_disable`）。
代价：智剧通进程/服务不可用时实例不会自停，需要人工或控制台定时关机。

智剧通侧另有总开关 `autodl_pro.idle_shutdown_enabled`（「自托管实例池」页面设置行的
「空闲自动关机」勾选框 + 「空闲阈值（分钟）」输入框，保存即热更新；也可在「系统配置」
搜索同一键修改）：设为 `0` 后看门狗不再做空闲关机判定（也不探 `/queue` 决定关机），
实例会一直计费直到手动/控制台关机；余额低于 `min_balance_yuan` 的告警不受影响。


### 「平台 running ≠ 服务就绪」（2026-12-01 事故与修复）

`start_command` 只有 **create / power_on** 两条途径能传进平台，且 power_on 会覆盖创建时的
设置。若实例是在 AutoDL 控制台新建（创建表单未填启动命令）或控制台手动开机：

- 平台状态是 `running`，但实例内没有任何东西执行 `/root/autodl_start.sh`，
  ComfyUI 不会启动（GPU 利用率 0%）；
- 通用层见 `running` 就跳过 `_request_boot`，于是**永远不会再下发 start_command**——
  每次任务重试都白等 `AUTODL_PRO_COMFYUI_READY_TIMEOUT_SECONDS`（180s）后失败，
  且状态恒为 running，永不自动恢复；
- 旧看门狗把「/queue 探不通」并入「繁忙」，实例还永不空闲关机 → 空烧 ¥1.68/时。

修复（三处）：

1. **SSH 兜底拉起**：`_ensure_service_started` 在「平台 running 但 `/system_stats` 不通」时，
   用 snapshot 的 `ssh_command`/`root_password` SSH 执行 `AUTODL_PRO_START_COMMAND`
   （镜像内脚本幂等：守护活着秒回 `GUARD_ALIVE`），同实例 60s 冷却
   （`AUTODL_PRO_SSH_START_RETRY_COOLDOWN_SECONDS`）；SSH 失败降级为继续等待，不中断重试。
2. **看门狗三态**：探不通不刷新 `last_activity`，连续
   `COMFYUI_INSTANCE_UNREACHABLE_SHUTDOWN_TICKS`（3）次不可达 → `AUTODL_PRO_COMFYUI_UNREACHABLE`
   告警 + 关机止烧。
3. **管理页分列**：新增「ComfyUI 服务」列（`runtime.comfyui_ready`），与「平台状态」
   （`status_cache`）分开显示——running + 未就绪即命中本事故形态。

新实例侧：`temp/autodl_build_image.py` 的 `create` 请求体现在也会带
`start_command="bash /root/autodl_start.sh"`，从控制台开机同样自启（存量实例无法补，
只能靠上面的 SSH 兜底）。

本地复现/应急：`ssh -p <port> root@<host>` 后执行 `bash /root/autodl_start.sh`，
再看 `/root/comfyui_guard.log` 与 `/root/comfyui_daemon.log`。

旧单实例入口 `task_started()` / `ensure_running()` / `task_finished()` 仍兼容
（自动落在成员 0）；轮询地址用 `comfyui_base_url(instance_id)`（snapshot 现查，
不触发开机）。

## 镜像构建（一次性，工具包 temp/autodl_build_image.py）

**执行前提（烧钱红线）**：用户 AutoDL 账号已完成个人实名 + 充值（建议 ≥¥10）+
**单独向用户确认花费**（预估 ¥3-8：构建期 4090D 约 1h + 镜像保存 + 系统盘日费）。

```bash
uv run --with-requirements requirements.txt pip install paramiko   # 工具包依赖
python temp/autodl_build_image.py --token <Token> --yes
# 常用参数：--gpu-spec 4090D（默认）/5090-p；--datacenter westDC3|beijingDC2（默认自动；
# Pro 只能这两区）；--disk-expand 80（默认）；--instance-uuid pro-xxx 断点续跑；--release 完成后销毁实例
```

工具包步骤：create（**非幂等，失败不自动重试**——第三方实测重试可能租到第二张卡；请求体
自带 `start_command="bash /root/autodl_start.sh"`，让控制台开机也自启）
→ 等 running → SSH 装环境（miniconda py3.12 + torch cu126 + ComfyUI v0.43.2 +
KJNodes/rgthree/VHS + sageattention + **H3 四模型 ModelScope 镜像源** aria2 下载含
stat 完整性校验）→ 写入 `/root/autodl_start.sh`（幂等启动 ComfyUI:6006）+
`/root/autodl_idle_shutdown.py`（**停用存根**，2026-12-01 起不再自动关机）→ 本地
curl `/system_stats` 验证 → power_off → `image/save` → 轮询 finished → 输出
`image_uuid`。默认保留实例（固定实例模式用）。

模型清单（ModelScope `Comfy-Org/MiniMax-H3`，共 ~42G）：
diffusion_models/minimax_h3_ref2va_pruned_int8_convrot（~21G）、
text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq（~15.7G）、
vae/minimax_h3_video_vae_fp16、vae/minimax_h3_audio_vae_fp32。

镜像共享：保存后可在控制台「共享」给指定用户 ID（无公开社区市场）；共享镜像能否直接
被 API create 引用**未实测**（`docs/autodl_provision_feasibility_20261122.md` 实测项 T1）。

## 已知限制与红线

1. **防持续计费防线**：开机余额闸门 + 空闲看门狗（默认 10 分钟，可调，最小 1 分钟）——
   2026-12-01 起镜像**不再内置**实例内自杀守护（避免双重关机），因此智剧通服务不可用时
   实例不会自停；AutoDL 无平台闲置关机且欠费不停机，最坏情况烧钱上限 ≈ 余额 + ¥50 欠费
   额度（4090D 约 ¥52/日）。建议保持余额告警并定期检查服务存活。
2. **载体必须 Pro**：普通容器实例零开放 API；Pro 只能 westDC3/beijingDC2 两区、仅按量
   计费、create 非幂等（调用层防重）
3. **6006 端口**：ComfyUI 启动必须 `--port 6006`（公网映射固定端口）；实例 running 期间
   ComfyUI 公网无鉴权（与仙宫云同，空闲关机限制暴露窗口）
4. **显存天花板同仙宫云**：24G 档 640×1152@124帧 峰值 23.8G 压线；P480/P720 两档
   收窄；5090 32G（¥2.78/时）有余量
5. Token 是敏感凭据：is_sensitive 存储、日志脱敏、不进 URL
6. 管理器纯线程实现 + fork pid 守卫（口径同仙宫云：调度器每任务新建事件循环，asyncio
   锁跨循环失效禁用；fork 子进程禁碰生命周期）
7. **`RecordNotFoundError` = 实例已不存在**（2026-12-01 事故固化）：`status` 接口返回
   `{"code": "RecordNotFoundError", "msg": "未查询到相关实例"}` 说明实例已被释放/销毁
   （控制台删除、到期自动释放），**重试永远不会成功**。管理器 `_is_permanent_failure`
   把它判为永久失效：置 `permanently_dead`、后续分配跳过、看门狗跳过、驱动返回
   `retry=False` 让任务立即落 FAILED + 退款。
   反例（事故实况）：按瞬时故障处理会让任务走熔断指数退避（60→120→…→1800s）+ 30s
   拥堵回队，`try_count` 30 次跨 17 小时才判死，期间管理端改槽位被 409 锁死。
   排查命令：`curl -H "Authorization: <token>" "https://api.autodl.com/api/v1/dev/instance/pro/status?instance_uuid=<uuid>"`

## 后续待办

- [x] 实例生命周期管理器（power_on/空闲自动关机/余额防护/fork 安全；2026-11-30 起
  改造为 `BaseComfyUIInstanceManager` 子类，通用池算法零复制）
- [x] 配置键注册（default_configs + example + 三 base）
- [x] 镜像构建工具包（temp/autodl_build_image.py，待用户 Token + 确认花费后执行）
- [x] 池化接入（注册表 provider `autodl_pro`，label「AutoDL Pro」；capabilities 全
  False 直至一键开通端点落地；管理页成员编辑/摘池/重置熔断可用；46 测试用例）
- [x] 快速配置弹窗卡片（`autodl_pro_video`，填开发者 Token + base_url；instance_uuid
  仍由「自托管实例池」页管理）
- [ ] 镜像构建实际执行 + H3 环境验证（烧钱操作，执行前单独确认）
- [x] 驱动 `minimax_h3_autodl_pro_v1`（挂任务 37 新实现方，ID 120/sort 5215；多重继承
  复用仙宫云 ref2v 驱动与模板 `templates/minimax_h3_xiangongyun_ref2v_api.json`，ComfyUI
  API 同构；tests/config 任务 37 implementations 精确列表已同步，新增
  tests/base/test_autodl_pro_drivers.py）
- [ ] 一键开通三端点（provision/confirm/destroy，蓝本 fb2518e89；前置实测项 T1-T8 见调研报告）
- [ ] ComfyUI 鉴权启动命令（消除公网暴露窗口）
- [ ] `service_6006_domain` 跨开关机稳定性实测（T5，决定地址缓存策略是否需要加固）
