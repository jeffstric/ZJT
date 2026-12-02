# 优云智算（Compshare）自托管 ComfyUI 接入配置（H3 四工作流）

> **⚠️ 已搁置（2026-11-27，不要新接入）**：优云智算的镜像**不自启 ComfyUI**，且平台
> 无命令执行通道（SDK 未实现 `RunCompShareInstanceCommand`），只能 SSH 密码拉起；
> 而手工创建的实例 root 密码各不相同，多实例池运维复杂度过高。2026-11-27 任务 568
> 卡死循环事故后决定放弃该供应商。当前处置为**摘除注册**：四实现方不挂入
> `ALL_IMPLEMENTATIONS`/任务类型/`DRIVER_IMPLEMENTATION_MAPPING`（管理页不显示、
> 调度不可达），驱动/管理器/池代码与本文档保留 dormant。重新启用步骤见
> `config/unified_config.py` 尾部 `COMPSHARE_IMPLEMENTATION_CONFIGS_SUSPENDED` 注释。

> **平台定位**：Compshare 是 UCloud 旗下 GPU 云（HOST `api.compshare.cn`），本项目的
> **第二个**自托管 ComfyUI 实例池 provider（第一个是仙宫云）。H3 四工作流环境已在该
> 平台重建并真实出片验证（`docs/video/compshare_h3_deployment.md`），社区镜像
> `compshareImage-1y50vmx6jtie`（ComfyUI 0.43.2 + 143G 模型全内置）开箱即跑。

## 概述

固定实例模式（与仙宫云同架构）：`compshare.instance_uuid` 指向常驻实例（`uhost-`
前缀），实例内预装 ComfyUI（**8188 端口**，地址 = `http://{公网IP}:8188`）+ H3 模型。
驱动按需开机、空闲自动关机停费（Postpay 关机不收计算费），不销毁实例。

- **管理器**：`task/visual_drivers/compshare_instance_manager.py`（继承通用池基类
  `BaseComfyUIInstanceManager`，纯线程实现 + fork pid 守卫，口径同
  `xiangongyun_instance_manager`）
- **池注册**：`comfyui_instance_pool_registry.py` 注册 `provider="compshare"`，池管理
  页 / `/api/admin/comfyui-instance-pools*` 自动出现；一键开通走前端轻流程
  （`compshare_provision_flow`：confirm 二次确认 + 15s 轮询，无弹窗）
- **凭据特殊性**：仙宫云/AutoDL 是裸 token，Compshare 是控制台创建的
  **AccessKey ID/Secret**；实例与费用归**运营方账号**（一键开通无用户 token 输入环节）

## API 端点与鉴权

SDK `ucloud-sdk-python3`（`client.ucompshare()` 子服务；requirements.txt 已声明）。
凭据：console.compshare.cn → 账户中心 → API 密钥 → 创建 AccessKey（Secret 只在创建时展示
一次）。默认 Region `cn-wlcb`、可用区 `cn-wlcb-01`（华北二A；社区镜像仅此区可部署）。

SDK 0.11.162 schema 源码核对（2026-11-26）后的接口契约：

| 操作 | SDK 方法（snake_case） | 关键参数 | 备注 |
|---|---|---|---|
| 查实例 | `describe_comp_share_instance` | `UHostIds`（**复数**数组） | 返回 `UHostSet[]`：State/IPSet/SshLoginCommand/Zone；SDK 不校验响应键，管理器兼容 `InstanceSet` 兜底 |
| 开机 | `start_comp_share_instance` | `UHostId`（**单数**）+ `Zone` | Zone 取实例自身（describe 返回值），配置值仅兜底 |
| 关机 | `stop_comp_share_instance` | `UHostId` + `Zone` | Postpay 关机不收计算费，数据保留 |
| 销毁 | `terminate_comp_share_instance` | `UHostId` + `Zone` | 实例已不存在时幂等成功（让摘池继续） |
| 创建 | `create_comp_share_instance` | `GPU`（**大写**）/GpuType/CPU/Memory(MB)/CompShareImageId/Zone... | 非幂等（SDK 强制 max_retries=0）；Password 要 base64 |
| 放行端口 | `update_comp_share_instance_ports` | `UHostId` + `Zone` + `TcpPorts: List[Int]` | **整体替换语义**：必须连同 SSH 端口 23 一起提交 |

**坑（实测/源码核实）**：
1. 参数名大小写不统一：create 收 `GPU`，价格接口才是 `Gpu`；开/关/销毁收 `UHostId`
   单数（只有 describe 收复数 `UHostIds`）——SDK schema 里 `required=True` 的是
   Region/Zone/UHostId。
2. **SDK 无远程执行命令接口**（文档页提到 RunCompShareInstanceCommand 但 SDK 未实现）
   → 实例内操作一律 SSH（`ssh -p 23 root@<公网IP>`，密码登录）。
3. **无余额查询接口**（`GetCompShareInstanceUserPrice` 是价格试算不是余额）→ 无 AutoDL
   式开机余额闸门，靠欠费前人工充值 + 空闲关机控制成本。
4. 实例状态枚举（State 字段，大小写混排）：Initializing/Starting/Running/Stopping/
   Stopped/Rebooting/Resizing/Install Fail；管理器统一 lower 后只认 `running`。

## ComfyUI 拉起与端口自愈

镜像部署后 **ComfyUI 不自启**（容器 sleep infinity），SDK 又无远程命令接口 → 拉起
必须 SSH 执行镜像内 `/root/start_comfy.sh`（重启式脚本：先 pkill 再启动）。关键设计：

1. **拉起挂在地址解析路径上，不是仅开机后**：平台 Running ≠ 服务就绪（控制台手动
   开机、服务 OOM、开机轮询早于 sshd 就绪都会命中"已运行未就绪"），而通用池基类
   的 ensure 流程无论哪条路径都会经过 `_resolve_comfyui_base` → 在这里做探测与拉起。
2. **三态探测**（`/system_stats`）：
   - `ready`（200）→ 直接返回；
   - `refused`（连接拒绝/非 200）→ 服务没起 → SSH 冷却闸门（60s）内执行启动脚本；
   - `filtered`（连接超时，SYN 被丢）→ 更像平台防火墙拦截 → 端口放行冷却闸门
     （300s）内调 `update_comp_share_instance_ports` 放行 TCP 23/8188（**连同 23
     一起提交**，否则 SSH 被锁死；失败降级日志不阻塞，由就绪超时报错引导人工放行）。
3. **看门狗联动**：空闲关机前若 ComfyUI 挂了，先拉起再查 `/queue`——否则队列查询
   失败会被通用层保守判"忙"，空闲关机永远无法执行（实例空烧计费）。
4. SSH 执行带 deadline 轮询（`exec_command` 的 timeout 不约束 `recv_exit_status`），
   paramiko 异常统一包装成 RuntimeError（通用池层按 RuntimeError 计失败）。

```
ensure_instance_running
  ├─ describe → State（Stopping 报错稍后重试；Starting/Rebooting 幂等等待；Stopped → start）
  ├─ _resolve_comfyui_base：describe → 公网 IP → http://{ip}:8188
  │    └─ 三态探测：refused → SSH 拉起（60s 冷却）；filtered → 放行端口（300s 冷却）
  └─ 轮询 /system_stats 就绪（超时报错附 8188 放行提示）
```

## 智剧通侧配置

配置键（`config/default_configs.py` + `config.example.yml` + 三 base 已同步）：

| 键 | 说明 | 默认 |
|---|---|---|
| `compshare.public_key` / `compshare.private_key` | API 密钥对（private is_sensitive；**两把都配齐**池才可用） | — |
| `compshare.base_url` | API 基础 URL | `https://api.compshare.cn` |
| `compshare.instance_uuid` | 固定实例 ID（槽位 0；`uhost-` 开头） | — |
| `compshare.pool.{1..7}.instance_uuid/note` | 扩展槽位（全池最多 8 台） | — |
| `compshare.pool.strategy` | least_busy / round_robin | least_busy |
| `compshare.idle_shutdown_minutes` | 空闲自动关机阈值（分钟） | 10 |
| `compshare.ssh_password` | SSH root 密码（端口 23；拉起 ComfyUI 与一键开通共用） | — |
| `compshare.project_id` / `region` / `zone` | 项目 ID（留空=账号默认项目）/ 地域 / 可用区 | 空 / cn-wlcb / cn-wlcb-01 |
| `compshare.provision.image_id` | 一键开通社区镜像 | `compshareImage-1y50vmx6jtie` |
| `compshare.provision.gpu_type` | 开通 GPU 型号 | `4090`（24G 显存） |
| `compshare.provision.cpu` / `memory_mb` | 开通规格 | 16 核 / 96256（94G） |
| `compshare.provision.disk_size_gb` / `name_prefix` | 系统盘 / 实例名前缀 | 300 / zjt-auto-compshare |

注：快速配置卡片里**不再有「实例 UUID」字段**——主实例由「自托管实例池」页统一管理
（槽位 0 与本键是同一配置），添加实例或一键开通后自动生效；仙宫云开通弹窗的
"销毁当前绑定实例"入口改为打开弹窗时从配置实时读取绑定 UUID。

**默认 24G 档的口径**（2026-11-26 用户拍板）：产品绝大部分是参考生视频，24G 显存够用
（仙宫云 24G 档验证过 ref2v/kfref/dh）；i2v 需要时后台把 `gpu_type` 改 `4090_48G`
（48G 显存 + 固定 96G 内存，约 ¥3.61/时）。4090 24G 档内存区间 64–94G
（DescribeAvailableCompShareInstanceTypes 实测），默认取上限 94G——最接近已通过 E2E
的 96G 内存配置，i2v 的瓶颈主要在主机内存（≥80G）。

一键开通流程（`api/admin_comfyui_instance_pool.py` `/compshare/provision*` 三端点，全部 `asyncio.to_thread`
隔离；凭据走系统配置，无用户 token 环节）：

```
provision（preflight：凭据/SSH 密码/满池/二次确认）→ create（秒回 uhost-…）
  → 前端 15s 轮询 confirm → probe：Running 且 8188 就绪（未就绪按三态自愈）
  → 就绪即写 compshare 槽位配置（最低空槽；池满 force 替换主绑定）→ done
destroy → suspend + 活跃检查 → terminate → 清槽位配置 → 摘池
前端轮询 20 分钟总超时：实例不销毁，按提示处理后手动填 ID 或重试
```

## 驱动对接（2026-11-27 完成）

四个实现方（参考生 ref2v / 图生 i2v / 首帧参考混合 kfref / 数字人 dh）已注册，
与仙宫云共用同一批工作流模板与素材逻辑，机制零差异：

- **provider 归属层**：`compshare_comfy_base_driver.py` 的 `CompshareComfyBaseDriver`
  继承 `SelfHostedComfyBaseDriver`（通用机制基类，2026-12-02 拆出），仅覆盖 provider 类属性（`_PROVIDER="compshare"`/
  配置前缀/文案「优云智算」/告警前缀 `COMPSHARE_`/上传文件名前缀 `cs`）、
  `_get_instance_manager()`（经类方法读模块符号，保持单测 patch 生效）与
  `_provider_credentials()`（必需凭据校验表：AccessKey ID/Secret，即
  `compshare.public_key/private_key`；基类默认校验 `compshare.api_key`，优云智算
  无此键——不覆盖会导致实现方管理页实例化校验失败、实现方被静默隐藏）。
  判死观测表（`_MISSING_OBSERVATIONS` 等）独立一份，与仙宫云完全解耦。
- **实现方驱动**：4 个 `*_compshare_v1_driver.py` 以多重继承组合
  `CompshareComfyBaseDriver + 对应仙宫云子类`（MRO：归属层在前、素材钩子复用
  仙宫云子类），`__init__` 显式调通用基类传 Compshare driver_name。
- **queue/history 双查判死**：整机制泛化自仙宫云基类（`/history` 主查，无条目再查
  `/queue`，两处均无连续 2 轮判 FAILED）——Compshare 守护重启 ComfyUI 清内存态
  队列/历史，判死语义与仙宫云完全一致，这正是待办要求泛化的原因。
- **注册**：`DriverImplementation` 4 个枚举（`*_compshare_v1`）、
  `DriverImplementationId` 116-119、`TaskProvider.COMPSHARE`、4 个
  `ImplementationConfig`（凭据键 `compshare.public_key/private_key`，算力/档位
  照抄仙宫云同档）、driver_factory 注册、任务类型 34/37/35 的 implementations
  挂载（排在仙宫云之后作次级备选）、`DRIVER_IMPLEMENTATION_MAPPING` 三键同步。
- **调度分流**：`config.constant.COMPSHARE_IMPLEMENTATION_IDS = {116,117,118,119}`；
  双队列与拥堵回队改用并集 `SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS`
  （仙宫云 ∪ 优云智算，visual_task 三处引用）；终态兜底释放
  `_release_comfyui_instance_for_task` 改经实例池注册表按 binding.provider 解析
  （未来 AutoDL 池自动覆盖）。

## 已知限制与未验证清单

1. **公网直连 8188 实测不通（2026-11-27，uhost 型实例）**：`curl http://{公网IP}:8188/system_stats`
   超时（防火墙拦截）；API 放行走 `update_comp_share_instance_ports`，但该接口
   **仅支持 pod 型实例**（实测报错 `230: only supported for pod instances`）——
   **uhost 型实例无官方端口放行途径**。对产品对接的影响：服务器侧若不能直连
   公网 8188，需 ① 控制台「外网防火墙」手动放行（待人工验证），或 ② 改用 pod 型
   实例，或 ③ 走内网/VPC。当前管理器的 `filtered→放行端口` 自愈路径对 uhost 型
   实例必然失败（降级日志不阻塞，行为安全但放行不生效）。
2. **待办：Compshare 默认启动端口切到 8888**。优云智算默认防火墙放行的端口是
   **8888**（8188 不在默认放行列表，且 uhost 型无官方放行接口）。后续将 ComfyUI
   默认启动端口从 8188 切到 8888：涉及镜像启动脚本（`COMPSHARE_START_COMMAND`
   内监听端口）、地址解析、`update_comp_share_instance_ports` 放行端口三处，统一
   引用 `config/constant.py` 的 `COMPSHARE_COMFYUI_PORT` 与供应商端口注册表
   `SELF_HOSTED_PROVIDER_COMFYUI_PORTS`（xiangongyun=8188 / compshare=8188 待切
   8888 / autodl_pro=6006）。切完后 uhost 型实例免控制台手动放行即可直连——
   2026-11-27 任务 568 卡死循环（约 3 分钟/轮空等就绪超时）即此限制触发。
2. **describe 响应键名**：SDK 不校验响应，`UHostSet` 未有真实响应佐证（管理器兼容
   `InstanceSet`）；`IPSet[].Type` 取值（BGP/Private）来自 SDK schema 推断。
3. **State 完整枚举**：目前只实测过 Stopped（关机实例）；Running/Starting 等来自平台
   文档口径，开机链路对非 running 一律视为未就绪，安全。
4. **关机再开机公网 IP 是否漂移未验证**：地址每次 describe 现查，漂移无影响。
5. **update_comp_share_instance_ports 实际语义未实测**：TcpPorts 是 `List[Int]`
   （schema 确认），"整体替换"行为以平台反馈为准；失败降级日志不阻塞。
   （另：该接口对 uhost 型实例整体不可用，见第 1 条。）
6. **ComfyUI 公网无鉴权**（与仙宫云同口径）：空闲自动关机限制暴露窗口；如需收严可在
   平台防火墙把 8188 来源限定为业务服务器出口 IP。
7. **镜像内 dh 模板用非 pruned 权重会出噪声片**（2026-11-25 晚目视确认）——与平台无
   关，是权重选择问题。**已于 2026-11-27 修复**：仓库模板改回 pruned +
   守护化镜像 `compshareImage-1y7cc1543q2f` 出片验证通过（dh 33s SUCCESS）。
8. **机型与沙箱限制（2026-11-27 实测）**：uhost 实例为容器化沙箱（缺
   CAP_SYS_ADMIN：swapon 被拒、cgroup 只读——swap 路线整体不可行）；GPU 实例
   resize 受 CPU:内存比例白名单限制（`8333: cpu memory ratio not in 2:1 - 1:12`），
   4090_48G ↔ 4090 24G 无法在线互换；账号仅开通 cn-wlcb-01（其他区 230）。
   详见 docs/video/compshare_h3_deployment.md 第八/九节。
9. **实例不存在 = 永久失效**（2026-12-01 随通用池固化）：
   `describe_comp_share_instance` 查不到实例（已销毁，或不属于当前 AccessKey 账号/
   项目）时抛的 `CompshareApiError` 由 `_is_permanent_failure` 判为永久失效
   （`permanently_dead`），后续分配/看门狗跳过、驱动返回 `retry=False` 使任务立即
   FAILED + 退款。**「不属于当前 AccessKey」也会命中**——换账号后旧实例 ID 会立即
   被判死，这是期望行为（该实例对本系统确实不可用）。

## 后续待办

- [x] 平台 adapter（4 hook + SSH 拉起 + 端口自愈 + 开通/销毁；47 测试用例全绿）
- [x] 配置键注册（default_configs + example + 三 base；init 导入即生效，无需迁移）
- [x] 快速配置弹窗卡片（admin.js PROVIDER_DEFINITIONS；admin.html 零改动）
- [x] 一键开通三端点 + 前端轻流程（confirm 二次确认计费 + 20 分钟总超时）
- [x] 首次真实开机 E2E（2026-11-27）：State=Running 确认、IP 不漂移（关机再开机
      待观察）、拉起路径与幂等守护版脚本协作正常；公网 8188 直连=不通（见限制 1，
      uhost 型无放行接口——**待定夺：控制台手动放行 / pod 型实例 / 内网方案**）
- [x] 驱动/实现方注册（driver_factory + unified_config，挂 compshare 池；
      2026-11-27 完成：仙宫云 queue/history 双查判死逻辑经 CompshareComfyBaseDriver
      泛化复用，Compshare 守护重启清内存态队列的判死语义与仙宫云一致，见上文
      「驱动对接」节）
- [x] 数字人镜像改 pruned 权重（2026-11-27 随守护化镜像
      compshareImage-1y7cc1543q2f 一并固化，E2E 验证通过；社区发布待定）
