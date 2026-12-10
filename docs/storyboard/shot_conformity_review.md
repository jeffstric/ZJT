# 分镜成图「3D 一致性审查」独立模块（LLM 判定）

> **商业版边界（2026-12-05 迁移）**：本文所述 3D 空间生成/修复/审查的商业实现已迁入 `enterprise` 私有仓，经商业加密包交付；社区版保留数据契约与普通生图；分镜卡 3D 入口和拆分「生成3D空间」开关在能力位关闭时置灰并提示商业版功能，商业请求返回 403 `enterprise_only`。能力位见 `/api/edition` 的 `storyboard_spatial_generation`。
>
> **文档分层（2026-12-08）**：本文的审查实现部分已整体迁入企业包文档 `enterprise/doc/shot_conformity_review.md`（该路径是运行时 clone 的独立企业仓，社区仓上不可点）。本文只保留**数据契约（§5）、接口语义与授权门（§6）、界面可见行为（§7）**与用户可见的一般限制（§12）；迁走的内容在原章节号处留指针块，章节号不重排（其它文档里的 `§N` 交叉引用照常有效）。

> **路由挂载与授权门（2026-12-06 修复）**：审查路由由 `server.py` 在 `enterprise_loader.load(app)` 之后调用 `api/storyboard.mount_shot_conformity_router(app)` 挂到 **app**（按 app 幂等）。两个时序约束都不能破：
> 1. **不能挂在 `api/storyboard.py` 模块顶层**——该模块先于商业 Provider 注册被导入，导入期 Provider 必为空，整组路由会被当成社区版永久跳过（事故现象：商业版 `POST .../review` 405、`GET` 404，而 `/api/edition` 能力位仍为 true）。
> 2. **不能挂到故事板主路由 `router`**——`server.py` 更早已 `app.include_router(router)`，那是逐条复制而非引用，事后追加到 `router` 上的路由进不了 app 的路由表（症状与第 1 条完全相同；单元测试若"先挂载后 include"则发现不了）。
>
> 构建路由不依赖许可证状态；四个端点逐请求过商业授权门：许可证未激活 / 运行中失效一律 403 `{"success": false, "error": <原因>, "code": "COMMERCIAL_LICENSE_REQUIRED"}`。社区版（未注册商业 Provider）仍不挂载这组路由。

> 2026-11-26 实施。模块可整体搬走（如移到商业版），对现有代码只有若干带
> `[shot-conformity]` 标记的一行挂点。

## 1. 背景与目标

社区侧只需要知道：审查会对照 3D 空间给出「符合 / 有瑕疵 / 不符」的结论，并显示在分镜卡与 3D 预览弹窗；判定由视觉大模型完成，代码侧不含判定逻辑。

> **商业实现细节不在本文**：本节讲审查模块要解决的成图与 3D 空间不一致问题、判定 100% 由模型完成的分工，以及判断规则所在的提示词资产位置。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§1 背景与目标」。

## 2. 对照材料从哪来

> **商业实现细节不在本文**：本节讲审查取用的对照材料清单（成图、3D 机位截图、场景图、角色参考图、鸟瞰图与构图指令文字事实）及其来源函数与降级口径。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§2 对照材料从哪来」。

## 3. 检查维度与输出

结论的落库字段结构见本文 §5，界面上的展示形态见 §7。

> **商业实现细节不在本文**：本节讲审查的检查维度、`major` 证据口径与三档结论（`pass` / `flawed` / `fail`）的判定规则原文。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§3 检查维度与输出」。

## 4. 模块结构

模块已随商业实现整体迁入企业包，本节原列的包结构、文件划分与只读依赖清单随之迁走；前端模块与样式仍留在主仓。

> **商业实现细节不在本文**：本节讲商业模块的包结构、文件划分与只读依赖清单。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§4 模块结构」。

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

> **商业实现细节不在本文**：本节讲审查的幂等短路、后台队列与并发名额策略、`pending` 有效期与 fail-open 行为。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§8 并发、幂等与过期」。

## 9. 配置（`config/shot_conformity_constants.py::ShotConformityConstants`）

模块常量（含超时）随模块一起留在企业包（现为企业包 `enterprise/services/shot_conformity/constants.py`），本节原列的开关 / 限额 / 超时 / 模型选择表随之迁走。

> **商业实现细节不在本文**：本节讲审查模块的开关、限额、超时与模型选择等配置常量表。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§9 配置」。

## 10. 迁移到商业版 / 摘除步骤

社区侧仍保留少量挂点：`api/storyboard.py`（路由挂载函数与派发一行）、`server.py`（enterprise 加载后的一行调用）、`services/storyboard_agent_cli_service.py`（批次回写处的派发一行）、`web/js/storyboard/*`（徽标 / 汇总条 / 面板 / 对比弹窗）与 `web/storyboard.html` 的一行样式引用；全部带 `[shot-conformity]` 标记，摘除时按标记定位即可，主流程零依赖。

> **商业实现细节不在本文**：本节讲商业模块的文件构成、迁移 / 摘除步骤与完整的挂点清单。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§10 迁移到商业版 / 摘除步骤」。

## 11. 测试

> **商业实现细节不在本文**：本节讲审查模块的测试清单（解析与规整、提示词契约、判定链、编排、授权门与路由挂载等商业用例）。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「§11 测试」。

社区侧仍保留的守护测试：

- `tests/api/test_shot_conformity_mount.py`：社区分支守护——真实 `server.app` 上一条审查路由都不挂。
- `tests/storyboard/test_storyboard_route_order.py`：桩 Provider、不依赖商业包，断言挂载顺序与挂载目标一致。
- `tests/services/test_vl_gateway.py`：`extra_images` 多图消息形状（通用基础设施，不随模块摘除）。
- `web/tests/shot_conformity.test.js`：前端徽标 / 时间轴角标 / 汇总条 / 对比弹窗 / 面板 / 守望与手动审查。

## 12. 已知边界与后续

- **真机验证未做**：模型的多图对比能力尚未实测，建议先用故事板 18 的已知问题镜与正常镜对比，看结论可信度；商业侧的调优口径（提示词与模型选择）见企业包文档
  `enterprise/doc/shot_conformity_review.md` 的「§12 已知边界与后续」。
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

> **商业实现细节不在本文**：本节讲门开闭与「3D 基准不可读」两条审查硬口径的原文。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「2026-12-03 补充：门开闭与 3D 基准不可读」。

## 2026-12-03 晚：门开闭状态改为确定性几何事实

> **商业实现细节不在本文**：本节讲门开闭状态改为确定性几何事实的修复口径与验证。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「2026-12-03 晚：门开闭状态改为确定性几何事实」。

## 2026-12-03 深夜补充：段首镜 world 未入链 + 冲突场景图隔离

> **商业实现细节不在本文**：本节讲段首镜 world 未进入构图指令链的漏点，以及冲突场景图隔离（提交前移除写实场景图）的修复口径。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「2026-12-03 深夜补充：段首镜 world 未入链 + 冲突场景图隔离」。

## 2026-12-03 晚：禁止新增 3D 未定义的拐角/岔路（分镜5 起传播）

> **商业实现细节不在本文**：本节讲禁止新增 3D 未定义的拐角 / 墙体转折 / 岔路的判定与生成侧修复口径。已迁入企业包文档
> `enterprise/doc/shot_conformity_review.md` 的「2026-12-03 晚：禁止新增 3D 未定义的拐角/岔路（分镜5 起传播）」。

---

> **商业实现细节不在本文**：本文 §1–§4、§8–§11、§12 的商业调优部分与文末各「补充」小节所描述的审查实现细节（判定规则、检查维度、提示词资产、阈值参数、并发与过期策略、模块内部结构、迁移与摘除步骤）已整体迁入企业包文档
> `enterprise/doc/shot_conformity_review.md`。
> 社区侧保留的是数据契约（§5）、接口语义与授权门（§6）、界面可见行为（§7）与用户可见的一般限制（§12）。
