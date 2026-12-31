# 贡献指南

[English](CONTRIBUTING_EN.md) | 中文

感谢你关注智剧通（ZJT）！报告 Bug、改进文档、补充翻译、提交代码，都是对社区的帮助。本指南说明如何搭建开发环境、遵循项目规范并提交贡献。

## 行为准则

参与本项目即表示你同意遵守[行为准则](CODE_OF_CONDUCT.md)（[中文对照稿](CODE_OF_CONDUCT_ZH.md)）。

## 我可以如何参与

| 你想做的事 | 怎么做 |
|---|---|
| 报告 Bug | 按 [Bug 模板](https://github.com/jeffstric/ZJT/issues/new?template=bug_report.yml)提 Issue |
| 提出新功能或改进 | 按[功能请求模板](https://github.com/jeffstric/ZJT/issues/new?template=feature_request.yml)提 Issue |
| 修正文档错漏、补充翻译 | 直接提 PR |
| 修复 Bug、小范围改进 | 直接提 PR |
| 实现新功能 | **先提 Issue 讨论**，维护者确认后再动手 |
| 接入新的 LLM 模型或视频生成驱动 | 按下方[扩展教程](#扩展教程)操作，然后提 PR |
| 报告安全漏洞 | 按[安全策略](SECURITY.md)**私下报告**，不要公开提 Issue |

**提 Issue 之前**：先搜索是否已有相同 Issue；使用模板并尽量填写完整；日志和截图里请抹掉 `api_key`、`auth_token` 等凭据。

**以下情况请先开 Issue**，等维护者回复认领后再写代码，避免白做：新功能、数据库结构变更、对外接口或配置格式的变更、架构调整、引入新的第三方依赖。

## 开发环境搭建

### 环境要求

| 依赖 | 版本 | 说明 |
|---|---|---|
| Python | 3.10 | `pyproject.toml` 锁定 `==3.10.*` |
| MySQL | 8.0 | |
| uv | 任意近期版本 | 可选；也可以直接用 pip |
| FFmpeg | — | 音视频处理；路径可在配置项 `bin.ffmpeg` 中指定 |
| Node.js | 20 | 仅运行前端测试（vitest）时需要 |

`web/` 目录是纯静态文件（HTML / CSS / JS），**不需要构建**，改完刷新浏览器即可。根目录的 `package.json` 只服务于前端测试。

### 1. 克隆仓库

```bash
git clone https://github.com/jeffstric/ZJT.git
cd ZJT
```

### 2. 创建虚拟环境并安装依赖

```bash
uv venv --python 3.10                 # 或：python3.10 -m venv .venv
source .venv/bin/activate             # Windows：.venv\Scripts\activate
uv pip install -r requirements.txt    # 或：pip install -r requirements.txt
```

> **注意**：`pyproject.toml` 没有声明运行时依赖，单独执行 `uv sync` 只会安装 dev 组的 pyarmor，**装不上 FastAPI 等运行时依赖**。请务必安装 `requirements.txt`。
>
> `uv venv` 创建的环境自带忽略规则；如果你用的是 `python -m venv`，请注意仓库的 `.gitignore` 并没有忽略 `.venv/`，不要把它提交上来。

### 3. 准备数据库

本项目的测试和开发都需要 MySQL 8.0。创建一个空库后导入基线：

```bash
mysql -u root -p -e "CREATE DATABASE zjt_dev DEFAULT CHARSET utf8mb4;"
mysql -u root -p zjt_dev < model/sql/baseline.sql
```

基线自带迁移版本标记，之后的迁移会在服务启动时自动执行（配置项 `alembic.auto_migrate`，默认开启）。

### 4. 准备配置文件

```bash
cp config.example.yml config_dev.yml   # Windows：copy config.example.yml config_dev.yml
```

编辑 `config_dev.yml`，至少填写 `database.*`（地址、端口、用户名、密码、库名）。其余配置项有默认值，需要调用大模型、生图、生视频服务时再逐项填写。各配置项含义见[开发者指南](docs/README.md#配置说明)。

`config_*.yml` 被 `.gitignore` 忽略，本地配置不会误提交。

### 5. 启动

```bash
export comfyui_env=dev                 # Windows PowerShell：$env:comfyui_env = "dev"
python scripts/running/run_dev.py
```

启动脚本会先执行数据库迁移，再拉起定时任务进程和 Web 进程。浏览器打开 <http://localhost:9003>（端口以配置项 `server.port` 为准）。

Windows 也可以直接双击 `start.bat` 一键启动，详见 [Windows 启动开发说明](docs/Windows启动开发说明.md)。

## 项目结构

| 路径 | 内容 |
|---|---|
| `server.py` | FastAPI 应用入口 |
| `api/` | HTTP 接口（路由） |
| `services/` | 业务服务 |
| `script_writer_core/` | 剧本创作核心：智能体编排、MCP 工具 |
| `llm/` | 大模型接入 |
| `task/` | 后台任务与定时任务 |
| `module_runtime/` | 实现方模块的运行时与进程监管 |
| `tools/`、`agents/` | 智能体工具与技能加载 |
| `model/` | ORM 模型；`model/sql/` 存放建库基线 |
| `alembic/` | 数据库迁移脚本 |
| `config/` | 配置读取与常量 |
| `web/` | 前端静态文件 |
| `tests/` | 测试 |
| `scripts/` | 启动、测试、lint、打包脚本 |
| `docker/` | Docker 部署 |
| `auto_test/` | 端到端测试（Playwright） |
| `docs/` | 项目文档，总索引见 [docs/doc_index.md](docs/doc_index.md) |

## 开发规范

以下规范大部分由 CI 自动检查（见[提交前自检](#提交前自检)）。根目录的 `AGENTS.md` 是这些规范的机器可读版本。

### 异步与阻塞

- Web 接口（非定时任务）内部使用的函数必须是非阻塞的。不要在 `async` 函数里调用同步阻塞函数（如 `requests`），否则会阻塞整个事件循环。

### 超时

- 所有 `concurrent.futures.Future.result()` 调用必须显式传 `timeout=`，禁止无超时等待；超时常量统一放在 `config/constant.py`。
- `ProcessPoolExecutor` / `ThreadPoolExecutor` 提交后必须在 future 上包超时保护。
- 用 `ThreadPoolExecutor.submit(asyncio.run, coro)` 跨事件循环包装时，必须使用模块级的长生命周期 executor，**不要用 `with` 上下文管理器**（退出时的 `shutdown(wait=True)` 会让 `.result(timeout=)` 假超时）。
- 用 `asyncio.wait_for(coro, timeout=)` 包装时，被包装的 coroutine 必须用 `try/finally` 清理临时文件等资源。

### import 位置

- `import` 一律写在模块顶部。不要在函数体内 import 该函数更早位置已经引用的名字（尤其是 `asyncio`）：Python 会把它变成整个函数的局部变量，触发 `UnboundLocalError`，还可能遮蔽原始异常。

### 数据库与迁移

- 表名使用 snake_case（如 `user_token`），时间字段统一命名为 `create_at` / `update_at`。
- 新建或修改表结构时，用 `python scripts/new_migration.py <描述>` 生成迁移脚本，命名为 `no_<N>_<YYYYMMDD>_<描述>.py`；`N` 不得重复，且必须挂在当前唯一的 head 上（任何时刻只允许一个 head）。
- 同步更新 `model/` 下对应模型文件末尾的 SQL 内容。
- 禁止对已有数据的库执行 `alembic stamp`（只写版本号、不执行迁移，数据迁移会静默丢失）。
- `ai_tools` 表的状态写入必须走 `transition_status` / CAS，不要直接 `update(status=...)`。
- `reference_images` 字段在文件仓与数据库之间桥接写入时必须做条目级合并，不要整字段覆盖。

迁移的完整说明见[数据库迁移指南](docs/database_migration.md)。

### 常量

- 常量集中在 `config/constant.py` 与 `config/unified_config.py`；功能专属的常量可以独立成 `config/<功能>_constants.py`（仓库中已有先例）。不要把魔法数字散落在业务代码里。

### 跨平台

- 代码需要同时在 Windows / Linux / macOS 上运行：路径用 `os.path` 或 `pathlib` 拼接，不要硬编码分隔符；读写文件显式指定 `encoding="utf-8"`。
- `alembic.ini` 必须保持纯 ASCII（中文 Windows 默认用 GBK 读取，会报错）。
- Windows 终端出现中文乱码时，设置环境变量 `PYTHONUTF8=1`。

### 接口签名

- `execute_tool` 是鸭子类型接口，运行期有多个实现者且没有共同基类。给它的任一调用点新增关键字参数时，必须同步更新所有实现者（包括测试里的 fake），否则只会在运行期抛 `TypeError`。

### 前端

- LLM 输出、用户输入、历史消息等不可信文本渲染为 HTML 时，必须走 `window.secureRenderMarkdown`（或 `window.secureSanitize`）。
- HTML 转义统一使用 `web/js/escape.js` 的 `window.escapeHtml` / `window.escapeHtmlAttr`，不要新增本地副本。
- 禁止把 `auth_token` 拼进 URL，认证一律走 Authorization 头。
- `web/video_workflow.html` 的 CSS / JS 尽量独立成文件；新增节点类型要保证工作流保存后重新加载能够复原。

### 文档同步

- 功能改动请同步更新 `docs/` 下对应模块的文档。

### 企业版红线

- 本仓库是社区版。`enterprise/` 目录属于独立的商业仓库，它的任何内容都**绝不能**提交到本仓库。CI 会检查工作树和完整提交历史，一旦出现即失败。相关条款见 [LICENSE](LICENSE) 第 1(c) 条。

### 提交信息

使用 Conventional Commits 格式 `type(scope): 描述`，中英文均可：

```
fix(storyboard): 修复分镜缩略图不刷新
docs: 补充部署说明
```

常用 type：`feat`、`fix`、`docs`、`refactor`、`test`、`chore`、`ci`、`revert`。

## 测试

### 准备测试配置

单元测试只认 `config_unit.yml`，并且强制使用独立的测试库：

```bash
cp config_unit.base.yml config_unit.yml
```

编辑 `config_unit.yml`，填写测试库连接。**库名必须以 `_test` 或 `_unittest` 结尾**，否则测试会直接报错。也可以用环境变量 `TEST_DB_HOST` / `TEST_DB_PORT` / `TEST_DB_USER` / `TEST_DB_PASSWORD` / `TEST_DB_NAME` 覆盖。

### 运行测试

```bash
# 全量单测：每个测试模块在独立子进程中运行，较慢但互不干扰
export comfyui_env=unit                # Windows PowerShell：$env:comfyui_env = "unit"
python scripts/testing/run_unit_tests.py

# 只跑某一类（--services-only、--task-only、--llm-only、--drivers-only 等）
python scripts/testing/run_unit_tests.py --services-only

# 日常迭代：用 pytest 跑子集
python -m pytest tests/services/test_xxx.py -q

# 前端测试
npm ci
npm run test                           # 匹配 web/**/*.test.js
npx vitest run web/tests/xxx.test.js   # 单个文件
```

`tests/js/*.js` 是独立的 node 断言脚本，用 `node tests/js/test_xxx.js` 逐个运行。端到端测试见 [docs/e2e_testing.md](docs/e2e_testing.md)。

### 两个必须知道的事实

- **仓库里有一批历史遗留的失败用例**，与你的改动无关。不要因为「全量跑完有失败」就认为是自己改坏了，也不要因此忽略新增的失败。判定方法：在改动前的提交上跑一遍，在改动后再跑一遍，对比两份失败清单，只有**新增**的失败才需要处理。
- **不要同时启动多个测试进程**。测试共享同一个测试库和进程级全局状态，并发会互相污染。

## 提交前自检

在仓库根目录运行（与 CI 等价，脚本均为零依赖的纯 Python）：

```bash
python scripts/lint_blocking_calls.py --allow-file scripts/lint_blocking_calls_allowlist.txt
python scripts/lint_migration_names.py
python scripts/lint_ai_tool_status_cas.py
python scripts/lint_tool_executor_signature.py --allow-file scripts/lint_tool_executor_signature_allowlist.txt
python scripts/lint_reference_images_overwrite.py --allow-file scripts/lint_reference_images_overwrite_allowlist.txt
python scripts/lint_commercial_leak.py --allow-file scripts/lint_commercial_leak_allowlist.txt
python scripts/lint_storyboard_render.py    # 改动 web/js/storyboard/ 时
python scripts/lint_frontend_xss.py         # 改动前端时；该脚本目前未接入 CI，请务必手动运行
```

## 提交 Pull Request

1. Fork 仓库并克隆到本地。
2. 从 `main` 创建分支，建议命名为 `fix/…`、`feat/…` 或 `docs/…`。
3. 完成修改，补上测试，跑通上面的自检。
4. 提交并推送到你的 Fork。
5. 向本仓库的 `main` 分支发起 PR，按模板填写：改了什么、为什么改、关联的 Issue（用 `Closes #编号`）、跑了哪些测试。

CI 会自动运行 lint。评审通过后 PR 会合入 `main`，并由维护者同步到内部开发主线。

PR 的一些约定：

- 一个 PR 只做一件事，体积尽量小；新功能请先有达成共识的 Issue。
- Bug 修复请附带能复现问题的测试。
- 如果你的 PR 尚未完成，请在标题前加上 `WIP:`。

## 扩展教程

仓库内置了几个常见扩展场景的分步教程（原本面向 AI 编程助手编写，步骤同样适用于人类贡献者）：

| 场景 | 教程 |
|---|---|
| 接入新的 LLM 供应商或模型 | [.agents/skills/add-llm-model/SKILL.md](.agents/skills/add-llm-model/SKILL.md) |
| 接入新的视频生成驱动 | [.agents/skills/add-video-driver/SKILL.md](.agents/skills/add-video-driver/SKILL.md) |
| 新建或修改数据库表 | [.agents/skills/database-migration/SKILL.md](.agents/skills/database-migration/SKILL.md) |
| 故事板自动化 API / CLI | [.agents/skills/storyboard-agent-api/SKILL.md](.agents/skills/storyboard-agent-api/SKILL.md) |

## 许可

本项目采用修改版 Apache License 2.0，见 [LICENSE](LICENSE)（[中文对照稿](LICENSE_ZH.md)）。你提交的贡献会并入本项目，即表示你同意这些贡献按同一许可授权，并且你有权作出该授权。社区版与企业版的能力差异见[版本差异说明](docs/版本差异说明.md)。
