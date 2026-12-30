# script_writer SSE 断线状态恢复

`web/script_writer.html` 在发送剧本创作消息后，会先创建后台任务，再通过
`/api/task/{task_id}/stream` 监听 SSE 流式响应。

> 底层实现说明：因该端点已启用 Bearer 鉴权而原生 EventSource 无法携带
> Authorization 头，前端已改用 `web/js/sse_client.js`（fetch + ReadableStream）
> 建立流连接；事件语义与断线兜底路径不变（`onError` 回调对应原 `onerror`）。

## 前端状态约定

- 发送开始时，`#send-btn` 会设置 `disabled = true` 并添加 `sending` class。
- 任务正常 `done`、任务返回 `error`、任务最终失败或取消时，必须调用 `resetProcessingState()`。
- `resetProcessingState()` 负责清理 `isProcessing`、`pendingVerificationId`、`pendingVerificationData`，并恢复发送按钮。

## ask_user / human_verification 输入框与发送按钮

AI 通过 `ask_user` 弹出询问选项时，底部 `#message-input` 可能已有用户草稿。提交验证答案的
`submitVerificationAnswer(userInput, { fromInput })` 约定：

- **点击预设选项**：`fromInput=false`，只提交选项文案，**不清空**输入框草稿。
- **从输入框发送**（Enter / 发送按钮）：`fromInput=true`，仅在**提交成功后**清空输入框。
- **提交失败**（业务失败、网络错误等）：始终保留输入框内容，便于用户重试；若仍处于
  `pendingVerificationId` 状态，会恢复发送按钮。

发送按钮状态约定（避免 ask_user 期间按钮长期 `disabled + sending`、半透明像“消失”）：

- 原始 `sendMessage` 发起任务时会禁用发送按钮；收到 `human_verification_required` 后，
  `handleHumanVerification` **必须**立刻 `disabled=false` 并移除 `sending`，以便用户点选项、
  或聚焦输入框后用 Enter / 发送按钮作答。
- `verification_timeout`：调用 `handleVerificationTimeout`——给对应提问卡片加 `.is-expired`、
  `disabled` 选项按钮并展示「提问已超时，选项已失效」；清除 `pendingVerificationId`，将
  `isProcessing=false`，并调用 `restoreSendButtonIdle()` 去掉 `#send-btn.sending` 旋转，
  允许用户重新发消息（超时处理不得清空用户草稿）。超时后点击选项必须直接 return，不得再加
  `sending`。提交 404/410 走同一套置灰 + idle 发送钮兜底。

## SSE 断线兜底

当 SSE `onerror` 触发时，前端会先调用 `/api/task/{task_id}/status` 确认后台任务状态：

- 如果任务已经 `completed`、`failed` 或 `cancelled`，立即调用 `resetProcessingState()`。
- 如果任务仍在运行，前端尝试重连 SSE。
- 如果 `/status` 也失败，说明浏览器已经无法确认后台任务是否存在，通常对应服务重启、端口断开或网络异常。此时前端必须隐藏打字和工具调用提示，调用 `resetProcessingState()`，并显示需要刷新/重试的错误提示，避免发送按钮长期停留在 `sending` 状态。

## 页面刷新后的 ask_user 与活跃任务恢复

复用营销智能体的历史恢复规则，只激活最新一条未回答的 `verification_request`：

- `restorePendingVerificationFromHistory()` 根据 `verification_status` 和后续
  `verification_answer` 判断问题是否已经作答；`approved`、`rejected`、`cancelled`、
  `timeout` 均保持历史只读样式。
- 最新 `pending` 问题复用 `handleHumanVerification()`，渲染真实按钮、绑定选项提交事件并恢复
  `pendingVerificationId`；底部输入框也可提交该问题的自定义答案。
- 历史加载后调用 `recoverActiveTaskStream()`，通过 `/api/session/{session_id}/latest-task`
  恢复 `running`、`pending`、`waiting_human` 任务的 SSE 连接。
- `latest-task` 返回 `task.last_event_id`。重连时将其交给 `SSEClient` 作为
  `Last-Event-ID`，只接收断点之后的新事件，避免页面刷新后重放旧消息；网络重连同样继承当前流的
  最新事件 ID。

历史消息与实时消息的展示规则保持一致：

- 用户气泡通过 `getUserMessageTextForDisplay()` 移除后端注入的 `[用户图片偏好]`、
  `[用户视频偏好]` 和 `[输出语言要求]`，这些内部指令仍保留在数据库和 LLM 上下文中。
- `tool_call` 历史只渲染实际文本，不再额外生成「执行了 N 个操作」「提出了一个问题」气泡；
  实时阶段这些工具指示器本来就会被后续消息隐藏。
- 新 `verification_answer` 统一显示为「我的回答：…」；相同文本的旧 `ask_user` 工具结果不再重复展示，
  没有新回答记录的旧会话仍可从工具结果恢复回答。
- `approved`、`rejected` 或已有 `verification_answer` 的问题卡片添加 `is-answered`，整卡灰化并禁止
  再次作答；实际选中的预设选项添加 `is-selected`，以灰色背景和勾选标记区分于其他选项。实时提交与
  历史恢复共用这一状态约定，自定义回答没有对应预设选项时只灰化卡片。

## 回归测试

```bash
node tests/js/test_script_writer_sse_disconnect_state.js
./node_modules/.bin/vitest run web/tests/script_writer_verification_restore.test.js
python -m pytest tests/api/test_latest_task_owner.py -q
```
