# 自托管 ComfyUI 实例池（平台无关）

## 目标与定位

`task/visual_drivers/comfyui_instance_pool.py` 提供平台无关的多实例调度能力：成员解析、
原子预留、least_busy / round_robin 选择、实例级熔断与拥堵冷却、任务-实例绑定、独立
空闲看门狗和 fork 安全。平台（仙宫云、优云智算 CompShare、AutoDL Pro 等）只需实现
状态查询、开关机与 ComfyUI 地址解析 hook，不复制池算法。

首个生产 adapter 为 `task/visual_drivers/xiangongyun_instance_manager.py`；本文件描述
通用契约，平台专属 API/镜像/计费见对应平台文档（如
[xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md)）。

## 平台 adapter 契约

子类继承 `BaseComfyUIInstanceManager`，设置：

- `config_prefix`：动态配置前缀，例如 `xiangongyun`。
- `provider_name`：绑定与跨进程锁使用的 provider 名。
- 平台超时：boot、ComfyUI 就绪、状态缓存、空闲轮询间隔等。

必须实现：

- `_query_instance_status(member, cfg) -> str | None`
- `_request_boot(member, cfg)`
- `_request_shutdown(member, cfg)`
- `_resolve_comfyui_base(member, cfg)`

可选 hook：

- `_before_boot`：开机前置检查（如 AutoDL 余额闸门）。
- `_on_watchdog`：看门狗平台扩展，不得改变通用空闲关机判定。
- `_on_shutdown_error`：关机失败告警。

通用层负责 `/system_stats` 就绪探测与 `/queue` 深度查询；平台 hook 返回的具体地址
可带端口/协议差异。

## 配置形态

成员 0 保留为旧单实例兼容入口；扩展槽为字符串键位：

```yaml
<prefix>:
  instance_uuid: ""        # 成员 0
  pool:
    strategy: "least_busy" # least_busy | round_robin
    "1": {instance_uuid: "", note: ""}
    # ...
```

默认全池上限 `COMFYUI_INSTANCE_POOL_MAX=8`（包含成员 0）。成员按 slot 稳定排序、
去空、按实例 ID 去重；热更新时保留仍存在成员的运行态。仅配置一台时，acquire 保留
旧 ComfyUI 排队语义，不因 `/queue` 非空拒绝任务；多台时默认每台一个活跃生成任务。

## 并发与锁

每实例独立 `lifecycle_lock`，状态字段、任务映射由池锁保护；平台/ComfyUI 网络请求
不持池锁。`acquire_instance(task_key, exclude=(), on_reserved=None)`：

1. 获取按 provider 命名的 MySQL 锁（`services/comfyui_instance_pool_db.py`）。
2. 在该锁内重新读配置并原子选择、预留实例。
3. 调用 `on_reserved(instance_id)`，通常由驱动同步持久化任务绑定；失败会立即释放预留。
4. 释放 DB 锁后才执行开机、就绪和队列检查。

Admin 的入池、替换、销毁也使用同一把 provider 锁，因此调度器「已预留+绑定落库」与
管理端「活跃检查+配置变更/销毁」互斥。Web/事件循环线程必须经 `asyncio.to_thread`
进入管理器。

锁函数（`comfyui_instance_pool_db_lock`）的实现约束：

- 连接池（`model/database.py`）固定 `DictCursor`，查询结果是 dict：`GET_LOCK` 结果经
  `AS acquired` 别名按列名读取，禁止 `row[0]` 下标访问。
- 未获锁（`GET_LOCK` 返回 0=等待超时、NULL=出错）直接抛 503，此时本会话不持锁；
  获锁后的全部路径经 `finally` 执行 `RELEASE_LOCK`。命名锁不随事务回滚释放，
  任何在获锁之后、`finally` 之前抛出的异常，都会让锁随池连接长期泄漏。
- 锁内读配置走同线程嵌套取连接：持锁连接不在空闲缓存里，嵌套查询必然拿到另一条
  物理连接（`test_nested_pool_query_inside_lock_does_not_reuse_lock_connection`）。

## 熔断、拥堵与失败语义

- 连续基础设施失败达到 `COMFYUI_INSTANCE_CIRCUIT_FAIL_THRESHOLD` 后熔断；冷却到期
  只允许一个 half-open 探测，探测失败指数退避并封顶，成功才复位。
- ComfyUI `/queue` 深度超阈值只设置 `busy_until`，不增加 fail_count；半开实例忙碌会
  释放探测位，冷却后可再次探测。
- 实例就绪不等于提交成功：`fail_count` 只在驱动获得有效 `prompt_id` 后清零。
- 所有实例忙碌/冷却时抛 `InstancePoolBusyError`，上层应按 `UPSTREAM_CONGESTED`
  延迟重试且不得消耗任务失败次数。
- 平台连接错误可安全换实例；HTTP 响应或读写超时等“结果未知”场景不得换实例，也不得
  跨供应商切换实现方。

## 任务绑定与重启恢复

驱动在 acquire 的 `on_reserved` 回调内把通用绑定写入 `ai_tools.extra_config`：

```json
{
  "comfyui_instance": {
    "provider": "<provider>",
    "instance_id": "<平台实例 ID>"
  }
}
```

提交成功后，调度器在 CAS 中一次写入 `project_id + extra_config`。轮询前驱动读取该
绑定并恢复管理器内存映射；服务重启后仍必须轮询原实例，不能跨实例查 `prompt_id`。
恢复绑定只计数一次，release 按 `task_key` 扣减自己的预留，终态重复释放为幂等 no-op。

轮询判死（2026-11-27，仙宫云 base 驱动先行；ComfyUI queue/history 为内存态、
进程重启即清零）：`/history` 无条目时用 `/queue` 双查区分「在跑」与「已丢」，
两处均无 / 网关 5xx（实例 running）/ 实例非 running，连续 2 轮确认即判 FAILED
并告警释放实例；提交后 30 分钟绝对时限兜底。**轮询期不再 ensure_instance_running**
（running 实例的 120s 就绪等待是白等，关机实例的在途任务已必丢）——开机拉起只属于
提交路径。判死逻辑已随 base 驱动泛化：`XiangongyunComfyBaseDriver` 的 provider 归属
（实例管理器/告警前缀/文案/绑定 provider）全部是类属性，优云智算经
`CompshareComfyBaseDriver` 覆盖归属后整机制复用（判死观测表独立一份，两池解耦）；
Compshare 镜像内守护重启 ComfyUI 同样清内存态队列/历史，判死语义与仙宫云完全一致。
详见 xiangongyun_comfyui_api_config.md「状态轮询与判死」与
compshare_comfyui_api_config.md「驱动对接」。

## 看门狗

一个池一个 daemon 线程，逐实例独立判断：无活跃/预留计数、平台 running、空闲超时、
ComfyUI `/queue` 空，才执行平台关机；关机前在实例锁与池锁内复查计数。单实例异常
不阻断其他实例；fork 子进程必须先 pid 守卫，不碰共享锁、不启动看门狗。

## 管理界面与 provider 注册

`task/visual_drivers/comfyui_instance_pool_registry.py` 维护 provider 注册表；管理后台
「自托管实例池」页面和 `/api/admin/comfyui-instance-pools*` API 都从注册表解析 provider，
不写死仙宫云。注册字段包括：

- `provider/config_prefix/label/pool_max`。
- `legacy_implementation_id`：仅迁移期平台需要（如仙宫云 112）。
- `capabilities`：声明 `provision/destroy` 能力及 provider 特有端点模板/前端动作。

仙宫云、优云智算（compshare，2026-11-26 接入）与 AutoDL Pro（autodl_pro，2026-11-30
接入；开发者 Token 凭据 + `_before_boot` 开机前余额闸门 + `_on_watchdog` 余额告警，
四 hook 之外无平台特例；capabilities 全 False——一键开通/销毁端点落地前管理页无
开通/销毁按钮）在注册表模块加载时自动注册。新增
provider 的套路：实现四个平台 hook（平台特有逻辑放子类，如 compshare 的 SSH 拉起与
端口自愈），创建自己的开通/销毁端点，然后注册一条 `PoolProviderSpec` 即可出现在同一个
管理页面；不要修改通用选择、熔断、看门狗或管理 API（compshare 接入全程通用层零改动，
仅凭据闸门通过 `_read_config` 把公钥+私钥映射进 `api_key`；AutoDL Pro 亦零改动，
`_read_config` 在通用配置之上追加 `min_balance_yuan`）。平台细节见
`compshare_comfyui_api_config.md` 与 `autodl_pro_comfyui_api_config.md`。

管理页支持：8 槽位成员列表、实例 ID/备注编辑、策略切换、运行态展示、重置熔断、
从池移除、能力内的平台销毁。「从池移除」只清除本系统绑定，绝不调用云平台销毁。
添加/编辑成员的弹窗内含平台字段：新建时可直接切换目标平台（切换后按目标平台
同槽位状态重建表单），编辑时平台只读（实例已绑定该平台，更换平台需移除后重加）。

## 静态局域网实例（jeffS7，2026-11-25 机器侧就绪）

LAN 常开机（无开关机语义）是第四类平台形态：四个 hook 退化为最小实现——
`_query_instance_status` 恒 `running`、`_request_boot/_request_shutdown` no-op（**必须
no-op，否则空闲看门狗会去"关机"**；或把 `idle_shutdown_minutes` 配成极大值）、
`_resolve_comfyui_base` 直接返回 `http://192.168.10.112:8188`；`_read_config` 仍走
`{prefix}.*` 动态配置且 `api_key` 需非空占位（`is_configured`/`acquire_instance` 闸门）。
注册 `PoolProviderSpec` 时 `capabilities` 全 False（无开通/销毁 UI）。范本即
`tests/base/test_comfyui_instance_pool.py` 的 `FakeInstanceManager`。

机器（appuser 账号，`ssh -i ~/.ssh/appuser_rsa -p 8887 appuser@ssh.perseids.cn`）：
ComfyUI 0.46.0 + torch 2.15 cu132，systemd user unit `comfyui.service`（:8188，0.0.0.0，
`Restart=always`）；节点包 12 个（KJNodes/rgthree/VHS/Impact/Essentials/Comfyroll/mtb/
audio-sep/SoundFlow/QwenVL/vrgamedevgirl）；H3 权重 sha256 校验齐备
（ref2va/fl2va pruned int8_convrot 21G×2 + qwen3vl nvfp4 15.7G + 双 VAE）。
**同机 vLLM 已停用**（显存互斥，回滚见 servers/jeffS7.md）。

四条在用工作流原生模板（`task/visual_drivers/templates/`）：参考生
`minimax_h3_xiangongyun_ref2v_api.json`（27 节点，XGY E2E 同款）；图生视频
`minimax_h3_i2v_api.json`（2026-11-25 新建，官方 Comfy-Org i2v 子图展平，
`MiniMaxH3ImageToVideo` 直收首/尾帧槽）；数字人 `minimax_h3_dh_locked_api.json`
（2026-11-25 新建，RH 图剥离 UI 节点，`VRGDG_MiniMaxH3AudioDrive` 锁源音频，
**mtb 节点入参名是 `input` 不是 `value`**）；首帧参考与参考生同模板（槽位语义
137=首帧/156=角色参考/187=尾帧）。冒烟记录（704×1280，S7 A6000 48G）：
ref2v/i2v/kfref/dh 全部 h264+aac 通过，详见 servers/jeffS7.md 变更记录。

驱动接入注意：模板 132/136/137 等节点号的注入语义与 RunningHub webapp 不同，
打补丁按本仓库模板的 API 字段直写（width/height 字面量、`values.a` 帧数表达式、
seed 可在驱动侧随机化——当前模板 seed 固定，同提示词复现同片）。

## 故障排查

只读排查命令：

```sql
-- NULL=空闲；非空为持锁连接 ID
SELECT IS_USED_LOCK('xiangongyun_instance_pool_config');
-- 必须带 env 列：system_config 按 env 分行（唯一键 uk_env_key）
SELECT env, config_key, config_value FROM system_config
WHERE config_key LIKE 'xiangongyun%' ORDER BY config_key, env;
```

| 现象 | 判读 |
| --- | --- |
| 任务提交即失败，提示「服务异常，请联系技术支持」，`project_id` 为空且 `extra_config` 无 `comfyui_instance` | 失败在 acquire 阶段（未绑定实例）。看 `仙宫云提交异常` 的 traceback 末行 |
| 日志出现 `Database connection error: ...` | 这是 `get_db_connection` 对 with 体内**任何**异常的兜底日志，不代表连接故障；以其中的异常类型为准（`KeyError`/`HTTPException` 均非 DB 错误） |
| 只有 `Task failed: <id>, retry count: N` 而无 ERROR，`ai_tools.status=4` | 任务在等 param_prepare 流水线步骤（如 h3_prompt_optimize 调 LLM），是正常轮询退避，不是失败；这些轮次会消耗 `tasks.try_count` |
| 池键 `xiangongyun.pool.*` 每键多行 | 按设计每个已存在的 env 各一行（迁移 `no_167` 幂等种入），不是重复数据 |
| `IS_USED_LOCK` 长期非空且当前无在途变更 | 命名锁被泄漏，持锁连接仍在某进程的池里。修复代码后须重启该进程；`KILL <连接 ID>` 可即时释放 |

事故记录（2026-11-24，任务 561，池化上线后首个真实任务）：锁函数用 `row[0]` 读
`DictCursor` 结果抛 `KeyError: 0`，每次 acquire 必失败，兜底日志把它包装成
`Database connection error: 0` 把排查带向连接池/启动方式；且异常先于 `RELEASE_LOCK`，
调度器进程的池连接一直持有命名锁；管理端走同一把锁的 7 处调用同样抛 `KeyError`（HTTP 500）。
修复为 `AS acquired` 按列名取值，并由 `tests/base/test_comfyui_instance_pool_db_lock.py` 在
真实测试库上执行锁函数——其余池测试都把锁替换为 `nullcontext`，覆盖不到这条路径。

修复后真实 E2E（2026-11-25，标准 `start.bat` 启动，任务 562，复刻 561 的提交：
multi_reference / 480P / 2 图）全链路通过：acquire 持锁并落库绑定（00:10:45）→ 开机与
ComfyUI 就绪约 2 分钟 → 上传 2 张参考图（png 经本地 URL 下载 + webp）并提交 → ComfyUI
执行 93.7s → 转存 CDN → 下载队列落盘 480×864 / 124 帧 / H.264+AAC（00:16:09 完成）→
空闲 10 分钟后看门狗自动关机（00:26:46，平台当秒停止 GPU 计费）；管理端持锁接口
`reset-circuit` 返回 200。

轮询提示：RUNNING 轮询与失败重试共用 `calculate_next_retry_delay`（`3×2^(n-1)`，封顶
`VIDEO_TASK_RETRY_DELAY_MAX_SECONDS=96`），所以上游完成后最晚约 96s 才被发现，属既定设计。

## 测试

- `tests/base/test_comfyui_instance_pool_db_lock.py`：真实测试库 + 真实连接池执行锁函数
  （获取/释放、临界区异常释放、锁被占 503、缓存失效、561 的 acquire 调用栈）。
- `tests/base/test_comfyui_instance_pool.py`：fake adapter 覆盖成员解析、并发预留、
  策略、熔断/半开、busy 独立、回调顺序、恢复计数与看门狗。
- `tests/base/test_comfyui_instance_pool_registry.py`：provider 注册/查询/重复注册。
- `tests/api/test_admin_comfyui_instance_pool.py`：fake provider 复用通用管理 API，
  证明界面与接口未绑定仙宫云。
- `tests/base/test_xiangongyun_instance_manager.py` / `tests/api/test_admin_xgy_provision.py`：
  仙宫云 adapter 与开通/销毁端点。
- `tests/base/test_autodl_pro_instance_manager.py`：AutoDL Pro adapter（四 hook 契约、
  开机前余额闸门、看门狗余额告警节流、https→http 协议降级、销毁、注册表 capabilities
  全 False；通用池行为由本文件 fake adapter 用例覆盖，不重复测）。
- `tests/base/test_autodl_pro_drivers.py` 覆盖 AutoDL Pro ref2v 和 i2v 的 provider 归属、
  注册链路和构造时的配置校验，并验证 ref2v 的 queue/history 双查判死。
- `web/tests/admin_self_hosted_instance_pool.test.js`：管理页 provider 切换、槽位编辑、
  摘池/销毁分流与策略保存。
- `tests/task/test_visual_task_uncertain_submission.py`：结果未知时禁止企业版跨实现方
  重试。
