# i18n 词典未就绪导致裸 key 落库（画布节点文案 / 分镜视频提示词）

> 事故时间：2026-12-23（用户报障，画布 id=72）
> 影响面：画布节点首次渲染出现 `director_stage_title` 等裸 key；分镜视频提示词被写成
> `video_prompt_duration video_prompt_scene …` 并**随自动保存落库**，刷新也不自愈，
> 且该文本会原样发给视频模型。

## 现象

1. 首次打开画布（如 `/video-workflow?id=72&from_world_id=37&auto_load_script=true`），
   导演台节点标题与按钮显示成 `director_stage_title` / `director_stage_empty_hint` /
   `director_stage_open` 等英文 key；**刷新页面后变成中文**。
2. 分镜节点的「视频提示词」显示成 `video_prompt_duration video_prompt_scene
   video_prompt_shot_type video_prompt_description video_prompt_scene_detail`，
   刷新后依旧是 key（且视频生成失败）。

## 根因

i18n 词典是异步加载的，而画布在词典就绪前就开始创建节点：

- `web/video_workflow.html` 末尾内联脚本调用 `ZJTi18n.init(['common','video_workflow'])`，
  内部 `fetch('/i18n/locales/<locale>/<ns>.json')`；而 `web/js/events.js` 的初始化 IIFE
  在脚本解析期就启动，`await initWorldSelector()` 之后直接 `loadWorkflow()` → `restoreWorkflow()`
  → 创建节点。两者是竞态：冷缓存首次访问时词典 fetch 慢于画布数据，节点在词典为空时渲染。
- `web/i18n/i18n-core.js` 的 `t()` 在词典未加载（或缺 key）时**原样返回 key，且不做
  `{value}` 占位符替换**（`if (!messages || Object.keys(messages).length === 0) return key;`）。
  节点 HTML 普遍写成 `window.t ? window.t('key') : '中文默认'`——`window.t` 在 head 里就已
  存在，所以这个三元表达式**永远不会走中文默认分支**。
- 现象 1 刷新后恢复：节点 DOM 每次加载重建，第二次词典已在 HTTP 缓存里，先于画布数据就绪。
- 现象 2 刷新不恢复：`web/js/shot_frame_node.js` 创建分镜节点时用
  `convertVideoPromptToText()` 生成 `data.videoPromptText`，该字段随自动保存落库；
  恢复时 `createShotFrameNodeWithData()` 用落库值覆盖新生成的值，脏文本永久保留，
  还会被 `shot_frame_video_generator.js` 原样当作视频提示词提交。

数据核对（2026-12-23）：画布 72 的 10 个分镜节点 `videoPromptText` 全部是裸 key，
`shotJson` 中原始字段（duration / location_name / shot_type / description / scene_detail）
完好，因此可以无损重新格式化。全库仅画布 72 命中此类脏数据。

## 修复

三层防线，缺一不可：

1. **加载时序（根因）** — `web/i18n/i18n-core.js` 新增就绪态：`init()` / `setLocale()`
   完成后置位，暴露 `isReady()` 与 `whenReady(timeoutMs)`（默认 5s，超时返回 `false`
   不阻塞页面）。`web/js/events.js` 在 `loadWorkflow()` 之前 `await ZJTi18n.whenReady()`，
   保证节点创建时 `t()` 能返回真实文案。
2. **生成期硬兜底（防落库）** — `web/js/nodes.js` 的 `convertVideoPromptToText()` 不再直接
   信任 `window.t`：新 `videoPromptTextT()` 在 `t()` 返回 key 本身时判定为未命中，改用
   内置中文兜底文案并自行替换 `{value}`。**任何情况下都不会把裸 key 写进提示词。**
3. **存量自愈（修数据）** — `nodes.js` 新增 `isRawI18nKeyPromptText()` /
   `healShotFrameVideoPromptText(node)`：整段每一行都是 `video_prompt_*` 裸 key 时，
   用 `shotJson` 重新格式化（用户编辑过的文本不会整段只有 key，不会被误改）。
   `web/js/workflow.js` 的 `loadWorkflow()` 在**去重基线建立之后**遍历分镜节点执行自愈，
   命中则 `markDirty()` + `autoSaveWorkflow({ skipHistory: true })` 把修复结果真正上传。
   顺序很关键：若在基线之前自愈，基线会把自愈结果当成「服务端已确认内容」吸收，
   去重门跳过 PUT，脏数据永远留在库里。

## 验证

- 单测：`web/tests/i18n_core_ready.test.js`（whenReady 在 init 前/后/超时三种时序）、
  `web/tests/shot_frame_video_prompt_i18n.test.js`（词典未加载时的硬兜底、脏数据判定、
  自愈与幂等、用户编辑文本不被改动）。
- 变异验证：把 `videoPromptTextT()` 还原成修复前行为后，兜底与自愈用例失败，
  失败输出与用户截图一致（`video_prompt_duration\nvideo_prompt_s…`）。

## 已知残留（未处理）

- 画布 54 的两个文字转语音节点标题被落库为裸 key `tts_title`（2026-09-14 的旧数据，
  同一根因）。标题是用户可改字段，且 `image` / `script` / `video` 等常见词本身就是词典 key，
  通用「标题像 key 就替换」的自愈存在误改用户标题的风险，故不做自动修复；
  需要时可在节点上手动改标题。

## 排查要点（下次遇到类似现象）

- 页面出现 `xxx_yyy` 形态的英文且刷新后变化/不变化，先确认是「DOM 重建型」还是「落库型」：
  前者看 i18n 就绪时序，后者直接查库（`video_workflow.workflow_data`）。
- `window.t ? window.t(k) : '默认'` 这种写法在词典未加载时等价于 `window.t(k)`，
  兜底分支永远不会执行，落库文本必须自带兜底。
