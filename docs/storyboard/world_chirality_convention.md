# 世界坐标与默认照片手性约定

日期：2026-11-23  
状态：已实施  
相关：`docs/storyboard/scene_plate_angle_cache.md`、`docs/storyboard/spatial_3d_preview_design.md`

## 1. 唯一坐标约定

世界采用 Three.js Y-up，地面 y=0，单位为米。

默认照片机位位于 -Z 侧，朝 +Z 看：

- 默认照片左侧 = +X；默认照片右侧 = -X；
- 照片近处/相机这一端 = -Z；照片深处/远端 = +Z。

俯视图另有自己的屏幕方向：+X=图右，+Z=图下。

其他叙事机位的画面左右必须由各自 eye/target 投影决定，不能套用「+X 永远是画面左」。

角色自身朝向数学不变：

- 脸前方 = `(sin(facing°), cos(facing°))`
- 角色右侧 = `(-cos(facing°), sin(facing°))`
- facing：0=+Z，90=+X（这是世界轴，不是「朝观众 / 画面右」）

## 2. Three.js 投影推导

`three_framing._camera_basis` 与 Three r128 `lookAt` 一致：

```text
z_back = normalize(eye - target)
x_right = normalize(up × z_back)
```

因此默认照片机位在 `-Z` 朝 `+Z` 看时，画面右轴为 `-X`：

- 世界 +X 落在默认照片左侧
- 世界 -X 落在默认照片右侧
- 同一物体在 opposite 机位（+Z 朝 -Z）必然换侧

不要翻转 `_camera_basis`、`screen_side`、`derive_opposite_anchor` 或俯视图渲染来「修」旧世界。根因在上游「照片 → 世界」的提示词约定。旧镜像 world 必须按本约定重拆。

## 3. 俯视 / 默认照片方向差异

`three_topview_capture.js` 顶视投影：+X 向图右、+Z 向图下。柜子若 `x=-1.75`，俯视图中在左；但 default 从 -Z 朝 +Z 看时，它应在照片右。

俯视图观感不能证明 default 照片机位手性正确。

## 4. 消费点

| 消费点 | 作用 |
|---|---|
| `llm/script_parser.py` `_THREE_SCENE_CODE_REQUIREMENTS_RAW` | 拆分布景世界时按默认照片映射摆体块 |
| `services/storyboard_spatial/scene_ref_images.py` | 每张参考照片的附图说明使用同一映射 |
| `services/storyboard_spatial/photo_camera_solver.py` | VL 推导 default 锚点时区分俯视坐标与默认照片坐标 |
| `build_orientation_lines` | 按各机位 `_camera_basis` 输出左右，不套用默认照片映射 |
| opposite 平视 3D 截图 | 对面图构图真源；不写本镜 `spatial_reference_image` |
| `services/storyboard_spatial/location_world_generate.py` | 按默认图生成布景世界：不另写映射文案，原样复用上面两条（`THREE_SCENE_CODE_REQUIREMENTS` + `scene_ref_image_caption`）——生成与拆分的左右必须同源 |
| `services/storyboard_spatial/location_world_adjust_chat.py` `_reference_frame` | 对话调整布景注入的画面 right/forward：right 取 `_camera_basis` 的 x 轴、forward 取水平 forward（2026-12-16 修复：曾手推 `up × forward` = 画面左，横向方位指令左右反向） |

## 5. 禁止翻转清单

- `_camera_basis`
- `screen_side`
- `derive_opposite_anchor`
- 俯视图渲染（+X 图右、+Z 图下）
- 角色右侧公式 `(-cos(facing°), sin(facing°))`
