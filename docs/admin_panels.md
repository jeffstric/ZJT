# 管理后台使用说明

本文档介绍管理后台的功能和使用方法。

## 访问入口

1. **顶部导航栏**：管理员登录成功后，首页会立即刷新当前用户角色，并在顶部导航栏显示「管理后台」按钮。**全局管理员与分组管理员（大组和任意层级子组的管理员）都有这个入口**：首页按 `GET /api/user/role` 返回的 `role == 'admin'` 或 `is_group_admin == true` 判断，入口只是一个跳转，真正的边界仍由后台各接口的鉴权保证
2. **直接访问**：访问 `/admin` 路径

## 权限要求

- 需要登录，且是全局管理员（用户角色为 `admin`）或分组管理员（有归属分组且被任命为该分组的管理员，见「9. 用户分组」）
- 分组管理员进入后**只有「用户管理」一个模块**（分「成员」「分组」两个页签，见 9.2.1），其余模块不可见、对应接口返回 403
- 普通用户访问管理后台会被拒绝并跳转

## 如何成为管理员

### 方式一：首个注册用户（推荐）

**系统会自动将第一个注册的用户设置为管理员**。

首次安装系统后，第一个注册的用户将自动：
1. 获得 `admin` 角色
2. 跳转到管理后台进行快速配置
3. 配置完成后引导查看使用手册

### 方式二：数据库手动设置

如果需要手动添加管理员，可在数据库中执行以下 SQL：

```sql
UPDATE users SET role = 'admin' WHERE phone = '你的手机号';
```

### 方式三：现有管理员设置

已有管理员可以在「用户管理」页面将普通用户提升为管理员。

## 功能模块

### 1. 仪表盘

显示系统概览数据：

| 指标 | 说明 |
|------|------|
| 用户总数 | 系统注册用户总数 |
| 3天活跃工作流 | 最近3天有更新的工作流数量 |
| 月活用户 | 当月活跃用户数量（需手动点击查询） |
| 队列积压 | 各调度队列待处理/处理中/停滞数量，15 秒自动刷新 |

#### 1.0 队列积压看板

位于统计卡片和模型成功率分析之间。接口 `GET /api/admin/dashboard/queues` 只读聚合下列队列，单表失败不影响其它卡片：

| 卡片 | 数据源 | 停滞（红） | 积压（黄） |
|------|--------|------------|------------|
| 媒体下载 | `download_queue`（附 `ai_tools.status=6`） | 处理中创建过久，或有积压但近窗口无成功 | 待处理+处理中 ≥ 20，或租约过期 |
| 视频生成 | `tasks` `task_type=generate_video` | 处理中/等待态 `updated_at` 过久 | 未完成 ≥ 50，或排队已过 `next_trigger` |
| 音频生成 | `tasks` `task_type=generate_audio` | 同上 | 未完成 ≥ 30，或逾期未调度 |
| 异步任务 | `async_tasks` | 排队/处理中更新过久 | 未完成 ≥ 30 |
| 宫格生图 | `grid_image_tasks` | 同上 | 未完成 ≥ 30 |
| 剧本拆分 | `script_split_task` | 执行中且租约过期 | 排队+执行中 ≥ 8 |
| 流水线步骤 | `ai_tool_pipeline_steps` | `status=1` 且 `updated_at` 过久 | 待处理+处理中 ≥ 50 |
| RunningHub 槽位 | `runninghub_slots` | 占用 ≥ 上限 | 占用 ≥ 上限的 80% |
| Agent 对话 | `agent_tasks` | `running` 过久 | pending+running ≥ 20 |

卡片颜色：绿=正常，黄=积压，红=停滞。停滞分钟数读动态配置 `download_queue_health.stale_minutes`（默认 30）。阈值常量见 `config/constant.py` `QueueBacklogConstants`。停留在仪表盘时每 15 秒轮询一次，切走页面即停止。

实现：`services/queue_backlog.py`，API 经 `asyncio.to_thread` 调用，不阻塞事件循环。

#### 1.1 模型成功率分析

仪表盘下方展示模型成功率分析图表和表格。模型列表由后端根据 `config/unified_config.py` 中启用的视频类任务配置动态生成，新增模型后无需前端改动；前端会隐藏调用量为 0 的模型，仅展示有实际数据的模型：

- **数据来源**：`implementation_attempts`（每次实现方尝试的成功/失败），JOIN `ai_tools.type` 聚合；**不**直接按 `ai_tools` 终态计数。这样供应商重试时失败可正确归因到实际失败的实现方。
- **attempt 写入**：任务首次提交时由 `visual_task` 写入 `attempt_number=1`。判断依据是「该任务是否已有 attempt 记录」，**不是** `ai_tools.implementation` 是否为空。画布创建任务时会预写 `implementation`（用于分辨率/算力），不影响首次 attempt 记录。供应商重试由 `ImplementationRetryPipelineDriver` 写 `attempt_number>=2`。
- **日期范围筛选**：支持今天、3 天、7 天快捷筛选，也支持开始日期和结束日期自定义筛选。
- **模型选择**：支持按模型类型选择展示范围，可全选或清空。
- **汇总卡片**：展示总调用次数、成功次数、失败次数、平均成功率。
- **每日趋势图**：使用 ECharts 折线图在同一个图中展示每日模型成功率和调用数量，左侧 Y 轴为成功率，右侧 Y 轴为数量，不同模型使用不同颜色。图表支持「混合 / 成功率 / 数量」三种展示模式切换，默认展示**数量**。
- **每日堆积柱状图**：按日期展示不同模型的调用量堆积，便于比较每日调用结构。
- **玫瑰图**：按所选日期范围汇总不同模型调用量，展示模型使用占比对比。
- **分组表格**：按模型类型分组，点击模型行可展开查看各实现方/供应商的成功率和平均耗时。暂未产生调用的模型会显示为 0 次。

#### 1.2 用户每日统计

仪表盘末尾展示各用户每日算力消耗统计，供管理员分析算力开销分布：

- **数据来源**：`computing_power_log` 中 `behavior='deduct'` 的扣减记录，JOIN `users` 表取昵称/备注，按「日期 + 用户」聚合消耗算力与扣减次数；有管理员备注的用户优先展示备注，便于识别。
- **时间筛选**：支持今天、3 天、7 天快捷筛选，也支持开始/结束日期自定义筛选（与模型分析一致）。
- **汇总卡片**：展示总消耗算力、消耗用户数、日均消耗。
- **每日消耗堆积柱状图**：按日期展示各用户算力消耗堆积，取总消耗 Top10 用户，其余归入「其他用户」。
- **分组表格**：按总消耗降序列出用户（排名、用户、消耗算力、消耗次数、活跃天数），点击用户行可展开查看该范围内每日消耗明细。所选范围内暂无消耗记录时展示空状态。

### 2. 用户管理

#### 2.1 用户列表

- **搜索**：按手机号搜索用户
- **筛选**：按状态（正常/待审核/禁用）、角色（用户/管理员）筛选
- **分页**：支持分页浏览
- **账号列**：手机号和邮箱合并为一列显示，由于用户只会绑定其中一种账号，列表中优先显示手机号，其次显示邮箱
- **注册时间**：列表默认只显示注册日期，鼠标移动到日期上可查看完整时间
- **操作按钮**：智剧通Token按钮在列表中以窄按钮 `Token` 显示，鼠标移动到按钮上可查看完整开启/关闭状态
- **角色配置**：管理员/普通用户的角色切换入口已移入用户详情弹窗，列表中仅展示当前角色
- **分组列**：展示用户当前所属分组（未分组显示灰色「未分组」徽标）

#### 2.2 用户操作

| 操作 | 说明 |
|------|------|
| 查看详情 | 查看用户完整信息（ID、手机号、角色、状态、算力、邀请码、渠道推广等级、注册时间） |
| 调整算力 | 增加或扣减用户算力（需填写原因） |
| 资产库容量 | 设置用户资产库容量上限（GB，0=不限制，默认 2GB），弹窗展示当前用量与资产数。资产文件永久存放，按用户记录已用容量；管理员清除资产后自动扣减（见 docs/backend/asset_library.md） |
| 审批登录 | 对状态为"待审核"的用户进行审批通过 |
| 开佣金/关佣金 | 开启或关闭该用户的渠道现金佣金（非社区版）。默认用户邀请链接只发算力；开启后其邀请的充值才会产生佣金 |
| 启用/智剧通Token | 开启或关闭用户的智剧通Token功能（非社区版） |
| 调整有效期 | 调整用户智剧通Token的过期时间（非社区版，需Token已启用） |
| 设组 | 把用户归入某个分组或移出分组（每个用户最多属于一个分组），详见「用户分组」章节。更换分组会同时撤销 TA 原分组的分组管理员身份 |
| 禁用/启用 | 切换用户状态 |
| 角色切换 | 在用户详情弹窗中将普通用户提升为管理员，或将管理员调整为普通用户 |

#### 2.3 算力调整

- 正数表示增加算力
- 负数表示扣减算力
- 必须填写调整原因
- 算力不能为负数（自动限制为0）

### 3. 系统配置

管理系统全局配置项。

#### 3.1 配置列表

- **搜索**：按配置键名搜索
- **分页**：支持分页浏览
- **列信息**：配置键、配置值、类型、描述、是否敏感、更新时间

#### 3.2 配置操作

| 操作 | 说明 |
|------|------|
| 快速配置 | 引导式配置向导，支持按分类（大模型/多媒体，多媒体合并生图+生视频+其他）选择服务商并填写API密钥 |
| 初始化配置 | 初始化系统默认配置 |
| 刷新缓存 | 刷新配置缓存使修改生效 |
| 编辑 | 修改配置值（支持字符串、数字、布尔、JSON类型） |
| 查看历史 | 查看配置项的修改历史记录 |

#### 3.3 快速配置弹窗

快速配置采用两栏模式：
- **左侧面板**：按分类标签（大模型、多媒体）展示服务商卡片；每个分类内推荐供应商（带 ★ 徽章）优先排在最前，其余按内部编号排列。「多媒体」合并了生图/生视频/其他三类。生图与生视频共用同一配置键的服务商（多米、火山引擎、火山引擎海外版、聚合站 1-5）在多媒体分类中各只有**一个条目**，选中即同时覆盖生图与生视频。点击未选中的卡片即选中；点击已选中的卡片**不会取消选中**，而是联动右侧面板滚动定位到该服务商的配置卡片（短暂高亮）。取消选中请使用右侧配置卡片右上角的 ✕（按 `baseName` 整组移除，如火山大模型/多媒体条目一起取消）
- **Autodl特惠广场独立密钥**：「多媒体」分类中 **AutoDL.Art**（MiniMax H3 ComfyUI 工作流，配置键 `autodl.api_key`）与 **Autodl特惠广场**（通用 Token，当前用于万相 3.0 转发，配置键 `autodl_cheap.api_key`）是两个独立接入模块，各自一张配置卡片、独立保存，互不同步。特惠广场 Token 与 ComfyUI 分组 Token 是两种不同密钥，不可混用；万相驱动和实现方可用性检查均不回落到 `autodl.api_key`。两者的 Token 都在 AutoDL.Art 令牌管理页获取，均**不是** `autodl_pro.api_key`（后者属于 AutoDL Pro 自托管 ComfyUI，是另一个平台）
- **实例站点引导**：聚合站卡片的描述文案为「例如: openlux 等中转站」，其中站点名 openlux 本身渲染为指向注册页的超链接（[openlux](https://www.openlux.ai/register?aff=OIt4)），引导用户去对应站点注册并获取 API Key。链接在 `web/js/admin.js` 的 `PROVIDER_DEFINITIONS` 中通过可选字段 `exampleName` / `exampleUrl` 配置：描述文案中出现 exampleName 时，该名称被替换为指向 exampleUrl 的超链接（静态 i18n 文案 + 常量 URL，无用户输入），未配置则描述显示纯文本（聚合站 2-5 暂未配置，待定站点后补充）
- **右侧面板**：选中服务商的配置表单，支持保存、测试连接、移除操作
- **密钥毛玻璃遮罩**：右侧配置卡片中的密钥字段（api_key/token/app_key/access_key/secret_key/asset_api_key）默认覆盖一层毛玻璃遮罩，密钥不可见；点击输入框右侧的眼睛按钮后移除遮罩显示完整密钥，再次点击眼睛可重新遮住。空字段不显示遮罩，可直接输入。共享同一密钥的条目（按 `baseName` 分组，如火山大模型/多媒体）眼睛状态同步。每次打开弹窗遮罩恢复默认遮住状态
- **条件字段与开关**：字段支持 `visibleIf` 条件显示（如火山引擎（多媒体）卡片填写 API Key 后才出现「真人库（私域素材库）」开关，开关开启后才展开 Access Key / Secret Key / 素材库地址）与 `switch` 开关类型（勾选 = asset_library、取消 = face_mask，映射同一配置键 `volcengine.human_asset_mode`）
- **自动勾选**：打开弹窗时读取已有配置，必填字段（如 api_key/token）已有值的服务商自动选中。共享同一配置键的条目会**同时勾选**（如 `volcengine.api_key` 对应的火山大模型与多媒体条目），即配置一份 Key 后多媒体标签打勾（大模型标签也打勾）
- **分类 tab 自动跳转**：打开弹窗默认停留在大模型分类；配置为异步逐项加载，全部加载完成后会自动跳到第一个有已配置服务商的分类。若用户在加载期间已手动点击过分类 tab，则尊重用户当前选择、不再自动跳转（避免加载完成后把用户刚选的分类覆盖回大模型）
- **自动取消选中**：保存某服务商配置后，若其密钥（api_key/token）为空，左侧选中自动撤销、右侧配置卡片随之移除；共享同一密钥的 `baseName` 整组一并撤销（与「自动勾选」规则互为正反）。重新点击左侧卡片即可再次选中并填写
- **进度指示**：显示已选择和已配置的服务商数量及进度条。跨分类共享同一凭证的服务商（如火山大模型/多媒体）按 `baseName` 合并计数，填一份 Token/Key 即计为「已配置 1」
- **一键选择（快速选择）**：自动选中当前推荐方案——**DeepSeek 大模型** + **多米**（单条目即覆盖生图/生视频，共享同一 Token）。智剧通 API 正在逐步下线，不再带「推荐」标签，也不再作为快速选择默认项
- **社区版限制**：社区版用户无法选择标记为"商业版专属"的服务商

#### 3.4 敏感配置

- 敏感配置值默认显示为星号遮罩
- 点击"查看"按钮可弹窗显示完整值
- 弹窗中提供复制功能
- 配置历史中敏感值显示为"已脱敏"

### 4. 实现方管理

管理AI服务实现方（服务商）的配置。

#### 4.1 使用说明

- **优先级**：同一类型有多个实现方时，按排序值从小到大依次尝试
- **算力消耗**：不同实现方消耗的算力不同，修改前请确认

#### 4.2 分组展示

实现方按 `driver_key` 分组展示（如图生视频、文生视频等），每组包含：

| 列 | 说明 |
|------|------|
| 排序值 | 数字越小优先级越高，可直接编辑 |
| 名称 | 实现方标识名 |
| 显示名称 | 实现方展示名称，标记"使用中"为当前默认 |
| 算力配置 | 支持按时长配置不同算力值，可恢复默认值 |
| 描述 | 实现方功能描述 |
| 调整优先级 | 同组有两个及以上实现方时显示六点拖拽手柄，可上下拖拽调整顺序 |

启用开关的显示与运行时同口径：代码级硬禁用的实现方（`config/unified_config.py` 中 `enabled=False`）始终显示为禁用，不受数据库中启用值的影响；其余实现方以数据库配置为准，没有配置时默认启用。

#### 4.3 拖拽调整优先级

- 按住行尾“调整优先级”列的六点手柄，将实现方拖到同组目标行后松开；不支持跨 `driver_key` 分组拖放。
- 同组有两个及以上实现方时才显示拖拽手柄；只有一个实现方时隐藏。
- 放下后按页面新顺序将整组 `sort_order` 重排为从 0 开始的连续值，通过 `POST /api/admin/implementation-configs/sort-order` 批量保存。
- 搜索框有关键字时同样可以拖拽，重编号仍按**完整分组**进行：被过滤掉的行会一并重新编号，相对顺序不变，不会与可见行的排序值冲突。
- 保存期间禁用手柄和排序输入；保存成功或失败后都会重新加载服务端顺序，失败时给出错误提示，避免本地顺序与生效优先级不一致。
- 拖拽或手动修改排序值后，刷新完成会恢复之前的页面滚动位置，避免跳回页面顶部。
- 数字越小优先级越高；拖拽排序与手动修改排序值共用同一套后端配置，不影响启用状态、算力配置和用户固定选择。

#### 4.4 算力配置

- 支持按视频时长分别配置算力消耗（如5s、10s等）
- 无时长选项的实现方使用固定算力值
- 可一键恢复为默认算力值

### 5. 模型管理（大模型分段计费）

管理 LLM 模型的启用状态，以及「供应商 × 模型 × token 区间」的算力计费档位。

#### 5.1 模型列表

| 列 | 说明 |
|------|------|
| 展开 | 展开查看该模型的供应商分段计费配置 |
| 启用状态 | 关闭后前端模型选择器不再展示该模型 |
| 计费档位 | 摘要：`N档 · M供应商`；未配置显示「未配置」 |

#### 5.2 分段计费说明

数据表：`vendor_model`（同一供应商-模型可有多行档位）。

| 字段 | 含义 |
|------|------|
| `raw_token_threshold` | 分段上界：当本次 `raw_input_token ≤` 此值时使用本档；`NULL` 表示无上限兜底档 |
| `input/out/cache_token_threshold` | 每 N 个 token 消耗 1 点算力（由单价自动换算）。`input`=缓存未命中输入价、`cache`=缓存命中输入价、`out`=输出价 |
| `commission_rate` | 抽成 0~1；计费 `算力 = 阈值算力 × (1+抽成)` |
| `time_period` | 计费时段：`normal`=不分峰谷（默认，向后兼容）、`peak`=高峰、`off_peak`=空闲。详见 5.6 峰谷计费 |

- **1 点算力 = 0.04 元**
- **录入方式**：界面主填 **元/百万 token（供应商成本）**，`threshold = 0.04 × 10⁶ / 单价`
- **用户收费** = 成本价 × (1+抽成)；前后对比以「钱」展示
- 删除全部档位后该模型调用无法扣费（算力记为 0），请至少保留一档

#### 5.3 操作

- **页面顶部「负责模型」**：全局选择用于 AI 自动配置价格的大模型，展示为 **供应商 / 模型名**（如 `deepseek / deepseek-v4-pro`）；同一模型挂多家供应商时分列多条。默认 `deepseek / deepseek-v4-pro`
- **展开行**：按供应商展示档位；非 `normal` 档位在区间旁显示高峰/空闲标签；内联改成本单价与抽成
- **添加/编辑档位**：供应商、计费时段（通用/高峰/空闲）、分段上界、输入/输出/缓存成本（元/百万）、抽成%
- **列表中的元/百万价格**：由系统按阈值公式反算展示，**不是**大模型实时计算
- **AI 生成方案**：自然语言 → 提案 → **金额前后对比确认** → 应用
- **删除档位**：二次确认后立即生效

#### 5.4 AI 改档

```
POST /api/admin/models/{id}/billing/ai-propose       # 生成提案（不写库）
POST /api/admin/models/{id}/billing/ai-apply         # 确认后批量应用
POST /api/admin/models/{id}/billing/reset-defaults   # 还原代码默认档位（?vendor_id=）
```

**行为约定**：

- 单价换算由大模型完成；系统内部统一为 **元/百万 token**
- 提示词要求：`元/千 tokens × 1000 = 元/百万`（例：0.0010→1.0，0.0020→2.0，命中 0.00020→0.2）
- 大模型若无法可靠换算/无法确定档位，必须返回 `{"ok":false,"error":"..."}`，接口以 **400** 展示原因，**不生成可确认的错误提案**
- 成功方案仍需管理员在对比弹窗中点「确认应用」后才写库

#### 5.5 还原默认档位

代码默认目录：`config/default_vendor_model_billing.py`（按 `vendor_name` + `model_name` 登记）。

```
POST /api/admin/models/{id}/billing/reset-defaults?vendor_id=可选
```

- **作用**：删除目标供应商-模型下现有档位，再按代码默认重建（含抽成、分段）
- **范围**：`vendor_id` 为空时还原该模型在目录中登记的**全部**默认供应商；传入则只还原该供应商
- **限制**：未在目录中登记的模型/供应商会返回 400，无法还原
- **UI**：模型计费展开区「还原默认档位」；各供应商旁「还原该供应商默认」
- 新增模型或改官方价后，请同步维护默认目录

#### 5.6 峰谷计费（Peak / Off-peak）

部分供应商（如 DeepSeek 官方自 2026-08-17）采用峰谷定价：高峰时段价格为空闲时段的倍数。

- **高峰时段**（北京时间，左闭右开）：**周一至周五** `9:00-12:00`、`14:00-18:00`；其余（含周末全天）为空闲。
  自 2026-08-23 00:00（北京时间）起周末全天为空闲；此前周末同时段同为高峰，历史补扣按旧规则
- **时段定义**：常量 `config/constant.py` → `PeakValleyBillingConstants.PEAK_TIME_RANGES` / `PEAK_WEEKDAYS` / `WEEKEND_OFF_PEAK_FROM`
- **判断工具**：`utils/billing_period.py` → `get_billing_period(dt)`（固定 UTC+8，不依赖系统时区库，星期与小时均按北京时间判定）
- **配置方式**：同一「供应商 × 模型 × token 区间」下分别配置 `peak` 与 `off_peak` 两档；`normal` 表示不分峰谷（旧模型默认值，完全向后兼容）
- **扣费时机**：按 `token_log.created_at`（调用发生时间）判断时段，而非后台扣费任务执行时间，避免跨时段边界算错
- **选档兜底**（三级，确保不漏扣）：① 当前时段精确档 → ② `normal` 档 → ③ 其余时段档。即未配峰谷的模型自动回退 `normal`，配错也不会漏扣
- **扣费流水**：`computing_power_log.note` 记录 `时段(调用:peak, 命中档:peak, 判定:调用时间)` 便于审计；入参缺失按当前时间兜底时标记 `判定:当前时间兜底`，对账可区分
- **官方 DeepSeek**：迁移 `20260813_vendor_model_time_period` 已为其 `flash/pro` 初始化峰谷两档；`flash-vision-exp` 由迁移 `no_123_20260901_ds_vision_peak_valley` 修正为峰谷两档（与 flash 同价）；其他中转商（zjt_api / 火山）是否峰谷需在界面按实际计费规则单独配置
- **时段说明展示**：模型管理页顶部「大模型分段计费说明」与「AI 生成方案」目标计费模式下拉旁均标注峰谷具体时段（北京时间周一至周五 9:00-12:00、14:00-18:00 高峰，其余含周末全天空闲）；计费档位弹窗时段下拉下方 hint 同步说明

> DeepSeek 官方峰谷价（元/百万 token）：flash 高峰 3/9/0.10、空闲 1.5/4.5/0.05；pro 高峰 9/27/0.30、空闲 4.5/13.5/0.15；flash-vision-exp 与 flash 同价（高峰 3/9/0.10、空闲 1.5/4.5/0.05）。

### 6. 签到管理

管理用户每日签到功能的配置。

| 配置项 | 说明 |
|--------|------|
| 启用签到 | 开关签到功能 |
| 基础奖励 | 每次签到获得的算力值 |
| 连续签到奖励 | 开关连续签到额外奖励 |
| 奖励阶梯 | 配置连续签到天数与对应每日额外奖励 |

**奖励阶梯语义**：达到第 N 天（含当天）起，每日奖励 = 基础奖励 + 该档每日额外奖励，持续到断签归零（非一次性奖励）。例如基础 8、阶梯 `3/18`：第 1~2 天每天 8，第 3、4、5…天每天 26。管理页「奖励预览」表格按当前填写内容实时展示各区间奖励，保存前可核对跳档日。

### 7. 媒体缓存管理

管理媒体文件本地缓存策略。入口：侧边栏「媒体缓存」。配置项写入 `system_config` 表（键前缀 `media_cache.`），运行时由 `utils/media_cache.py` 与 `task/scheduler.py` 读取消费。详见 [媒体文件缓存管理方案](媒体文件缓存管理方案.md)。

本页面向用户开放的配置项：

| 配置项 | 配置键 | 类型 | 说明 |
|--------|--------|------|------|
| 启用媒体缓存 | `media_cache.enabled` | bool | 媒体文件本地缓存总开关 |
| 文件保留天数（保持时长） | `media_cache.max_days` | int | 超过该天数的缓存文件将被清理（0=不限制） |
| 最大缓存容量（最大磁盘大小） | `media_cache.max_size_gb` | int | 缓存总大小超过该容量时按最旧优先清理，单位 GB（0=不限制） |
| 启动时执行清理 | `media_cache.cleanup_on_startup` | bool | 服务启动时自动执行一次缓存清理 |
| 定时清理间隔 | `media_cache.cleanup_interval_hours` | int | 周期性执行缓存清理的间隔（小时） |

> 注：
> - 保留天数为「天」、最大缓存容量为「GB」，二者均为整数；填 `0` 表示不限制。
> - **缓存目录 `media_cache.cache_dir` 不开放给用户配置**（固定走 YAML/元数据默认值，如 `upload/cache`）；本页不展示、不读写该键。
> - 修改保存后立即生效（配置缓存 TTL 30 秒内全节点感知），清理阈值在下次清理任务执行时按新值计算。

#### 数据接口

媒体缓存配置页复用通用配置接口，无新增后端接口：
- 读取：`GET /api/admin/config?keyword=media_cache.`
- 保存：`PUT /api/admin/config/batch`（批量更新本页开放的 `media_cache.*` 键，不含 `cache_dir`）

### 8. 通知中心

展示系统通知和版本更新信息。

#### 8.1 版本升级提示

当检测到新版本时，显示升级横幅：
- 最新版本号
- 更新日志内容
- 完整更新日志链接

#### 8.2 二进制依赖提醒

- **版本升级所需依赖**：新版本可能需要的二进制工具，提供下载链接
- **本地缺失依赖**：检测当前环境缺失的二进制工具，显示工具名称、描述、下载地址和放置路径

#### 8.3 通知列表

- **通知类型**：公告、维护、新功能、安全
- **通知级别**：info、warning、error、success
- **操作**：标记单条已读、全部标记已读
- **未读角标**：侧边栏菜单显示未读数量（超过99显示"99+"）
- **自动轮询**：每30秒自动轮询新通知

### 9. 用户分组

分组支持**无限层级嵌套**（组中组）：每个分组有一个父分组，顶级分组的父分组为空。用户仍是**单组制**：每个用户最多直接属于一个分组，NULL=未分组。

#### 9.1 两类管理员

| 身份 | 判定 | 能进入的后台 | 管理范围 |
|------|------|--------------|----------|
| 全局管理员 | `users.role = 'admin'` | 完整后台 | 全部分组与用户 |
| 分组管理员 | `users.is_group_admin = 1` 且有归属分组 | 仅「用户管理」一个模块（成员 / 分组两个页签；侧栏只剩返回首页 / 用户管理 / 退出） | **所在分组及其全部后代分组**的分组结构与成员归属；并可把自己账户里的算力分给成员 |

- 分组管理员身份**绑定归属**：管理员就是所在分组的管理员。用户换组时同一条 UPDATE 把 `is_group_admin` 清零（`UsersModel.set_group_membership`），不会留下悬空授权。
- 分组管理员的 `role` 仍是 `user`：仪表盘、用户列表（`/api/admin/users`）、报表、系统配置等接口仍走 `require_admin`，对其返回 403；只有分组相关接口（含「用户管理 → 成员」页签的 `GET /api/admin/members` 与分配算力 `POST /api/admin/members/{user_id}/power-transfer`）走 `require_group_admin`。
- **层层嵌套的权限边界**：任意层级的管理员都只能管自己的子树——管不到上级分组、兄弟分组、其他分组，以及这些分组里的用户。

#### 9.2 操作与约束

| 操作 | 全局管理员 | 分组管理员 |
|------|-----------|-----------|
| 新建分组 | 任意位置，可建顶级分组 | 只能在自己范围内的分组下建子分组，不能建顶级 |
| 编辑名称/备注 | 任意分组 | 范围内分组 |
| 移动分组（改父分组） | 任意；不能移到自身或自己的后代下 | 被移分组、其**当前父分组**、**新父分组**都必须在范围内；不能移到顶级，也不能移动自己所在的分组 |
| 删除分组 | **仍有子分组或成员时拒绝**（400），需先移走 | 同左，且仅限范围内分组 |
| 查看成员 | 任意分组，可勾选「含全部下级分组的成员」 | 同左；手机号/邮箱脱敏 |
| 成员平铺列表（搜索、按分组筛选） | 「用户管理」页的用户列表 | 「用户管理 → 成员」页签：只列范围内的成员，手机号/邮箱脱敏，搜索不匹配管理员备注 |
| 添加成员 | 任意用户（含未分组用户） | 仅已在自己范围内的用户；未分组用户不可见、不能吸收 |
| 移出成员 | 移出后回到未分组 | 同左 |
| 转移到其他分组 | 任意 | 只能转到范围内的分组；不能把成员移到范围外，也不能调整全局管理员的归属 |
| 任命/移除分组管理员 | 任意分组的成员 | 只能任命/移除**严格后代分组**的管理员；不能动所在分组（含自己）、上级、兄弟分组 |
| 分配算力 | 「调整算力」：凭空增减成员的余额（不扣自己的） | 「分配算力」：从**自己账户**里的算力转出，自己扣多少、成员加多少，余额不足拒绝；界面显示我的可用算力，不能分给自己 |

- 范围外的分组/用户对分组管理员按「不存在」（404）处理，避免借接口探测 id。
- 分组名称仍全局唯一（≤100 字符），备注 ≤500 字符。
- **成员数口径**：列表里的「直属」只算直接归属该组的用户（与成员弹窗、报表一致），「含下级」为自身及全部后代分组之和。
- 父分组下拉会排除自身及其全部后代；后端在事务内加锁复查，并发移动也不会成环。

#### 9.2.1 分组管理员的「用户管理」模块

分组管理员进入后台只有这一个模块（页面标识仍是 `userGroups`，侧栏与页头对它显示「用户管理」，对全局管理员显示「用户分组」），分两个页签，进入时默认停在「成员」：

| 页签 | 内容 |
|------|------|
| 成员 | 管理范围内（所在分组及其全部下级分组）全部成员的**平铺列表**：按分组筛选、按手机号 / 邮箱 / 昵称搜索（回车或点「搜索」才生效，不匹配管理员备注）、翻页。每行显示算力余额，可「分配算力」（从自己的余额转给 TA）、「设组」（换到范围内的分组，或选「未分组」移出）、「移出」、设为 / 取消所在分组的管理员——所在分组是自己管理范围的根时不能改，按钮置灰并提示。表头实时显示「我的可用算力」 |
| 分组 | 即上面的分组树：新建 / 编辑 / 移动 / 删除分组、查看成员、任命管理员，按管理范围裁剪，操作与全局管理员的「用户分组」页一致 |

- **新增的写操作只有「分配算力」**：`POST /api/admin/members/{user_id}/power-transfer`，转出方恒为调用者本人（模型层 `ComputingPowerModel.transfer_between_users`：单个事务内建行加锁、余额不足不写、写转出 / 转入两条流水、按请求号幂等）；其余操作全部复用 9.2 表里已有的接口。能不能操作以接口返回的行级开关 `can_manage_admins` 为准，前端只负责置灰。
- 「添加成员」先选要加入的分组（默认是管理范围的根分组），确认后打开该分组的成员弹窗并直接展开候选搜索。
- **分组管理员不能改自己的归属**：身份绑定归属，改了自己的归属会立刻失去管理员身份。所以成员页签里本人那一行的「设组」「移出」、成员弹窗里的「移出」、添加成员候选里的「加入」，对本人一律置灰并提示「由全局管理员或上级分组的管理员操作」，对应的方法入口也直接返回（判定 `isOwnMemberRow`，依据是 `GET /api/admin/me` 返回的 `user_id`，只对分组管理员生效）。**这只是界面约束，后端接口没有改**——直接调接口仍能对自己设组 / 移出；全局管理员没有这个限制。
- 成员页签、分组页签的成员弹窗、设组弹窗里发生的归属变更会互相刷新（`refreshAfterMembershipChange`）；每次切回「成员」页签都会重新拉取。
- 代码：`web/js/admin/user_members.js`（mixin，`window.UserMembersAdminMixin`）复用 `user_groups.js` 暴露的请求工具（`window.UserGroupsAdminShared`）与设组、成员弹窗；样式在 `web/css/admin_groups_reports.css` 的 `.scope-tabs` / `.scope-tab`。
- 全局管理员不受影响：仍是原来的「用户管理」「用户分组」两个页面，没有页签栏，进入后台也不请求 `/api/admin/members`。

数据表：`user_group`（`parent_id` 指向父分组，NULL=顶级；model/user_group.py），`users.group_id` 指向直接所属分组，`users.is_group_admin` 为分组管理员标记。迁移脚本 `no_167_20261119_add_user_group`、`no_194_20261220_user_group_hierarchy`。树形计算（子树 / 祖先 / 先序平铺）在内存完成，见 `services/user_group_tree.py`；脏数据（自指、成环、父分组不存在）只会截断并告警，不会死循环。

#### 9.3 测试

同一组多角色隔离场景（`tests/base/user_group_isolation.py`）会在内存桩和真实 MySQL 上各跑一遍，保证「各管理员互不影响、分组管理员的身份不放开其他后台能力」：

| 文件 | 覆盖 |
|------|------|
| `tests/services/test_user_group_tree.py` | 子树 / 祖先 / 先序 / 深度；脏环数据不死循环 |
| `tests/model/test_user_group_model.py` | 移动与删除的加锁复查及结果常量、成员与候选查询、范围内成员搜索的 SQL（范围 IN、关键字字段、是否含备注、空范围不查库）、任命幂等、换组清零管理员标记 |
| `tests/api/test_admin_user_group_hierarchy.py`、`tests/api/test_admin_user_group_routes.py` | 鉴权矩阵、范围裁剪、成环 / 非空删除、任命约束、`GET /api/admin/members` 的范围 / 脱敏 / 越权筛选 404，同步 DB 调用全部经 `asyncio.to_thread` |
| `tests/api/test_admin_user_group_isolation.py` | 12 个隔离场景（含「范围内成员列表」与「分配算力」：范围外 404、余额不足不留痕、幂等 409、流水成对守恒）；随机混合操作；后台其余读写接口对分组管理员全部 403，对分组管理员放行的路由恰好是白名单那 11 条 |
| `tests/api/test_admin_user_group_realdb.py` | 同一组场景跑在真实 MySQL 上（默认跳过，见下） |
| `tests/api/test_user_role_group_admin_entry.py` | 首页入口判定：`GET /api/user/role` 的 `is_group_admin` 只对「有归属分组且被任命」的用户为真，角色仍是 `user`，不泄漏备注与分组 id |
| `web/tests/admin_user_group_tree.test.js`、`web/tests/admin_group_admin_scope.test.js`、`web/tests/admin_template_compiles.test.js` | 树形展示与弹窗；受限模式不改变全局管理员流程、分组管理员进入后台只请求身份 / 分组 / 成员三个接口、根应用确实挂上了两个分组相关 mixin；模板可编译且标签配平 |
| `web/tests/admin_scope_members.test.js`、`web/tests/index_admin_entry.test.js` | 成员页签：加载 / 搜索 / 筛选 / 翻页、过期请求结果丢弃、任命 / 移出 / 设组各打到哪个接口、行级开关为假时不发请求、归属变化的联动刷新、添加成员流程、不能对自己设组 / 移出 / 加入（三处入口都拦、全局管理员不受影响）、模板挂载点与文案键；首页入口：按模板里的真实条件表达式求值、`isGroupAdmin` 的赋值（严格布尔）与 6 处清空 |

- **随机混合操作**：全局管理员、两棵树里 5 个不同层级的分组管理员、普通成员、未分组用户混着发成批随机请求（约四成是越权或非法的），每一步都把接口返回与一个**独立实现**的判定器（`Oracle`）比对，并核对底层状态的不变量（无环、管理员标记与归属一致等）。
- **其余后台接口**：测试直接枚举 `api/admin.py` 的全部路由，用分组管理员的 token 逐个调用（带能通过参数校验的请求体），除分组相关路由外必须全部 403 且不改动任何状态。以后新增后台接口会自动纳入这项检查。
- **并发移动**：两个管理员同时把分组移到对方下面，结果必须一成一拒（行锁 + 锁内复查），树里不能出现环。

真实 MySQL 那一层默认跳过（`USER_GROUP_REALDB=1` 才开启），只会连接本机且库名以 `_unittest` / `_test` 结尾的库，否则直接失败，避免误连业务库：

```bash
USER_GROUP_REALDB=1 DB_HOST=127.0.0.1 DB_PORT=13390 DB_USER=root DB_PASSWORD= DB_NAME=zjt_usergroup_unittest \
  uv run --offline --no-project --with-requirements requirements.txt \
  pytest tests/api/test_admin_user_group_realdb.py -q -p no:cacheprovider
```

夹具先按旧结构建表再执行 `no_189` 迁移（升级 → 重复执行 → 回滚 → 再升级，存量数据保持），然后跑隔离场景、随机混合操作、真实 token 鉴权与并发移动。另有两类问题只在真实 MySQL 上暴露过，各有确定性的回归用例：重复任命 / 撤销分组管理员必须幂等（MySQL 对值没变化的 UPDATE 返回 0 行，不能拿影响行数当结果），以及被拒绝的删除 / 移动不能在日志里留下 `Database connection error`（业务拒绝要返回结果常量，不能靠在事务里抛异常）。可以用项目自带的 MySQL 起一个一次性沙箱：`bin/mysql/bin/mysqld --no-defaults --initialize-insecure --datadir=<临时目录>` 初始化后，以独立端口加 `--bind-address=127.0.0.1` 启动，用完关闭并删除临时目录。

### 10. 报表中心

#### 10.1 月度分组算力消耗报表

- **口径**：统计 `computing_power_log` 中 `behavior='deduct'`（消耗）的算力总和，与仪表盘「每日统计」口径一致
- **月份范围**：`YYYY-MM` 起止月份，默认最近 6 个月（含当月），最大跨度 24 个月
- **汇总**：按月汇总各分组消耗总和，未分组用户计入「未分组」桶（虚拟分组 id=0）
- **图表**：ECharts 堆叠柱状图（x=月份，series=分组，未分组固定灰色），点击柱体可直接下钻
- **下钻**：点击汇总表行或图表柱体，弹窗查看该月该分组内每个用户的消耗明细（备注优先展示，零消耗用户也列出）；汇总表的分组名以蓝字下划线链接样式提示可点击，悬停整行高亮
- **导出**：汇总表与明细表均支持导出 CSV（带 BOM，Excel 直接打开）
- **分组口径说明**：按用户的**当前分组**归集，不回溯分组变动历史（用户换组后，历史消耗按换组后的归属展示）
- **与分组层级的关系**：报表只按用户的**直属分组**统计，不向上级分组汇总；报表接口仅全局管理员可用，分组管理员无权访问

## API 接口

所有管理接口需要在请求头中携带 `Authorization: Bearer <token>`，且用户角色必须为 `admin`。例外：「当前后台身份」「用户分组管理」两组接口（含「用户管理 → 成员」页签的 `GET /api/admin/members`）同时接受分组管理员，详见对应章节。

### 仪表盘

```
GET /api/admin/dashboard
```

响应示例：
```json
{
    "code": 0,
    "data": {
        "total_users": 1234,
        "active_workflows_3d": 56
    }
}
```

### 月活用户查询

```
GET /api/admin/dashboard/monthly-active-users
```

响应示例：
```json
{
    "code": 0,
    "data": {
        "count": 89,
        "year": 2026,
        "month": 5
    }
}
```

### 模型成功率分析

```
GET /api/admin/dashboard/model-analysis?days=7&start_date=2026-06-03&end_date=2026-06-09
```

参数：
- `days`：快捷时间范围，支持 1 到 30 天。未传日期范围时按该参数查询。
- `start_date`：可选，开始日期，格式 `YYYY-MM-DD`。
- `end_date`：可选，结束日期，格式 `YYYY-MM-DD`，按整天包含结束日期。

返回数据包含模型汇总 `models` 和每日聚合 `daily`。前端使用 `daily[].models` 渲染每日趋势折线图、每日堆积柱状图，并使用 `models` 渲染调用量玫瑰图和明细表格。

`models` 会返回所有启用的图生视频、文生视频、数字人类任务类型（数据为 0 的模型也包含在内），新增模型后无需前端维护映射；页面渲染时会过滤掉调用量为 0 的模型，仅展示有数据的模型。统计仅计入 `implementation_attempts.status IN (2, -1)` 的终态尝试；任务创建时预写的 `ai_tools.implementation` 不会阻止 attempt 记录。

### 每日统计

```
GET /api/admin/dashboard/daily-power-stats?days=7&start_date=2026-10-10&end_date=2026-10-16
```

参数：
- `days`：快捷时间范围，支持 1 到 30 天，默认 7 天。未传日期范围时按该参数计算默认日期窗口。
- `start_date`：可选，开始日期（含），格式 `YYYY-MM-DD`。
- `end_date`：可选，结束日期（含），格式 `YYYY-MM-DD`。

按「日期 + 用户」聚合 `computing_power_log` 中 `behavior='deduct'` 的消耗记录，返回每日明细：

```json
{
    "code": 0,
    "data": {
        "days": 7,
        "start_date": "2026-10-10",
        "end_date": "2026-10-16",
        "daily": [
            {
                "date": "2026-10-10",
                "total_power": 1200,
                "users": [
                    {"user_id": 1, "nickname": "用户1", "power": 800, "count": 3}
                ]
            }
        ]
    }
}
```

`daily[].users` 已按当日消耗降序排列；`nickname` 为空时后端回退为 `用户{user_id}`；`display_name` 为展示名——有管理员备注（`users.remark`）时优先返回备注，否则回退昵称。前端据此渲染每日消耗堆积柱状图（Top10 用户 + 其他用户）与用户消耗汇总表格。

### 月度分组算力报表（汇总）

```
GET /api/admin/reports/monthly-group-power?start_month=2026-06&end_month=2026-11
```

参数：
- `start_month`：可选，起始月份（含），格式 `YYYY-MM`。未传时默认取最近 6 个月（含当月）。
- `end_month`：可选，结束月份（含），格式 `YYYY-MM`。
- 跨度最大 24 个月，超出返回 400。

按月+分组聚合 `computing_power_log` 中 `behavior='deduct'` 的消耗（口径与每日统计一致）。未分组用户计入 `group_id=0` 的"未分组"虚拟桶：

```json
{
    "code": 0,
    "data": {
        "start_month": "2026-06",
        "end_month": "2026-11",
        "months": [
            {
                "month": "2026-11",
                "total_power": 1200,
                "groups": [
                    {"group_id": 3, "group_name": "设计组", "total_power": 800, "record_count": 12, "user_count": 3},
                    {"group_id": 0, "group_name": "未分组", "total_power": 400, "record_count": 6, "user_count": 2}
                ]
            }
        ]
    }
}
```

`user_count` 为该月该组内有消耗记录的去重用户数；`groups` 按当月消耗降序。统计按用户**当前分组**归集，不回溯分组变动历史。

### 月度分组算力报表（下钻明细）

```
GET /api/admin/reports/monthly-group-power/detail?month=2026-11&group_id=3
```

参数：
- `month`：必填，`YYYY-MM`。
- `group_id`：分组 id；`0` 表示"未分组"桶。默认 0。

组内零消耗用户也返回（`power=0`）：

```json
{
    "code": 0,
    "data": {
        "month": "2026-11",
        "group_id": 3,
        "group_name": "设计组",
        "total_power": 800,
        "users": [
            {"user_id": 5, "nickname": "张三", "remark": "设计部", "display_name": "设计部", "power": 500, "record_count": 8}
        ]
    }
}
```

### 队列积压

```
GET /api/admin/dashboard/queues
```

响应示例：
```json
{
    "code": 0,
    "data": {
        "generated_at": "2026-08-23 12:00:00",
        "stale_minutes": 30,
        "overall": "ok",
        "queues": [
            {
                "id": "download_queue",
                "level": "ok",
                "headline": 0,
                "headline_key": "open",
                "metrics": [
                    {"key": "pending", "value": 0, "alert": false},
                    {"key": "processing", "value": 0, "alert": false}
                ],
                "hint": null
            }
        ]
    }
}
```

`overall` / `level` 取值：`ok` / `warn` / `danger` / `unknown`。`unknown` 表示该表查询失败（例如尚未执行迁移）。前端用 `id` / `metrics[].key` / `hint` 走 i18n，不直接展示后端中文。

### 当前后台身份

```
GET /api/admin/me
```

返回 `{user_id, is_global_admin, is_group_admin, scope_group_id, scope_group_name}`。前端进入 `/admin` 时先调它：全局管理员加载完整后台；仅分组管理员只进入「用户管理」模块（依次加载分组树与范围内成员列表，默认停在「成员」页签）；两者都不是返回 403。

首页的「管理后台」入口不看这个接口（它需要后台权限），而是看 `GET /api/user/role` 响应里的 `is_group_admin`：有归属分组且 `users.is_group_admin` 为真时为 `true`（判定与这里的 `is_group_admin` 一致），全局管理员为 `false`、入口仍由 `role == 'admin'` 显示。它只告知用户自己的身份，不带分组 id、备注等信息。

### 用户分组管理

除特别说明外，本组接口同时接受全局管理员与分组管理员（`require_group_admin`）。分组管理员只能操作其所在分组及其全部后代：范围外的分组/用户按 404 处理，不被允许的动作返回 403。其余后台接口仍只接受全局管理员。

#### 分组列表

```
GET /api/admin/user-groups
```

返回**先序平铺**的分组树（父分组总排在子分组之前），每行字段：`id / parent_id / name / remark / depth（相对树根）/ has_children / member_count（直属成员）/ total_member_count（含全部后代）/ group_admins[{user_id, display_name}] / can_manage_admins / create_at / update_at`。分组管理员只返回其所在分组的子树。

#### 创建分组

```
POST /api/admin/user-groups
{"name": "华东大区", "remark": "可选备注", "parent_id": 1}
```

`parent_id` 省略或为 null 表示顶级分组（仅全局管理员）。分组管理员必须指定范围内的父分组：未传返回 403，父分组不存在或不在范围内返回 404。名称必填、全局唯一（≤100字符），重名返回 400「分组名称已存在」。

#### 更新分组（含移动）

```
PUT /api/admin/user-groups/{group_id}
{"name": "新名称", "remark": "新备注", "parent_id": 3}
```

名称、备注每次都会更新。**只有请求体里出现 `parent_id` 字段才会移动**：传分组 id 移到其下，传 null 移到顶级（仅全局管理员）。移动要求被移分组、其当前父分组与新父分组都在管理范围内，否则返回 403/404；新父分组是自身或其后代返回 400「不能把分组移动到自身或其子分组下」。

#### 删除分组

```
DELETE /api/admin/user-groups/{group_id}
```

仍有子分组或成员时返回 400，需先移走子分组、移出成员；空分组直接删除。

#### 分组成员

```
GET /api/admin/user-groups/{group_id}/members?page=1&page_size=20&include_descendants=false
```

分页返回成员（`page_size` 最大 100），`display_name` 备注优先，每行带 `group_id` 与 `is_group_admin`。`include_descendants=true` 时连同全部后代分组的成员一起返回。响应里的 `can_manage_admins` 表示调用者能否在本组任命/移除分组管理员。分组管理员看到的 `phone` / `email` 为脱敏值。

#### 管理范围内的成员列表（「用户管理 → 成员」页签）

```
GET /api/admin/members?keyword=张&group_id=3&page=1&page_size=20
```

把调用者管理范围内的成员**平铺**返回（全局管理员是全部用户；分组管理员是所在分组及其全部后代分组的成员），用于分组管理员的成员页签：

- `keyword` 可选，匹配手机号 / 邮箱 / 昵称；**分组管理员的搜索不匹配管理员备注**（与候选接口口径一致），去首尾空白后为空视为不筛。
- `group_id` 可选，只看某个分组；不在管理范围内（或不存在）返回 404。
- `page_size` 最大 100，按用户 id 升序。
- 响应 `data`：`{scope_group_id（全局为 null）, total, page, page_size, my_power（调用者自己的算力余额）, members[]}`；每行 `user_id / phone / email / nickname / remark / display_name / status / created_at / group_id / group_name / is_group_admin / is_global_admin / computing_power / can_manage_admins`。分组管理员看到的 `phone` / `email` 为脱敏值。
- `can_manage_admins` 是行级开关：调用者能否改这个人所在分组的管理员（所在分组是自己管理范围的根、或这个人是全局管理员时为 `false`）。它是给界面置灰用的，真正的约束仍由 `PUT /api/admin/users/{user_id}/group-admin` 校验。
- 只读。页签里的任命 / 移出 / 设组 / 添加成员分别复用下面已有的接口；「分配算力」见下一节。

#### 分配算力（把调用者自己账户里的算力分给成员）

```
POST /api/admin/members/{user_id}/power-transfer
{"amount": 100, "request_id": "8-64位字母数字下划线连字符", "note": "可选备注，≤200 字"}
```

1:1 实时到账：调用者自己扣多少、成员加多少，**不凭空发放**，到账后不可撤回。

- 范围：分组管理员只能分给所在分组及其全部后代分组的成员（范围外或不存在的用户按 404，防探测）；全局管理员的范围是全部用户（界面未使用，其「调整算力」仍是原接口）。
- 转出方恒为调用者本人：给自己分返回 400；`amount` 必须为正整数；`request_id` 不合法返回 400。
- **幂等**：同一个 `request_id` 重复提交返回 409（上一次其实已到账）；前端每次打开分配弹窗生成一次、失败重试沿用。并发重复由流水表唯一索引兜底。**请求在途期间弹窗不可关闭、也不可重开**（× / 遮罩 / 取消全部无效，× 与提交按钮置灰）：否则关掉再打开会换一个新的 `request_id`，同一笔可能被提交两次、成员收到两份；请求带 30s 客户端超时，保证 `loading` 一定会被收掉、弹窗不会被锁死。
- **余额不足**返回 400，不写任何数据（不像「调整算力」那样钳到 0）。
- 实现：`ComputingPowerModel.transfer_between_users`（model/computing_power.py）——单个事务内对双方 `INSERT ... ON DUPLICATE KEY UPDATE` 建行、按 user_id 升序 `SELECT ... FOR UPDATE` 加锁读余额、扣减 / 到账、写两条 `computing_power_log`（转出方 `gat_<request_id>:out` 为 `deduct`、接收方 `gat_<request_id>:in` 为 `increase`）。这类划转流水**不计入**月度分组报表、每日统计与月活（按 `gat_` 前缀排除，否则给成员分算力会显示为本组消耗）。
- 响应：`{code: 0, data: {amount, from_before, from_after, to_before, to_after}}`。

#### 添加成员候选

```
GET /api/admin/user-groups/{group_id}/member-candidates?keyword=张&page=1&page_size=20
```

返回可加入该分组、且当前不在该分组的用户 `candidates[]`（`user_id / display_name / phone / email / current_group_id / current_group_name / is_group_admin`）。全局管理员可把任何用户加入（含未分组用户）；分组管理员只能看到其管理范围内的用户（手机号 / 邮箱脱敏、不匹配管理员备注、候选中不含全局管理员），**未分组用户一律不可见**——分组管理员不能枚举全站未分组用户。

#### 设置用户分组

```
PUT /api/admin/users/{user_id}/group
{"group_id": 3}
```

`group_id` 传 `null` 表示移出分组（回到未分组）。单组制：设组即覆盖原分组归属。分组管理员要求用户的**当前归属**（必须在范围内；未分组用户按「不存在」处理，不能吸收、也不能逐个 id 试探）与**目标分组**（null 或范围内）同时满足，且不能调整全局管理员的归属。**用户换组时其分组管理员标记自动撤销**。

#### 任命 / 移除分组管理员

```
PUT /api/admin/users/{user_id}/group-admin
{"is_group_admin": true}
```

分组管理员只能是某个分组的成员：全局管理员给未分组用户任命返回 400。分组管理员只能操作其严格后代分组的成员，不能动所在分组（含自己，403）；未分组用户与范围外的用户一律按「不存在」处理（404），避免借 400/403 的差异探测未分组用户。

### 用户列表

```
GET /api/admin/users?page=1&page_size=20&keyword=138&status=1&role=user
```

参数：
- `page`: 页码（默认1）
- `page_size`: 每页数量（默认20，最大100）
- `keyword`: 搜索关键词（手机号）
- `status`: 状态筛选（0=禁用, 1=正常, 2=待审核）
- `role`: 角色筛选（user/admin）

### 用户详情

```
GET /api/admin/users/{user_id}
```

### 更新用户状态

```
PUT /api/admin/users/{user_id}/status
Content-Type: application/json

{
    "status": 0  // 0=禁用, 1=正常
}
```

### 更新用户角色

```
PUT /api/admin/users/{user_id}/role
Content-Type: application/json

{
    "role": "admin"  // user 或 admin
}
```

### 调整用户算力

```
POST /api/admin/users/{user_id}/power
Content-Type: application/json

{
    "amount": 100,      // 正数增加，负数扣减
    "reason": "系统补偿"  // 必填
}
```

响应示例：
```json
{
    "code": 0,
    "message": "算力调整成功",
    "data": {
        "old_power": 500,
        "new_power": 600
    }
}
```

### 审批用户登录

通过更新用户状态实现（将待审核用户 status=2 改为正常 status=1）：

```
PUT /api/admin/users/{user_id}/status
Content-Type: application/json

{
    "status": 1  // 1=正常
}
```

### 切换智剧通Token

```
PUT /api/admin/users/{user_id}/zjt-token
Content-Type: application/json

{
    "zjt_token_enabled": true
}
```

### 获取智剧通Token状态

```
GET /api/admin/users/{user_id}/zjt-token
```

### 调整Token有效期

```
PUT /api/admin/users/{user_id}/zjt-token-expire
Content-Type: application/json

{
    "expire_at": "2027-01-01T00:00:00"
}
```

### 系统配置列表

```
GET /api/admin/config?page=1&page_size=20&keyword=search
```

### 更新配置

```
PUT /api/admin/config/{config_key}
Content-Type: application/json

{
    "config_value": "new_value"
}
```

### 配置历史

```
GET /api/admin/config-history?key={config_key}
```

### 初始化配置

```
POST /api/admin/config/init
```

### 刷新配置缓存

```
POST /api/admin/config/reload
```

### 签到配置

签到配置通过通用的系统配置接口管理，配置键以 `checkin.` 为前缀：

```
GET /api/admin/config?keyword=checkin    # 查看签到相关配置
PUT /api/admin/config/{config_key}       # 修改单个配置项
PUT /api/admin/config/batch              # 批量修改配置
```

相关配置键：
- `checkin.enabled` - 是否启用签到功能
- `checkin.base_reward` - 每次签到基础奖励算力
- `checkin.streak_bonus_enabled` - 是否启用连续签到奖励
- `checkin.streak_bonus_config` - 连续签到阶梯奖励配置（JSON）。语义：达到第 N 天（含当天）起每日发放 `base_reward` + 该档额外奖励，直至断签归零。如 `{"3":18,"7":28}` 表示第 3~6 天每日额外 +18、第 7 天起每日额外 +28；与 `services/checkin_service.py` 的发放及签到状态预览接口（`next_bonus`/`days_to_next_reward`）语义一致

### 实现方管理

```
GET /api/admin/implementation-configs          # 获取实现方配置列表
GET /api/admin/implementation-powers           # 获取实现方算力配置
PUT /api/admin/implementation-config           # 更新实现方配置（排序、启用等）
POST /api/admin/implementation-power           # 设置实现方算力
DELETE /api/admin/implementation-power         # 删除实现方算力配置
POST /api/admin/implementation-configs/sort-order  # 批量更新排序
```

### 模型管理 / 大模型分段计费

```
GET    /api/admin/models                       # 模型列表（含 billing_summary）
PUT    /api/admin/models/{model_id}/enabled    # 启用/禁用模型
GET    /api/admin/models/{model_id}/billing    # 档位明细（含 money 用户价/成本价）
GET    /api/admin/vendors                      # 供应商列表
POST   /api/admin/vendor-models                # 新增计费档位
PUT    /api/admin/vendor-models/{tier_id}      # 更新计费档位
DELETE /api/admin/vendor-models/{tier_id}      # 删除计费档位
POST   /api/admin/models/{id}/billing/ai-propose
POST   /api/admin/models/{id}/billing/ai-apply
POST   /api/admin/models/{id}/billing/reset-defaults   # ?vendor_id= 可选
```

新增档位（推荐元/百万）：

```json
{
  "vendor_id": 5,
  "model_id": 12,
  "raw_token_threshold": 128000,
  "input_yuan_per_m": 1.0,
  "out_yuan_per_m": 2.0,
  "cache_yuan_per_m": 0.1,
  "commission_rate": 0.2
}
```

`commission_rate` 为 0~1；`raw_token_threshold` 为 `null` 表示无上限。

### 通知管理

```
GET /api/notifications/admin/list?page=1&page_size=20
DELETE /api/notifications/admin/{id}
```

## 安全说明

1. **权限校验**：所有 `/api/admin/*` 接口都会校验管理员权限
2. **自我保护**：管理员不能禁用自己、不能降级自己的权限
3. **操作记录**：算力调整会记录操作原因和管理员信息
4. **敏感配置保护**：敏感配置值默认脱敏显示，需手动点击查看完整值
5. **社区版限制**：部分功能（如智剧通Token管理、商业版服务商）在社区版中不可用

## 国际化支持

管理后台支持多语言切换：
- 支持中文和英文
- 通过侧边栏顶部的语言切换器切换
- 所有文本使用 i18n 翻译键，支持 `data-i18n` 属性和 Vue `$t()` 函数

## 文件结构

```
api/
├── __init__.py          # API 模块
├── admin.py             # 管理员 API 路由
└── notifications.py     # 通知 API 路由

web/
├── admin.html           # 管理后台主页面（Vue 3 单页应用）
├── css/
│   └── admin.css        # 管理后台样式
└── js/
    └── admin.js         # 管理后台逻辑（Vue 3 应用、服务商配置定义）

i18n/
├── i18n-core.js         # 国际化核心库
├── i18n-dom.js          # DOM 扫描翻译
└── i18n-switcher.js     # 语言切换器

server.py                # 主服务（通过 include_router 注册 admin 路由）

model/
├── users.py             # UsersModel 管理员方法
├── computing_power.py   # ComputingPowerModel.admin_adjust
├── video_workflow.py    # VideoWorkflowModel.count_active_recent_days
└── notifications.py     # 通知数据模型

services/
├── notification_service.py  # 通知拉取服务
└── queue_backlog.py         # 仪表盘队列积压聚合

config/
├── constant.py          # NotificationConstants 等常量定义
└── required_binaries.yml # 二进制依赖配置

alembic/versions/        # 数据库迁移脚本
```

## 后续扩展

以下功能暂未实现，可根据需要后续添加：

- 订单管理
- 音色库管理
- 操作日志（商业版功能）
