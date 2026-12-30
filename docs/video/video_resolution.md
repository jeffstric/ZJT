# 视频分辨率选择与算力联动

视频生成入口支持按实现方配置展示分辨率选项。前端提交 `resolution` 后，后端会按实际 implementation 校验，落库到 `ai_tools.extra_config.video_resolution`，并通过 `context.resolution` 参与算力计算和失败退款。

## 支持范围

| 模型 | 支持分辨率 | 默认分辨率 | 驱动参数值 |
| --- | --- | --- | --- |
| Happy Horse | `720P`、`1080P` | `720P` | `720P`、`1080P` |
| 万相3.0（标准版/高速版） | `480P`、`720P`、`1080P` | `1080P` | `480P`、`720P`、`1080P` |
| Vidu Q3（turbo/pro） | `540P`、`720P`、`1080P` | `720P` | `540p`、`720p`、`1080p` |
| 可灵 4.5 Preview 官方 | `480P`、`1080P` | `480P` | `480p`、`1080p`（不含 draft-to-video） |
| Seedance 2.0 Fast | `480P`、`720P` | `720P` | `480p`、`720p` |
| Seedance 2.0 Mini | `480P`、`720P` | `720P` | `480p`、`720p` |
| Seedance 2.0 | `480P`、`720P`、`1080P`、`4K` | `720P` | `480p`、`720p`、`1080p`、`4k` |

国内版和海外版 Seedance 2.0 implementation 使用相同的分辨率选项。

## 定价倍率

现有 Seedance 2.0 系列基础算力按 720P 输入视频情况下的最高价格配置，因此新增分辨率只通过 `PowerModifier(attribute='resolution')` 调整倍率，不改变原 720P 基价。

| 模型 | 480P | 720P | 1080P | 4K |
| --- | ---: | ---: | ---: | ---: |
| Seedance 2.0 Fast | `200880 / 432000 = 0.465` | `1.0` | 不支持 | 不支持 |
| Seedance 2.0 Mini | `200880 / 432000 = 0.465` | `1.0` | 不支持 | 不支持 |
| Seedance 2.0 | `200880 / 432000 = 0.465` | `1.0` | `972000 * 31 / (432000 * 28) ≈ 2.4911` | `3888000 * 16 / (432000 * 28) ≈ 5.1429` |
| 可灵 4.5 Preview 官方 | `0.42 / 1.57 ≈ 0.2675` | 不支持 | `1.0` | 不支持 |

可灵 4.5 Preview 的基础算力表按 1080P 刊例价计算，480P 通过实现方级 `resolution` 修饰符折算。

算力最终仍按统一逻辑向上取整。由于 720P 基础算力本身已经是整数，部分档位会比截图价格直接换算多 1 个算力点，属于不低收的取整结果。

## 配置

- `ImplementationConfig.supported_video_resolutions` 定义前端展示值（`value` / `label`）；各驱动实际下发的参数值由 `VideoResolution` 常量统一维护（`config/unified_config.py`）。
- `ImplementationConfig.default_video_resolution` 定义默认分辨率。
- `UnifiedTaskConfig.power_modifiers` 使用 `PowerModifier(attribute='resolution')` 承载算力倍率。

## 大小写口径

实现方声明的分辨率写法可能与任务修饰符键不同（如用户模块 manifest 声明 `480p`/`720p`，任务 `power_modifiers` 键为 `480P`/`720P`）。平台统一按大小写不敏感处理，语义相同的档位视为同一档：

- `validate_video_resolution`（`utils/video_resolution.py`）：提交值与声明档位仅大小写不同时，归一到实现方声明的写法后落库，不再降级到默认值。
- `get_computing_power`（`config/unified_config.py`）：修饰符取值精确匹配未命中时按小写归并匹配，避免 `480p` 错走 default 倍率而多收算力。
- 实现方管理页（`utils/computing_power.py` 的 `resolution_options_for_driver_key` / `effective_resolution_multipliers`）：档位按大小写不敏感去重，DB 覆盖键归并到已有档位，同一档位只显示一行、倍率不分裂。

## 接口

`/api/ai-app-run` 和 `/api/ai-app-run-image` 接收可选表单字段 `resolution`。

后端处理顺序：

1. 根据用户和任务解析实际使用的 implementation。
2. 通过 implementation 的 `supported_video_resolutions` 校验分辨率。
3. 未传入时使用 implementation 默认分辨率。
4. 非法值降级为默认分辨率并记录日志。
5. 写入 `extra_config.video_resolution`，并作为 `context.resolution` 计算算力。

Seedance 火山驱动优先读取 `extra_config.video_resolution`，兼容旧字段 `extra_config.resolution`，并转换为火山 payload 的 `resolution` 参数。

## 前端

`TaskConfig` 提供：

- `getVideoResolutionOptions(modelKey, implName)`
- `getDefaultVideoResolution(modelKey, implName)`

制作工坊生视频节点会将选择值保存到 `node.data.videoResolution`，工作流重新加载后可恢复。首页和营销智能体仅在当前模型支持分辨率时显示选择器。

`video_workflow.html` 的节点链路：

- 生视频节点实现位于 `web/js/image_to_video_node.js`。节点在视频模型下方显示分辨率选择器，模型或图片模式变化时通过 `TaskConfig.getVideoResolutionOptions()` 重新生成选项；提交文生视频和图生视频时都会把 `node.data.videoResolution` 传给 `generateVideoFromText()` / `generateVideoFromImage()`，最终写入表单字段 `resolution`。
- 分镜节点实现位于 `web/js/shot_frame_node.js`，视频生成提交位于 `web/js/shot_frame_video_generator.js`。分镜节点的选择值保存到 `node.data.videoResolution`，提交时通过 `appendVideoResolutionToForm(form, videoModel, node.data.videoResolution)` 下发。
- 工作流配置延迟加载或重新加载时，`web/js/workflow.js` 会刷新生视频节点和分镜节点的分辨率选项，并在全局算力刷新时把 `context.resolution` 传给 `TaskConfig.getComputingPower()`。
- `getComputingPower()` 未显式传实现方时，依次使用用户偏好、后端标记的生效实现方、默认实现方，最后回退到首个可用实现方，从而应用实现方级分辨率倍率；文生、图生和工作流节点共用此逻辑。

## 退款

退款算力通过任务记录恢复：

- `extra_config.video_resolution` 还原到 `context.resolution`
- `ai_tools.implementation` 还原实际 implementation

旧数据没有 `video_resolution` 或 `implementation=0` 时仍按原有兼容逻辑退款。
