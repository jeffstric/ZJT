# 相邻镜越轴（180° 轴线）修复策略（商业实现）

> **迁回说明（2026-12-13）**：本文档描述的 3D 空间实现已整体回迁社区仓（`services/storyboard_spatial/` 与 `services/shot_conformity/`，经 `services/storyboard_spatial/commercial_provider.py` 注册、许可证门控不变），本文随之自主企业仓 `enterprise/doc/` 迁入；文内实现路径已改写为主仓路径，对仍留在企业仓的文档（如 `enterprise/doc/spatial_docs_migration.md`）的引用保持原样。


> 本文是 3D 空间商业能力中「相邻镜越轴修复」的**商业实现口径**：机位镜像、
> 30° 规则推开、候选机位三重校验、越轴提示词条款。
> 判定口径（轴线选取、相机相对轴线的侧、豁免条件、诊断事实）是社区公共层，
> 见主仓 `docs/storyboard/spatial_3d_preview_design.md` §27 与
> `services/storyboard_spatial/three_axis.py`；分层与 `three_framing`（公共测量层）
> / `three_framing_repair`（商业修复层）一致。

## 1. 背景（真机 2026-12-08 world311 第1集 storyboard 136）

分镜4 机位 `eye=(0.22, 1.6, 5.21)`、分镜5 机位 `eye=(2.55, 1.5, -0.71)`，两镜共同
在画角色都是赵志高、王小胖，机位分居两人连线轴线两侧 **3.11m / 3.20m**，绕焦点
方位角相差 **176.8°**——观众看到的角色左右关系整体翻转。

既有守卫（站位碰撞、景别取景、orbit、槽位锚定、`desc_facing_back_conflict`）
全是单镜内部检查，从不比较相邻两镜的机位关系，因此无人拦截；拆分提示词里的
「180 度轴线原则」只约束首帧描述文本，不约束 `setCamera`。

## 2. 文件边界

主仓（社区）：

- `services/storyboard_spatial/three_axis.py`：测量与判定公共层（轴线选取、侧
  符号、豁免、诊断事实、序列级只诊断 `detect_axis_crossings`），**不含修复
  动作**；
- `services/storyboard_spatial/__init__.py`：`repair_axis_sequence` 委托（fail-open
  语义：无商业包 / 老商业包无该入口 / 许可证不放行时返回 None，调用方退化为只
  诊断）；
- `services/script_split_engine.py`：`_repair_axis_crossing` 编排（判定在社区、
  修复委托商业，写回 `final_result` 并挂诊断）；
- `config/three_scene_constants.py`：`ThreeSceneAxisConstants`（阈值与诊断码，
  全局常量集中管理，企业实现只读取这些常量）。

Enterprise（本文档所在仓）：

- `services/storyboard_spatial/three_axis_repair.py`：修复策略层
  （`mirror_camera` / `rotate_camera_about` / `validate_camera` /
  `repair_axis_sequence`）；
- `services/storyboard_spatial/split_prompts.py`：
  `THREE_SCENE_AXIS_REQUIREMENTS`（越轴提示词条款全文，属商业提示词资产）；
- `services/storyboard_spatial/provider.py`：白名单暴露
  `repair_axis_sequence` 与 `THREE_SCENE_AXIS_REQUIREMENTS`；
- `enterprise/tests/services/test_storyboard_spatial_axis_repair.py`：修复策略测试。

## 3. 修复策略

对越轴那一镜（本例分镜5）按优先级试候选机位：

1. **镜像**：机位（eye 与 target）关于轴线做水平镜像 → 落到上一镜同侧，高度、
   距离、fov 与构图关系不变；
2. **30° 规则推开**：镜像落点与上一镜绕轴线锚点的方位角不足 30° 时，沿圆弧推开
   到 `MIN_SEPARATION_DEG + SEPARATION_MARGIN_DEG`（30°+1°）。这一步是真机验证
   补出来的：纯镜像落点 `eye=(-0.48, 1.50, 4.93)` 与分镜4 只差 **13.5°**、间距
   0.76m——越轴没了，但变成同机位跳切；1° 余量用于吸收 `rewrite_set_camera` 两位
   小数取整的角度损失（不留余量时落库机位实测只有 29.93°，等于规则没生效）；
3. **三重校验**（`validate_camera`，任一不过即换下一个候选）：
   - 原机位在画的角色仍在画（以原机位的真实视锥为准——声明名单常含机位身后的
     角色，拿它当「必须入画」会让合法候选被误拒）；
   - 不新增「拍后脑」（原机位就在背后的角色不追究，fail-open）；
   - 不穿墙/不出界：eye 不嵌布景体块、不出场景世界地面范围（外扩
     `CAMERA_OUTSIDE_MARGIN`）、eye→target 视线不被体块遮挡；
4. **fail-open**：全部候选被拒 → **保留原机位**，只落 `axis_crossing` 诊断（并在
   文案里写明拒绝原因），绝不产出更差的机位；
5. 修复后与上一镜方位角仍 <30° 时追加 `axis_jump_cut_risk` 警告（提示用户在
   3D 编辑器里再拉开角度或改景别）。

链式：修复后的机位作为下一镜的比较基准；`repair_axis_sequence` 纯函数、幂等、
零 LLM。

## 4. 提示词条款（商业提示词资产）

`split_prompts.THREE_SCENE_AXIS_REQUIREMENTS`：相邻镜机位必须留在轴线同侧；换侧
只能靠角色走位或插入过渡镜；相邻镜绕主体方位角至少差 30°；场景切换不受约束。
主仓注入点 `llm/script_parser.py` 经 Provider 白名单读取——老商业包没有该资产
时按「不注入」处理（`getattr` 兜底 + warning 日志），不能让拆分因 AttributeError
崩掉。

## 5. 诊断码

| 码 | 级别 | 含义 |
| --- | --- | --- |
| `axis_crossing` | warning | 检出越轴且未能修复（自动修复被拒或商业修复不可用），应把机位移到与上一镜同侧 |
| `axis_repaired` | info | 检出越轴并已把机位调整到上一镜同侧 |
| `axis_jump_cut_risk` | warning | 越轴已修复，但与上一镜机位方位角仍 <30°，有同机位跳切风险 |

诊断经 `prompt_json['location_diagnostics']` 落库，前端 3D 预览诊断面板直接可见。

## 6. 挂点

- **拆分发布整链终检**（`script_split_engine._repair_axis_crossing`）：唯一写回
  挂点，必须在 `_repair_three_scene_framing`（碰撞/取景/orbit）之后——那些守卫
  都会移动机位，越轴只能在最终机位上收敛；
- **3D 预览读侧**：只诊断、不改机位（落库 `setCamera` 是机位唯一真源）。

## 7. 测试与真机验证

- `enterprise/tests/services/test_storyboard_spatial_axis_repair.py`（11 例）：镜像
  保距/保高/保 fov、旋转保半径、30° 推开、诊断只读、幂等、三重校验各分支、全部
  候选被拒时只落诊断。
- 真机复核（world311 第1集，8 镜）：仅分镜4→5 判越轴，修复为
  `setCamera(-1.17, 1.5, 4.23, 1.45, 1.07, 2.34, 40)`，与分镜4 方位角差 31°；
  其余 6 个相邻镜对全部合法。

## 8. 已知边界

- 存量已发布故事板不会自动收敛（不做历史数据修复）；预览读侧报 `axis_crossing`，
  由用户在 3D 编辑器里调整，或重拆时由发布终检修复。
- 轴线锚点取两人连线中点（单人取角色站位），30° 规则以它为圆心度量。
- 单人轴线用 facing 视线直线：角色本人大幅转身即豁免，此时不做判定。
