# Manny 人台资产档案（manny_mannequin.glb）

> 2026-11-18 起，`web/assets/puppet/` 下的人偶由来源不明的 `male_base_mesh.glb`
> （无版权元数据，合规风险）替换为本资产。接入范围：工作流导演台
> （`web/js/director_stage_editor.js`）与故事板 3D 空间预览
> （`web/js/storyboard/spatial_mannequin_glb.js`）。

## 版权与许可（CC-BY 4.0 法律义务）

| 项 | 值 |
|---|---|
| 模型名称 | UE5 Male Mannequin - Manny - Web Ready |
| 作者 | sketchpunk（https://sketchfab.com/sketchpunk） |
| 许可 | **CC-BY 4.0**（允许商用，必须在产品可见处署名） |
| Sketchfab | https://sketchfab.com/3d-models/ue5-male-mannequin-manny-web-ready-9fcaadd206f449c2ab446d84350df370 |
| 本地路径 | `web/assets/puppet/manny_mannequin.glb`（5.2 MB） |
| 版权元数据 | GLB `asset.extras` 已含 author/license/source/title |

**标准署名行（改动模型展示处时需保留）：**

```
Mannequin model: "UE5 Male Mannequin - Manny - Web Ready" by sketchpunk (sketchfab.com/sketchpunk) — CC-BY 4.0
```

当前产品可见署名位置：

- 导演台状态栏右侧：`web/js/director_stage_editor.js` 注入的 `.ds-credit`
  （`web/css/director_stage.css` 样式，完整署名在 title 提示里）
- 故事板 3D 预览弹窗左下角：`web/js/storyboard/spatial_3d_preview.js` 注入的
  `.spatial3d-credit`（`web/css/spatial_3d_preview.css` 样式）

## 技术规格（r128 GLTFLoader 实测）

- 1 SkinnedMesh（`Object_7`）+ 80 骨 + 1 段动画（`TPose`，项目无
  AnimationMixer 不播放）+ 1 材质 2 张 JPEG 贴图（共约 0.57 MB；文件体积大头是
  92k 面几何体，r128 无 draco 解码器故不压缩）。
- **原生面向 +Z**（实测左脚趾骨方向），接入时无需旋正。
- **绑定姿态是 A-pose**（臂下垂约 55°，非 T-pose）；`TPose` 动画负责把四肢
  驱动到 T-pose。立正旋臂算法按实测方向做最小旋转，与起始姿态无关。
- 骨骼名 UE 命名且**左右不对称**（`upperarm_l_28` vs `upperarm_r_55`、
  `thigh_l_77` vs `thigh_r_69`、`foot_l_71` vs `foot_r_63`），所有引用必须
  走显式映射表（导演台 `GLB_JOINT_BONES` / 预览 `MANNY_BONES`），禁止后缀拼接。
- GLTFLoader r128 的 PropertyBinding 清洗不影响这类名字（无 `.`），加载后
  原样保留。
- Sketchfab 导出链带单位缩放（场景 bbox 高 2.61m，几何属性空间 1.805），
  归一化一律走运行时 bbox/骨骼世界坐标，不硬编码尺寸。
- Manny 头部为同材质浅浮雕五官，正面偏平；**保持原生五官，不附加任何小件**
  （加挂眉弓/鼻梁/唇/耳小件的方案已被用户否决，2026-11-18；若未来生图出现
  正反面混淆，可回滚到当日提交恢复 `buildFaceFeatures`，两文件各一份）。

## 骨骼实测坐标（mannequin_landmarks.json）

`services/storyboard_spatial/mannequin_landmarks.json` 是后端空间守卫/回看
共用的骨骼实测表（stand/crouch 的髋/头/膝/脚/手/持握扬起手，人偶局部坐标，
三位小数）：`three_collision._HOLD_HAND_LOCAL` 镜像 raised hand (x, z)，
`three_space_review` 按它换算髋膝脚手头世界坐标。2026-12-04 起由
`web/tests/spatial_mannequin_landmarks.test.js` 从本资产实测生成（真实
r128 GLTFLoader × 生产 `buildGlbMannequin`/`swingHoldArm`；头取 `head_0`
头骨，替代旧 male_base_mesh 的颈切蒙皮顶点中心近似），默认逐字段校验，
换模型或改骨骼角度后必须重新生成：

```
WRITE_MANNEQUIN_LANDMARKS=1 npx vitest run web/tests/spatial_mannequin_landmarks.test.js
```

## 回归测试

- `web/tests/manny_glb_rig.test.js`：真实 GLB × 真实 r128 GLTFLoader × 提取的
  `buildGlbPuppetRig/buildFaceFeatures` 全链路（骨骼名、面向、A-pose、16 关节
  attach、材质克隆换色、五官小件、归一化、NaN 扫描、双人偶独立性）。
- `web/tests/spatial_mannequin_glb.test.js`：故事板侧模板加载/构建/蹲姿/摆臂/
  dispose 契约。
- `web/tests/spatial_mannequin_landmarks.test.js`：真实 GLB 实测生成/校验
  `mannequin_landmarks.json`（生成器见上节），含独立已知前伸回归（持握扬起手
  在体前 +Z 腰胸高度、左右符号正确）。
- `web/tests/director_stage_rendering.test.js`：导演台接线断言（映射表、手术
  删除、dispose 豁免、脚本挂载、资产文件存在性）。
