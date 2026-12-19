# 场景朝向分桶缓存（Scene Plate Angle Cache）实现方案

> 交接文档 ｜ 2026-11-19 ｜ 需求来源：用户验收通过 t2i 生成"该镜专属场景图"的实验结论
>
> **文档分层（2026-12-08）**：本篇描述的「场景朝向分桶缓存 + 3D 底图（scene_plate）」**商业生成实现**
> 已整体迁入企业包文档 `docs/storyboard/scene_plate_angle_cache.md`（`enterprise/` 是运行时 clone 的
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
> 之前的行为。实现细节见文末「商业实现细节篇」。

---

## 0. 实施记录（2026-11-19 已落地）

> **商业实现细节不在本文**：本节记录本机制的实现清单、与草图的实现决策差异、真机验证与逐轮改造
> （阈值调整、生成输入增强、参考序列、隔离指令、自动重提开关等）。见本文
> 文末「商业实现细节篇」的「§0 实施记录」。

### 0.1 已实现清单

> **商业实现细节不在本文**：本节讲本机制各层（迁移/模型/常量/纯函数/编排/VLM/API/注入/前端/测试）
> 的已实现文件清单。见文末「商业实现细节篇」的「§0.1 已实现清单」。

### 0.2 与 §6 草图的差异（实现决策，勿"纠正"回去）

> **商业实现细节不在本文**：本节讲实现与草图的六处差异（t2i 提交位置、方位清单生成位置、桶号公式、
> 左右方位真源、长体块可见性、图例不硬编码图号）。见本文
> 文末「商业实现细节篇」的「§0.2 与 §6 草图的差异」。

### 0.3 验收对照（§7）

> **商业实现细节不在本文**：本节讲验收标准的逐条对照与对应测试用例名。见本文
> 文末「商业实现细节篇」的「§0.3 验收对照（§7）」。

### 0.4 真机验证（2026-11-19 01:19 重启后，故事板 12《新来的保安有点怪》）

> **商业实现细节不在本文**：本节讲首轮真机走通记录（14 镜双场景）与暴露的 4 个缺陷。已迁入企业包
> 文档 文末「商业实现细节篇」的「§0.4 真机验证」。

### 0.5 首轮真机缺陷修复（2026-11-19 第二轮）

> **商业实现细节不在本文**：本节讲首轮四项缺陷的修复（merge/status 幂等、基准锚定同场景首镜、
> 方位清单横跨措辞与贴机位带剔除、ID 名过滤）。见本文
> 文末「商业实现细节篇」的「§0.5 首轮真机缺陷修复」。

### 0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张（2026-11-19 第三轮）

> **商业实现细节不在本文**：本节讲 v2 的三项改造（阈值调整、每场景一张桶图与复用优先、3D 俯视鸟瞰图
> 作生成参考）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张」。

### 0.7 v3：鸟瞰双机位标注 + 照片材质参考入链路（2026-11-20 用户拍板）

> **商业实现细节不在本文**：本节讲 v3 的两处生成输入增强（鸟瞰双机位标注、image_edit 参考序列加场景
> 照片）与 prompt 角色区分。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.7 v3：鸟瞰双机位标注 + 照片材质参考入链路」。

### 0.8 追加：0°（default）锚点改 VL 看照片推导 + reference_yaw 对齐（2026-11-20）

> **商业实现细节不在本文**：本节讲 0° 锚点与照片视角反向的根因与三项修复（VL 推导模块、基准优先取
> 锚点 yaw、decompose 接入）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.8 追加：0°（default）锚点改 VL 看照片推导 + reference_yaw 对齐」。

### 0.12 对面图三参考、动态图号与手性自检（2026-11-23）

> **商业实现细节不在本文**：本节讲手性与质感两层根因、三参考注入序列、opposite 平视截图前端取图、
> VL 手性自检与重试策略。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.12 对面图三参考、动态图号与手性自检」。

### 0.13 角度口径统一为罗盘方位角 + GLB 绑定场景以世界元数据为准（2026-12-19）

> **对外契约变化（社区版也需知）**：
> 1. **角度口径**：机位 yaw 与 `location.reference_yaw` 自 2026-12-19 起统一为
>    罗盘方位角（`services/storyboard_spatial/compass.py::azimuth_deg`：0=北=-Z、
>    90=东=+X、180=南=+Z、顺时针），与对话调整、罗盘球、prompt 方位话术同一套数。
>    历史值（atan2(dx,dz)：0=+Z、逆时针）由 alembic
>    `no_191_20261219_ref_yaw_compass` 换算：**新值 = (180° − 旧值) mod 360**
>    （方向不变；自反，downgrade 同一条 SQL）。人工读写 `reference_yaw`（§10.1
>    朝向基准接口）须按新口径填数。
> 2. **权威**：绑定 GLB（`location.glb_url` 合法）的场景，锚点只认
>    `location.anchor_json`，**不再回退**退役的体块世界代码 setAnchor；没有
>    `anchor_json` 就没有朝向基准，`ensure` 一律 `not_needed/no_reference_yaw`，
>    库内遗留的 `reference_yaw` 不作数。未绑定 GLB 的存量体块世界维持迁移期回退。
> 3. **补齐通道**：缺锚点的 GLB 场景由系统按世界元数据生成双锚点并锁定
>    （`glb_anchor_service`，§30.7.31）：创建者**保存场景**时后台生成（「摆完
>    再首次保存」，读取场景 3D 空间不触发），或调
>    `POST /api/locations/{id}/anchors/generate`；`ensure` 接口判到
>    `no_reference_yaw` 时也会先补锚点再重判。生成后 `reference_yaw`
>    对齐新 default 锚点的罗盘方位角（同一规则：`sync_reference_yaw_to_default_anchor`）。
>
> **商业实现细节不在本文**：根因（体块世界与 GLB 差 180° 致偏角整圈反向）、逐消费点
> 改动与测试清单见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.13 角度口径统一为罗盘方位角 + GLB 绑定场景以世界元数据为准」；
> 全链路说明见 `spatial_3d_preview_design.md` §30.7.30。

### 0.9 偏角示意图（2026-11-21）

> **商业实现细节不在本文**：本节讲偏角定义与 `normalize180` 折返区间、选图阈值口径，以及
> `docs/storyboard/yaw-delta.png` 的读图约定。见本文
> 文末「商业实现细节篇」的「§0.9 偏角示意图」。

### 0.10 对面半圈一张图（2026-11-21）

> **商业实现细节不在本文**：本节讲选图/机位/库存与标签三层的旧新口径对照，以及已入库编辑写回的
> 删除规则。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.10 对面半圈一张图」。

### 0.11 机位隔离三件套：鸟瞰 shot 绿标 + 隔离指令 + VL 自检兜底（2026-11-22 路线A实施）

> **商业实现细节不在本文**：本节讲机位隔离三件套（鸟瞰 shot 绿标、机位隔离指令、注入序与指令落位）
> 与 VL 自检兜底链路。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.11 机位隔离三件套」。

#### 0.11.1 真机验收与点名校准（2026-11-22 实测闭环）

> **商业实现细节不在本文**：本节讲真机复验结果与点名校准三类豁免（吊顶类身旁候选、同款孪生整基、
> 墙类结构面）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.11.1 真机验收与点名校准」。

#### 0.11.2 晚间补充：自检真机触发 + 两 bug 修复 + 画幅回退（2026-11-22 20:57）

> **商业实现细节不在本文**：本节讲自检真机触发暴露的两个 bug（取图路径误拒、判定回写平铺）与画幅
> 二次拍板回退。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.11.2 晚间补充」。

#### 0.11.3 自动重提开关默认关闭（2026-11-24）

> **商业实现细节不在本文**：本节讲误判率过高导致的自动重提开关关闭、开关实现与重新打开前必须先修的
> 三项。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§0.11.3 自动重提开关默认关闭」。

## 1. 背景与已验证结论（实验数据）

> **商业实现细节不在本文**：本节讲问题背景与 4 轮 A/B 实验结论（image_edit 模式下照片像素构图
> 不可撼动、朝向控制必须走 t2i、方位信息必须程序化生成而非 LLM 手编）。见本文
> 文末「商业实现细节篇」的「§1 背景与已验证结论」。

## 2. 目标

> **商业实现细节不在本文**：本节讲本机制的三条目标（按朝向生成专属空场景图、复用优先不重建、
> 失败降级不阻断生图）。见文末「商业实现细节篇」的「§2 目标」。

## 3. 核心机制：朝向分桶 + 复用优先

> **商业实现细节不在本文**：本节讲朝向分桶的分桶口径与桶 key、复用优先的判定伪代码与漂移控制
> 三原则。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§3 核心机制：朝向分桶 + 复用优先」。

### 3.1 角度桶

> **商业实现细节不在本文**：本节讲每 location 独立分桶、桶宽常量与桶号换算公式、桶 key 的画幅分键
> 规则。见文末「商业实现细节篇」的「§3.1 角度桶」。

### 3.2 复用判定（伪代码）

> **商业实现细节不在本文**：本节讲 ensure 阶段的复用优先判定伪代码（含失败降级与写回分支）。已迁入
> 企业包文档 文末「商业实现细节篇」的「§3.2 复用判定（伪代码）」。

### 3.3 漂移控制三原则

> **商业实现细节不在本文**：本节讲桶内唯一图、材质描述文本化缓存、方位清单程序化三条漂移控制原则。
> 见文末「商业实现细节篇」的「§3.3 漂移控制三原则」。

## 4. 数据契约

`location` 表扩展（模型在主仓 `model/location.py`，迁移脚本
`alembic/versions/no_172_20261119_location_scene_plate_fields.py`）：

- `reference_yaw FLOAT NULL` — 朝向基准（度，**罗盘方位角**：0=北=-Z、90=东=+X、180=南=+Z、
  顺时针，2026-12-19 起，换算见 §0.13）。取自场景 default 锚点（`location.anchor_json`）的
  机位方位角；未绑定 GLB 的存量体块世界没有锚点时才按该 storyboard 首条 setCamera 的方位角
  初始化。**绑定 GLB 但没有 `anchor_json` 的场景没有基准**（库内遗留值不作数）。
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

- 偏角 `Δ = normalize180(方位角_shot - location.reference_yaw)`，取值范围 (-180°, 180°]；
  两个角度同口径（罗盘方位角，`compass.azimuth_deg`）；
- `|Δ| < SCENE_PLATE_DELTA_MIN`：用场景库默认照片 `location.reference_image`；
- `|Δ| ≥ SCENE_PLATE_DELTA_MIN`：用该场景、该画幅的那一张对面图（`source=scene_plate_t2i`、
  标签固定「对面」`SCENE_PLATE_OPPOSITE_LABEL`）。
- 两个常量在主仓 `config/constant.py`；`normalize180` 与分桶/复用判定的实现见企业包文档。

存储约束：

- 一个 location 同一画幅只保留一张对面图；写回时 `source=scene_plate_t2i` 的条目只留最新这一张
  （其它画幅的旧条目一并清掉），手传的多角度图（没有 `source=scene_plate_t2i` 标记）不受影响；
  提交入库这类跨仓桥接对系统条目的保护见
  docs/backend/reference_images_ownership.md（2026-12-14 起入库按所有权合并）。
- 存量条目里可能带朝向分桶时代的历史字段（`angle_bucket` / `bucket_center_delta`）：这两个字段
  已不参与选图、命名与库存，读到时忽略。
- `material_caption_version` 的**判废口径**（版本不一致时何时作废重建）属商业生成链，见企业包文档。

## 5. t2i 生成（阶段A 正式化）

> **商业实现细节不在本文**：本节讲 t2i 的 prompt 模板、方位清单生成算法与 t2i 调用参数。已迁入
> 企业包文档 文末「商业实现细节篇」的「§5 t2i 生成（阶段A 正式化）」。

### 5.1 Prompt 模板

> **商业实现细节不在本文**：本节讲对面图 prompt 的模板结构与占位符（方位清单段、材质段、画幅）。
> 见文末「商业实现细节篇」的「§5.1 Prompt 模板」。

### 5.2 方位清单生成算法（移植自 `.tmp_e2e/annot14.html`）

> **商业实现细节不在本文**：本节讲方位清单的程序化生成算法（重放场景状态、相机坐标系方位计算、
> 清单行格式）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§5.2 方位清单生成算法」。

### 5.3 调用参数

> **商业实现细节不在本文**：本节讲 t2i 的调用参数（驱动复用、image_path 传空、model 与 size 映射）。
> 见文末「商业实现细节篇」的「§5.3 调用参数」。

## 6. 调用链路与改动点

> **商业实现细节不在本文**：本节讲前后端调用链路（ensure → 提交 → 轮询 → 写回 → 注入替换）与各层
> 改动点、配置项、测试清单。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§6 调用链路与改动点」。

## 7. 验收标准

> **商业实现细节不在本文**：本节讲本机制的验收标准（专属图替换、同向镜零调用复用、零回归、
> 失败降级、全量测试绿）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§7 验收标准」。

## 8. 任务状态鉴权与前端 single-flight（2026-12-04）

> **商业实现细节不在本文**：本节讲任务状态鉴权补口与前端同镜并发 ensure 的 single-flight 改造。
> 对外的鉴权语义与状态码见本文 §10.2；生成链路的实现细节见本文
> 文末「商业实现细节篇」的「§8 任务状态鉴权与前端 single-flight」。

## 9. 已知限制与后续

> **商业实现细节不在本文**：本节讲已知限制与后续课题（AI 补全幻觉、材质描述二期、算力成本、
> 跨故事板共享、效果模式门控）。见本文 `docs/storyboard/scene_plate_angle_cache.md` 的
> 「§9 已知限制与后续」。

## 10. 社区侧契约：接口语义与诊断码

### 10.1 接口端点

三个端点在主仓 `api/storyboard.py`（故事板路由前缀 `/api/storyboard`）：

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| POST | `/api/storyboard/scene/{scene_id}/scene-plate/ensure` | `storyboard:generate` | 判定是否需要对面图并提交生成。请求体 `{ ratio?, opposite_view_url?, top_view_url? }`（两个 URL 必须是本站 `/upload/` 或 http(s) 绝对地址，否则丢弃该项）。返回 `not_needed`（用默认照片）/ `ready`（已有，直接给 `url`）/ `need_build` → `submitted` + `project_id`（含 `ref_mode`）。 |
| GET | `/api/storyboard/scene/{scene_id}/scene-plate/status?project_id=&ratio=&bucket=` | `storyboard:generate` | 轮询生成终态；`ready` 时给出 `url` 并写回 `location.reference_images`，`failed` 时静默降级默认照片、不阻断生图。`bucket` 查询参数已忽略（保留兼容）。 |
| PATCH | `/api/storyboard/location/{location_id}/scene-plate-meta` | `location:update` | 人工读写 `reference_yaw` / `material_caption`，请求体 `{ reference_yaw?: number|null, material_caption?: string|null }`。`reference_yaw` 按罗盘方位角填数（0=北=-Z、90=东=+X，顺时针，§0.13）。按白名单挑键后透传商业实现（2026-12-09：此前请求体任意键 `**data` 裸展开，未知键 TypeError 500、force 类参数可被注入；白名单外键返回 400「无可更新字段」）。 |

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


---

# 商业实现细节篇（scene_plate_angle_cache，2026-12-13 自 enterprise/doc 迁回合入）

# 场景朝向分桶缓存（Scene Plate Angle Cache）商业实现

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

本文是社区主仓 `docs/storyboard/scene_plate_angle_cache.md` 的**商业实现篇**：社区侧只保留
**数据契约（主仓 §4）、接口语义与诊断码（主仓 §10）**与停用声明；分桶阈值、复用优先策略、
t2i 生成与参考序列、调用链路与编排步骤、验收标准、实施记录与已知限制全部在本文。

章节号沿用主仓原文编号（0 ~ 9），便于与社区文档交叉引用；主仓文档在被迁走的位置留了指针块。

路径归属标注：`主仓 ...` 指社区仓根，`企业包 enterprise/...` 指本仓。

> **当前生效开关**：生图注入侧默认停用——`StoryboardFeatureFlags.SCENE_PLATE_INJECTION_ENABLED = False`
> （常量在主仓 `config/constant.py`）；停用原因与替代方案见主仓 `docs/storyboard/scene_photo_topview.md`。
> 本文的 ensure / 提交 / 轮询 / 落库 / 手性自检 / VL 机位隔离**代码与 DB 资产全部保留**，置
> `SCENE_PLATE_INJECTION_ENABLED = True` 即完整回滚到 2026-12-07 之前的行为。下文内容在
> 「回滚口径」下仍然成立。

---

## 文首口径块（迁入）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

原社区文档文首的若干条口径与计划变更，原文照搬：

> **⚠️ 历史生效口径（2026-11-21，§0.9 / §0.10）**：偏角 Δ ∈ (-180°, 180°]。
> |Δ| < 90° 用默认照片；|Δ| ≥ 90°（含正好 ±90°）用该场景、该画幅的一张对面图，
> 标签固定为「对面」。不再按 60° 分格起名或分库存。图见 §0.9。
> §0.6 的「优先桶3」和 §1–8 的 30°/每桶一张/纯 t2i 是历史方案。
>
> **偏角图（2026-11-21）**：`主仓 docs/storyboard/yaw-delta.png`，读图见 §0.9。
>
> **✅ 计划变更（已生效，2026-11-20 实施，2026-11-21 放宽到整个对面半圈）**：
> 对面图机位用 location 的 opposite 锚点（0°/180° 双锚点，场景边缘拍摄点），
> 与触发镜机位解耦——见 `主仓 docs/storyboard/location_3d_space_design.md` §2.4 / 决策点 #6。落地：
> `scene_plate_angle_service.ensure_scene_plate_phase1` 在 |Δ| ≥ 90° 且
> location 世界带 opposite 锚点时，机位/方位清单直接从
> `setAnchor('opposite', ...)` 推导（布景状态取 location 世界代码）；锚点
> 缺失（存量 world 无 setAnchor）回退触发镜机位。
> 鸟瞰图改画双机位标注（`主仓 web/js/storyboard/three_topview_capture.js` `buildAnchorMarkers`：
> 蓝=default 场景照片机位 0x3b82f6 / 红=opposite 对角机位 0xe0342b，default
> 缺失 fail-open 只画红标；只进离屏渲染 scene、不进 root/取景框）。
>
> **✅ 对面图三参考 + 手性自检（已实施，2026-11-23，见 §0.12）**：
> 参考序列按实际可用项注入 [opposite 平视 3D 截图, 俯视图, 默认场景照片]。
> 3D 截图是机位/左右/构图真源；俯视图只辅助墙门窗布局；照片只锚定材质/
> 脏旧/外观。只有照片时走纯 t2i。落库前 VL 手性自检，明确反侧最多重试一次。
> 坐标约定见 `主仓 docs/storyboard/world_chirality_convention.md`。
>
> **✅ 生成输入增强（2026-11-20 用户拍板，§0.7 文档曾写「鸟瞰+照片」但生产
> 实际只传俯视图）**：已被 §0.12 取代。旧口径把照片当构图锚会失败；新口径
> 照片只作材质，构图由 opposite 3D 首位承担。
>
> **✅ 2026-11-20 复现修复**：鸟瞰只重放 location 布景世界（`replayWorldCode`），
> 人偶、名牌不进图；没有世界代码时才回退分镜链并藏起人偶。拆分附图说明对任何
> 场景通用（内景/外景），具体家具与陈设一切以照片为准、文案不写死场景特有
> 家具清单：照片里的大块按相对位置摆（画面左/右/深处对应视线左/右/远端，
> 大件分段、颜色与墙明显不同、不与墙合成一体；长条家具长轴写「深」），
> 叙事 `setCamera` 仍不抄照片机位。门的位置以照片为准：照片里看得到门/门框
> 在哪面墙（含贴画面边缘的近处门），门洞就写在哪面墙；照片看不到门时才默认
> 放镜头这一端（近墙两段+门楣），露天无墙场景不硬造门，不能把入口整面省掉。
> 180° 成图固定用布景世界的 opposite 锚点和世界代码做方位清单，不再用触发镜里的道具增量。0° 照片不进 image_edit 参考，只留鸟瞰图，避免成图被照片吸成同一张。照片机位推导补上 `call_vl(..., llm_timeout=)`，
> 避免缺参后静默回退首镜机位。已有 `three_scene_code` 的场景重新拆分不会覆盖世界，
> 复现须先清空该场景的布景世界、`reference_yaw` 和同画幅对面图。
>
> **✅ 门洞显式行（2026-11-21 门位纠偏）**：方位清单只列体块名（近墙左段/
> 近墙右段/门楣），图像模型不知道两段墙之间的缺口是门洞——真机更衣室对面
> 图把门画到右侧墙中部（默认照片的门在右墙近端、3D 的门洞在正前方尽头中央，
> 两个参照都对不上）。**门位走结构化登记**（用户方案）：拆分落库/场景编辑器
> 保存时把 `audit_entrance` 的入口候选固化成 `location.entrances`
> （`extract_entrances`：{code_hash, entries[{edge,from,to,center,width,kind}]}），
> 对面图生成（`build_orientation_lines(stored_entrances=…)`）优先读登记快照，
> code_hash 与当前布景代码一致才采用；未登记（存量 location）或场景被编辑过
> （hash 不匹配）回退实时 `audit_entrance`——「拆分时认可的门」与「对面图
> 画出的门」永久同口径，绝不用过期门位。输出行：`门洞（{方位词}）：在「A」
> 和「B」之间…门扇必须画在缺口正中，禁止画在画面左右两侧的墙上`。
> 过滤规则：door_block（实心门体）跳过——门体自身是可见体块已有清单行；
> 缺口宽 >3.5m 是整面开放侧不是门；缺口在机位背后/贴机位带不输出；
> 墙角重叠零点几米不吞相邻墙段名。
> 登记依赖的 audit_entrance 两处修复（同日）：①边覆盖排除矮块（地面端点距
> 包围盒边恰 0.1m，浮点噪声决定地面是否吞掉整个缺口——靠尾数工作不可接受）；
> ②`_gap_in_covered`/`_is_wall_like` 浮点容差（1.5m 墙段 span 实测
> 1.4999999999999996 卡线被排除，三面墙房间凑不满墙数直接跳过审计）+边端
> 开放不再遮蔽真门洞（优先两段墙之间的缺口）。
>
> **✅ 画幅口径（⚠️ 2026-11-22 两次反复后定稿：固定 16:9，见 §0.11.1）**：
> 2026-11-21 调查后改为固定 16:9（用户预期场景库资产横屏）；2026-11-22 上午按
> handoff §4.7 改跟 workflow_ratio（分镜生图同画幅参考），真机产出竖屏对面图
> 与用户预期不符；**2026-11-22 晚用户二次拍板回退固定 16:9**。分镜生图输出
> 画幅由请求 workflow_ratio 锁定，16:9 参考注入 9:16 生图的画幅差由机位隔离
> 指令「严禁照抄视角构图」+ 请求画幅参数兜底。
> 落库（`merge_bucket_plate`）时清掉全部旧 `scene_plate_t2i` 条目（含其他
> 画幅的存量竖图），每场景（每画幅）只留最新一张「对面」，手传多角度图不受
> 影响（入库桥对系统条目的保护见 docs/backend/reference_images_ownership.md）；旧画幅分镜级缓存因条目被清经 `resolve_scene_plate_override` 自动失效
> （下次 ensure 按 16:9 重建）。
> **批次预热同步等待（2026-11-21）**：`主仓 web/js/storyboard/auto_missing_images.js` 原先
> fire-and-forget 的前提「调度器逐镜推进需数分钟」已被打破（实际每镜约
> 10 秒提交完，对面图约 85 秒出图，真机 job=121：8 镜 0 张用上）——改为
> `await ensureScenePlatesQuiet(...)` 等预热完成再提交批次；预热失败仍不
> 阻断批次（降级路径不变）。`企业包 services/storyboard_spatial/scene_plate_batch.py` 的等待机制
> （`plate_followup` 等）仍是死代码，未接线。
> 桶仍按 ratio 分键：旧画幅图自然不再复用、不会被误删；分镜生图拿 16:9
> 对面图做参考时构图先验与竖幅成片略有差异（鸟瞰 image_edit 图例已声明
> 「不锚定任何参考图的像素构图」，机位语义不受影响）。

---

## 0. 实施记录（2026-11-19 已落地）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

### 0.1 已实现清单

| 层 | 文件 | 内容 |
|---|---|---|
| 迁移 | `主仓 alembic/versions/no_172_20261119_location_scene_plate_fields.py` | location 加 `reference_yaw` / `material_caption`（幂等，information_schema 判存） |
| 模型 | `主仓 model/location.py` | 两新字段进 `__init__`/`to_dict`/`update` 白名单/末尾建表 SQL |
| 常量 | `主仓 config/constant.py` | 当日快照：`SCENE_PLATE_BUCKET_DEG=60`、`SCENE_PLATE_DELTA_MIN=30`。现行只留 `SCENE_PLATE_DELTA_MIN=90` 与 `SCENE_PLATE_OPPOSITE_LABEL`，见 §0.10 |
| 纯函数 | `企业包 services/storyboard_spatial/scene_plate_angle_cache.py` | 角度换算（桶 0 以基准为中心）/ 桶图条目与合并 / 方位清单（程序化）/ prompt 组装 / 简化材质兜底 / `resolve_scene_plate_override`（生图注入侧校验） |
| 编排 | `企业包 services/storyboard_spatial/scene_plate_angle_service.py` | `ensure_scene_plate_phase1`（判定+复用）/ `ensure_scene_plate_submit`（t2i 提交）/ `scene_plate_status`（轮询终态+落盘+写回）/ `update_scene_plate_meta` |
| VLM | `主仓 services/image_describe.py` | 新 purpose `location_material`：材质描述（家具清单/颜色/材质/光照，100~200 字） |
| API | `主仓 api/storyboard.py` | `POST /scene/{id}/scene-plate/ensure`、`GET /scene/{id}/scene-plate/status`、`PATCH /location/{id}/scene-plate-meta`（全部 `asyncio.to_thread` 包装，非阻塞） |
| 注入 | `主仓 services/storyboard_agent_cli_service.py` | `_collect_reference_image_items`：`prompt_json.scene_plate` 命中时场景项替换为桶图 + 图例注明；过期/桶不匹配/桶被清时保持默认照片 |
| 前端 | `主仓 web/js/storyboard/scene_plate_cache.js`（新） | `ensureScenePlateForScene` / `ensureScenePlatesQuiet`（防重入）/ `saveScenePlateRecord`（幂等写 `prompt_json.scene_plate`） |
| 前端 | `主仓 web/js/storyboard/api.js` | `ensureScenePlate` / `getScenePlateStatus` |
| 前端 | `主仓 web/js/storyboard/events.js` | 单镜生图前 `await ensureScenePlatesQuiet([sceneId])`（首次建桶 toast 说明约 1 分钟） |
| 前端 | `主仓 web/js/storyboard/auto_missing_images.js` | 批量生图前 fire-and-forget 预热（不阻塞批次提交；先落桶的镜即用，未赶上的降级默认照片） |
| 测试 | `企业包 enterprise/tests/services/test_scene_plate_angle_cache.py`（26 例） | 桶边界/复用优先（第二次 ensure t2i 调用次数 0）/方位清单/覆盖判定/CLI 替换 |
| 测试 | `主仓 web/tests/scene_plate_cache.test.js`（11 例） | ensure 全链/幂等/轮询/静默降级/防重入 |

### 0.2 与 §6 草图的差异（实现决策，勿"纠正"回去）

1. **t2i 提交放后端**（草图写前端提交）：前端故事板 UI 无独立文生图模型槽位；
   服务端走 `generate_text_to_image`（`主仓 script_writer_core/mcp_tool.py`，
   令牌回退链 = 请求头令牌 → 故事板主人未过期令牌；模型解析 = 用户偏好 → 默认 GPT Image 2，
   与 §5.3 的 GptImageDuomiV1Driver 实验一致）。前端只做 ensure 调用 + 轮询 + 写分镜级缓存。
2. **方位清单在后端生成**：后端已有 Python 重放积木（`replay_plate_state` /
   `_camera_basis` / `_stage_placement`，分别落在 `企业包 services/storyboard_spatial/scene_plate_prompt.py`
   与 `企业包 services/storyboard_spatial/three_framing_repair.py`），可用 pytest 穷举验证；
   前端沙箱重放保留为 3D 预览能力，不参与本机制。
3. **桶号公式修正**：§3.1 的 `floor(((delta+180)%360)/60)` 会把 delta=0 映射到桶 3，
   与同节"0 号桶中心 = reference_yaw、abs(delta)<30 走默认照片"矛盾。以文字定义为准：
   `bucket = floor(((delta + 30) % 360) / 60)`（桶 0 以基准为中心，桶 k 覆盖 delta ∈ [60k-30, 60k+30)）。
4. **左右方位真源**：`.tmp_e2e/annot14.html`（一次性实验文件，未入库）的 `right = cross(fwd, up).negate()` 与 three.js
   lookAt 基相反（相机右侧应为 `_camera_basis` 的 x 轴 = `cross(up, eye-target)`）。
   v4 实验 prompt 为手写，该 overlay 缺陷未暴露。移植时以 `_camera_basis` 为真源。
5. **长体块可见性**：墙/走廊中心点可能在机位背后而边缘在画面里，方位判定沿用
   `企业包 services/storyboard_spatial/scene_plate_prompt.py` 的 `_stage_placement` 的沿长边采样口径（任一采样点在前方即可见），
   避免整段长墙被误标"背后勿画"。
6. **图例不硬编码"图1"**：`SCENE_PLATE_LEGEND_NOTE` 用"…以3D空间构图参考为准"——
   3D 构图是否为图1取决于该镜是否带机位截图，硬编码图号会误导。

### 0.3 验收对照（§7）

1. ✅ 与基准差 ≥60° 的镜生图时 location 项替换为该朝向桶专属图（`test_collect_swaps_location_item_with_bucket_plate`）
2. ✅ 同 storyboard 第二个同向镜直接复用，t2i 调用次数为 0（`test_first_ensure_submits_t2i_then_reuse_never_resubmits`）
3. ✅ 与基准同向（<30°）镜 `not_needed`，行为与现状完全一致（`test_phase1_not_needed_when_same_direction` + 前端 not_needed 直接跳过）
4. ✅ t2i 失败/超时静默降级默认照片，生图流程不中断（前端 failed 不写缓存、不抛错；后端 `_collect` 无 scene_plate 时原行为）
5. ✅ vitest 全量 1281 绿 + 相关 pytest 147 绿；本文档已同步

### 0.4 真机验证（2026-11-19 01:19 重启后，故事板 12《新来的保安有点怪》）

ensure/status 全链路在运行中的服务器上真机走通（14 镜、双场景）：

| 镜 | 场景 | Δyaw | 结果 |
|---|---|---|---|
| 分镜8 (s657) | 保安更衣室首镜 | 0（基准锚到自己） | not_needed → 默认照片 |
| 分镜9 (s658) | 保安更衣室 | -90.6° | 桶 5 t2i 出图 → 落库 |
| 分镜10 (s659) | 保安更衣室 | -62.9° | 桶 4 t2i 出图 → 落库 |
| 复用轮 | 同上 | 同上 | 二次 ensure 均 ready+reused，t2i 调用 0 次 |
| 分镜1-7 | 大厦大堂 | — | 同向镜 not_needed（零回归） |
| 分镜11-14 | 保安更衣室 | — | **无 three_scene_code → not_needed**（按设计不介入，走前一镜成图链） |

材质描述 VLM 一次生成缓存，两个桶的 prompt 材质段逐字一致（防漂移核心生效）；桶图
（9:16 更衣室空镜）材质/布局与方位清单吻合。

**真机首轮暴露 4 个缺陷（已修 + 回归测试，见 §0.5）：**
1. 🔴 `merge_bucket_plate` 不接受 JSON 字符串 → 每次写回整组覆盖，桶 2 条目被桶 1 丢失；
2. 🟠 `scene_plate_status` 非幂等 → 完成态重复 poll 重拷文件 + 覆盖条目（URL 漂移）；
3. 🟠 基准锚到**全板首镜** → 首镜属于另一场景时（本例大堂）锚错基准 → 改锚同 location 首镜；
4. 🟡 方位清单质量：横跨画面的长体块误标单侧（储物柜行标"右侧"）、贴机位带实体（f=0.44m）
   被标"右侧"、内部 ID 名（prop_003）泄入 prompt → 加横跨措辞/贴机位带剔除/ID 名过滤。

**另（与桶机制无关的批次问题）**：该批次分镜12/13/14 生图失败是登录令牌过期
（401×3 → 降级单图也报"登录已过期"，13/14 依赖连锁失败）；分镜11/12 的图实际已生成
（tool 1085/1088 有结果文件）但下载绑定被令牌过期打断，UI 显示"免分镜图"——重新补图即可。

### 0.5 首轮真机缺陷修复（2026-11-19 第二轮）

- `merge_bucket_plate`：兼容 JSON 字符串输入（`LocationModel.get_by_id` 返回原始 text）；
- `scene_plate_status`：桶已存在时幂等短路，直接返回既有地址（不再拷贝文件）；
- `_init_reference_yaw(storyboard_id, location_id)`：基准锚定改为**同 location 首镜**
  （照片朝向语义）；全板首镜属于其他场景时不再错锚；
- `build_orientation_lines`：横跨体块（`_stage_placement.spans`）单列
  `{名称}横在画面里，左右都占到`；贴机位带（最近前向 < 0.6m）不进清单；
  纯 ASCII ID 形态名（`prop_003`）跳过。

回归测试：`企业包 enterprise/tests/services/test_scene_plate_angle_cache.py` 32 例全绿
（含字符串 merge / status 幂等 / 同场景基准 / 横跨措辞 / 贴机位剔除 / ID 名过滤）。

已知限制（沿用 §8）：批量调度走前端 fire-and-forget 预热，未赶上的镜该批次降级默认照片
（服务端批量调度器级 gating 为后续课题）；`material_caption_version` 判废为二期。

### 0.6 v2：鸟瞰参考 + 阈值 90° + 每场景一张（2026-11-19 第三轮）

真机复盘（故事板13，11 镜双场景）暴露三个问题：①桶图为纯 t2i、各桶独立生成，
无共同视觉锚——60° 与 120° 两张桶图场景结构完全对不上；②阈值 30° 太激进，
30~90° 同向偏角的镜也建桶图，图多反而乱；③每桶一张，图数量膨胀。用户拍板三项改造：

1. **阈值 30° → 90°**（`SCENE_PLATE_DELTA_MIN`）：|Δ|<90° 直接用默认照片
   （照片同向偏角的方位误导可接受）；≥90° 才进桶图机制。桶宽 60° 不变（180°=桶3）。
2. **每场景 (location, 画幅) 一张桶图**：新 `find_reusable_plate`——已有任意同画幅
   桶图时直接复用（优先桶3/180° 对面视角，与默认照片互补性最强），绝不新建第二张
   （桶图间无共同视觉锚，多张必然互相矛盾）。首张桶图按触发镜机位生成（方位清单
   按实机位算才准）。`resolve_scene_plate_override` 注入侧同步放宽：删「重算桶号=
   记录桶号」校验，改判 |Δ|≥DELTA_MIN + 任意桶图存在；图例文案改中性
   「同场景的空场景参考图」（桶图可能来自其他桶的触发镜视角）。
3. **3D 俯视鸟瞰图作生成参考**：前端新 `主仓 web/js/storyboard/three_topview_capture.js`——重放场景代码后
   把相机放到**内容包围盒**正上方（`collectContentObjects` 剔除地面网格/名牌标签/
   机位辅助后取景，`topViewCameraPose` 按最长边外扩 12% 铺满画幅；2026-11-19 修复：
   旧对角线取景被 startScene 的 12m 网格撑大，6m 房间只占画幅约 1/3，生图模型
   看不清。+Z 0.02m 防 lookAt 退化，浅底 1024×1024），渲染上传，随 ensure 请求带
   `top_view_url`。
   服务端 `ensure_scene_plate_submit` 带鸟瞰时走 `edit_image`（prompt 头部加图例
   「图1是俯视布局示意图：只定墙/门/窗/固定陈设的空间位置关系，成图必须是平视
   机位照片级空场景」），无鸟瞰、edit 抛错（含 image_edit 槽位未配模型）或返回
   失败 → 降级纯 t2i（prompt 同步去掉图例——图例与参考图必须同进退）。
   **铁律边界重申（已被 §0.7 新口径取代）**：~~场景**照片**仍绝不进链路~~
   （v1/v2/v3 实验失败的是照片像素**构图**锚定；2026-11-20 起照片以【材质/外观】
   参考身份进链路，见 §0.7）；鸟瞰是程序渲染示意图，属新用法，真机效果待验证。

存档佐证（真机故事板13，ai_tools 1101/1113-1116）：桶图任务 `reference_images=NULL`
且 prompt 为纯文字——印证 v1 纯 t2i 无参考的现状，即桶间漂移根因。

测试：pytest `企业包 enterprise/tests/services/test_scene_plate_angle_cache.py` 41 例全绿（新增 find_reusable_plate
优先桶3/任意回退、phase1 跨桶复用、|Δ|=60 not_needed、submit 鸟瞰三分支、prompt
图例、override 跨桶接受/|Δ|<90 拒绝）；vitest `主仓 web/tests/three_topview_capture.test.js` +
`主仓 web/tests/scene_plate_cache.test.js` 24 例全绿（机位纯函数、location 键口径、降级路径、
top_view_url 透传）。真机验收（image_edit 服从度 + 桶间一致性）待重启后执行。

### 0.7 v3：鸟瞰双机位标注 + 照片材质参考入链路（2026-11-20 用户拍板）

桶图纯 t2i 无共同视觉锚（§0.6 第七轮调查：60° 与 120° 对不上的根因是没传顶视图，
桶间漂移必然）；鸟瞰图已作 image_edit 参考后，本轮再补两处生成输入增强。
**只动生成输入，判定/复用/存储全部不动**（±90° 门槛、每场景一张、find_reusable_plate
优先桶3、画幅锁键、opposite 推导回退链、scene_plate 绑定/过期/回退语义原样）：

1. **鸟瞰图双机位标注**（`主仓 web/js/storyboard/three_topview_capture.js`）：
   `buildOppositeAnchorMarker` 泛化为 `buildAnchorMarkers(default, opposite)`——
   蓝 = `anchors.default`（场景照片机位，0x3b82f6 与预览 gizmo 同约定）、
   红 = `anchors.opposite`（对角机位，0xe0342b）。任一锚点缺失跳过该标记
   （fail-open），两个都缺返回 null；仍只进离屏渲染 scene、不进
   replayCtx.root（预览/取景框/机位截图零影响，方案 A 原则不变）。
   取景余量：锚点在边缘带内缩 ≥0.5m + 圆片半径 0.5m，顶视 padding 1.12
   （正方形画幅视锥与地面交两方向同宽）理论覆盖；vitest 加守护用例锁
   「锚点标记不被裁出画幅」常量契约。
2. **image_edit 参考序列加场景照片**（`ensure_scene_plate_submit`）：
   `[鸟瞰（双标）, 场景照片]`（`edit_image` 的 image_url 逗号拼接，序即图1/图2）。
   照片地址走与鸟瞰同一本站 `/upload/` 校验（`_absolute_site_upload_url`，
   原 `_absolute_top_view_url` 泛化改名）；缺失或非本站路径 fail-open 只传鸟瞰。
   prompt 角色描述区分（`企业包 services/storyboard_spatial/scene_plate_angle_cache.py`）：鸟瞰 = 空间结构示意
   （`SCENE_PLATE_TOPVIEW_LEGEND` 强化：红标=本次拍摄机位、蓝标=照片机位对照）；
   照片 = 材质/外观/家具参考（新 `SCENE_PLATE_PHOTO_REFERENCE_ROLE`：
   「仅取材质与陈设外观……机位与视角以图1红色标记为准，禁止照抄照片视角」）。
   `build_scene_plate_prompt` 加 `photo_reference` 参数；ref_mode 细化为
   `top_view_photo` / `top_view` / `t2i`（供日志）。edit 失败仍降级纯 t2i
   （prompt 图例同进退原则不变）。
   ⚠️ **有意推翻旧铁律「场景照片不进链路」**（§1 实验三次同向失败）：旧失败
   根因是把照片当【构图】锚定（像素构图不可撼动）；新用法照片只作【材质/外观】
   参考，构图与机位由鸟瞰双标 + 方位清单承载。真机效果待验证，若仍出现照抄
   照片构图则回退本条。

测试：pytest 80 例全绿（原 76 + 新增 prompt 照片段 1、双参考提交断言 1、
照片缺失 fail-open 1、照片非本站 fail-open 1；旧 submit 两例断言更新为
双参考口径）；vitest `主仓 web/tests/three_topview_capture.test.js` 19 例全绿（原 14 +
双标记结构/缺 default fail-open/取景余量守护 5）。真机验收：故事板 15
（world_id=3，9:16）选 |Δ|≥90° 镜（分镜8，yaw≈114.7° vs 基准 280.46°，
→|Δ|≈166°）触发生成，确认鸟瞰带蓝红双标、成图视角与照片相反、第二个同场景
背对镜直接复用不重生成。

### 0.8 追加：0°（default）锚点改 VL 看照片推导 + reference_yaw 对齐（2026-11-20）

真机验收发现系统性缺陷：0° 蓝标（default 锚点）与照片视角**反向约 180°**
（照片从门口看向窗户，蓝标却在窗侧朝门口看）。根因（见
`主仓 docs/storyboard/location_3d_space_design.md` §2.4 口径升级）：

- default 锚点旧口径 = 段首镜 `setCamera`（`append_anchor_lines`），实现
  假设「拆分 LLM 给首镜写机位时参照照片」不成立——首镜机位是叙事机位；
- `reference_yaw` 旧口径 = 同 location 首镜 yaw（280.46°），与照片真实
  朝向（几何上 ≈0°，从门洞朝 +z 看窗）差约 80°；
- 「非空则复用」把错误固化（世界代码与初始副本一致，从未拖改过）。

修复（用户拍板：多模态模型推导，不接受手动操作）：
1. **`photo_camera_solver`（新模块，`企业包 services/storyboard_spatial/photo_camera_solver.py`）**：布景世界上提时，照片 + 程序化
   布局清单（`build_layout_brief`：坐标系统一标注 +z=后/-z=前/+x=右/-x=左，
   墙段/门洞缺口（前墙左+右两段）/高窗离地/靠墙物/道具逐行坐标）→ VL
   输出 JSON `{eye,target}` → `parse_camera_json` 容错解析 →
   `sanitize_photo_camera` 几何钳制（eye 钳进内缩 0.5m 边缘带、高度
   1.2~2.2、视线 ≥1m）。VL 失败/非法 fail-open 回退段首镜机位（诊断
   `location_anchor_from_photo` / `location_anchor_fallback_first_shot`）。
   只可在 to_thread worker 线程调用（`asyncio.run` 包装异步 VL 链）。
2. **`_init_reference_yaw` 优先取世界 default 锚点 yaw**（照片机位语义
   闭环；桶判定基准与照片朝向对齐），无锚点（存量世界）回退同 location
   首镜（旧口径）。
3. `decompose` 空则上提分支接入（`主仓 api/storyboard.py`）。

测试：`企业包 enterprise/tests/services/test_photo_camera_solver.py`。

### 0.12 对面图三参考、动态图号与手性自检（2026-11-23）

world 3 真机：180° 对面图柜子仍在左（默认照片柜子在左，旋转后应到右），墙地
质感变成奶黄新装修。根因有两层：

1. **手性**：拆分提示词写「x+ 为画面右、z+ 朝观众」，与 Three lookAt 实际投影
   相反，布景世界相对默认照片是镜像世界。opposite 算法没有转错，是世界本身
   镜像。只加 opposite 3D 截图救不了旧 world，必须先统一坐标约定并重拆。
2. **质感**：生产链实际只传俯视图，`SCENE_PLATE_PHOTO_REFERENCE_ROLE` 是死代码，
   墙白/地面脏旧只有文字没有像素锚定。

实施：

1. **唯一坐标约定**见 `主仓 docs/storyboard/world_chirality_convention.md`。
   不翻转 `_camera_basis` / `screen_side` / `derive_opposite_anchor` / 俯视图。
2. **三参考** `ensure_scene_plate_submit`：
   `[opposite_view, top_view, photo]`，prompt 图号与 URL 由同一 `reference_kinds`
   列表生成。单项非法 URL 只丢本项；同 host 非 `/upload/` 也拒绝。只有照片时
   纯 t2i。`ref_mode` 如 `opposite_view+top_view+photo`。
3. **前端** `ensureOppositeViewUrl`：opposite 锚点 16:9 平视 3D 截图，藏人偶，
   只返回 URL，不写 `spatial_reference_image`。`ensureScenePlateForScene` 独立
   透传 `opposite_view_url` / `top_view_url`。
4. **手性自检** `企业包 services/storyboard_spatial/plate_chirality_check.py`：从方位清单提取强侧别实体，VL 判定
   实际 left/right。只有明确反侧才 FAIL。首次 FAIL 不把坏图写桶，用原 3D URL
   重提交一次（`chirality_attempt=2`）；二次 FAIL / error fail-open 接受。
   元数据在对面图自己的 `ai_tools.extra_config.plate_chirality`。
   **不并入** `企业包 services/storyboard_spatial/plate_isolation_check.py`（那是分镜首帧隔离）。
5. **前端轮询**：status 返回 `submitted` + 新 `project_id` 时改跟新任务，
   最终 ready 才写 `prompt_json.scene_plate`。

测试：pytest `企业包 enterprise/tests/services/test_scene_plate_angle_cache.py` /
`企业包 enterprise/tests/services/test_plate_chirality_check.py` /
`企业包 enterprise/tests/services/test_photo_camera_solver.py` /
`主仓 tests/services/test_scene_ref_images.py` /
`主仓 tests/llm/test_script_parser_scene_ref.py`；vitest `主仓 web/tests/three_topview_capture.test.js` /
`主仓 web/tests/scene_plate_cache.test.js` / `主仓 web/tests/world_chirality_projection.test.js`。
首帧隔离 `企业包 enterprise/tests/services/test_plate_isolation_check.py` 原样回归。

测试：`企业包 enterprise/tests/services/test_photo_camera_solver.py` 11 例（brief 纯函数/
解析容错/钳制/VL mock 回退链）+ `主仓 tests/api/test_decompose_locations.py` 增 2 例
（照片机位入锚点 / 失败回退首镜）+ `企业包 enterprise/tests/services/test_scene_plate_angle_cache.py` 增
1 例（基准优先锚点 yaw）。**真机验收待办**：重启服务后重新拆分故事板15
（世界已存在会被「非空则复用」——需清掉 location.three_scene_code 才会
走「空则上提 + VL 推导」；或用场景编辑器「返回初始」前先删除世界），
确认 0° 蓝标落在门洞侧朝窗。

### 0.13 角度口径统一为罗盘方位角 + GLB 绑定场景以世界元数据为准（2026-12-19）

根因（真机故事板 14 大堂，location 13）：全库 14 个场景都已绑定 GLB，其中 9 个
`anchor_json` 为空，`resolve_location_anchors` 迁移期回退到退役的体块世界代码
setAnchor——体块世界与 GLB 是两套世界（大堂体块世界公案在 +Z、GLB 在 -Z，
差 180°），于是 `reference_yaw=0°`、默认/对面锚点全是旧世界口径：对面图分桶
对大堂 15 镜全部反向（分镜 1 与照片同向却判偏差 168.8°，分镜 14 差 123° 却判
56.7°）。当前未影响出图（注入侧 2026-12-07 起停用，15 镜实际带的都是照片
顶视图），但 ensure 仍按错基准触发了空场景图生成；视频派生段的「反打/侧打」
也是对着旧锚点算的。另有两套角度口径并存（见下）。

实施：

1. **口径统一**：`camera_yaw_deg` 改为委托 `compass.azimuth_deg`（函数名、导出、
   Provider 映射不动），`three_code._yaw_deg` 同。旧口径 atan2(dx, dz) 与新口径
   是镜像关系：方位角 = (180° − yaw) mod 360；存量 `reference_yaw` 由 alembic
   `no_191_20261219_ref_yaw_compass` 换算（自反，downgrade 同一条 SQL）+ 列注释，
   `model/location.py` CREATE_TABLE_SQL 同步。`yaw_delta` 正值语义变为「机位在
   基准顺时针侧」；对面图判定只看 |Δ|、`audit_anchor_constraints` 取 abs，均不受
   影响。真机只读对账：有 anchor_json 的 5 个场景换算值与权威锚点方位角一致。
2. **锚点权威**：`resolve_location_anchors` 对绑定 GLB 的场景不回退体块世界码，
   支持行对象 / dict；新增 `env_glbs.env_glb_of`。
3. **朝向基准**：GLB 场景没有 `anchor_json` 的 default 锚点即无基准——
   `_init_reference_yaw` 不拿首镜机位猜、`_photo_reference_yaw` 不沿用库内遗留值，
   phase1 返回 `not_needed/no_reference_yaw`。有 opposite 锚点时方位清单经
   `location_world_code` 取世界码（GLB 场景为空 → `no_orientation`），`entrances`
   不消费；`resolve_scene_plate_override` 同口径，且不重放体块世界算隔离实体。
4. **视频派生段**：`three_composition.background_segment_text` 收到调用方解析好的
   `anchors`（dict）时只认它，没有 default 不注偏转角；传 None 才回退链码 setAnchor。
5. **补齐通道**（同日稍后，`spatial_3d_preview_design.md` §30.7.31）：
   `glb_anchor_service` 按 GLB 世界元数据（`spatial_json` 布局清单，罗盘俯视
   坐标）让 VL 看场景照片推照片机位 → default，几何推导 → opposite，写入
   `anchor_json`（只在为空时写，生成后锁定）。朝向基准的写入规则抽成公共函数
   `sync_reference_yaw_to_default_anchor`（对面图 ensure 与锚点生成共用）。接口
   层 `POST /scene/{id}/scene-plate/ensure`：phase1 返回
   `not_needed/no_reference_yaw` 时先调一次补锚点，补上后重判 phase1；补不上
   按原状态返回，不阻断生图。
6. **材质描述识图取图不带 user_id**（同日）：`ensure` 接口里
   `describe_image(reference_image, purpose='location_material')` 改为
   `user_id=None`。场景照片是共享目录 `/upload/location/pic` 下的可信资产，
  VL 链取图带 `user_id` 只放行该用户的 `upload/workflow/<uid>/`，相对路径照片
   会报「非法的图片路径」，材质描述静默生成失败（真机：只有照片是绝对地址、
   走远程下载兜底的大堂有描述，其余 13 个场景全无）。通用识图接口（用户自填
   URL）仍带 `user_id`，那是真实的用户隔离边界。

测试：pytest `tests/services/test_scene_plate_angle_cache.py` 79 例（存量 20 例按
新口径更新断言；新增 3 例）/ `test_location_anchors.py`（新增 2 例）/
`test_background_facts_derived.py`（新增 1 例）；`scripts/lint_migration_names.py`
通过（单头、no_ 命名）。补齐通道的测试见 §30.7.31。

行为变化：无 `anchor_json` 的 GLB 场景在锚点补齐之前没有朝向基准——对面图
不启用、视频派生段不出现偏转角提示（宁缺勿错）；补齐之后两者恢复可用。

### 0.9 偏角示意图（2026-11-21）

偏角是本镜水平朝向减去照片基准朝向。换算在
`企业包 services/storyboard_spatial/scene_plate_angle_cache.py`：

```
delta = normalize180(yaw_shot - location.reference_yaw)
```

> **口径（2026-12-19 起，§0.13）**：两个角度都是**罗盘方位角**（0=北=-Z、90=东=+X、
> 顺时针，`compass.azimuth_deg`）。下文的「度数」「蓝箭头记 0°」是 2026-11-21
> 体块世界旧口径（照片视线 = 朝 +Z = 0°）的历史记法，按新口径这条视线是 180°；
> 选图只看 |Δ|，不受影响。

`normalize180` 把结果折进 **(-180°, 180°]**。左端开着，-180° 不会出现；右端关着，
+180° 可以取到。190° 折成 -170°，-190° 折成 +170°，-180° 与 +180° 都记成 +180°。

选图只看这条差的绝对值，阈值是 `SCENE_PLATE_DELTA_MIN = 90`：

- |Δ| < 90°：用 `location.reference_image`（默认照片）
- |Δ| ≥ 90°：用该场景、该画幅的那一张对面图（没有才新建）。标签是「对面」

60° 六格是 v1 给「每桶一张」起的名字。v2 起选图已经按 90° 半圈决定用照片还是对面图，但落库仍把第一张的槽位（例如 120°）写进标签，所以同一张图会显示成 120°/180°/240° 三种名字。2026-11-21 起槽位不再参与判定、命名或库存。§3.1 的桶号公式只作历史。

图文件：`主仓 docs/storyboard/yaw-delta.png`（偏角 Δ 的取值范围示意图，图在社区主仓 docs 目录）

读图约定和鸟瞰一致：画面上方是门，下方是窗；+X 向画面右，+Z 向画面下。

- 蓝箭头朝下，是照片视线，记 0°。它对着当前记下的照片基准朝向（default 锚点 / `reference_yaw`）。基准一变，整圈一起转。
- 红箭头朝上，是对面视线，记 +180°。-180° 也折到这根箭头上。
- 正偏角从照片视线往画面右侧转，负偏角往左侧转。**2026-12-19 换成罗盘口径后
  正负含义对调**：方位角顺时针增大，正偏角 = 机位在基准的右手边（按这张图的
  朝向是画面左侧）。示意图 `yaw-delta.png` 仍是旧正负标注，读图时以本条为准
  （重绘待办）；选图只看 |Δ|，不受正负影响。
- 下半圆（不到 90°）用默认照片。上半圆（达到或超过 90°）用对面图。正好 ±90° 用对面图。

`主仓 docs/storyboard/spatial_3d_preview_design.md` §13.5 指向本节。改偏角口径时两处一起改。

### 0.10 对面半圈一张图（2026-11-21）

60° 格子和「对面覆盖 180°」是两套口径叠在一起：

| 层 | 旧行为 | 现在 |
|---|---|---|
| 选图 | \|Δ\| ≥ 90° 用对面那一张 | 不变 |
| 生成机位 | 有 opposite 锚点就用锚点 | 不变，整个对面半圈都走锚点 |
| 库存与标签 | 仍按 60° 槽位记 `angle_bucket` / `朝向桶N(中心°)`，第一张越过 90° 的镜决定名字 | 只认 `source=scene_plate_t2i` + `ratio`。标签固定 `SCENE_PLATE_OPPOSITE_LABEL = "对面"`。不写桶号 |

常量只留 `SCENE_PLATE_DELTA_MIN = 90` 与 `SCENE_PLATE_OPPOSITE_LABEL`。`SCENE_PLATE_BUCKET_DEG` 已删除。

已入库编辑写回（`主仓 web/js/location_ref_images.js`，`collectLocationData` 调用；2026-11-21 用户拍板：删哪个格子删哪条，不做跨角度/跨画幅连带）：

- 留下的格子按原始条目写回，字段不降级成 label/angle/url。
- 删掉的格子（原始条目在页面上已无对应格子）做两件事：
  1. 去掉与该格子同一个 url 的条目；
  2. 若该条目能识别出角度（优先 `bucket_center_delta`，其次 label 里的度数如「朝向桶2(120°)」，再次条目自己的 angle：90/180/270 或 right/back/left），再去掉该场景**该角度**的全部 `scene_plate_t2i` 条目，含其它画幅；相邻 60° 桶不算同一角度（删 180° 不动 120°/240°）。
- 手传图之间不互相删除（角度级删除只作用 `scene_plate_t2i` 条目）：删 180° 手传图，用户上传的 120° 图照常保留。
- 对面图条目标签固定「对面」、无角度字段，删它的格子只按 url 精确去掉，不做跨画幅连带。
- 全部删光写回 `[]`。PATCH 省略该字段会保留旧列，所以空列表必须显式带上。
- 编辑器给无角度格子补的 `angle=front` 不参与判定。

某角度的桶被删掉之后，以后偏角落到该角度且 ≥90° 的镜仍按现规则新建，属预期。
开发库里的旧桶图行（带 `bucket_center_delta` / `朝向桶N(中心°)` 标签）按上述角度规则精确删除；png 文件保留，行没了就不会再被复用。

### 0.11 机位隔离三件套：鸟瞰 shot 绿标 + 隔离指令 + VL 自检兜底（2026-11-22 路线A实施）

> 依据：`temp/scene_plate_shot_camera_impl_handoff_20261121.md`（一次性交接稿，未入库）
> 与 `temp/scene4_camera_reference_agent_review_20261121.md`（一次性评审稿，未入库）。

**问题**：|Δ|≥90° 分镜注入固定 180° 对面图后，**远档全景镜**（人物占幅小、无锚定力）
成图机位被对面图带偏——真机 storyboard16 分镜6（task 1291）实锤：真机位紧邻洗手台、
方镜在身后，成图却把洗手台+方镜+挂衣钩全景搬进画面（构图=对面图元素布局+塞人）。
失败是双重来源：①scene_desc 按上帝视角写景与真机位矛盾；②对面图给出现成的全景构图
模板。近/中景档靠 3D 站位图首位+构图指令数字已基本正确（A/B 天花板效应）。

**拍板边界**：不生成每镜专属空场景图；写实场景图继续用现有固定选图（|Δ|≥90° 一律
对面图，桶机制不动）；**「按机位接近度选图」明确不实现**（防同场景写实图来源摇摆）。

**实施三件套**：

1. **鸟瞰 shot 绿标（前端 `主仓 web/js/storyboard/three_topview_capture.js`）**：`buildAnchorMarkers` 第三参
   shot 机位（绿 0x22c55e），`renderTopViewImage` options 接 `shotCamera`/`legendText`
   （2D canvas 图例叠加：「绿=本镜机位；蓝/红=写实照片机位（仅材质）」）；
   `ensureShotTopViewUrl(sceneId)` 渲染上传后写回
   `prompt_json.shot_top_view_image = {url, camera, generated_at}`。缓存分两级：
   location 级（无 shot 标，对面图 ensure 用，行为不变）+ 分镜级
   `shotTopViewCacheKey = location|sceneId|机位摘要`（机位两位小数摘要，机位改过
   key 变化旧缓存自动失效，绝不串图）；重载复原走 `shotTopViewFresh` 保鲜契约
   （camera 与代码机位一致直接复用）。挂点：`主仓 web/js/storyboard/scene_plate_cache.js` ensureScenePlateForScene
   在 ensure 结果非 not_needed（该镜真用对面图）时 await ensureShotTopViewUrl
   （写在 saveScenePlateRecord 之前，同镜串行写 prompt_json 防互相覆盖）。
2. **机位隔离指令（后端程序化，`企业包 services/storyboard_spatial/scene_plate_angle_cache.py`）**：
   - `compute_isolation_entities(world_code, camera)`：点名清单——布景世界
     （makeStage/makeProp）中对本镜机位不可见的实体。判定采样化：体块全部采样点
     前向投影 ≤0.4m 判「身后」（复用 _stage_placement 口径，纯中心判定会把横跨
     画面的长墙误点名）；最近前向距离 <0.8m（NEAR_CAMERA_DISTANCE，紧贴机身被挡）
     且最大边 ≤1.6m（NEAR_ENTITY_MAX_SIZE，长墙透视边是合法画面内容）判「身旁」；
     道具按点实体。按距机位由近到远排序截断 6 个（真机 scene805 同构样例实算
     点名 = [洗手台, 方镜, 挂衣钩]，与实验手写清单一致）。
   - `build_isolation_geometry_line`：机位几何描述（布局分区 + 距焦点距离 + 视线朝向）。
   - `build_plate_isolation_prompt`：G2' 实验模板程序化参数化——图号与实际注入序
     联动（3D构图截图→鸟瞰→写实图，缺失项整体去句）；点名句「不得出现 X、Y、Z」；
     scene_desc 命中点名实体词时追加显式覆盖句（引用原句「以本段为准，忽略该句」）。
     fail-open：world 缺失/解析不出实体只声明机位归属不点名；无鸟瞰去图号引用。
   - `resolve_scene_plate_override` 返回结构追加 `entities` + `isolation_prompt`。
3. **注入序与指令落位（`主仓 services/storyboard_agent_cli_service.py.generate_image`）**：
   注入序 = **[3D构图截图, 鸟瞰, 对面图, 角色, 道具]**（G2' 实验验证序——把对面图
   location 项提到角色之前），图例与隔离指令图号按此序联动；隔离指令追加在参考
   图说明之后、视觉后缀之前。仅影响 image_edit 分镜生图链路（generate_image 内
   重排），视频参考 bundle 与 context 条目不动。`suppress_scene_plate=True`（降级
   路径）整项摘除写实场景图（含默认照片，宁缺毋错）。提交时把自检元数据盖进
   `ai_tools.extra_config.plate_isolation = {entities, attempt, plate_suppressed}`。

**VL 自检兜底（`企业包 services/storyboard_spatial/plate_isolation_check.py`）**：
生图完成后（延迟选中切换 / 批次对账完成回写，双触发幂等）VL 判定点名实体是否入画。
**自动重提默认关闭**（2026-11-24，`ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL
= False`，见 §0.11.3）：FAIL 只回写 verdict 与日志、保留成图，是否重新生成由用户
决定。开关打开时的原链路：FAIL → 带图重试一次（attempt=2，task_type 锁原模型）；
仍 FAIL → 降级 attempt=3 不传写实图重新生成，降级镜不再自检。判定结果回写同键
`{..., verdict: pass|fail|error, visible, checked_at}`（后端自有字段无前端写竞争，
verdict 存在即短路）。执行模型同 photo_camera_solver：同步检查链只跑在 worker 线程
（to_thread / 调度器线程），内部 `asyncio.run(asyncio.wait_for(...))`（AGENTS.md
#1/#9/#10）；任何失败 fail-open 只记日志。触发点：`get_scene_task_status` 轮询
（create_task + to_thread，不阻塞轮询）与批次 `_complete_image_batch_item`
（daemon 线程，覆盖无页面轮询的批次）。

**相关（独立模块，2026-11-26）**：首帧图就绪后另有一道覆盖面更广的「成图 3D
一致性审查」——视觉大模型对照本镜 3D 机位截图 / 场景图 / 角色参考图，判断成图的
人物、机位视角、场景是否符合 3D 空间，结论显示在分镜卡徽标与 3D 预览弹窗。它与
本节自检在同一处触发、写在 `extra_config` 的不同键上，彼此独立、互不影响；实现为
可整体搬走的独立模块，见 [shot_conformity_review.md](./shot_conformity_review.md)（企业包文档）。

**图例文案升级**：`SCENE_PLATE_LEGEND_NOTE` 升级为逐图归属表述
（「同场景对面视角空场景图，仅提供材质与空间结构，严禁照抄它的视角与构图；
本镜机位与画面左右以3D构图截图为准」）。

**画幅口径再修正（§0.10「固定 16:9」作废）**：对面图 ensure 改为跟故事板
`workflow_ratio`（`ensureScenePlatesQuiet` 新增 ratio 透传，`主仓 web/js/storyboard/events.js` /
`主仓 web/js/storyboard/auto_missing_images.js` 传 `state.workflowRatio`，空值回退 16:9）——对面图是分镜
生图的 image_edit 参考，必须与成图同画幅，防横图注入竖版（handoff §4.7 顺带
存量缺陷修复；桶仍按 ratio 分键，旧画幅图自然失效）。场景库同画幅一张的约束不变。

**常量**：`主仓 config/scene_plate_isolation_constants.py`（点名阈值/清单上限/重试上限/
自动重提开关 `AUTO_RESUBMIT_ON_FAIL`，AGENTS.md #5 功能级独立）；VL 自检超时在
`主仓 config/constant.py`（PLATE_ISOLATION_*，AGENTS.md #9 超时统一）。

**测试**：pytest `企业包 enterprise/tests/services/test_scene_plate_angle_cache.py`（点名三态/长墙豁免/几何行/图号
联动/矛盾覆盖/保鲜）+ `企业包 enterprise/tests/services/test_scene_plate_prompt.py`（generate_image 注入序/无鸟瞰
降级/suppress 降级/盖章）+ `企业包 enterprise/tests/services/test_plate_isolation_check.py`（VL 回复解析/守卫短路/
重试-降级链）+ `主仓 tests/services/test_storyboard_reference_prompt_service.py`（shot 鸟瞰保鲜）；
vitest `主仓 web/tests/three_topview_capture.test.js`（三机位标注/缓存 key/保鲜/复原）+
`主仓 web/tests/scene_plate_cache.test.js`（绿标 ensure 接线/ratio 透传）。

**真机验收**（待重启验证）：分镜6（scene805）重生图无洗手台/方镜/挂衣钩入画；
分镜4（scene803）中景构图不劣化；每镜鸟瞰带自己的绿标；自检 FAIL 链路日志可查。

#### 0.11.1 真机验收与点名校准（2026-11-22 实测闭环）

真机复验（storyboard16 分镜4/6 重生图，任务 1304/1305）：

**链路全部生效**：`shot_top_view_image` 落库且 camera=本镜机位；绿标鸟瞰图渲染
正确（绿=本镜机位、蓝/红=照片机位、底部图例）；scene_plate 重建为 9:16（ratio
透传生效，旧 16:9 条目失效）；注入序 = 图1 3D构图截图 → 图2 3D俯视鸟瞰 →
图3 对面图 → 图4/5 角色（ai_tools.prompt 图例实证）；隔离指令在 prompt 尾部
（点名+矛盾覆盖句）；`extra_config.plate_isolation` 盖章。

**成图验收 PASS**：分镜6 成图无洗手台/方镜/挂衣钩（对照失败基线 1291 全部入画）；
分镜4 中景构图与已验收基线 1289 同水平（柜/凳/顶灯均自然元素，无洗手台/方镜）。

**点名校准（真机干跑 VL 判定揪出两类假 FAIL，已修）**：
1. **吊顶类身旁候选豁免**：旧口径复用带俯仰的 3D 相机基，把 1m 前方头顶的
   顶灯二算成「0.44m 身旁」点名 → VL 把成图天花板上的灯判为入画。改为
   **xz 水平投影**（回归 handoff §4.2 原口径 view_dir 仅 x,z）+ 身旁候选底面
   高于视点（y > eye_y）豁免——自然照片本就会带到天花板，出现不构成照抄证据。
2. **同款孪生整基豁免**：顶灯一/顶灯二、更衣柜N——同基名（去尾号）下任一实体
   明显在前方（前向 > 0.8m，大概率入画）时整基不点名：VL 无法区分孪生个体，
   且柜子/灯入画常是文字（scene_desc）自然的构成，不是对面图证据。
3. **墙类结构面豁免**：「尽头墙」被 VL 泛化匹配到画面里任意背墙（1304 干跑
   误 FAIL 实锤）——任何室内照片都有「尽头的墙」，不具判别力；名字含
   墙/天花板/吊顶/地面/地板的实体不点名。窗/门是可判别的开口，保留。

校准后 `compute_isolation_entities` 返回 `{"prompt": [...], "check": [...]}`，
`resolve_scene_plate_override` 追加 `check_entities`（自检盖章用，与 prompt
清单当前一致）。**校准后干跑复验：1304/1305 双 PASS**（清单 = [洗手台, 方镜,
尽头小窗]）。

**自检触发条件（实测确认）**：直连提交（storyboard_ui 单镜）不产生批次 item，
批次对账钩子不触发；页面关闭/停轮询时延迟选中不切换、轮询钩子不触发——自检
惰性等下次轮询（fail-open 设计）。**注意**：校准前已盖章的任务（1304/1305 的
extra_config 存旧清单）在旧服务进程下若触发自检会误 FAIL 重试——重启服务后
建议把这两条旧盖章更新为新清单（或接受一次重试+降级链）。

**遗留观察（非本功能缺陷）**：①同 location 并发 ensure 会重复建桶（1302/1303
两张 9:16 对面图同时提交，浪费一张算力；终态一致——location 只留最后合并的
一张，`resolve` 以条目为真源，两镜注入同图）——`inFlightScenes` 按镜守卫不按
location，存量竞态，建议后续加 location 级在途守卫；②成图构图与 3D 投影仍有
模型服从度偏差（1305 柜/门的左右与 3D 截图镜像、人物距离档偏近）——隔离指令
压不住的随机长尾，正是 VL 自检兜底的目标场景。

#### 0.11.2 晚间补充：自检真机触发 + 两 bug 修复 + 画幅回退（2026-11-22 20:57）

当晚用户重建故事板（16 → 17，分镜换 id）期间页面轮询触发了一次真实自检
（20:57:55，任务 1304），暴露两个 bug（均已修）：

1. **取图路径误拒**：自检把轮询者 user_id 传给 `resolve_upload_path`，被限进
   `workflow/<uid>` 目录，而成图在 `/upload/cache/` →「非法的图片路径」
   verdict=error。修复：自检取图不带用户目录限定（成图是站级生成资产，路径
   安全由 resolve_upload_path 防穿越校验承担），`run_plate_isolation_check_sync`
   去掉 user_id 参数。
2. **判定回写平铺**：`_stamp_verdict` 曾把 `{**iso, **patch}` 整体写进
   extra_config，丢掉 `plate_isolation` 包裹键（下次检查读到 None 按非隔离镜
   跳过）且覆盖掉 `generation_snapshot` 等兄弟键。修复：读-改-写全量、只覆盖
   包裹键（pytest 回归 `test_stamp_verdict_preserves_wrapper_and_siblings`）。
   被 1304/1305 上被平铺污染的 extra_config 不恢复——其分镜已随重建删除，
   盖章/判定失效无副作用。

**画幅二次拍板回退**：真机竖屏对面图（1302/1303, 9:16）与用户预期不符——
handoff §4.7 的「跟 workflow_ratio」口径作废，回退**固定 16:9**（场景库口径，
2026-11-21 用户首次拍板 + 2026-11-22 晚二次确认）。分镜生图输出画幅由请求
workflow_ratio 锁定，画幅差由隔离指令+请求画幅兜底；现有 9:16 条目在下次
16:9 建桶写回时被 `merge_bucket_plate` 自动清掉。**重启服务后生效**（同批
携带点名校准 + 两 bug 修复）——新故事板 17 生图前必须重启。

#### 0.11.3 自动重提开关默认关闭（2026-11-24）

**起因**：storyboard18 分镜1（scene 834）成图出现 3D 里没有的洗手台。根因三环：

- 用户只发起一次批次（job 129，首帧条目 #1429 → ai_tool 1356），自检两次判
  FAIL 后**自动重提两次**（ai_tool 1363 / 1370，不挂批次条目、用故事板主人令牌
  提交、页面无提示），最终选中的首帧是 attempt=3 的降级图；
- 两次 FAIL 均为误判：点名清单里的「储物柜C/储物柜D」——`_base_name` 正则
  `[0-9０-９一二三四五六七八九十]+$` 不剥字母尾号，储物柜A/B/C/D 成四个独立
  基名，同款孪生整基豁免失效（前两次成图里洗手台/镜子/长凳/窗框均未入画）；
- 降级镜只保留 3D 截图 + 角色/道具：本镜机位朝门口拍、竖屏水平半视角仅 13°，
  世界 8 件陈设全在视野外，3D 截图是一片空墙；scene_desc 却是房间全貌文字
  （「两侧分别是储物柜列与白色洗手台、长方镜…」），而隔离指令段随底图一起被
  摘掉 → 模型按文字脑补全屋陈设；且降级镜不盖章、不再自检，直接被延迟选中为
  首帧。同批次分镜2（835）/分镜9（842）同病。

**用户决定**：未经用户同意不得自动重新生成；误判率过高（当日 13 次自检 11 次
FAIL，其中 10 次「入画」只有储物柜C/D）——**先临时新增开关关闭自动重提**。

**改动**：`主仓 config/scene_plate_isolation_constants.py` 新增
`ScenePlateIsolationConstants.AUTO_RESUBMIT_ON_FAIL = False`。
`run_plate_isolation_check_sync` 在 FAIL 且开关关闭时只回写 verdict 与日志
（`[plate-isolation] … 自动重提开关已关闭，保留成图不重试`），不调用
`_resubmit_for_retry`。自检本身、提交盖章、隔离指令注入（前两件套）全部不变；
前端不读 verdict、后端无其它读取方，关闭自动重提无副作用。
**改的是代码常量，需重启服务生效。**

**重新打开前必须先修（未修）**：

1. `_base_name` 兼容字母尾号（A/B/C/D…），止住同款孪生误点名；
2. 降级路径（`generate_image(suppress_scene_plate=True)`）只摘写实图，保留点名
   禁令与矛盾覆盖句——当前 `plate_override=None` 时 `isolation_prompt` 为空；
3. 降级镜继续盖章并自检——`generate_image` 末尾盖章条件依赖 `plate_override`，
   降级提交恒为假。

证据：`temp/_invest_sb18_pool/`（复算脚本与世界布景代码，临时目录，未入库）、
`主仓 logs/app.2026-11-24.log`（20:12:07 / 20:23:10 / 20:23:12）。

---

## 1. 背景与已验证结论（实验数据）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

问题：场景库 location 只有单张参考照片（`location.reference_image`），全部分镜共用。
当某镜机位与该照片朝向差异大（90°~270°）时，照片的空间方位会误导生图模型
（真机案例：分镜13/14 朝向差约 180° 却共用同一张照片，生成分镜图朝向错乱）。

**实验结论（4 轮 A/B，同一场景同一模型 gpt-image-2）：**

| 尝试 | 模式 | 输入 | 结果 |
|---|---|---|---|
| v1 | image_edit | 照片+three_shot+去人空镜 | 同向（照抄照片构图） |
| v2 | image_edit | +顶视平面图 | 同向（示意图输给照片像素锚） |
| v3 | image_edit | +画面内文字"勿画清单" | 同向（连红字禁画清单都拦不住） |
| **v4** | **text_to_image** | **纯文字：方位清单+材质描述** | **翻转成功，方位清单 5/5 命中** |

铁律：**image_edit 模式下输入照片的像素构图不可撼动；朝向控制必须走 t2i。**

次生结论：
- three.js 直渲"去人空镜"对特写/过肩镜几乎全白（机位怼人+体块稀疏），不能当场景图，只能当辅助输入
- 方位信息必须**程序化生成**（从 three_scene_code 重放状态算相机系方位词），不能依赖 LLM 手编

> 实验证据（勿重复踩坑）：`.tmp_e2e/` 下 `scene_plate14_v*.png`（v1/v2/v3 同向失败、v4 翻转成功）、
> `annot14.html/png`（方位清单渲染器）、`plan14.html/png`（顶视平面图）、`gen_scene_plate14_v4.py`（t2i 参考实现）
> ——一次性实验目录，未入库。

## 2. 目标

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

1. 机位朝向与场景基准差异 ≥ 阈值的分镜，生成分镜图前拥有**该朝向专属的写实空场景图**（t2i 生成）
2. **复用优先**：同一 location 的同一"朝向桶"永远只有一张图；桶已存在直接复用，**绝不重建**（防场景漂移）
3. 桶不存在时才新建；新建失败降级为现有行为（用默认照片），不阻断生图

## 3. 核心机制：朝向分桶 + 复用优先

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

### 3.1 角度桶

- 每个 location 独立分桶；以 `location.reference_yaw`（该场景照片的朝向基准，度）为 0 号桶中心
- 桶宽 `SCENE_PLATE_BUCKET_DEG = 60`（常量入 `主仓 config/unified_config.py`），六桶
- 换算：`delta = normalize180(yaw_shot - reference_yaw)`；`bucket = floor(((delta + 180) % 360) / 60)`，0..5
  - `abs(delta) < 30` 视为 0 号桶 → **走现有单图逻辑**（`location.reference_image`），不进本机制
- 桶 key 附加画幅：`bucket + ':' + ratio`（不同 workflow_ratio 各建各的图）

> ⚠️ 本节是历史方案（见 §0.10 / §0.9）：桶宽常量 `SCENE_PLATE_BUCKET_DEG` 已删除，选图按 90° 半圈口径。

### 3.2 复用判定（伪代码）

```
ensure_scene_plate(location, shot_yaw, ratio):
    if abs(normalize180(shot_yaw - location.reference_yaw)) < 30:
        return None                      # 用默认照片（现有逻辑）
    key = bucket_key(shot_yaw, reference_yaw, ratio)
    hit = location.reference_images.find(bucket == key)
    if hit: return hit.url               # 复用，不重建 ← 防漂移核心
    prompt, list_meta = build_scene_plate_prompt(...)   # 见 §5
    url = text_to_image(prompt, ratio)                   # gpt-image-2 t2i（参考 .tmp_e2e/gen_scene_plate14_v4.py，一次性实验文件）
    if not url: return None              # 降级：调用方回退默认照片
    upload 并写回 location.reference_images（含 bucket/meta，见 §4）
    return url
```

### 3.3 漂移控制三原则

1. **桶内永远一张图**：同桶请求直接复用，机位在桶内变化不触发重建
2. **材质描述文本化并缓存**：t2i prompt 的材质段来自 `location.material_caption`（一次性生成、存库、可手改），**禁止每次现编**——否则新桶之间材质漂移
3. **方位清单程序化**：由 three_scene_code 重放状态计算（算法见 §5.2），不经 LLM

## 4. 数据契约（商业生成链部分）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

原文 §4 里 `location` 表字段定义（`reference_yaw` / `material_caption` / `reference_images`）与
面向普通生图的选图口径属对外契约，已留在社区主仓 `docs/storyboard/scene_plate_angle_cache.md` §4；
本节只保留属商业生成链的部分。

### 4.1 对面图条目（现行）

`location.reference_images` 的元素（由
`企业包 services/storyboard_spatial/scene_plate_angle_cache.py::scene_plate_record()` 产出）：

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

- `source` 固定 `SCENE_PLATE_SOURCE = "scene_plate_t2i"`，是「这条是对面图」的唯一判定；
- `label` 固定 `SCENE_PLATE_OPPOSITE_LABEL = "对面"`（常量在主仓 `config/constant.py`）；
- `ratio` 是分键维度：同一画幅只认第一条带 url 的 `scene_plate_t2i`
  （`find_reusable_plate`）；写回时（`merge_bucket_plate`）全部 `scene_plate_t2i`
  只留最新这一张，其它画幅的旧条目一并清掉；手传的多角度图（没有
  `source=scene_plate_t2i`）不受影响；入库桥的所有权合并规则见
  docs/backend/reference_images_ownership.md；
- `reference_images` 兼容 JSON 字符串输入（`LocationModel.get_by_id` 返回原始 text 列），
  否则写回会把已有条目整组丢掉。

### 4.2 历史桶条目字段（分桶时代，已不参与判定）

原文（v1/v2 口径）的桶条目结构：

```json
{
  "url": "/upload/location/plate/xxx.png",
  "label": "朝向桶1(60°)",
  "angle_bucket": 1,
  "bucket_center_delta": 60,
  "ratio": "9:16",
  "source": "scene_plate_t2i",
  "material_caption_version": 1,
  "generated_at": "2026-11-19 00:10:00"
}
```

2026-11-21 起槽位不再参与判定、命名或库存（见 §0.10）：`angle_bucket` /
`bucket_center_delta` 不再写入新条目；存量行按 §0.10 的角度规则精确删除
（png 文件保留，行没了就不会再被复用）。

### 4.3 判废规则

判废规则（可选二期）：`material_caption_version` 与当前 `material_caption` 版本不一致 → 桶图视为过期可重建。
材质段禁止每次现编，否则新桶之间材质漂移（见 §3.3）。

## 5. t2i 生成（阶段A 正式化）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

### 5.1 Prompt 模板

```
写实摄影风格，{location_name}内景空场景，画面中没有任何人物。
机位视角与画面构图按以下清单严格组织：
{orientation_lines}
{material_caption}
照片级真实感，竖构图 {ratio}。
```

### 5.2 方位清单生成算法（移植自 `.tmp_e2e/annot14.html`）

1. 重放该镜及之前全部 `three_scene_code`（前端沙箱 `replayToIndex` 已有此能力），得到最终场景状态与最后一条 `setCamera`
2. 对每个 makeStage 体块/非手持 makeProp 道具，计算相机水平坐标系下的方位：
   - `fwd = normalize(target-eye)`（水平投影）、`right = fwd × up`
   - `f = dot(rel, fwd)`，`r = dot(rel, right)`；`f < 0` → "背后勿画"；
     `|r|/f < 0.5` → "前方/正前"；否则 → "左侧/右侧"（按 r 符号）
3. 清单行：
   - 可见物：`{名称}（{方位词}）`
   - 背后物单独成行：`{名称}位于相机背后，一律不要出现在画面中`
   - （"地面/地板"跳过；"门"等名称直接用场景代码里的中文名）

### 5.3 调用参数

复用 `GptImageDuomiV1Driver`（`主仓 task/visual_drivers/gpt_image_duomi_v1_driver.py`）：
t2i = `build_create_request` 时 `image_path` 传空（payload 不含 image 即文生图），
model `gpt-image-2`，size 按 ratio 走 `SIZE_MAPPING['1k']`（与分镜图同规格，直接当背景）。

## 6. 调用链路与改动点

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

```
用户点生图 / 批量调度
  └─ 前端 ensure 阶段（新模块 scene_plate_cache.js，仿 spatial_snapshot.js）
       ├─ 已有该镜 prompt_json.scene_plate？→ 校验 ratio/桶 仍匹配 → 直接用
       ├─ 否则调后端 ensure 接口：后端判定复用/需新建
       │     ├─ 复用：返回桶图 URL
       │     └─ 需新建：前端重放场景代码生成方位清单 → 提交 t2i → 上传 → 写回 reference_images → 返回 URL
       └─ 写 prompt_json.scene_plate = {url, bucket, generated_at}（按镜缓存，幂等）
  └─ 后端 StoryboardAgentCliService._collect_reference_image_items
       └─ prompt_json 带 scene_plate 时：location 项替换为该图，legend 注明
          "本镜机位方向的空场景（材质与场景库一致），人物站位与朝向以图1(3D空间构图)为准"
```

**前端**（均在主仓 `web/js/storyboard/`）：
- 新 `scene_plate_cache.js`：`ensureScenePlate(sceneId)` / 方位清单生成 / 上传写回
- `events.js` 生图前 ensure 链路接入（模式参考 `ensureSpatialSnapshotsQuiet`）
- 顶视平面图渲染（`.tmp_e2e/plan14.html` 逻辑，一次性实验文件，未入库）作为可选调试/兜底输入，不进 v1 必需路径

**后端**：
- `主仓 api/storyboard.py`：location `reference_images`/`reference_yaw`/`material_caption` 读写端点（或并入现有 location 更新接口）
- `主仓 services/storyboard_agent_cli_service.py`：`_collect_reference_image_items` 读 `prompt_json.scene_plate` 替换默认照片项 + legend 更新
- `主仓 model/location.py`：新字段 + reference_images 结构化读写
- 商业实现：`企业包 services/storyboard_spatial/scene_plate_angle_cache.py` +
  `企业包 services/storyboard_spatial/scene_plate_angle_service.py`（判定/复用/提交/轮询落库）

**配置**（`主仓 config/unified_config.py` + `主仓 config/constant.py`）：
`SCENE_PLATE_BUCKET_DEG=60`、`SCENE_PLATE_DELTA_MIN=30`、t2i task_type 快照键

**测试**（vitest + pytest）：
- 角度→桶换算边界（±180/360/负角/恰在桶边界）
- 复用优先：同桶二次请求 t2i 调用次数为 0（mock）
- legend 替换与编号连续性
- 降级：t2i 失败 → 默认照片路径不变

## 7. 验收标准

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

1. 分镜14（或任意与基准差 ≥60° 的镜）生图时，参考图序列里 location 项为**该朝向桶的专属图**，不再是公共照片
2. 同 storyboard 第二个同向镜生图时，**直接复用**同一张桶图（network 无 t2i 调用）
3. 与基准同向（<30°）的镜行为与现状完全一致（零回归）
4. t2i 失败时静默降级默认照片，生图流程不中断
5. 全量 vitest + pytest 绿；docs 同步（本文档 + `主仓 docs/storyboard/spatial_3d_preview_design.md` 相关段落）

## 8. 任务状态鉴权与前端 single-flight（2026-12-04）

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

- `GET /scene/{id}/scene-plate/status` 在 scene EDIT 校验之后、进入成图轮询/下载/手性检查/写 `reference_images` 之前，还必须对 `project_id` 对应的 `ai_tools` 任务执行 `ensure_resource_access(..., Action.EDIT)`。独立空间仅任务属主可轮询，共享空间按既有协作规则放行；任务不存在返回 404，越权返回 403。
- 通用 `GET /api/get-status/{ai_tool_id}` 同步封堵同类缺口：普通任务和 `compose_` 任务在返回状态、错误、结果 URL/CDN 前做 `Action.VIEW` 校验；批量 ID 中任一越权整体 403，不存在任务仍保持原 `NOT_FOUND` 契约。
- 前端 `主仓 web/js/storyboard/scene_plate_cache.js` 的同镜并发 ensure 改为 `Map<sceneId, Promise>` single-flight：等待者共享同一张对面图的就绪结果，不再收到 `not_needed` 后继续提交主生图；仅创建者清理 Promise，失败结果共享并 fail-open。
- 定向测试：`主仓 tests/api/test_generation_status_access.py`（15 例）、`主仓 web/tests/scene_plate_cache.test.js`、`主仓 web/tests/storyboard_direct_image_lock.test.js`。

> 对外的鉴权语义与状态码（404 / 403 / `NOT_FOUND`）已留在社区主仓
> `docs/storyboard/scene_plate_angle_cache.md` §10.2。

## 9. 已知限制与后续

> 本节自 2026-12-08 自主仓 `docs/storyboard/scene_plate_angle_cache.md` 迁入（2026-12-13 随实现回迁社区仓，合并入主仓本文）。

- **AI 补全幻觉**：180° 场景的细节（柜子数量/窗位）是模型推测，非真实布局；3D 体块越稀疏推测越多。治本需提升拆分 LLM 的场景代码丰富度（独立课题）
- **material_caption 二期**：v1 可先用"场景代码 makeStage 的颜色词 + location 名称"拼简化材质段；VLM caption 作为增强
- **算力**：每桶一次性 2 点算力（gpt-image-2），六桶全建 = 12 点/location，一次性成本
- **跨 storyboard 共享**：桶图存 location 级，多故事板共用同一场景自动共享同一套角度图（防漂移的天然收益）
- 效果模式（quality）门控与否由产品定；建议 v1 不门控（均衡/速度模式同样受益）
