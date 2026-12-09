# 前端静态资源版本号（`?v=`）

> 统一说明 HTML 中静态资源（js / css）引用如何携带版本号，以及 `__VERSION__` 占位符的替换机制。

## 背景

前端各类 `js` / `css` 引用希望带上版本号，以便发版后强制浏览器刷新缓存。HTML 模板中常见的写法：

```html
<script src="/i18n/i18n-core.js?v=__VERSION__"></script>
<link rel="stylesheet" href="/i18n/i18n-switcher.css?v=__VERSION__" />
```

其中的 `__VERSION__` 是**占位符**，必须由后端在返回 HTML 时替换为真实版本号，而不是原样输出字符串。

## 版本号来源

- 版本号统一定义在项目根目录的 [`pyproject.toml`](../pyproject.toml) 中：
  ```toml
  [project]
  version = "1.9.2"
  ```
- 读取入口：[`config/version.py::get_app_version()`](../config/version.py)，带缓存，返回形如 `1.9.2` 的真实版本字符串。
- `server.py` 启动时通过 `STATIC_VERSION = get_app_version()` 获取该值，供 HTML 处理逻辑使用。

> 历史问题：早期 `server.py` 自行读取 `pyproject.toml` 并生成 MD5 hash 作为版本号，导致 URL 中出现的是 hash 而非真实版本号，且开发模式下 `__VERSION__` 不会被替换、原样泄露。已修正为直接使用真实版本号。

## 替换机制

HTML 由 [`server.py::_get_processed_html()`](../server.py) 统一处理后返回。所有 HTML 路由（`/video-workflow`、`/video-workflow-list`、`/marketing-agent`、`/index` 等，以及 SPA 兜底路由）都会经过该函数。处理步骤：

1. **无条件替换 `__VERSION__` 占位符**
   无论是否开启 `cache_bust`，都会执行：
   ```python
   if "__VERSION__" in content:
       content = content.replace("__VERSION__", STATIC_VERSION)
   ```
   保证开发模式（`cache_bust.enabled: false`）下也不会泄露 `?v=__VERSION__` 这种占位字符串。

2. **cache_bust 开启时的自动版本化**（生产模式 `cache_bust.enabled: true`）
   - 对所有本地 `/js/`、`/css/`、`/i18n/` 开头的 `js`/`css` 引用自动追加 `?v={STATIC_VERSION}`（已有 `?v=` 参数会先移除再统一添加，避免重复）。
   - 在版本号后追加**文件内容指纹**（mtime 变化时按 md5 前 8 位重算，见 `server.py::_static_file_fingerprint`）：版本号整个版本周期不变时，文件内容一变 URL 也变，浏览器自动拉新，不再依赖手动改版本号/强刷。
   - 注入 `window.__STATIC_VERSION`，供 JS 动态 `fetch`（如 i18n `locales/*.json`）做缓存失效。

两种模式最终都把 i18n 等显式写出的 `?v=__VERSION__` 解析为真实版本号，例如：

```
/i18n/i18n-core.js?v=__VERSION__   →   /i18n/i18n-core.js?v=1.9.2
```

## cache_bust 配置

| 环境 | 配置 | 行为 |
|------|------|------|
| 开发 `config_dev.yml` | `frontend.cache_bust.enabled: false` | 不自动版本化其余资源，对静态资源返回 `no-store` 头；仅替换 `__VERSION__` 占位符 |
| 生产 `config_prod.base.yaml` | `frontend.cache_bust.enabled: true` | HTML 引用加 `?v=<version>.<file-hash>` 指纹；裸 URL（ES 模块相对导入）返回 `Cache-Control: no-cache` + ETag 304 协商 |

## ES 模块裸 URL 的协商缓存（2026-11-30 修复）

HTML 入口脚本经指纹替换后带 `?v=` 参数，但 ES 模块内部的**相对导入**（`import './state.js'`）
是裸 URL，不经过 HTML 处理，浏览器按启发式缓存。部署新代码后若旧模块仍在缓存中，会与
新入口拼成**新旧混搭的模块图**，实例化失败（import 的导出不匹配）——表现为页面永久停在
"正在打开故事板…"：无任何 Console 报错、无 API 请求（`main()` 从未执行）、主线程空闲。

修复（`server.py::serve_spa`）：`cache_bust` 开启时，对**不带 `?v=` 参数**的裸 URL
js/css/json 响应：

- `Cache-Control: no-cache`（每次使用必须校验，不再启发式缓存）；
- 按 Starlette 同款算法生成 ETag（`md5(mtime-size)`），命中 `If-None-Match` 时回 **304**，
  未变更时每次加载仅多一次 ~1ms 的协商往返；带 `?v=` 指纹的引用不受影响。

回归测试：[`tests/api/test_static_cache_headers.py`](../tests/api/test_static_cache_headers.py)。
排查此类问题的快捷探针：Console 执行
`performance.getEntriesByType('resource').filter(r => r.name.includes('/api/'))`——
若为空说明 `main()` 未启动，优先怀疑模块图实例化失败（缓存混搭）。

## 发版缓存失效

更新 `pyproject.toml` 中的 `version` 后，重启服务即可让所有带版本号的 URL 变化，浏览器缓存随之失效。

## 注意事项

- `__VERSION__` 仅作为版本占位符使用，不要用于其它含义。
- 新增前端静态资源引用时，本地资源（`/js/`、`/css/`、`/i18n/`）无需手写版本号；如需显式指定，使用 `?v=__VERSION__` 占位符，由后端统一替换。
- 真实版本号统一通过 `config/version.py::get_app_version()` 获取，避免在多处重复解析 `pyproject.toml`。
- ⚠️ **禁止用动态 `import('./xxx.js')` 引用入口模块**：HTML 入口（如 `bootstrap.js?v=2.0.0`）带版本号，而 ES 模块内部的 `import './xxx.js'` 会按 URL 规范解析为**不带版本号**的 URL（`xxx.js`）。两者被浏览器视为**两个不同的模块**，分别求值，导致模块顶层副作用（如 `main()` 调用）被执行两次，引发难以排查的状态重置类 BUG。若某模块需要被「入口」反向调用（存在循环依赖），应通过共享模块（如 `state.js`）注册回调的方式解耦，而不是动态 import 入口模块。参见 storyboard 比例门禁「选择尺寸后立即又弹出默认值弹框」BUG 的修复（`bootstrap.js` / `events.js`）。
