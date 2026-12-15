# script_writer 对话白点刷屏与选项不可点 —— SSE 回调作用域回归修复

## 现象

用户在 `script_writer.html` 与智能体对话时，聊天区左侧不断出现白色小圆角块（"小白点"），
持续堆积铺满聊天区；`ask_user` 提问选项卡片被不断顶走/挤出可视区，用户无法点击选项。

## 根因

回归由提交 `58e459fb`（2026-09-11，P0 安全审计：统一鉴权与属主校验）引入。

该提交将前端裸 `EventSource` 替换为 `SSEClient.createEventStream`（fetch 流，可携带
Authorization 头）。重构 `web/js/script_writer.js` 首次发送路径时，把原本位于流外、
每次发送只执行一次的初始化代码（`addMessage('assistant', '')` 气泡容器、`fullText` 重置、
`startTime`）误留在了 `onMessage` 回调体内。

`SSEClient`（`web/js/sse_client.js`）对**每一条** SSE 事件都调用 `onMessage`，而
`/api/task/{id}/stream` 在一次任务中会推送大量非文本事件：

| 事件 | 频率 |
| --- | --- |
| `connected` | 连接建立时 1 条 |
| `heartbeat` | 流空闲时每 9 秒 1 条（`api/script_writer.py` stream 端点） |
| `progress` | PM 主循环每次迭代 1 条，上限 50 轮（`script_writer_core/agents/pm_agent.py`） |
| `tool_call` | 每次工具调用 1 条 |

因此每条事件都会新建一个**空白** assistant 气泡（`.assistant-message .message-content`
白底圆角 + padding，无内容时即为约 38x30px 的白色小块），且 `addMessage` 内部的
`scrollToBottom()` 不断把视口拉向堆积区，选项卡片被顶走——即"白点 + 无法点击选项"。

### 为什么之前没有

`58e459fb` 之前权限装饰器为空实现（`be8e30b8`），SSE 端点实际零鉴权，原生
`EventSource` 可直连；旧代码结构为：

```javascript
const eventSource = new EventSource(url);
const messageDiv = addMessage('assistant', '');  // 流外，每次发送仅 1 次
eventSource.onmessage = (event) => { ... };      // 回调内不创建气泡
```

一条回复只建 1 个气泡，所有 message 事件向同一气泡累加，无白点。`58e459fb` 将
`eventSource.onmessage = (event) => {` 替换为 `onMessage: async (data) => {` 时，
回调边界划分失误，上述初始化代码被划入回调体内，语义从"每次发送 1 次"变为
"每条事件 1 次"。

## 修复内容

### web/js/script_writer.js

1. 首次发送路径：`messageDiv`/`contentDiv`/`fullText`/`startTime` 移回
   `createEventStream` 调用之前（恢复"整次任务一个气泡容器"语义）。顺带修复了
   `startTime` 被卷入回调导致状态栏"AI 正在回复... (等待了 Xs)"恒为 0.0s 的问题。
2. `reconnectSSE` 重连路径：message 分支增加 `!contentDiv` 判空——首连尚未收到任何
   message 就断线时，旧实现会对 `undefined.innerHTML` 赋值抛 TypeError。

### web/js/marketing_agent.js（同一提交的孪生回归）

`handleStream` 中 `fullContent`/`msgUid`/`streamSettled`/`streamTimeoutId` 等流式状态
及 `settleStream`/`ensurePlaceholder`/`findMsgByIdx` 辅助函数同样被误卷入 `onMessage`
回调体内：

- 状态变量每条事件被重置（流式内容无法跨事件累加，每条 message 事件新建占位气泡）；
- 平级的 `onError` 回调与外层超时 `setTimeout` 引用这些变量时触发 ReferenceError，
  网络错误/超时的清理与 reject 逻辑失效。

修复：将上述声明整体移回 `createEventStream` 调用之前（Promise 构造器作用域）。

> **后续变更（2026-12-02）**：上文"每条 message 事件新建占位气泡"如今是 `handleStream` 的
> **有意行为**——每个 SSE `message` 事件是一条完整的 assistant 消息，按事件独立成气泡
> （不再 `fullContent +=` 累加），缘由见 `docs/marketing_agent.md`「去重与续传」。
> 该回归的危害始终是**状态声明的位置**（卷入回调体后每条事件被重置、`onError` / 超时
> 清理引用不到变量触发 ReferenceError），而非分条本身；声明仍须位于
> `createEventStream` 之前，`tests/js/test_sse_stream_state_scope.js` 的静态断言不变。

## 后续修复：用户上滑阅读时保持视野（2026-12-10）

`script_writer.js` 的 `scrollToBottom()` 原先无条件执行 `scrollTop = scrollHeight`，导致 SSE 流式消息、重连消息、工具状态和提示通知把正在查看历史的用户强制拉到底部。

现改为与营销智能体一致的贴底跟随策略：

- 距离底部不超过 `100px` 时视为正在跟随，新内容到达后继续滚底。
- 距离底部超过 `100px` 时视为用户正在阅读历史，新内容只追加或更新 DOM，不修改 `scrollTop`。
- 是否在底部必须在 DOM 增高前采样，通过 `scrollToBottom({ shouldStick })` 传给更新后的滚动调用，避免新增内容把距离顶大后误判为用户已上滑。
- 首连和 `reconnectSSE` 的流式更新、`addMessage`、系统消息、输入状态、工具调用状态及成功/错误/提示通知均遵守该规则。
- 用户主动发送消息仍通过 `force` 强制滚底；原本贴底的助手消息继续自动跟随。

对应回归测试为 `web/tests/script_writer_chat_scroll.test.js`，直接提取并执行生产源码中的滚动函数和 `addMessage`，覆盖上滑保持、贴底跟随、DOM 更新前采样、用户发送强制滚底以及首连/重连接线：

```bash
npx vitest run web/tests/script_writer_chat_scroll.test.js
```

## 后续功能：上滑阅读时有新内容，亮起向下箭头（2026-12-15）

上一节让新内容不再抢视野，副作用是用户可能察觉不到下方已经有新回复。现在在输入区顶边正中加一个持续向下浮动的箭头（`#chat-new-content-btn`），专门提示「下方有新内容」。

显示规则（判定点唯一：`scrollToBottom()` 的「不贴底」分支）：

- 所有往聊天区追加内容的路径（流式分片、`addMessage`、系统消息、输入中/工具状态、提示条）都汇聚到 `scrollToBottom()`，只要本次判定为「不贴底」就亮箭头，调用点无需各自处理。
- 只是上滑、没有新内容到达时不亮；箭头亮着期间仍未贴底的滚动事件也不会误撤。
- 撤掉箭头的三种情形：点击箭头（`scrollToBottom({ force: true })` 强制回底）、用户自行滚回底部（`#chat-messages` 的 `scroll` 事件里贴底即撤）、用户主动发送消息（强制滚底）。
- 流式分片连续到达时反复调用 `classList.toggle(cls, true)`，类已存在时不会触发样式重算。

实现位置：

| 内容 | 位置 |
| --- | --- |
| 按钮标记（含 `data-i18n="chat_new_content:title,aria-label"`） | `web/script_writer.html` 的 `.input-section` 首子元素 |
| 定位（跨在输入区顶边）、显隐过渡、`chatNewContentArrowBob` 浮动动画 | `web/css/script_writer.css` 的 `.chat-new-content-btn` |
| 亮/撤逻辑与监听挂载（`initNewContentHint()`） | `web/js/script_writer.js` 滚动函数区 |
| 中英文文案 `chat_new_content` | `web/i18n/locales/{zh-CN,en}/index.json` |

注意事项：

- 浮动动画加在按钮内部的 `svg` 上，按钮本体的 `transform` 只负责 `translate(-50%, -50%)` 定位，两者互不覆盖。
- 开启系统「减少动态效果」（`prefers-reduced-motion: reduce`）时关闭浮动，箭头保持静止。
- 回归用例在同一测试文件的 `script_writer 聊天区「下方有新内容」箭头` 分组内，含静态接线断言（按钮位于输入区内、样式与文案齐备、初始化时挂监听）。

## 防回归测试

`tests/js/test_sse_stream_state_scope.js`（node 直接运行，静态断言风格）：

- script_writer.js：`const messageDiv = addMessage('assistant', '')` 必须位于
  `SSEClient.createEventStream` 调用之前且相邻（同一函数内）；
- script_writer.js：重连路径必须存在 `!contentDiv || needsNewMessageDiv` 判空；
- marketing_agent.js：全部流式状态声明与辅助函数必须位于 `createEventStream` 之前。

```bash
node tests/js/test_sse_stream_state_scope.js
```

## 经验

把 `X.onmessage = (event) => {` 机械替换为回调风格 `onMessage: async (data) => {` 时，
必须核对新回调的**边界**：位于旧回调赋值语句之前的初始化代码属于"流外"，不可随之
卷入回调体。凡是 SSE 流会推送多种事件类型的端点，回调体内只应包含"对事件的处理"，
不应包含"每轮对话仅需一次"的状态初始化。
