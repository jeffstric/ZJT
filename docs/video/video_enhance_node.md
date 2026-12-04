# 视频高清修复节点

## 概述

「视频高清修复」已从 AI 工具页接入视频工作流画布，位于「+ → 视频」分组。节点复用 AI 工具的
`POST /api/video-enhance` 与 RunningHub 修复链路，不新增后端接口或数据表。

## 连接与产物

```
视频节点（已上传成片） → 视频高清修复节点 → 新视频节点（修复结果）
```

- 输入：一个 `video` 节点；视频必须已上传到服务端，不能是仍在上传的 `blob:` 地址或尚未出片的生成中节点。正确连线方向为「视频输出 → 修复节点输入」；若已有反向的「修复节点输出 → 视频」连线，提交时也会识别并自动纠正方向（已生成的结果节点除外）。
- 输出：提交成功后自动创建并连接一个新的视频节点，`project_id` 绑定高清修复任务。
- 生成状态：节点通过既有 `pollVideoStatus` 轮询 `/api/get-status/{project_id}`；成功后把成片 URL、预览和下载能力回填到结果视频节点。
- 工作流保存：输入地址、时长回退档、参数、任务 ID、结果节点 ID、状态均随工作流持久化。刷新后若任务未完成，会按 `lastProjectId + resultNodeId` 恢复轮询；提交在途但未拿到任务 ID 的记录会归一为可重新提交状态，避免按钮永久禁用。

## 时长与算力

- 支持 **4–15 秒**，与后端 `_snap_duration_to_enhance_tier` 同口径：读取源视频时长后向上取整，低于 4 秒按 4 秒档，超过 15 秒禁止提交并提示先截取。
- 下拉档位只在服务端 ffprobe 探测失败时作为 `duration_seconds` 回退；探测成功时以后端实际探测档位和计费为准。
- 算力优先读取 `TaskConfig.getComputingPower('video_enhance', tier)`，配置未加载时使用与后端一致的兜底表。

## 修复参数

- 从 `GET /api/system/task-configs` 的 `video_enhance.params_schema` 动态生成表单。
- 当前开放 `max_resolution`（720P/1080P/1440P/1920P）；提交时以 `params` JSON 字符串传给后端，由后端再次校验。
- schema 为空或加载失败时不显示参数区，按驱动默认值提交。

## 权限与失败处理

- 接口沿用 `@require_permission("video:enhance")`，无权限时按后端 403/错误信息提示。
- 提交失败展示后端 `detail/message`；任务失败把原因写入结果视频节点状态和 `lastError`。
- 算力预扣、失败退费、内容审核原因透出均沿用 AI 工具既有链路，详见
  [../backend/video_enhance_runninghub_v2.md](../backend/video_enhance_runninghub_v2.md)。

## 相关文件

- `web/js/video_enhance_node.js`：节点 UI、连接、提交、轮询与重载恢复
- `web/css/video_enhance_node.css`：节点按钮与错误提示样式
- `web/video_workflow.html`：菜单项、脚本和样式引入
- `web/js/events.js` / `web/js/video_node.js`：菜单创建与输出连接白名单
- `web/js/node_asset_panel.js`：节点管理面板元数据与视频缩略图
- `web/tests/video_enhance_node.test.js`：时长吸附、URL 校验和接线回归测试
