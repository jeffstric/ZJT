# 前端多语言支持

## 支持范围

前端统一语言切换器支持以下 13 种语言：

- 简体中文（`zh-CN`）、English（`en`）、繁體中文（`zh-TW`）
- 日本語（`ja`）、한국어（`ko`）、Español（`es`）、Français（`fr`）、Deutsch（`de`）
- العربية（`ar`）、Русский（`ru`）、Português（`pt-BR`）
- Bahasa Indonesia（`id`）、Tiếng Việt（`vi`）

语言列表集中维护在 `web/i18n/i18n-core.js`，首页、工作流、工作流列表、剧本创作、故事板及故事板列表、营销创作、灵感页和后台共用 `web/i18n/i18n-switcher.js`。选择保存在 localStorage 的 `zjt_locale` 中。

## 词典

每种语言包含 `common`、`index`、`video_workflow`、`workflow_list`、`storyboard`、`marketing_agent`、`marketing_inspiration`、`admin`、`user_settings` 9 个命名空间。新增词条时，以英文词典为结构基准同步所有语言，保留 `{name}`、`{{name}}` 插值以及 HTML、URL 和代码片段。

`user_settings` 覆盖首页用户设置的全部页签：个人资料、服务商偏好、创作偏好、API Token 和内容标识。`settingsText()` 负责带中文回退的动态反馈，`settingsTaskName()` 按任务 key 翻译内置任务名称，`settingsProviderName()` 只翻译已知的内置供应商名称，保留用户自定义名称。统计时长通过 `formatDuration()` 使用当前语言输出。

```text
web/i18n/locales/<locale>/<namespace>.json
```

切换语言会更新 `<html lang>`；阿拉伯语同时设置 `dir="rtl"`，其他语言为 `dir="ltr"`。日期格式化直接使用当前 BCP 47 语言代码。音色选择器优先筛选与界面语言一致的音色，语言名称使用各自的原生名称。

## 页面接入

静态文案使用 `data-i18n`，动态渲染使用 `window.t(key)` 或故事板模块的 `t(key, fallback)`。弹窗、确认框和 Toast 同样必须调用翻译函数，带参数的消息使用 `{value0}` 等占位符。不要在模块加载阶段固化翻译结果；动态文案应在渲染时求值，语言变化后重新渲染。

新增页面应加载：

```html
<script src="/i18n/i18n-core.js"></script>
<script src="/i18n/i18n-dom.js"></script>
<script src="/i18n/i18n-switcher.js"></script>
<link rel="stylesheet" href="/i18n/i18n-switcher.css">
```

随后初始化当前页面命名空间，并调用 `ZJTi18nSwitcher.render(target)` 挂载切换器。切换器只重载当前页面已初始化的命名空间，避免不同模块的同名键互相覆盖。故事板动态重建页面时继续使用现有单例挂载方式，避免重复注册事件。剧本创作页顶栏使用 `overflow-x: clip` 保留横向裁剪，同时允许语言菜单纵向溢出，避免选项被顶栏遮挡。管理后台的语言菜单通过逻辑属性与按钮起始边对齐，避免长语言名称被窄侧栏裁剪，并同时适配 LTR 和阿拉伯语 RTL 布局。

## 校验

```bash
npx vitest run web/tests/i18n_core_ready.test.js web/tests/i18n_multilingual.test.js
node --check web/i18n/i18n-core.js
node --check web/i18n/i18n-switcher.js
```

`i18n_multilingual.test.js` 检查所有语言的命名空间、键集合、插值、HTML 标签和 URL，并验证阿拉伯语 RTL 切换。
