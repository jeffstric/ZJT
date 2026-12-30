# 分镜成图「3D 一致性审查」独立模块（LLM 判定）

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。
>
> **文档分层（2026-12-08）**：本文的审查实现部分已整体迁入企业包文档 `docs/storyboard/shot_conformity_review.md`（该路径是运行时 clone 的独立企业仓，社区仓上不可点）。本文只保留**数据契约（§5）、接口语义与授权门（§6）、界面可见行为（§7）**与用户可见的一般限制（§12）；迁走的内容在原章节号处留指针块，章节号不重排（其它文档里的 `§N` 交叉引用照常有效）。

> **路由挂载与授权门（2026-12-06 修复）**：审查路由由 `server.py` 在 `enterprise_loader.load(app)` 之后调用 `api/storyboard.mount_shot_conformity_router(app)` 挂到 **app**（按 app 幂等）。两个时序约束都不能破：
> 1. **不能挂在 `api/storyboard.py` 模块顶层**——该模块先于商业 Provider 注册被导入，导入期 Provider 必为空，整组路由会被当成社区版永久跳过（事故现象：商业版 `POST .../review` 405、`GET` 404，而 `/api/edition` 能力位仍为 true）。
> 2. **不能挂到故事板主路由 `router`**——`server.py` 更早已 `app.include_router(router)`，那是逐条复制而非引用，事后追加到 `router` 上的路由进不了 app 的路由表（症状与第 1 条完全相同；单元测试若"先挂载后 include"则发现不了）。
>
> 构建路由不依赖许可证状态；四个端点逐请求过商业授权门：许可证未激活 / 运行中失效一律 403 `{"success": false, "error": <原因>, "code": "COMMERCIAL_LICENSE_REQUIRED"}`。社区版（未注册商业 Provider）仍不挂载这组路由。

> 2026-11-26 实施。模块可整体搬走（如移到商业版），对现有代码只有若干带
> `[shot-conformity]` 标记的一行挂点。

## 1. 背景与目标

社区侧只需要知道：审查会对照 3D 空间给出「符合 / 有瑕疵 / 不符」的结论，并显示在分镜卡与 3D 预览弹窗；判定由视觉大模型完成，代码侧不含判定逻辑。

> **商业实现细节不在本文**：本节讲审查模块要解决的成图与 3D 空间不一致问题、判定 100% 由模型完成的分工，以及判断规则所在的提示词资产位置。见本文
> 文末「商业实现细节篇」的「§1 背景与目标」。

## 2. 对照材料从哪来

> **商业实现细节不在本文**：本节讲审查取用的对照材料清单（成图、3D 机位截图、场景图、角色参考图、鸟瞰图与构图指令文字事实）及其来源函数与降级口径。见本文
> 文末「商业实现细节篇」的「§2 对照材料从哪来」。

## 3. 检查维度与输出

结论的落库字段结构见本文 §5，界面上的展示形态见 §7。

> **商业实现细节不在本文**：本节讲审查的检查维度、`major` 证据口径与三档结论（`pass` / `flawed` / `fail`）的判定规则原文。见本文
> 文末「商业实现细节篇」的「§3 检查维度与输出」。

## 4. 模块结构

模块已随商业实现整体迁入企业包，本节原列的包结构、文件划分与只读依赖清单随之迁走；前端模块与样式仍留在主仓。

> **商业实现细节不在本文**：本节讲商业模块的包结构、文件划分与只读依赖清单。见本文
> 文末「商业实现细节篇」的「§4 模块结构」。

## 5. 数据契约

`ai_tools.extra_config.shot_conformity`（后端自有键，无前端写竞争；结论跟着
「生成这张图的任务」走，同一分镜的每张候选图各有自己的结论）：

```
{verdict: pending|pass|flawed|fail|error, trigger: auto|manual, checked_at, model,
 summary, confidence, observations, issues,
 inputs: {has_three_ref, actor_ref_count, has_top_view},
 space_fingerprint,            # 审查时的 3D 空间指纹（过期判定）
 started_at, error}            # 仅 pending / error 态
```

写回一律全量读-改-写、只覆盖本键（兄弟键如 `plate_isolation`、`generation_snapshot`
保留）——沿用 2026-11-22 机位隔离自检事故的教训。

**3D 空间指纹** = sha1(布景世界 ⊕ 段内增量链全部代码 ⊕ **本镜代码** ⊕ 本镜 3D 截图
URL)。读取时与当前指纹比较，不一致 → `stale=true`（界面标「3D 已改·待复审」）。
本镜代码必须单独计入：合成链不含本镜，漏掉它用户改了机位结论也不会过期（首轮
单测抓出的漏项）。

## 6. 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/storyboard/shot-conformity/storyboards/{id}` | storyboard:view | 全板每镜「当前选中首帧」的结论摘要 `{items: {scene_id: {scene_id, asset_id, report}}}`，不调模型 |
| GET | `/api/storyboard/shot-conformity/scenes/{id}?asset_id=` | storyboard:view | 单镜结论 `{eligible, reason, report}`，不调模型 |
| GET | `/api/storyboard/shot-conformity/scenes/{id}/inputs?asset_id=` | storyboard:view | 「成图 vs 3D」对比 + 生成输入（徽标弹窗数据源），不调模型 |
| POST | `/api/storyboard/shot-conformity/scenes/{id}/review` | storyboard:update | 发起审查并等待，body `{asset_id?, force?}`；等待超时返回 `{success:false, pending:true}`（后台仍在跑） |

**商业授权门（2026-12-06）**：四个接口都逐请求校验商业许可证
（`_commercial_license_required`，位于登录校验之后）：未登录 401；许可证未激活 /
运行中失效返回 403 `{"success": false, "error": <原因>, "code": "COMMERCIAL_LICENSE_REQUIRED"}`，
不触达业务（不查库、不调模型）。响应与主仓 3D 商业路由的能力门同形态（平铺），
前端 `readJson` 直接取 `error` 作提示文案。路由在注册期挂载、构建不过许可证门，
所以授权必须每个请求重判——否则许可证运行中失效后审查接口仍会放行。

**inputs 只读接口**（2026-11-28，徽标点击弹窗的数据源）：成图与 3D 侧与审查同源
（`build_review_inputs` 同一函数产出：3D 机位截图 / 鸟瞰 / 场景图 / 角色参考 /
文字事实）；`generation` 读 `ai_tools` 行——生成时刻落库的**最终完整提示词**
（含图例、构图指令、机位隔离指令等系统注入段）与**实际传入的参考图 URL 清单**
（序号与提示词图号对应），另带模型名 / 模式 / 比例 / 分辨率 / 时间（取自
`extra_config.generation_snapshot` 与行字段）。上传图没有生成任务，
`generation.source="uploaded"`。

**用户解析（2026-11-28）**：三个接口的 user_id 一律优先取 `require_permission` 从
Authorization（或 `?auth_token=`）解析注入的 `request.state.user_id`；`X-User-Id` 头仅作
兜底。此前处理器只认 X-User-Id，纯 Bearer 的外部智能体调用被 400「user_id is required」
卡死轮询（真机验收抓出，测试 `test_read_endpoints_resolve_user_from_authorization_without_x_user_id`）。
摘要只读「当前选中首帧」——批次生图后选中指针靠 task-status 轮询切换，agent 先调一次
`GET /api/storyboard/{id}/task-status?asset_type=first_frame` 再拉摘要即可看到结论。

无 3D 代码的镜不进全板结果（界面不出徽标）。接口内每个 `await` 都包
`asyncio.wait_for`（`READ_TIMEOUT`），审查链走 `to_thread`，不阻塞事件循环。

**外部智能体轮询口径**（2026-11-28，`.agents/skills/storyboard-agent-api/SKILL.md`
「3D conformity review」节）：批次生图自动审查已覆盖 agent 路径，agent 只需轮询上面
两个只读 GET（建议间隔 10s、总上限镜数×6min），`verdict=fail` 或 `flawed` 时引用
`report.issues[]`，并明确区分「明确不符合」与「轻微瑕疵 / 存疑」。
生图前可用 `list-scenes` / `scene-context` 的 `has_three_scene_code` / `has_three_ref`
预判会否降级（`has_three_ref=false` = 无 3D 机位截图，审查降级为纯文字判断）。

⚠️ 模块路由用**相对前缀** `/shot-conformity`，挂进故事板主路由后才是完整路径。
路由自带完整前缀再被 `include_router` 会拼成 `/api/storyboard/api/storyboard/...`
（实施时首轮测试抓出）。处理函数必须声明 `request: Request`——权限装饰器靠它在
参数里找到 Request，否则 500。

挂载时机与目标：`server.py` 在 enterprise 加载（商业 Provider 注册）之后调用
`api.storyboard.mount_shot_conformity_router(app)`，把审查路由直接挂到 **app**
（`app.include_router(review_router, prefix=router.prefix)`）。**不能写回
`api/storyboard.py` 模块顶层**——该模块在 `server.py` 中先于
`enterprise_loader.load(app)` 导入，导入期 Provider 必为空；**也不能挂到本模块的
`router`**——`app.include_router(router)` 发生在更早的 `server.py:694`，且是逐条
复制（见文首「路由挂载与授权门」）。

## 7. 触发与前端

**自动**（`AUTO_REVIEW_ON_COMPLETE=True`）：首帧图就绪的两处挂点各一行
`spawn_shot_conformity_review(scene_id, asset_id)`——入队派发（模块内固定工作线程
逐个消费，批次多镜同时触发只排队、不丢）。注意门面 `_delegate` 在未注册商业
Provider（社区版/旧商业包）时会**同步抛** `StoryboardEnterpriseFeatureRequired`
（许可证失效时抛 `LicenseAccessDenied`），fail-open 语义由调用点的 gate + try
保证，门面自身不降级：
- `get_scene_task_status` 轮询到延迟选中切换（2026-12-09 修复：先判
  `get_spatial_provider() is not None` 再调，派发异常仅 warning——此前社区版
  首帧完成那轮轮询直接 500）；
- 批次对账 `_complete_image_batch_item`（覆盖无页面轮询的批次；2026-12-09
  同款修复：先判 Provider 再派发、异常仅 warning——此前社区版每个完成 item
  抛 enterprise_only 会中断当轮对账）。

**手动**：3D 预览弹窗头部「审查成图」按钮 → 先落盘挂起的机位修改 → 重拍本镜 3D
截图（`ensureThreeShotRefImage(refresh:true)`，让审查对照当前 3D）→ 调审查接口。

**前端展示**：
- 分镜卡状态行徽标（Grid 视图）：红「不符3D」/ 绿「符合3D」/ 黄「有瑕疵」「3D审查中」
  「3D已改·待复审」/ 灰「3D审查失败」，悬停给摘要与第一条问题。未审查不出徽标。
- **时间轴缩略图右上角角标**（2026-12-07，时间轴是默认视图，Grid 只是总览：
  审查结论原先只在 Grid 卡片上，用户从 Grid 切回时间轴就看不到「哪几镜不对」）：
  与 Grid 徽标**同源同语义**（结论 → tone + 图标只在 `VERDICT_TONE` 里定义一次），
  但只出图标不出文字——时间轴缩略图竖屏时只有 72px 宽，右下已被时长与复制/删除
  占满，文字 chip 必然重叠。颜色：绿=符合 / 黄=有瑕疵 / 红=不符 / 蓝转圈=审查中 /
  橙=3D已改待复审 / 灰=审查失败；悬停 tooltip 与 aria-label 给完整文案；点击同样开
  对比弹窗。元素挂在 `.scene-timeline-item` 下、`.scene-timeline-thumb` **外面**
  （兄弟节点）：缩略图局部刷新只换 thumb 的 innerHTML，角标不受影响；点角标也不会
  连带切镜（角标不在 `[data-scene]` 内），不触发整板重绘。窄画幅（9:16 / 3:4 固定宽
  72px）下角标缩到 14px 贴角，左上角标题牌同步缩字号，两者互不重叠。
- **头部「3D 审查」汇总条**（时间轴 / Grid 头部共用）：`3D审查 已审 5/7 ✓2 ⚠1 ✕1 ⟳1`，
  让「后台到底审了没有、审了多少」一眼可见（审查是异步的，可能跑好几分钟）。
  `eligible` = 有首帧图 + 有 3D 空间代码的镜（只有这些镜会被审查），`reviewed` =
  其中已出结论的镜；各结论计数互斥（过期的最终结论单独计入「待复审」，不再重复
  计入符合/瑕疵/不符），加起来等于 `reviewed`。板里没有可审查的镜时整条不出现。
- **徽标点击 → 「成图 vs 3D 空间」对比弹窗**（2026-11-28）：有最终结论的徽标可点击
  （不符 / 有瑕疵 / 符合 / 审查失败 / 待复审都行，审查中不可点）。弹窗自管理（`shot_conformity.js`
  插入 body、document 级点击委托，不依赖 render.js）：上排左右对比**分镜成图与 3D
  机位截图**（附鸟瞰小图），下方依次为**审查结论**（复用结论面板）与**生成输入**——
  生成时刻完整提示词、输入参考图网格（序号对应提示词图号）、本镜信息与文字事实；
  「在 3D 预览中打开」按钮动态 import `openSpatial3dPreview`，关闭本弹窗后跳 3D 预览。
  数据来自两个只读接口（结论 + `/inputs`），不调模型。
- 3D 预览弹窗侧栏「成图一致性审查（3D 空间）」面板：结论、逐条问题（明显不符标红、
  轻微偏差标黄）、应为 / 成图 / 依据、观察描述、把握、模型、时间。
- 图就绪后前端每 4 秒问一次后台审查结果（上限 150 秒）；机位保存后向服务端对一次账
  （旧结论标成待复审）。

徽标元素自带 `data-shot-conformity-badge` 标记（另带 `data-scf-variant` 区分
Grid 徽标 / 时间轴角标两种渲染），结论变化时模块用 `mountOrRepaintBadge`
**原位替换或按挂载点补建**该元素——同一镜在两处出现时两处一起刷新，不依赖
`render.js` 重绘。汇总条自带 `data-shot-conformity-summary` 标记，同样由模块原位替换。
前端模块不静态依赖 `render.js` / `spatial_3d_preview.js` /
`three_shot_capture.js`（后者用动态 import），不引入导入环；只多静态依赖
`icons.js`（无任何 import，不成环）。

> **⚠️ 为什么必须「补建」而不只是「原位替换」（2026-12-07 真机回归）**
>
> 现象：分镜图**第一次**生成后，右上角 3D 审查角标不显示，必须刷新页面才出现。
>
> 链路：
> 1. 图生成前 `scene.firstFrameUrl` 为空，`shotConformityTimelineBadgeHtml` 直接
>    `return ''` → 时间轴上**根本没有角标节点**；
> 2. 图就绪后 `polling.js` `finishScenePolling` → `applySceneUpdate` →
>    `updateSceneThumb` 对时间轴只换 `.scene-timeline-thumb` 的 innerHTML
>    （角标是它的**兄弟节点**），节点依然不存在；
> 3. `watchShotConformity` 轮询到结论 → `applyReport` → 原 `repaintBadge` →
>    `querySelectorAll('[data-shot-conformity-badge]')` 找不到该镜节点 → 什么都不做；
> 4. 刷新页面时 `loadShotConformityMap` 先把结论灌进 `entries` 再整板 render，
>    `badgeView` 有值 → 角标才出现。
>
> 修法：`mountOrRepaintBadge(sceneId)` 在原位替换之外补「节点缺失就按挂载点插入」
> ——时间轴插到 `.scene-timeline-thumb` 之后，Grid 追加到 `.card-status` 末尾。
> `applyReport` 每次都调它（不受 `changed` 门控：节点可能因「图刚就绪但整板还没
> 重渲」而缺失，此时结论没变也需要补建）。挂载点用 DOM 属性契约定位
> （`[data-scene-item]` / `[data-scene]`），不 import `render.js`，保持模块独立约定。
>
> **第二个漏洞：守望可能根本不启动**（同一天补）。`polling.js` 的
> `finishScenePolling` 原本第一行就是 `if (!pollHadActivity[sceneId]) return;`，
> 而 `pollHadActivity` 只在「本轮轮询见过进行中任务」时才置位。`SCHEDULER_OPTS.initial`
> 是 2000ms——若首轮轮询时图已生成完（生成极快 / 轮询被推迟），`hasRunning(data)`
> 为假 → `pollHadActivity` 始终为空 → 早退 → **守望与节点补建都不会执行**。
> 现在 `mountShotConformityBadge(sceneId)` + `watchShotConformity(sceneId)` 提到
> 该门控**之前**无条件执行（两者对「无图 / 无 3D 代码」都自行跳过）；
> `loadSceneCandidates` 回写 `firstFrameUrl` 之后再补建一次角标节点。
> 批量路径（`auto_missing_images.js`）同样补上 `mountShotConformityBadge`——
> 它的 `updateSceneThumb` 对时间轴同样只换 thumb 内部，不会带着角标重渲。

## 8. 并发、幂等与过期

> **商业实现细节不在本文**：本节讲审查的幂等短路、后台队列与并发名额策略、`pending` 有效期与 fail-open 行为。见本文
> 文末「商业实现细节篇」的「§8 并发、幂等与过期」。

## 9. 配置（`config/shot_conformity_constants.py::ShotConformityConstants`）

模块常量（含超时）随模块一起留在企业包（现为主仓 `services/shot_conformity/constants.py`），本节原列的开关 / 限额 / 超时 / 模型选择表随之迁走。

> **商业实现细节不在本文**：本节讲审查模块的开关、限额、超时与模型选择等配置常量表。见本文
> 文末「商业实现细节篇」的「§9 配置」。

## 10. 迁移到商业版 / 摘除步骤

社区侧仍保留少量挂点：`api/storyboard.py`（路由挂载函数与派发一行）、`server.py`（enterprise 加载后的一行调用）、`services/storyboard_agent_cli_service.py`（批次回写处的派发一行）、`web/js/storyboard/*`（徽标 / 汇总条 / 面板 / 对比弹窗）与 `web/storyboard.html` 的一行样式引用；全部带 `[shot-conformity]` 标记，摘除时按标记定位即可，主流程零依赖。

> **商业实现细节不在本文**：本节讲商业模块的文件构成、迁移 / 摘除步骤与完整的挂点清单。见本文
> 文末「商业实现细节篇」的「§10 迁移到商业版 / 摘除步骤」。

## 11. 测试

> **商业实现细节不在本文**：本节讲审查模块的测试清单（解析与规整、提示词契约、判定链、编排、授权门与路由挂载等商业用例）。见本文
> 文末「商业实现细节篇」的「§11 测试」。

社区侧仍保留的守护测试：

- `tests/api/test_shot_conformity_mount.py`：社区分支守护——真实 `server.app` 上一条审查路由都不挂。
- `tests/storyboard/test_storyboard_route_order.py`：桩 Provider、不依赖商业包，断言挂载顺序与挂载目标一致。
- `tests/services/test_vl_gateway.py`：`extra_images` 多图消息形状（通用基础设施，不随模块摘除）。
- `web/tests/shot_conformity.test.js`：前端徽标 / 时间轴角标 / 汇总条 / 对比弹窗 / 面板 / 守望与手动审查。

## 12. 已知边界与后续

- **真机验证未做**：模型的多图对比能力尚未实测，建议先用故事板 18 的已知问题镜与正常镜对比，看结论可信度；商业侧的调优口径（提示词与模型选择）见企业包文档
  文末「商业实现细节篇」的「§12 已知边界与后续」。
- **页面关闭时的非批次生图不会自动审查**（轮询侧挂点依赖页面轮询；批次侧已覆盖）。
- 判「不符合」后**只标记不重提**（沿用 2026-11-24 关闭自动重提的决定）。
- `extra_config` 的读-改-写与机位隔离自检的回写存在极小概率的互相覆盖（既有设计的
  固有竞态；后果只是丢一条信息性结论，可手动复审）。
- 审查调用不传用户令牌，模型消耗由平台承担（与两个既有 VL 自检同口径）。
- **agent 路径已可读结论**（2026-11-28）：批次生图自动触发 + 两个只读 GET 已写入
  SKILL.md「3D conformity review」节；CLI/agent 拆分的镜没有 3D 机位截图
  （截图由前端浏览器沙箱回传），审查自动降级（`has_three_ref=false`，confidence 不得
  high）。服务端 headless 渲染截图是独立立项，本模块未做。
- 外部智能体仍不能**主动发起**一次审查（只读 + 自动触发已覆盖批次闭环）；需要时在
  `StoryboardAgentCommandService` 加一个 `review-shot-image` 命令即可。分镜助手对话出图后
  也不会自动审查。

## 2026-12-03 补充：门开闭与「3D 基准不可读」

> **商业实现细节不在本文**：本节讲门开闭与「3D 基准不可读」两条审查硬口径的原文。见本文
> 文末「商业实现细节篇」的「2026-12-03 补充：门开闭与 3D 基准不可读」。

## 2026-12-03 晚：门开闭状态改为确定性几何事实

> **商业实现细节不在本文**：本节讲门开闭状态改为确定性几何事实的修复口径与验证。见本文
> 文末「商业实现细节篇」的「2026-12-03 晚：门开闭状态改为确定性几何事实」。

## 2026-12-03 深夜补充：段首镜 world 未入链 + 冲突场景图隔离

> **商业实现细节不在本文**：本节讲段首镜 world 未进入构图指令链的漏点，以及冲突场景图隔离（提交前移除写实场景图）的修复口径。见本文
> 文末「商业实现细节篇」的「2026-12-03 深夜补充：段首镜 world 未入链 + 冲突场景图隔离」。

## 2026-12-03 晚：禁止新增 3D 未定义的拐角/岔路（分镜5 起传播）

> **商业实现细节不在本文**：本节讲禁止新增 3D 未定义的拐角 / 墙体转折 / 岔路的判定与生成侧修复口径。见本文
> 文末「商业实现细节篇」的「2026-12-03 晚：禁止新增 3D 未定义的拐角/岔路（分镜5 起传播）」。

---

> **商业实现细节不在本文**：本文 §1–§4、§8–§11、§12 的商业调优部分与文末各「补充」小节所描述的审查实现细节（判定规则、检查维度、提示词资产、阈值参数、并发与过期策略、模块内部结构、迁移与摘除步骤）已整体迁入企业包文档
> `docs/storyboard/shot_conformity_review.md`。
> 社区侧保留的是数据契约（§5）、接口语义与授权门（§6）、界面可见行为（§7）与用户可见的一般限制（§12）。


---

# 商业实现细节篇（shot_conformity_review，2026-12-13 自 enterprise/doc 迁回合入）

# 分镜成图「3D 一致性审查」商业实现（LLM 判定模块）

> 本节自 2026-12-08 自主仓 `docs/storyboard/shot_conformity_review.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

本文是社区主仓 `docs/storyboard/shot_conformity_review.md` 的**商业实现篇**：社区侧只保留
**数据契约（主仓 §5）、接口语义（主仓 §6）、界面可见行为（主仓 §7）**；审查的判定规则、
检查维度、提示词资产、并发与过期策略、阈值参数、模块内部结构与迁移/摘除步骤全部在本文。

章节号沿用主仓原文编号（1 / 2 / 3 / 4 / 8 / 9 / 10 / 11 / 12 与文末各「补充」小节），便于与
社区文档交叉引用；主仓文档在被迁走的位置留了指针块。

路径归属标注：`主仓 ...` 指社区仓根，`企业包 enterprise/...` 指本仓。

## 1. 背景与目标

分镜成图经常与 3D 空间对不上：人不对或多出人、机位视角不对（照抄了场景照片 /
对面图的视角）、幻觉出 3D 里没有的家具、该入画的人缺失。此前没有任何环节发现这些
问题——拆分期 QC（`enable_qc`）查的是 LLM 输出的文本；生图后只有两个很窄的 VL
自检（机位身后实体是否入画、对面图左右手性），结论也不显示在界面上。

本模块新增一个**由视觉大模型判断**的审查环节：对照 3D 机位截图、场景图、角色
参考图，逐镜判断成图是否符合 3D 空间与场景图，结论显示在分镜卡与 3D 预览弹窗。

**判定 100% 由模型完成**：判断规则全在提示词
`主仓 services/shot_conformity/constants.py::ShotConformityPrompts`。模块代码只做
取材料 → 调模型 → 解析结构化结论 → 落库 → 展示，**不含任何**
「人数不符 / 角度偏差超过阈值」式的代码判定（用户要求）。

## 2. 对照材料从哪来

审查对照的就是**生图当时实际注入的那批空间参考**，全部只读复用现有能力：

| 序 | 材料 | 来源 |
|---|---|---|
| 图1 | 分镜成图（待审） | 主仓 model 层 `storyboard_scene_asset.result_url`，空时 `ai_tools.result_url` 兜底 |
| 图2 | 本镜 3D 机位截图 | 主仓 `services/storyboard_agent_cli_service.py::StoryboardAgentCliService.scene_context().reference_image_items` 里 `source_type=three_shot` 的项（即 `prompt_json.three_shot_ref_image`） |
| 图3 | 场景图 | 同上 `source_type=location` 的项——已含「机位偏角≥90° 换对面图」的替换逻辑 |
| 图4.. | 在场角色参考图（上限 4 张） | 同上 `source_type=character` 的项 |
| 末尾 | 带本镜机位绿标的鸟瞰图（已存在才带） | 主仓 `services/storyboard_reference_prompt_service.py::build_shot_top_view_item(prompt_json)`（自带保鲜校验） |
| 文字 | 构图指令 | 企业包 `services/storyboard_spatial/three_composition.py::build_directive_for_scene(...)`（社区门面 `主仓 services/storyboard_spatial/__init__.py`），与生图提示词里的构图指令同一函数产出：机位、每人的画面方位 / 距离 / 朝向、颜色人偶身份行；有新鲜的 `three_shot_actor_visibility` 时按截图同次真实网格视锥检测结果判定角色入画，缺失/过期时退回中心点投影。颜色身份行与生图共同读取后端唯一颜色表 `actor_palette` 的 `prompt_colors`（前端截图同样按该表染色），不再读截图回写的颜色映射；且截图必须先通过统一新鲜度门（`capture_ver`、`code_hash`、截图记录的 `three_shot_ref_actor_color_hash` 等于后端当前表 hash、机位一致）才传入 `three_ref_url` 并输出身份行，过期/不一致时图与颜色行都不进审查（`three_ref_url` 置空），`SYSTEM_PROMPT` 也明确无身份行时禁止按人偶颜色猜角色姓名。道具方位与角色同口径：按布景世界 ⊕ 同场景前面各镜 ⊕ 本镜代码链重放（`PropChainState`，注册键 = `options.id ||` 首参，与前端沙箱一致）后投影——按 id 移动的道具不再被拆成「显示名 + 裸 id」两条（2026-12-08 修复，见 `主仓 docs/storyboard/spatial_3d_preview_design.md` §12.10） |
| 文字 | 景别、在场角色、画面描述 | `prompt_json`（主仓 model 层，画面描述仅作背景参考，截断 600 字） |

没有 3D 截图时（CLI / 批次生图时前端未截图）：系统提示词追加「材料不全」段，
模型被要求降低 confidence、不硬下结论；结论里记 `inputs.has_three_ref=false`，
界面在悬停与面板里注明「把握有限」。单张参考图读取失败只跳过该图，不终止审查。

## 3. 检查维度与输出

提示词要求模型先分别写下「成图里看到什么」「3D 截图里看到什么」，再逐项对比：

1. **人物身份**：人数与对应关系、长相 / 发型 / 服装是否与角色参考图相符；有无
   3D 里不存在的人；有无本应入画却没画的人。
2. **人物位置与朝向**（2026-11-30 强化）：把成图里每个人物的画面排位（左/中/右）
   与文字事实**逐人核对**；每人的左右、离镜头远近（占幅）、整体头身朝向是否与
   3D 截图一致；是否站在 3D 的位置上（没穿进家具、没悬空）。落地检查必须看
   **脚底与地面/家具顶面是否接触**——悬浮/漂浮/半截入地是常见错误，不因人物
   整体方位正确就略过。前后左右必须结合当前机位的透视、纵深与遮挡理解，不能把
   「前方」机械等同于画面正前方。
3. **机位视角**（2026-11-30 强化）：景别、机位高度、拍摄角度与朝向是否与 3D 截图
   是同一机位；特别留意两类系统性偏移——①机位被场景图带偏（成图其实是场景图/
   对面图的视角）；②机位绕轴偏移（像从 3D 机位左/右侧或更高处拍摄，人物左右
   排布整体镜像或旋转）。判机位反向必须有门窗、墙体、储物柜等固定参照物证据，
   分别确认「相机在哪里」「镜头朝哪里」，不凭感觉猜。
4. **场景空间**：墙 / 门窗 / 固定陈设的方位；陈设外观是否符合场景图；有无 3D 里
   没有的大件；有无清晰可见却没画的大件；有无画进机位背后 / 身旁的东西。

不算问题：姿势细节、表情、服装细节、手持小道具、光影色调、灰盒方块的具体形状
（3D 表达不了，属正常发挥）。灰盒人偶只能提供整体头身朝向，不能提供真人五官、
脖子前伸、头颈比例等细节的真源；这些存疑项不得构造 `major`，但整体头身朝向有
清晰反证时仍按实际证据判断。

输出 JSON：`{verdict: pass|flawed|fail, summary, confidence, observations{shot_image,
three_ref}, issues[{dimension, severity, expected, actual, evidence}]}`。
`dimension` 取 `actor_identity / actor_position / camera / scene_layout /
scene_appearance / extra_object / missing_object`，`severity` 取 `major / minor`。
三档业务结论（2026-11-28）：

- `pass`（符合）：没有问题；
- `flawed`（有瑕疵）：只有 `minor` 问题，或关键项证据不足、无法可靠判断；
- `fail`（不符合）：存在有明确证据的 `major` 问题。

`major` 的证据口径（2026-12-01 修正，305室内 分镜2 误判案）：既可以是 3D 截图/场景图
直接显示，也可以是**文字事实与场景图相互印证、且与成图直接矛盾**（两条独立材料说
同一关系，成图相反，即为证据明确，不属猜报）。方位颠倒或对调（左↔右、前↔后、所在
墙面或参照物互换、人物与关键陈设的相对方位对调）不是「字面差异」，交叉印证一致时
必须判 `major`/`fail`。缺 3D 机位截图（`NO_THREE_REF_NOTE`）只降低机位视角类判断的
把握（confidence 不得为 high），不豁免这类交叉印证的明确矛盾。

只有 `minor` 时不得给 `pass` 或 `fail`；看不清、无法判断不得标 `major`。同镜若另有
证据明确的 `major`，总体仍为 `fail`。verdict 由模型给出，代码侧 `parse_review` 只
校验结构、归一枚举、裁剪长度；verdict 不是 pass/flawed/fail 或 JSON 非法时记
`error`，**不由代码推断**。

## 4. 模块结构

实现已随代码迁入企业包（原 `services/shot_conformity/` → `services/shot_conformity/`，
常量文件由 `config/shot_conformity_constants.py` 收拢为 `services/shot_conformity/constants.py`）：

```
企业包 services/shot_conformity/   独立模块包（可整体搬走）
  __init__.py      对外门面：build_shot_conformity_router / get_shot_conformity /
                   list_storyboard_conformity / review_shot_conformity /
                   spawn_shot_conformity_review / is_enabled
  inputs.py        取材料：参考图清单、构图指令、3D 空间指纹
  judge.py         调模型 + 解析（plan_images / build_user_text / parse_review 纯函数）
  store.py         结论落库 ai_tools.extra_config.shot_conformity（不建表、无迁移）
  service.py       编排：守卫 → 取材料 → 判定 → 落库；只读查询；后台派发
  api.py           模块自带路由（相对前缀 /shot-conformity）
主仓 services/shot_conformity/constants.py  开关 / 限额 / 超时 / 全部提示词
主仓 web/js/storyboard/shot_conformity.js 前端独立模块（取数、徽标、面板、守望、手动审查）
主仓 web/css/shot_conformity.css          仅「审查成图」按钮样式；徽标与面板复用既有类
```

模块对现有代码的依赖全是**只读调用**：`StoryboardAgentCliService.scene_context`（主仓
`services/storyboard_agent_cli_service.py`）、`_compose_location_chain_for_scene`（主仓同上）、
`build_directive_for_scene`（企业包 `services/storyboard_spatial/three_composition.py`）、
`build_shot_top_view_item`（主仓 `services/storyboard_reference_prompt_service.py`）、
`vl_gateway`（主仓 `services/vl_gateway.py`，`call_vl / pick_vl_model / image_url_to_base64`）、
模型层。模块不 import `api.storyboard`（主仓）——分镜访问校验由挂载方注入
（`ensure_scene_access`）。

## 8. 并发、幂等与过期

- **幂等**：同一张图已有未过期的 `pending`、或指纹未变的最终结论时直接返回，不重复
  调模型（轮询侧 + 批次侧双触发只跑一次）。手动审查 `force=true` 跳过短路。提示词版本
  不计入空间指纹：三档规则上线前的旧 `pass/fail` 不会自动重审，需在 3D 预览中点
  「重新审查」才会按新规则判定。
- **并发与排队**：后台派发入模块级队列 `_REVIEW_QUEUE`，由固定 `MAX_CONCURRENT_REVIEWS=2`
  条工作线程逐个消费（2026-11-27 事故修复：原先每镜开线程抢信号量，等 20 秒拿不到
  名额就把批次尾部的镜永久落库成 busy error，分镜卡钉上「审查失败」再也翻不了身）。
  名额现在只约束「手动审查 vs 后台审查」的争用：名额等不到（`CLAIM_WAIT_TIMEOUT=120s`）
  **不落 error**——恢复领取前的旧结论（首次审查无旧结论则清掉 pending 戳），返回
  `skipped busy`，等下次触发或手动复审。
- **pending 有效期**：`PENDING_TTL_SECONDS=420`，超过视为中断（进程被杀留下的永久
  pending），界面不再转圈，可重新发起。
- **上传的图**（没有生成任务 / `ai_tool`）照常审查但无处落库，返回 `persisted=false`。
- **fail-open**：任何失败只记日志与 `error` 态结论，不影响生图、轮询、批次。

（常量定义见企业包 `services/shot_conformity/constants.py`。）

## 9. 配置（`主仓 services/shot_conformity/constants.py::ShotConformityConstants`）

| 常量 | 默认 | 说明 |
|---|---|---|
| `ENABLED` | True | 模块总开关（后期接商业版门控改 `service.is_enabled()` 一处即可） |
| `AUTO_REVIEW_ON_COMPLETE` | True | 图就绪后是否自动审查 |
| `MAX_ACTOR_REFS` | 4 | 角色参考图上限 |
| `MAX_CONCURRENT_REVIEWS` / `CLAIM_WAIT_TIMEOUT` | 2 / 120s | 后台工作线程数与并发名额 / 等名额时限（超时不落 error，见 §8） |
| `FETCH_TIMEOUT` / `LLM_TIMEOUT` / `TOTAL_TIMEOUT` / `READ_TIMEOUT` | 30 / 150 / 240 / 15s | 取图 / 模型调用 / 整链 / 接口只读 |
| `PREFERRED_VENDOR` / `PREFERRED_MODEL` | 同全站首选 VL | 需要更强的多图对比能力时只改这两项 |
| `MAX_OUTPUT_TOKENS` / `TEMPERATURE` | 2000 / 0.2 | |

常量（含超时）随模块放在一起、不进 `主仓 config/constant.py`，以保证模块自包含；
本模块不使用 `Future.result()` / 进程线程池提交。

## 10. 迁移到商业版 / 摘除步骤

**要搬走的文件**（自成一体）：

```
企业包 services/shot_conformity/            后端模块包
主仓 services/shot_conformity/constants.py 常量 + 提示词
主仓 web/js/storyboard/shot_conformity.js              前端模块
主仓 web/css/shot_conformity.css                       样式
企业包 enterprise/tests/services/test_shot_conformity_review.py  后端测试
主仓 web/tests/shot_conformity.test.js                 前端测试
主仓 web/i18n/locales/{zh-CN,en}/index.json            里 shot_conformity_* 开头的 69 个键
```

**现有代码里的挂点**（全部带 `[shot-conformity]` 标记，全局搜索即可定位；摘除模块
时删掉即可，主流程零依赖）：

| 文件 | 挂点 |
|---|---|
| 主仓 `api/storyboard.py` | import；`get_scene_task_status` 内 `spawn_shot_conformity_review(...)` 一行；文件末尾 `mount_shot_conformity_router(app)`（内含 `app.include_router(build_shot_conformity_router(...), prefix=router.prefix)`，导入期不执行） |
| 主仓 `server.py` | enterprise 加载之后 `mount_shot_conformity_router(app)` 一行（独立 try，挂载失败只丢审查路由） |
| 主仓 `services/storyboard_agent_cli_service.py` | `_complete_image_batch_item` 内函数内 import + `spawn_shot_conformity_review(...)` 一行 |
| 主仓 `web/js/storyboard/render.js` | import；状态行 `${shotConformityBadgeHtml(scene)}`；时间轴条目 `${shotConformityTimelineBadgeHtml(scene)}`；头部 `${shotConformitySummaryHtml()}` |
| 主仓 `web/js/storyboard/polling.js` | import；`finishScenePolling` 内 `watchShotConformity(sceneId);` |
| 主仓 `web/js/storyboard/auto_missing_images.js` | import；`refreshSceneCandidatesAfterBatchComplete` 内 `watchShotConformity(sceneId);` |
| 主仓 `web/js/storyboard/bootstrap.js` | import；`finishBootstrapAfterStoryboardReady` 的 `Promise.all` 里 `loadShotConformityMap(state.storyboardId)` |
| 主仓 `web/js/storyboard/spatial_3d_preview.js` | import；模板里按钮与面板两个元素；`this.el` 两条；按钮点击绑定；`show()` 末尾 `mountShotConformityPanel(...)`；`_reviewShotConformity()` 方法；`_saveCameraNow` 成功后 `syncShotConformity(sceneId);` |
| 主仓 `web/js/storyboard/api.js` | 三个接口封装函数 |
| 主仓 `web/storyboard.html` | 一行 `<link rel="stylesheet" href="/css/shot_conformity.css...">` |

主仓 `services/vl_gateway.call_vl` 的可选参数 `extra_images` 是通用基础设施增强，其它
VL 调用方不传时行为不变，**不随模块摘除**。

门控参考：社区 / 企业分流 facade 的现成写法见
主仓 `services/storyboard_spatial/__init__.py`（`_impl()`）；四种商业门控模式见记忆
`digital-human-community-core-not-enterprise`。

## 11. 测试

- `企业包 enterprise/tests/services/test_shot_conformity_review.py`（75 例，不触真库 / 不调真 VL）：
  解析容错与规整（含 `flawed`）、三档提示词与防误报契约、图片计划与用户消息、指纹
  （含本镜代码）、判定链（多图顺序、单图读失败跳过、无 3D 截图降把握、取图超时有界）、
  编排（守卫 / 幂等 / 瑕疵终态缓存与过期 / 过期重审 / force / 判定失败落 error / busy
  恢复旧结论或清 pending 不落 error / 上传图不落库）、只读查询、
  **生成输入查询（对比两侧同源 / ai_tools 行回读 / 上传图 / 守卫 / 路由）**、
  后台派发（队列排队与工作线程消费、fail-open）、路由（含**挂载后
  真实请求**路径校验、纯 Bearer 无 X-User-Id 亦可读）、落库只覆盖单键、现有代码挂点在位。
- **挂载时机、挂载目标与授权门（2026-12-06）**：
  - `test_review_router_mounts_only_after_provider_registration`：按 `server.py`
    的顺序搭 app（先 include 主路由、后挂载）——未注册 Provider 不挂载 → 注册
    后 4 条路由进的是 **app** 的路由表 → 重复调用幂等（按 app 计数）；
  - `test_router_builder_does_not_require_license`：许可证未激活也能构建路由，
    而后台派发等其它商业入口仍 fail-closed；
  - `test_review_endpoints_fail_closed_when_license_denied`：许可证失效时 4 个端点
    一律 403、不触达业务，未登录仍 401；
  - `test_spawn_hooks_present_in_existing_code`：源码级断言——挂载不在
    `api/storyboard.py` 模块顶层、挂载目标是 app 而非主路由、`server.py` 的调用在
    `enterprise_loader.load(app)` 之后。
- `企业包 enterprise/tests/services/test_shot_conformity_server_mount.py`（`integration`）：
  子进程按**真实配置** `import server`，对生产同一个 `server.app` 的路由表断言
  （主仓夹具把配置打桩成社区版，覆盖不到商业分支）。守护的是「手工复刻顺序」
  漏掉的那一层：先挂载后 include 的复刻脚本全绿，真实 `server.py`（先 include
  后挂载）却仍然 405。全程不打桩许可证：挂载必须成功，请求在授权门 403。
- 主仓 `tests/storyboard/test_storyboard_route_order.py`：桩 Provider、不依赖
  商业包，同一顺序与目标断言。
- 主仓 `tests/api/test_shot_conformity_mount.py`：直接 `import server`（夹具配置
  为社区版），守护社区分支——真实 `server.app` 上一条审查路由都不挂。
- 主仓 `tests/services/test_vl_gateway.py`：`extra_images` 多图消息形状。
- 主仓 `web/tests/shot_conformity.test.js`（40 例）：徽标各状态（含黄色有瑕疵）与原位替换、
  **时间轴角标（不出角标的场景 / 隐藏占位原位替换 / 六种结论的 tone / 只出图标 /
  点击开对比弹窗）**、**全板汇总（eligible 与各结论计数、过期单独计、无可审查镜不出现、
  结论到达后原位刷新）**、面板与按钮、取全板结论、守望、手动审查、对账、
  **徽标点击对比弹窗（开合方式 / 两侧对比 /
  生成输入 / 上传图说明 / XSS 转义）**、挂点在位与「无静态导入环」约束。

## 12. 已知边界与后续

本节只保留**商业实现侧**的后续项；用户可见的一般限制（页面关闭时不自动审查、
判「不符合」后只标记不重提、`extra_config` 读-改-写竞态、模型消耗由平台承担、
agent 路径只读、外部智能体不能主动发起等）见主仓
`docs/storyboard/shot_conformity_review.md` §12。

- **真机验证未做**：模型的判断准确率（尤其 `doubao-seed-2-0-lite` 这类轻量 VL 的
  多图对比能力）尚未实测。建议先用故事板 18 的已知问题镜与正常镜对比，再按结果
  调提示词或把 `PREFERRED_MODEL`（企业包 `services/shot_conformity/constants.py`）
  换成更强的多图模型。

## 2026-12-03 补充：门开闭与「3D 基准不可读」

故事板3 分镜5 误判案后，审查提示词补充两条硬口径：

1. **场景图不是空间状态真源**：场景照片只用于材质、色调、陈设外观，不能
   覆盖 3D 的结构、人物位置、门窗位置与开闭状态。照片里门敞开，不代表本镜
   也应敞开。
2. **门窗开闭纳入场景空间维度**：3D 中门板位于门框平面内（关闭）、本镜
   文字未要求打开，而成图明显敞开并改变人物与门的相对位置时，属于有证据
   的状态不一致；若把人物变成站在门外/走廊或改变剧情空间关系，按 major。
3. **3D 截图不可读时不得 pass**：截图严重裁切、只剩局部身体、无法辨认
   人物位置与布景关系时，必须在 `observations.three_ref` 写明「3D 基准
   不可读」，总体 verdict 最多 `flawed`，不得凭场景照片猜测位置后给 pass。

配套的生成侧修复见 `主仓 docs/storyboard/spatial_3d_preview_design.md` §24（姿态继承、景别
守卫、截图 hash 保鲜与参考图优先级）。

## 2026-12-03 晚：门开闭状态改为确定性几何事实

分镜1/3 成图反复照抄场景默认照片里**敞开的入户门**。此前只有条件式规则
「若 3D 与文字表现为关闭，则不得照抄照片」，但模型无法从灰盒截图判断门
是否关闭，规则未被触发。

修复（企业包 `services/storyboard_spatial/three_composition.py::_closed_door_state_lines`）：

- 从世界 `stage_blocks` 识别门板：高 ≥1.8m、宽 0.6~1.8m、薄板且宽轴沿 X
  （与门墙同向），中心 z 与最近门框/门楣 ≤0.35m → 高置信「关闭」。
- 在构图指令中新增【门窗状态】段，正向声明「门板与门框共面、完整封住
  门洞，成图保持关闭；场景照片只参考材质与色调」，避免反复出现「敞开」
  字样反而强化开门概念。
- 本镜文字明确要求开门（打开门/推开门/半开等）时豁免；同时出现关门/反锁
  词时仍以关闭为准。主仓 `services/storyboard_agent_cli_service.py` 的
  `agent_cli` 生图与企业包 `services/shot_conformity/` 的审查调用
  `build_directive_for_scene` 时都传入 `scene_text`，因此审查的 expected
  与生成提示使用同一门状态事实。
- 旋转到与门墙垂直的门板（宽轴沿 Z）或明显离开门框的门不判关闭，避免
  误伤真实开门场景。

验证：`enterprise/tests/services/test_storyboard_spatial_stage_relation.py` 新增 3 例（关闭识别、开启
几何不报、文字要求开门豁免）；相关 167 例通过；真实分镜303/305 的构图
指令均含关闭门事实；lint 0 error。

## 2026-12-03 深夜补充：段首镜 world 未入链 + 冲突场景图隔离

分镜1 在「门关闭事实」上线后仍画成开门。复查 `scene_context` 发现真正漏点：

- 主仓 `services/storyboard_agent_cli_service.py::_compose_location_chain_for_scene` 只在 `seg_codes`（向前收集的段内前镜）
  非空时才把 `location.three_scene_code` 加到链头。分镜1 是段首、没有前镜
  代码，`seg_codes=[]`，于是 **world 完全没有进入构图指令**——门、家具、
  `【门窗状态】` 都不存在，上一轮修复对该镜等于没生效。
- 修复：段首用本镜代码判断是否旧形态 `startScene`；只要不是旧完整序列，
  即使 `seg_codes` 为空也加载 location world。新增段首回归测试。
- 视觉冲突隔离：当 `scene_context.image_prompt` 含 `【门窗状态】`、本镜
  3D 截图可用时，主仓 `services/storyboard_agent_cli_service.py::generate_image` 在提交前移除全部 `source_type=location`
  的写实场景图（默认照片/对面 plate），只保留 3D 构图、角色、道具图，
  并在 prompt 尾部再强调「门必须保持关闭」。实测仅靠文字无法压过开门
  照片的视觉信号。

验证：真实 `scene_context(303/305)` 均含门状态且 `will_remove_location=True`；
相关 199 例通过（首帧/审查/参考图/关系/framing/orbit），lint 0 error。

## 2026-12-03 晚：禁止新增 3D 未定义的拐角/岔路（分镜5 起传播）

分镜5–9 的成图在左侧反复出现 3D 直走廊里不存在的拐角，并影响后续镜头。
排查确认 `dependency_item_id` 为空、实际参考图中也没有前一镜成图，因此
不是依赖链传播；共同误差源是每镜都传入的 **location 写实场景照片**，模型
按「走廊」常识自行补出转角。

修复：

- 企业包 `services/storyboard_spatial/three_composition.py::_space_structure_lines`：世界中有 ≥2 面高薄墙时，
  注入【空间结构】事实——不得新增 3D 中不存在的拐角、墙体转折、岔路、
  斜向通道或额外门洞；场景照片不得作为这些结构的依据。
- 主仓 `services/storyboard_agent_cli_service.py::generate_image`：`scene_context.image_prompt` 含【空间结构】或
  【门窗状态】且 3D 截图可用时，提交前移除全部 `source_type=location`
  写实图，并在 prompt 尾部追加本镜硬约束。移除图片后，
  `_compose_image_prompt` 改用 `location.material_caption` 纯文字承接
  材质/色调，不引入剧情与空间设定。
- 相符审查：新增拐角/墙体转折/岔路/斜向通道/额外门洞列为空间一致性检查，
  直走廊画成带转角或岔路且证据明确时按 major。

验证：真实 `scene_context(307–311)` 全部含【空间结构】+【门窗状态】且
`remove_loc=True`；新增 2 个结构事实测试，相关 144 例通过，lint 0 error。
## 2026-12-14 补充：视觉模型调用失败——供应商注入的畸形 JPEG 元数据

现象：nano-banana-3 成图的分镜，3D 审查大面积「审查未完成：视觉模型调用失败」，
火山 VL 返回 400「Image exceeds the maximum allowed total pixels」（乱数尺寸如
40932x33033、39066x62902，每次请求都不同）。

排查过程（两层根因，第一层修复后仍失败才挖到第二层）：

1. **后缀与内容不符**（已修复但非充分条件）：nano-banana-3 结果 URL 后缀 `.png`、
   内容实为 JPEG，data URL 曾错标 `image/png`。按魔数嗅探修正 MIME 后 payload
   已是 `data:image/jpeg`，但火山仍 400——说明另有根因。
2. **JPEG 结构畸形（真根因）**：供应商网关向 JPEG 注入 AIGC 元数据（TC260 XMP
   APP1 + JUMBF APP11）时，APP1 长度字段比实际内容**少 2 字节**（真机两个样本
   183/184 同缺陷：声明 567、实际 569）。PIL/libjpeg 对此宽容，但火山方舟的
   严格解码器在错位处丢失 marker 同步、从元数据区解析出乱数尺寸被拒。
   gpt-image-2 成图是真 PNG（命中强制转 JPEG 分支、PIL 重编码后结构干净），
   故历史上不出问题。

决定性验证（真实火山 API，三变体同一张图）：原始字节 → 400；仅修正 APP1 长度
字段（元数据保留）→ 成功；PIL 重编码（剥离元数据）→ 成功。证明元数据本身
无害，畸形长度字段才是根因。

修复（`utils/image_compressor.py`）：新增 `jpeg_structure_ok(path)` 严格遍历
JPEG marker 链校验各段长度字段；`compress_local_image_to_base64` 与
`async_download_and_compress_to_base64` 的 max_pixels 分支检出畸形 JPEG 后强制
PIL 重编码修复结构（重编码产物为 `_llm.jpg`，MIME 按后缀即正确），并记
WARNING。覆盖所有以成图为输入的 VL 链（审查/风格识别/剧本提取），合法 JPEG
不受影响（原字节直出）。回归：`tests/utils/test_image_compressor.py` 的
`TestJpegStructureOk` / `TestMalformedJpegRepair`；端到端用真机文件 183 走真实
压缩函数 + 真实火山 API 验证通过。存量畸形文件无需处理——修复发生在每次编码
时，重跑审查即恢复。

## 2026-12-15 补充：生图链回溯跨 location 串链（段边界判定顺序）

现象：故事板158 分镜3（门厅）的生图提示词里出现「夏朋捷太太…、爱莉丝·夏朋捷…」
两个本镜没有的角色，成图被画成 4 人，审查判 fail（机位反向）。

根因：`services/shot_conformity/inputs.py::chain_codes_for_scene` 复用的
`services/storyboard_agent_cli_service.py::_compose_location_chain_for_scene`
在向前回溯段链时**先判 `startScene`、后判 location 变更**：前镜分镜2 属于**另一个
location**（客厅）且带 `startScene('夏朋捷府邸客厅')`，于是被当成「本镜段首」整段
吞进链，并因「段首含 startScene」跳过加载门厅世界——分镜3 的链头变成客厅段首镜的
整段代码（客厅布景 + 两个演员 + 折扇）。审查的「文字事实」与生图提示词同源，因此
同样带着这两个人，结论自然对不上 3D 参考图（预览按 location 变更判段首，只有 2 个
人偶）。

修复：回溯时先判 location 变更（跨段 → 不并入、直接停），再判 `startScene`（同段
旧数据段首 → 并入并停）；世界加载条件不变。同 location 段首、location 缺失、无代码
镜三类旧数据行为不变。修复后分镜3 链头=门厅世界、角色 2 人、布景 45 块，与 3D 预览
一致。回归测试见 `tests/services/test_quality_first_frame_three_split.py`
（跨 location 段首不得并入 / 同 location 旧数据段首仍并入）。

存量数据不订正：历史 `ai_tools` 提示词不重算；受影响的镜因 3D 空间指纹
（`space_fingerprint` = 合成链 + 本镜代码 + 3D 截图 URL）变化，`_is_stale` 判为过期，
下次审查按修复后的链重算。
