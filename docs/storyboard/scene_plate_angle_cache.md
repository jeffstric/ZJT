# 场景朝向分桶缓存（Scene Plate Angle Cache）实现方案

> 交接文档 ｜ 2026-11-19 ｜ 需求来源：用户验收通过 t2i 生成"该镜专属场景图"的实验结论
>
> **文档分层（2026-12-08）**：本篇描述的「场景朝向分桶缓存 + 3D 底图（scene_plate）」**商业生成实现**
> 已整体迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md`（`enterprise/` 是运行时 clone 的
> 独立企业仓，社区仓上不可点）。社区版只保留**对外契约**（§4 数据契约、§10 接口语义与诊断码）
> 与下面的停用声明；分桶阈值、复用优先策略、t2i 生成与参考序列、调用链路与编排步骤、验收标准、
> 实施记录与已知限制全部迁走。**原章节号与标题全部保留（不重排）**，迁走处留指针块，其它文档里的
> `§N` 交叉引用（如 `scene_plate_angle_cache.md` §0.6 / §0.7、`spatial_3d_preview_design.md` §13.5）
> 照常可解析。
>
> **🛑 2026-12-07 起本机制在生图注入侧默认停用**（`StoryboardFeatureFlags.
> SCENE_PLATE_INJECTION_ENABLED = False`，常量在主仓 `config/constant.py`）。原因与替代方案见
> `docs/storyboard/scene_photo_topview.md`：
> 1. **3D 俯视鸟瞰图改为全镜必传**（`SHOT_TOP_VIEW_ALWAYS_INJECT = True`）——
>    旧实现把它嵌在「服务端判定 not_needed 的 else 分支」里，同向机位（|Δ|<90°）
>    的分镜永远拿不到鸟瞰（真机：任务 14926 / scene 2825 无鸟瞰，14925 / scene 2827 有）。
> 2. **场景项改传「场景顶视图」**（由场景默认照片 AI 生成，提示词「我需要本图的顶视图」），
>    不再传默认照片，也不再需要对面积补偿。
> 3. 鸟瞰图**只保留绿色本镜机位标记**（蓝/红锚点标记仅 location 级鸟瞰保留）。
>
> 本文档描述的 ensure / 提交 / 轮询 / 落库 / 手性自检 / VL 机位隔离**代码与 DB 资产
> 全部保留**，置 `SCENE_PLATE_INJECTION_ENABLED = True` 即完整回滚到 2026-12-07
> 之前的行为。实现细节见企业包文档 `enterprise/doc/scene_plate_angle_cache.md`。

---

## 0. 实施记录（2026-11-19 已落地）

> **商业实现细节不在本文**：本节记录本机制的实现清单、与草图的实现决策差异、真机验证与逐轮改造
> （阈值调整、生成输入增强、参考序列、隔离指令、自动重提开关等）。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§0 实施记录」。

### 0.1 已实现清单

> **商业实现细节不在本文**：本节讲本机制各层（迁移/模型/常量/纯函数/编排/VLM/API/注入/前端/测试）
> 的已实现文件清单。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§0.1 已实现清单」。

### 0.2 与 §6 草图的差异（实现决策，勿"纠正"回去）

> **商业实现细节不在本文**：本节讲实现与草图的六处差异（t2i 提交位置、方位清单生成位置、桶号公式、
> 左右方位真源、长体块可见性、图例不硬编码图号）。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§0.2 与 §6 草图的差异」。

### 0.3 验收对照（§7）

> **商业实现细节不在本文**：本节讲验收标准的逐条对照与对应测试用例名。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§0.3 验收对照（§7）」。

### 0.4 真机验证（2026-11-19 01:19 重启后，故事板 12《新来的保安有点怪》）

> **商业实现细节不在本文**：本节讲首轮真机走通记录（14 镜双场景）与暴露的 4 个缺陷。已迁入企业包
> 文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§0.4 真机验证」。

### 0.5 首轮真机缺陷修复（2026-11-19 第二轮）

> **商业实现细节不在本文**：本节讲首轮四项缺陷的修复（merge/status 幂等、基准锚定同场景首镜、
> 方位清单横跨措辞与贴机位带剔除、ID 名过滤）。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§0.5 首轮真机缺陷修复」。

### 0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张（2026-11-19 第三轮）

> **商业实现细节不在本文**：本节讲 v2 的三项改造（阈值调整、每场景一张桶图与复用优先、3D 俯视鸟瞰图
> 作生成参考）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张」。

### 0.7 v3：鸟瞰双机位标注 + 照片材质参考入链路（2026-11-20 用户拍板）

> **商业实现细节不在本文**：本节讲 v3 的两处生成输入增强（鸟瞰双机位标注、image_edit 参考序列加场景
> 照片）与 prompt 角色区分。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.7 v3：鸟瞰双机位标注 + 照片材质参考入链路」。

### 0.8 追加：0°（default）锚点改 VL 看照片推导 + reference_yaw 对齐（2026-11-20）

> **商业实现细节不在本文**：本节讲 0° 锚点与照片视角反向的根因与三项修复（VL 推导模块、基准优先取
> 锚点 yaw、decompose 接入）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.8 追加：0°（default）锚点改 VL 看照片推导 + reference_yaw 对齐」。

### 0.12 对面图三参考、动态图号与手性自检（2026-11-23）

> **商业实现细节不在本文**：本节讲手性与质感两层根因、三参考注入序列、opposite 平视截图前端取图、
> VL 手性自检与重试策略。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.12 对面图三参考、动态图号与手性自检」。

### 0.9 偏角示意图（2026-11-21）

> **商业实现细节不在本文**：本节讲偏角定义与 `normalize180` 折返区间、选图阈值口径，以及
> `docs/storyboard/yaw-delta.png` 的读图约定。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§0.9 偏角示意图」。

### 0.10 对面半圈一张图（2026-11-21）

> **商业实现细节不在本文**：本节讲选图/机位/库存与标签三层的旧新口径对照，以及已入库编辑写回的
> 删除规则。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.10 对面半圈一张图」。

### 0.11 机位隔离三件套：鸟瞰 shot 绿标 + 隔离指令 + VL 自检兜底（2026-11-22 路线A实施）

> **商业实现细节不在本文**：本节讲机位隔离三件套（鸟瞰 shot 绿标、机位隔离指令、注入序与指令落位）
> 与 VL 自检兜底链路。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.11 机位隔离三件套」。

#### 0.11.1 真机验收与点名校准（2026-11-22 实测闭环）

> **商业实现细节不在本文**：本节讲真机复验结果与点名校准三类豁免（吊顶类身旁候选、同款孪生整基、
> 墙类结构面）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.11.1 真机验收与点名校准」。

#### 0.11.2 晚间补充：自检真机触发 + 两 bug 修复 + 画幅回退（2026-11-22 20:57）

> **商业实现细节不在本文**：本节讲自检真机触发暴露的两个 bug（取图路径误拒、判定回写平铺）与画幅
> 二次拍板回退。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.11.2 晚间补充」。

#### 0.11.3 自动重提开关默认关闭（2026-11-24）

> **商业实现细节不在本文**：本节讲误判率过高导致的自动重提开关关闭、开关实现与重新打开前必须先修的
> 三项。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§0.11.3 自动重提开关默认关闭」。

## 1. 背景与已验证结论（实验数据）

> **商业实现细节不在本文**：本节讲问题背景与 4 轮 A/B 实验结论（image_edit 模式下照片像素构图
> 不可撼动、朝向控制必须走 t2i、方位信息必须程序化生成而非 LLM 手编）。已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§1 背景与已验证结论」。

## 2. 目标

> **商业实现细节不在本文**：本节讲本机制的三条目标（按朝向生成专属空场景图、复用优先不重建、
> 失败降级不阻断生图）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§2 目标」。

## 3. 核心机制：朝向分桶 + 复用优先

> **商业实现细节不在本文**：本节讲朝向分桶的分桶口径与桶 key、复用优先的判定伪代码与漂移控制
> 三原则。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§3 核心机制：朝向分桶 + 复用优先」。

### 3.1 角度桶

> **商业实现细节不在本文**：本节讲每 location 独立分桶、桶宽常量与桶号换算公式、桶 key 的画幅分键
> 规则。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§3.1 角度桶」。

### 3.2 复用判定（伪代码）

> **商业实现细节不在本文**：本节讲 ensure 阶段的复用优先判定伪代码（含失败降级与写回分支）。已迁入
> 企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§3.2 复用判定（伪代码）」。

### 3.3 漂移控制三原则

> **商业实现细节不在本文**：本节讲桶内唯一图、材质描述文本化缓存、方位清单程序化三条漂移控制原则。
> 已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§3.3 漂移控制三原则」。

## 4. 数据契约

`location` 表扩展（模型在主仓 `model/location.py`，迁移脚本
`alembic/versions/no_172_20261119_location_scene_plate_fields.py`）：

- `reference_yaw FLOAT NULL` — 朝向基准（度）。首次启用时取该 storyboard 首条 setCamera 的 yaw 写入；已有角度图时以其为准
- `material_caption TEXT NULL` — 材质描述（100~200 字：家具清单/颜色/材质/光照风格）。首次需要时由 VLM/LLM 对 `reference_image` 生成并缓存；可人工修改
- `reference_images JSON NULL`（字段已存在）— 元素结构扩展：

```json
{
  "url": "/upload/location/plate/xxx.png",
  "label": "对面",
  "ratio": "16:9",
  "source": "scene_plate_t2i",
  "material_caption_version": 1,
  "generated_at": "2026-11-19 00:10:00"
}
```

面向普通生图的**选图口径**（对外可见的行为；判定与生成过程属商业实现）：

- 偏角 `Δ = normalize180(yaw_shot - location.reference_yaw)`，取值范围 (-180°, 180°]；
- `|Δ| < SCENE_PLATE_DELTA_MIN`：用场景库默认照片 `location.reference_image`；
- `|Δ| ≥ SCENE_PLATE_DELTA_MIN`：用该场景、该画幅的那一张对面图（`source=scene_plate_t2i`、
  标签固定「对面」`SCENE_PLATE_OPPOSITE_LABEL`）。
- 两个常量在主仓 `config/constant.py`；`normalize180` 与分桶/复用判定的实现见企业包文档。

存储约束：

- 一个 location 同一画幅只保留一张对面图；写回时 `source=scene_plate_t2i` 的条目只留最新这一张
  （其它画幅的旧条目一并清掉），手传的多角度图（没有 `source=scene_plate_t2i` 标记）不受影响。
- 存量条目里可能带朝向分桶时代的历史字段（`angle_bucket` / `bucket_center_delta`）：这两个字段
  已不参与选图、命名与库存，读到时忽略。
- `material_caption_version` 的**判废口径**（版本不一致时何时作废重建）属商业生成链，见企业包文档。

## 5. t2i 生成（阶段A 正式化）

> **商业实现细节不在本文**：本节讲 t2i 的 prompt 模板、方位清单生成算法与 t2i 调用参数。已迁入
> 企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§5 t2i 生成（阶段A 正式化）」。

### 5.1 Prompt 模板

> **商业实现细节不在本文**：本节讲对面图 prompt 的模板结构与占位符（方位清单段、材质段、画幅）。
> 已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§5.1 Prompt 模板」。

### 5.2 方位清单生成算法（移植自 `.tmp_e2e/annot14.html`）

> **商业实现细节不在本文**：本节讲方位清单的程序化生成算法（重放场景状态、相机坐标系方位计算、
> 清单行格式）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§5.2 方位清单生成算法」。

### 5.3 调用参数

> **商业实现细节不在本文**：本节讲 t2i 的调用参数（驱动复用、image_path 传空、model 与 size 映射）。
> 已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的「§5.3 调用参数」。

## 6. 调用链路与改动点

> **商业实现细节不在本文**：本节讲前后端调用链路（ensure → 提交 → 轮询 → 写回 → 注入替换）与各层
> 改动点、配置项、测试清单。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§6 调用链路与改动点」。

## 7. 验收标准

> **商业实现细节不在本文**：本节讲本机制的验收标准（专属图替换、同向镜零调用复用、零回归、
> 失败降级、全量测试绿）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§7 验收标准」。

## 8. 任务状态鉴权与前端 single-flight（2026-12-04）

> **商业实现细节不在本文**：本节讲任务状态鉴权补口与前端同镜并发 ensure 的 single-flight 改造。
> 对外的鉴权语义与状态码见本文 §10.2；生成链路的实现细节已迁入企业包文档
> `enterprise/doc/scene_plate_angle_cache.md` 的「§8 任务状态鉴权与前端 single-flight」。

## 9. 已知限制与后续

> **商业实现细节不在本文**：本节讲已知限制与后续课题（AI 补全幻觉、材质描述二期、算力成本、
> 跨故事板共享、效果模式门控）。已迁入企业包文档 `enterprise/doc/scene_plate_angle_cache.md` 的
> 「§9 已知限制与后续」。

## 10. 社区侧契约：接口语义与诊断码

### 10.1 接口端点

三个端点在主仓 `api/storyboard.py`（故事板路由前缀 `/api/storyboard`）：

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/storyboard/scene/{scene_id}/scene-plate/ensure` | `storyboard:generate` | 判定是否需要对面图并提交生成。请求体 `{ ratio?, opposite_view_url?, top_view_url? }`（两个 URL 必须是本站 `/upload/` 或 http(s) 绝对地址，否则丢弃该项）。返回 `not_needed`（用默认照片）/ `ready`（已有，直接给 `url`）/ `need_build` → `submitted` + `project_id`（含 `ref_mode`）。 |
| GET | `/api/storyboard/scene/{scene_id}/scene-plate/status?project_id=&ratio=&bucket=` | `storyboard:generate` | 轮询生成终态；`ready` 时给出 `url` 并写回 `location.reference_images`，`failed` 时静默降级默认照片、不阻断生图。`bucket` 查询参数已忽略（保留兼容）。 |
| PATCH | `/api/storyboard/location/{location_id}/scene-plate-meta` | `location:update` | 人工读写 `reference_yaw` / `material_caption`，请求体 `{ reference_yaw?: number|null, material_caption?: string|null }`。按白名单挑键后透传商业实现（2026-12-09：此前请求体任意键 `**data` 裸展开，未知键 TypeError 500、force 类参数可被注入；白名单外键返回 400「无可更新字段」）。 |

生成任务状态另走通用 `GET /api/get-status/{ai_tool_id}`。

### 10.2 鉴权语义

- `ensure` / `status` 先过场景 EDIT 校验（`ensure_resource_access(..., Action.EDIT)`）；独立空间仅
  任务属主可轮询，共享空间按既有协作规则放行。
- `status` 在进入成图轮询 / 下载 / 手性检查 / 写 `reference_images` 之前，还要对 `project_id`
  对应的 `ai_tools` 任务执行 `Action.EDIT` 校验：任务不存在返回 **404**（`生成任务不存在`），
  越权返回 **403**。
- 通用 `GET /api/get-status/{ai_tool_id}` 同步封堵同类缺口：普通任务和 `compose_` 任务在返回状态、
  错误、结果 URL/CDN 前做 `Action.VIEW` 校验；批量 ID 中任一越权整体 403，不存在任务仍保持原
  `NOT_FOUND` 契约。
- 商业能力门：`ensure` 与 `scene-plate-meta` 在未注册 3D 空间商业 Provider 时返回 403
  （`enterprise_only`），社区版不提供该能力。

### 10.3 分镜级缓存与降级语义

- 分镜级缓存写在 `prompt_json.scene_plate = {url, ratio, generated_at}`（前端
  `web/js/storyboard/scene_plate_cache.js::saveScenePlateRecord` 幂等写库，url/ratio 全同则不写）。
- 生图注入侧读到 `prompt_json.scene_plate` 时，把参考图序列里的场景项替换为这张图并更新图例说明；
  没有可用条目时保持默认场景照片（`SCENE_PLATE_INJECTION_ENABLED = False` 时该段整体不注入）。
- 生成失败 / 超时静默降级默认照片，生图流程不中断。

### 10.4 诊断码

| 诊断码 | 含义 |
|---|---|
| `location_anchor_from_photo` | 默认机位锚点改由 VL 看照片推导（推导实现属企业包，主仓只消费诊断码） |
| `location_anchor_fallback_first_shot` | 照片机位推导失败/非法，fail-open 回退同场景首镜机位，拆分不阻断 |
| `scene_plate_failed` | 批次调度中对面图生成失败的错误码（`StoryboardAutoGenerateConstants.ERROR_SCENE_PLATE_FAILED`） |
