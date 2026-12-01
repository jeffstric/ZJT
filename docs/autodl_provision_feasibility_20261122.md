# AutoDL Pro 实例"一键开通"可行性调研（2026-11-22）

> 背景：仙宫云一键开通（fb2518e89，`docs/drivers/xiangongyun_comfyui_api_config.md`）因 4090 系
> 持续无货（2026-11-21 全天 544 次 deploy 全"可用GPU不足"）阻塞真实 E2E。本报告调研把同一套
> 逻辑迁到 AutoDL.com（算力租赁）的可行性。**注意区分**：AutoDL.com 开放 API（HOST
> `api.autodl.com`，本报告对象）≠ AutoDL.Art 托管工作流 API（HOST `autodl.art`，已接
> impl 108/109，见 `docs/drivers/autodl_comfyui_api_config.md`）。两平台同属视拓云、账号通用、
> 开发者 Token 同源，但端点前缀不同（art 多一段 `/adl_dev/`），接入时严禁混用。

## 一、结论先行

**方案 1（完全复刻仙宫云三端点架构）技术可行，载体是"容器实例 Pro"**——普通容器实例
完全没有开放 API（官方对比页原文"不支持API创建管理实例"），一键开通必须基于 Pro 实例。

Pro API 覆盖了方案所需的全部原语：API 创建实例、开机/关机/释放、保存镜像/私有镜像列表、
实例状态与详情（含 ComfyUI 可用的 6006/6008 公网域名）、账户余额查询。鉴权方式与仙宫云
完全一致（`Authorization: <裸 token>`），Token 同在控制台"设置 → 开发者 Token"获取。

但有 **4 个与仙宫云的实质劣化/差异**，其中 2 个是方案设计必须吸收的：

| # | 差异 | 影响 |
|---|---|---|
| 1 | **欠费不停机**：余额到 0 实例继续计费，欠费超 ¥50 平台才"保留删除数据的权利"（仙宫云欠费自动销毁） | 防"忘关机烧钱"的风险高于仙宫云，兜底链必须加强（余额监控 + 实例内自杀脚本） |
| 2 | **镜像只能定向共享**（共享给指定用户 ID），无公开社区镜像市场（仙宫云镜像是 0 元公开发布、任何人可直接 deploy） | 一键开通流程要加"用户 ID ↔ 镜像共享"环节，或每个用户自存一份镜像；且共享镜像能否直接被 API `create` 引用**文档未写明，需实测** |
| 3 | 无"GPU 闲置自动关机"平台设置；定时关机只有控制台**单次**入口（无 API） | 平台层兜底弱于仙宫云（其 1.5h GPU 闲置关机是重要防线） |
| 4 | 闲置成本更高：Pro 系统盘 30GB ¥0.1/日起 + 扩容按日付费且不可缩容（H3 70GB 环境估 ~¥17/月 vs 仙宫云 ~¥2.3/月） | 建议默认"用完关机 + 长期闲置引导销毁（镜像保留）"策略 |

**推荐**：先做一轮小额前置实测（§八，半天、¥5-20 级花费、需用户确认），实测通过则实施
方案 1（估 5-8 人日）；实测堵死则降级方案 2（半自动绑定，2-3 人日）；方案 3
（AutoDL.Art 托管）维持现状兜底不变。

---

## 二、API 能力矩阵（含仙宫云对照）

出处：[容器实例Pro API](https://www.autodl.com/docs/instance_pro_api/)、
[Common API](https://www.autodl.com/docs/common_api/)、
[弹性部署 API](https://www.autodl.com/docs/esd_api_doc/)（企业认证专属，本方案不用）。
无官方 SDK；契约经两套独立第三方实现交叉验证（Minato-Aqukin/AutoDL-cli、wuzihuang/AUTODL-PLUGIN）。

| 能力 | 仙宫云 | AutoDL Pro | AutoDL 契约 |
|---|---|---|---|
| 创建实例 | ✅ `POST /open/instance/deploy`（image_type=community 公开镜像） | ✅ `POST /api/v1/dev/instance/pro/create` | 见下 |
| 开机 | ✅ `POST /open/instance/boot` | ✅ `POST .../pro/power_on`（payload="gpu"，暂不支持 API 无卡开机；start_command 会覆盖创建时的） | `{"instance_uuid","payload":"gpu","start_command"?}` |
| 关机 | ✅ `shutdown_release_gpu`（GPU 停费+磁盘微量费+无限保留） | ✅ `POST .../pro/power_off`（GPU 停费+数据保留 60 天） | `{"instance_uuid"}` |
| 销毁 | ✅ `shutdown_destroy` | ✅ `POST .../pro/release`（**须先 power_off**） | `{"instance_uuid"}` |
| 实例状态 | ✅ `GET /open/instance/{uuid}` | ✅ `GET .../pro/status`（GET 带 JSON body，第三方实测后端也接受 query string）→ `data:"running"`；**完整状态枚举文档未列** | `{"instance_uuid"}` |
| 实例详情 | 同上（含 ssh/password） | ✅ `GET .../pro/snapshot` → 含 `ssh_command/root_password`、`payg_price`、`usage_info`（pull_image_progress 镜像拉取进度）、**`service_6006_domain`/`service_6008_domain`**、`jupyter_domain` | 6006 域名样例 `u1-xxx.xxx.autodl.com:8443`（协议 http） |
| 实例列表 | ✅ `GET /open/instances` | ✅ `POST .../pro/list`（分页；无单实例 GET，第三方确认） | 含 `status/charge_type="payg"/timed_shutdown_at(只读)` |
| 保存镜像 | ✅ `saveimage`（须关机） | ✅ `POST .../pro/image/save` → 返回 `image_uuid`；`POST .../pro/image/private/list` 查询 | `{"instance_uuid","image_name"}` |
| 镜像分发 | ✅ 公开社区镜像市场（0 元定价） | ⚠️ 仅**定向共享**（控制台操作，共享给指定用户 ID）；不支持导入自定义镜像 | 共享镜像可否被 API create 引用**需实测** |
| 余额查询 | ✅ 账号 API | ✅ `POST /api/v1/dev/wallet/balance` → `data.assets/1000=元`（另有 accumulate 累计消费、voucher_balance 代金券） | 无请求参数 |
| 定时关机设置 | ❌ API 无（仅控制台全局 GPU 闲置关机） | ❌ API 无（仅控制台单次定时关机） | `timed_shutdown_at` 仅列表只读字段 |
| 库存查询 | ❌（deploy 报错感知） | ❌ Pro 无库存端点（弹性部署体系才有 `machine/region/gpu_stock`，企业认证专属） | 无货时 create 的报错形态需实测 |
| 微信通知 | — | ✅ `POST www.autodl.com/api/v1/wechat/message/send`（每日 50 条、每分钟 5 条） | 可做余额告警推送渠道 |

### create 完整请求体（文档原样）

```json
{
  "data_center_list": ["westDC3", "beijingDC2"],   // 选填，默认系统自动选有货地区
  "req_gpu_amount": 1,                              // 必填，1-4
  "expand_system_disk_by_gb": 0,                    // 必填，系统盘扩容 0-500GB（无数据盘字段）
  "gpu_spec_uuid": "pro6000-p",                     // 必填，规格 ID 见下表
  "image_uuid": "image-xxxxxxxxx",                  // 必填，私有镜像或附录公共基础镜像
  "cuda_v_from": 113,                               // 必填，CUDA 版本下限（113=cuda>=11.3）
  "instance_name": "API创建的实例",                  // 选填
  "start_command": "sleep 1"                        // 选填，开机后执行，失败不关机
}
```

- 计费：官方原文"默认以按量计费方式创建实例，暂不支持选择其他计费方式"（API 无包周期）
- 响应：`{"code":"Success","data":"pro-76419909953e","msg":"",...}`——`data` 即实例 UUID
- 前提：账号需**个人实名或企业认证**；第三方实测 **Pro 实例只能创建在 westDC3（西北）/beijingDC2（北京）两区**
- 第三方实测警示：**create 非幂等**（重试可能租到第二张卡）——智剧通侧必须防重（对应仙宫云 provision 端点的幂等 409 逻辑，此处为平台调用层再加一层）
- 错误响应形态（非 Success 时的 code/HTTP 状态码）：文档未写明，需实测

### GPU 规格表（官方附录）与 H3 适配

| 前台型号 | 规格ID (`gpu_spec_uuid`) | 显存 | H3 适配（≥24G 硬下限） |
|---|---|---|---|
| **4090D** | `4090D` | 24G | ✅ 生产档位（对应仙宫云 4090D 24G） |
| **5090-32G** | `5090-p` | 32G | ✅ 余量更大（P720 不压线；长视频潜力） |
| 4090-48G | `v-48g` | 2×4090=48G | ✅ 但双卡计费、贵 |
| 4080(S)-32G | `v-32g-p` | 32G（双卡口径待核） | 待核 |
| 3090-48G | `v-48g-350w` | 48G | ✅ 老卡 |
| PRO6000-96G | `pro6000-p` | 96G | 超配 |
| H800-80G | `h800` | 80G | 超配 ¥9.98/h |

注意：Pro 规格表**没有普通 4090-24G 单卡**（4090D 即 24G 档）。ComfyUI 需改用 **6006 端口**
（公网映射固定端口，启动命令加 `--port 6006`；仙宫云是 8188+域名公式，此处地址改从
snapshot API 读取）。

---

## 三、防持续计费机制（第一优先项）

出处：[充值与计费](https://www.autodl.com/docs/price/)、[省钱绝招](https://www.autodl.com/docs/save_money/)、
[容器实例数据概要](https://www.autodl.com/docs/instance_pro_data/)、[子账号](https://www.autodl.com/docs/c_user/)。

### 1. 计费语义（官方原文）

- "实例开机开始计费，关机结束计费。费用=时长×单价，时长=关机时间-开机时间，**精确到秒，最低计费0.01元**"；"**计费时长是以实例开关机时间为准，而不是以是否调用GPU计算**"→ **关机即停 GPU 费，无卡不空转计费**
- 扣费时机：整点一次 + 关机时一次
- "按量计费的实例计费价格以开机时的价格为准，中途价格变化不受影响"
- 存储：**Pro 系统盘默认 30GB ¥0.1/日，"只要当天存在此实例则当日结算最低¥0.1元"**，扩容部分按日付费（单价"以网页显示为准"，文档未公布；参考普通数据盘会员价 0.0066 元/GB/日）、**扩容后不可缩容**（克隆实例间接完成）；镜像 ¥0.01/GB/日（30GB 以下免费，最多 20 个）→ 70GB 镜像 ≈ ¥0.4/日
- 数据保留：Pro **连续关机 60 天**释放清空（普通实例 15 天），"释放后无法恢复"，无付费延长选项
- 欠费："账户余额不足时会**优先保留实例数据产生计费，不会立即释放**"；"欠费超50元，平台将保留删除数据的权利"（超 50 元未删导致的持续扣费以代金券补偿）→ **欠费不停机，烧穿到 -¥50 级才可能终止**
- 唯一文档化"余额不足自动关机"开关在**子账号**：虚拟余额不足后强制关机（子账号体系，主账号无此功能；子账号的 Pro API 能力未写明）

### 2. 实例内自动关机（官方推荐原语）

[省钱绝招](https://www.autodl.com/docs/save_money/) 场景三原文："不确定程序执行多久结束……可用
shutdown 命令（建议用完整路径 /usr/bin/shutdown）"；示例 `python train.py; /usr/bin/shutdown`。
配合 `start_command`（create/power_on 参数）即可实现"开机自启 ComfyUI + 空闲自杀"。

### 3. 智剧通侧兜底链设计（AutoDL 版，较仙宫云加强）

```
第一道：智剧通看门狗（移植 xiangongyun_instance_manager 模式，~10 分钟空闲 → power_off）
        + 新增：每 tick 查 wallet/balance，低于阈值（如 ¥2）→ 立即 power_off + Sentry 告警
第二道：实例内空闲自杀脚本（镜像预置，start_command 拉起，独立于智剧通进程）：
        ComfyUI /queue 空 + GPU 利用率低持续 N 分钟 → /usr/bin/shutdown
        ——智剧通进程死了/服务退役时，这道还活着（仙宫云版没有此道，靠平台 GPU 闲置关机补位；
          AutoDL 无该平台功能，故必须内置进镜像）
        ⚠️ **2026-12-01 已撤销**：实测与看门狗形成双重关机语义、且实例自行关机后平台侧
        无法解释，镜像改为停用存根，自动关机仅由第一道看门狗负责；代价 = 智剧通服务死亡时
        实例不自停。详见 docs/drivers/autodl_pro_comfyui_api_config.md「镜像内不再自动关机」。
第三道：控制台单次"定时关机"（无 API）：开通完成后引导用户设置（如 3 小时后），
        作超长尾巴保险丝（官方迁移文档即这么用）
第四道：资金闸门 = 小额充值（一次 ≤¥20-50）+ 智剧通余额告警（可接微信消息 API 推送）
        + 用户引导文案明示"AutoDL 欠费不会自动停机"
最后：欠费 >¥50 平台保留删除数据权利（非计费兜底，烧到 -50 级才触发）
```

**最坏情况量化**（所有兜底失效、忘关机 24h）：4090D 24G ~¥52（按 ¥2.18/h 待实测）/ 4090 24G
¥45.1（¥1.88/h）/ 5090 32G ¥66.7（¥2.78/h）+ 系统盘日费 ~¥0.6；叠加资金闸门，实际最大损失
≈ 余额 + ¥50 欠费额度。对比仙宫云：GPU 闲置 1.5h 平台关机兜底存在，同场景上限 ~¥4。

**防呆演练设计**（对应验收标准 2）：
- 实验A：kill 智剧通服务 → 重启 → 看门狗接管 → 空闲 10 分钟 power_off（账单停）
- 实验B：kill 智剧通服务且不重启 → 实例内自杀脚本兜底 /usr/bin/shutdown（账单停）
- 实验C（量化口径）：SSH 手动杀掉自杀脚本 → 无兜底 → 账单上限 = 开机时长×单价 + 系统盘日费

---

## 四、镜像机制

官方（[镜像](https://www.autodl.com/docs/image/)）："当前AutoDL不支持导入自定义镜像""保存镜像
= 关机后在更多操作中将整个系统盘保存下来""**共享镜像：保存镜像后可在操作中点击「共享」，
共享给指定的用户（对方用户ID可在页头用户名下拉获取）**"。

- 无公开社区镜像市场（仙宫云有；其 0 元公开镜像+deploy 是一键开通的关键前提）→ 流程改为：
  运营方把 H3 Pro 私有镜像**定向共享**给用户账号 ID（用户在控制台页头查自己的用户 ID 提供给
  admin），或引导用户用共享镜像开一次实例后 `image/save` 存为**自己的**私有镜像
- **共享镜像能否直接填入 API create 的 `image_uuid`：文档未写明，需实测**（§八 T1）。若可行
  则流程最简；若不可行，降级为"用户自存镜像"引导（多一步人工，仍可全自动开通）
- H3 环境移植（一次性）：Pro 实例从 `base-image-*`（PyTorch 系列）起步 → 系统盘扩容
  `expand_system_disk_by_gb≈80` → 装 ComfyUI 0.43.2 + KJNodes/rgthree/VHS + H3 四模型
  （ModelScope 内网 324MiB/s 实测，参照仙宫云迁移）→ `image/save` 固化。镜像费
  (70-30)×¥0.01 ≈ ¥0.4/日（归镜像所有者）
- 保存镜像须关机状态；API 开机不支持无卡模式（`payload` 仅 "gpu"），无卡模式（¥0.1/h）
  只能控制台操作，仅用于配环境省钱

---

## 五、库存与价格实况（2026-11-22 调研当天）

| 卡型 | AutoDL 首页标价（会员95折标注） | 仙宫云对照 | 现货 |
|---|---|---|---|
| 4090 24G | ¥1.88/时 | 4090 24G ¥1.89/时 | 需登录控制台实测（匿名 API 全 404/需鉴权） |
| 4090D 24G | 首页在列未标价（第三方参考 ~¥1.98-2.18/时，**待实测**） | 4090 D 24G ¥1.59/时 | 同上 |
| 5090 32G | **¥2.78/时，首页在售** | 5090 系仅进目录、零库存（31+ 轮实测） | 需实测 |
| 4090-48G | 双卡口径（≈2×4090 价） | D48G ¥2.59 / 48G ¥3.39/时 | 需实测 |
| 地域差异 | Pro 只能 westDC3/beijingDC2 两区（第三方实测），分主机定价"以网站显示为准" | — | — |

- 库存判定：Pro API **无库存查询端点**——无货时 create 报错（对应仙宫云"可用GPU不足"文案
  映射），具体报错形态需实测；市场页/控制台接口均需登录态（控制台内部接口 `instance/allocate`、
  `instance/timed/shutdown`、`wallet/balance` 已从 JS bundle 确认存在，但属登录态内部契约，
  不作为集成依据）
- H3 单条成本估算（仙宫云实测 124帧/640×1152/5.17s = 313.55s GPU 时口径）：

| 档位 | 单价 | 每条成本 | 每视频秒 | vs 仙宫云 ¥0.0268/s |
|---|---|---|---|---|
| 4090 24G | ¥1.88/h | ¥0.164 | ¥0.0317 | +18% |
| 4090D 24G | ¥1.98-2.18/h（待实测） | ¥0.172-0.19 | ¥0.0334-0.0368 | +25~37% |
| 5090 32G | ¥2.78/h（按算力 +27% 线性提速估） | ¥0.19 | ¥0.0369 | +38%（不提速 +75%） |

  即便贵 18-38%，仍低于 AutoDL.Art 托管 API 的 ¥0.0446/s（720p 折算口径）约 29%；5090 32G
  显存余量对 1344×768/15s 长视频有潜力（24G 档 640×1152@124帧 峰值 23.8G 压线）。

---

## 六、方案映射表（仙宫云 fb2518e89 → AutoDL Pro）

| 仙宫云组件 | AutoDL 对应 | 改动量 |
|---|---|---|
| `deploy_instance`（POST /open/instance/deploy，image_type=community） | `pro_create`（POST .../pro/create，image_uuid=共享镜像） | 小（参数映射 + create 防重） |
| `query_instance_status`（GET /open/instance/{uuid}） | `pro_status`（GET status）+ 地址改走 `pro_snapshot`（service_6006_domain） | 小-中（地址不再可计算，需缓存；跨开关机稳定性需实测） |
| `_boot_instance`（POST boot，空字段省略坑） | `pro_power_on`（payload="gpu"；start_command 覆盖语义记录在案） | 小 |
| `shutdown_release_gpu` | `pro_power_off` | 小（语义差异：AutoDL 关机免费保留 60 天；仙宫云收微量磁盘费无限保留） |
| `destroy_instance`（shutdown_destroy） | `pro_power_off` + `pro_release` 两步 | 小 |
| ComfyUI 地址公式 `https://{uuid}-8188.container.x-gpu.com` | snapshot `service_6006_domain`；ComfyUI 启动命令 `--port 6006` | 中 |
| 公开镜像市场（0 元） | 定向共享（用户 ID）或用户自存镜像 | 中（流程 + 引导文案） |
| 部署期间不计费（实测） | create 后镜像拉取期是否计费**未写明**（snapshot 有 pull_image_progress 可轮询） | 观测项 |
| 看门狗（计数+/queue+空闲→关机） | 同构移植 + **新增余额阈值监控**（wallet/balance） | 中 |
| 平台 GPU 闲置关机（1.5h 兜底） | 无 → **实例内自杀脚本内置镜像**（start_command 拉起） | 新增 |
| 欠费自动销毁（平台兜底） | 无（欠费不停机）→ 余额告警 + 引导文案 | 新增 |
| `XGY_PROVISION_*` 常量 | `AUTODL_PROVISION_*`（gpu_spec_uuid="4090D"、image_uuid、cuda_v_from、expand_system_disk_by_gb） | 小 |
| 配置键 `xiangongyun.*` | **`autodl_pro.*`（新前缀）**——注意既有 `autodl.*` 已被 AutoDL.Art 托管 API（impl 108/109）占用，严禁撞车；三 base + example 同步 | 小 |
| `XiangongyunApiError` + `_parse_platform_error` | 平行实现（响应形态 `{code:"Success"}`，错误形态需实测后定） | 小 |
| 前端 `xgyProvisionModal`（三步进度/15s 轮询/sessionStorage） | 复制改造为 autodl_pro 版（或泛化多平台） | 小-中 |
| 端点幂等 409/错误文案映射/两段销毁确认 | 同构复用（错误关键字按 AutoDL 实测报错重映射） | 小 |

**红线沿用**：费用归属（用户 token）、24G 显存下限、Token 脱敏（is_sensitive/不进 URL/日志只打
code）、规则 1（asyncio.to_thread）/R4/R6/R7、fork pid 守卫先行、烧钱操作先确认。

## 七、工作量估计

| 项 | 估时 |
|---|---|
| 后端管理器（新 `autodl_pro_instance_manager.py` 平行实现，复用仙宫云模式：RLock+看门狗+pid 守卫+余额监控） | 2-3 天 |
| 端点三件套 + 配置键 + 常量 + 三 base | 0.5-1 天 |
| 前端弹窗 + i18n | 0.5-1 天 |
| H3 环境移植做镜像（一次性，运营侧，含小额花费） | 0.5-1 天 |
| 测试（pytest 单测/契约桩 + vitest 前端） | 1-1.5 天 |
| E2E（含账单验证 + 防呆演练）+ 文档 | 1 天 |
| **合计（方案 1）** | **5.5-8 人日** |
| 方案 2（半自动绑定：跳过 create/镜像环节，仅绑定+开关机+看门狗） | 2-3 人日 |

## 八、需实测确认清单（文档没写、按实测定案）

| # | 事项 | 实测方法 | 花费 |
|---|---|---|---|
| T1 | **共享镜像能否直接被 API create 引用**（`image_uuid` 填共享镜像 ID） | 运营方把任意小镜像共享给测试账号 → 测试账号 token 调 create | 按量几分钟 ~¥0.1 |
| T2 | 4090D 规格精确价格与 Pro 两区（westDC3/beijingDC2）**当前有货情况** | snapshot 响应 `payg_price`/控制台市场页登录查看；create 探测 | 0（查询）/失败不计费待核 |
| T3 | create 无货时错误形态（HTTP 状态码/响应体）——错误文案映射依据 | 对无货卡型发 create | 0 |
| T4 | create 后镜像拉取期是否计费、状态枚举全集（booting?/pulling?） | 创建一次观察 list/status/snapshot 各阶段 | ~¥0.1-1 |
| T5 | `service_6006_domain` 跨 power_off/power_on 是否稳定（决定地址缓存策略） | 同一实例开关机两次对比 snapshot | ~¥0.2 |
| T6 | 错误响应形态（token 无效/余额不足的具体 code 字段值） | 假 token / 低余额账号调 create | 0 |
| T7 | 子账号能否使用 Pro API / 余额不足强制关机对 Pro 实例生效性 | 若走子账号硬闸门路线 | 0 |
| T8 | 共享镜像的使用是否向被共享方收镜像费 | T1 时查被共享方账单 | 0 |

前置实测合计花费 **¥5-20 级**（多次短时 4090D/4090 开关机），**执行前需用户单独确认**（红线 7）。
实施前置条件：用户 AutoDL 账号已完成**个人实名认证**（Pro API 硬性前提）+ 小额充值。

## 九、E2E 验证设计（对应验收标准）

1. **全新部署一键开通**：admin 粘贴 AutoDL 开发者 Token → provision（create+防重）→ 15s 轮询
   confirm（status/pull_image_progress → running + ComfyUI /system_stats 就绪，6006 域名探活）
   → 自动写 `autodl_pro.api_key/instance_uuid` → type 37 出片 → 空闲 10 分钟看门狗 power_off
   → **账单验证**：关机 1h 后 wallet/balance `accumulate` 与控制台账单无增量（除系统盘日费）
2. **防呆演练**：§三实验 A/B/C（杀智剧通进程、杀智剧通+靠实例内脚本、全灭量化口径）
3. **回归**：仙宫云 91+ 用例零改动零影响（AutoDL 平行新增，不动仙宫云代码路径）；
   `tests/base` 断言任务 37 implementations 精确列表的测试需同步追加（1ad9275f 教训）
4. **文档同步**：`docs/drivers/autodl_pro_comfyui_api_config.md`（接入配置+一键开通章节，
   蓝本=仙宫云文档结构）+ 驱动文档
5. 真实创建计费实例的步骤均单独标注、执行前请用户确认（红线 7）

## 十、主要出处

- [容器实例Pro API](https://www.autodl.com/docs/instance_pro_api/) / [Common API](https://www.autodl.com/docs/common_api/) / [弹性部署 API](https://www.autodl.com/docs/esd_api_doc/)（企业认证，未采用）
- [充值与计费](https://www.autodl.com/docs/price/) / [省钱绝招（/usr/bin/shutdown）](https://www.autodl.com/docs/save_money/) / [Pro 数据概要](https://www.autodl.com/docs/instance_pro_data/) / [实例数据](https://www.autodl.com/docs/instance_data/) / [镜像](https://www.autodl.com/docs/image/) / [子账号](https://www.autodl.com/docs/c_user/) / [微信消息](https://www.autodl.com/docs/msg/) / [迁移实例（定时关机用法）](https://www.autodl.com/docs/migrate_instance/) / [Pro 概要（API 能力对比）](https://www.autodl.com/docs/instance_pro/)
- 第三方交叉验证：[Minato-Aqukin/AutoDL-cli](https://github.com/Minato-Aqukin/AutoDL-cli)、[wuzihuang/AUTODL-PLUGIN](https://github.com/wuzihuang/AUTODL-PLUGIN)（26 端点盘点）
- 控制台内部接口存在性：`www.autodl.com/assets/index-*.js` bundle 分析（2026-11-22，仅作佐证）
