# Contributing Guide

English | [中文](CONTRIBUTING.md)

Thank you for your interest in ZJT (智剧通)! Reporting bugs, improving docs, adding translations, and submitting code all help the community. This guide explains how to set up a development environment, follow project conventions, and submit contributions.

## Code of Conduct

By participating in this project you agree to abide by the [Code of Conduct](CODE_OF_CONDUCT.md) ([Chinese reference](CODE_OF_CONDUCT_ZH.md)).

## Ways to Contribute

| What you want to do | How |
|---|---|
| Report a bug | Open an issue with the [bug report template](https://github.com/jeffstric/ZJT/issues/new?template=bug_report.yml) |
| Propose a feature or improvement | Open an issue with the [feature request template](https://github.com/jeffstric/ZJT/issues/new?template=feature_request.yml) |
| Fix docs or add translations | Open a PR directly |
| Fix a bug or make a small improvement | Open a PR directly |
| Build a new feature | **Open an issue first** and wait for maintainer feedback before writing code |
| Add a new LLM provider/model or video generation driver | Follow the [tutorials](#extension-tutorials) below, then open a PR |
| Report a security vulnerability | Report **privately** per the [Security Policy](SECURITY.md); do not open a public issue |

**Before opening an issue**: search for existing issues first, use the template and fill it in as completely as you can, and redact credentials such as `api_key` and `auth_token` from logs and screenshots.

**Open an issue first** (and wait for a maintainer to confirm) before writing code for any of the following, so your work does not go to waste: new features, database schema changes, changes to public APIs or configuration formats, architectural changes, or adding new third-party dependencies.

## Development Setup

### Requirements

| Dependency | Version | Notes |
|---|---|---|
| Python | 3.10 | `pyproject.toml` pins `==3.10.*` |
| MySQL | 8.0 | |
| uv | any recent version | Optional; plain pip works too |
| FFmpeg | — | Audio/video processing; path is set with the `bin.ffmpeg` config key |
| Node.js | 20 | Only needed for front-end tests (vitest) |

The `web/` directory holds plain static files (HTML / CSS / JS) and **does not need a build step** — just refresh the browser after editing. The top-level `package.json` only serves the front-end tests.

### 1. Clone the repository

```bash
git clone https://github.com/jeffstric/ZJT.git
cd ZJT
```

### 2. Create a virtual environment and install dependencies

```bash
uv venv --python 3.10                 # or: python3.10 -m venv .venv
source .venv/bin/activate             # Windows: .venv\Scripts\activate
uv pip install -r requirements.txt    # or: pip install -r requirements.txt
```

> **Note**: `pyproject.toml` declares no runtime dependencies. Running `uv sync` on its own only installs pyarmor from the dev group and **does not install FastAPI or the other runtime dependencies**. Make sure you install `requirements.txt`.
>
> Environments created by `uv venv` ignore themselves; if you use `python -m venv`, note that the repository's `.gitignore` does **not** ignore `.venv/` — do not commit it.

### 3. Prepare the database

Both development and tests need MySQL 8.0. Create an empty database and import the baseline:

```bash
mysql -u root -p -e "CREATE DATABASE zjt_dev DEFAULT CHARSET utf8mb4;"
mysql -u root -p zjt_dev < model/sql/baseline.sql
```

The baseline already carries a migration version marker; later migrations run automatically when the service starts (`alembic.auto_migrate`, enabled by default).

### 4. Prepare the config file

```bash
cp config.example.yml config_dev.yml   # Windows: copy config.example.yml config_dev.yml
```

Edit `config_dev.yml` and fill in at least `database.*` (host, port, user, password, database name). The remaining keys have defaults; fill them in as you need LLM, image, or video services. See the [developer guide](docs/README.md#配置说明) for what each key means.

`config_*.yml` is ignored by `.gitignore`, so local settings are never committed by accident.

### 5. Run

```bash
export comfyui_env=dev                 # Windows PowerShell: $env:comfyui_env = "dev"
python scripts/running/run_dev.py
```

The launcher runs database migrations first, then starts the scheduler process and the web process. Open <http://localhost:9003> in a browser (the port comes from the `server.port` config key).

On Windows you can also double-click `start.bat` for a one-click start; see the [Windows setup guide](docs/Windows启动开发说明.md).

## Project Layout

| Path | Contents |
|---|---|
| `server.py` | FastAPI application entry point |
| `api/` | HTTP routes |
| `services/` | Business services |
| `script_writer_core/` | Script-writing core: agent orchestration, MCP tools |
| `llm/` | LLM integrations |
| `task/` | Background and scheduled tasks |
| `module_runtime/` | Runtime and process supervision for implementation modules |
| `tools/`, `agents/` | Agent tools and skill loading |
| `model/` | ORM models; `model/sql/` holds the database baseline |
| `alembic/` | Database migrations |
| `config/` | Configuration loading and constants |
| `web/` | Front-end static files |
| `tests/` | Tests |
| `scripts/` | Launch, test, lint, and packaging scripts |
| `docker/` | Docker deployment |
| `auto_test/` | End-to-end tests (Playwright) |
| `docs/` | Project docs; full index at [docs/doc_index.md](docs/doc_index.md) |

## Development Conventions

Most of the conventions below are enforced by CI (see [Pre-submit Checks](#pre-submit-checks)). The top-level `AGENTS.md` is the machine-readable version of these rules.

### Async and blocking

- Functions used inside web endpoints (as opposed to scheduled jobs) must be non-blocking. Never call synchronous blocking functions (such as `requests`) from an `async` function — it blocks the whole event loop.

### Timeouts

- Every `concurrent.futures.Future.result()` call must pass an explicit `timeout=`; waiting without a timeout is forbidden. Timeout constants live in `config/constant.py`.
- After submitting work to a `ProcessPoolExecutor` / `ThreadPoolExecutor`, wrap the future with timeout protection.
- When bridging event loops with `ThreadPoolExecutor.submit(asyncio.run, coro)`, use a module-level, long-lived executor and **never a `with` context manager** (the `shutdown(wait=True)` on exit makes `.result(timeout=)` time out falsely).
- When wrapping with `asyncio.wait_for(coro, timeout=)`, the wrapped coroutine must clean up temporary files and other resources in a `try/finally`.

### Import placement

- Put all `import` statements at the top of the module. Never import, inside a function body, a name that the function already references earlier (especially `asyncio`): Python turns it into a local variable for the whole function, which raises `UnboundLocalError` and can mask the original exception.

### Database and migrations

- Table names use snake_case (for example `user_token`); timestamp columns are named `create_at` / `update_at`.
- When creating or altering a table, generate the migration with `python scripts/new_migration.py <description>`. The file is named `no_<N>_<YYYYMMDD>_<description>.py`; `N` must be unique and the revision must attach to the single current head (only one head is allowed at any time).
- Update the SQL block at the end of the matching model file under `model/`.
- Never run `alembic stamp` on a database that already holds data (it only writes the version number without running the migration, silently skipping data migrations).
- Status writes for the `ai_tools` table must go through `transition_status` / CAS; never call `update(status=...)` directly.
- When bridging writes of the `reference_images` field between the file store and the database, merge entry by entry; never overwrite the whole field.

See the [database migration guide](docs/database_migration.md) for details.

### Constants

- Constants live in `config/constant.py` and `config/unified_config.py`; feature-specific constants may live in their own `config/<feature>_constants.py` (there are existing examples). Do not scatter magic numbers through business code.

### Cross-platform

- Code must run on Windows, Linux, and macOS: build paths with `os.path` or `pathlib` instead of hard-coded separators, and pass `encoding="utf-8"` when reading or writing files.
- `alembic.ini` must stay pure ASCII (Chinese Windows reads it as GBK by default and fails).
- If Chinese text is garbled in a Windows terminal, set the `PYTHONUTF8=1` environment variable.

### Interface signatures

- `execute_tool` is a duck-typed interface with several runtime implementers and no common base class. When adding a keyword argument at any call site, update every implementer at the same time (including fakes in tests); otherwise it fails with a `TypeError` only at runtime.

### Front end

- Untrusted text rendered as HTML — LLM output, user input, message history — must go through `window.secureRenderMarkdown` (or `window.secureSanitize`).
- Use `window.escapeHtml` / `window.escapeHtmlAttr` from `web/js/escape.js` for HTML escaping; do not add local copies.
- Never put `auth_token` in a URL; authentication always goes through the Authorization header.
- Keep the CSS / JS of `web/video_workflow.html` in separate files where possible; a new node type must survive a workflow save-and-reload cycle.

### Documentation

- Update the matching module docs under `docs/` whenever you change functionality.

### Enterprise boundary

- This repository is the Community Edition. The `enterprise/` directory belongs to a separate commercial repository, and **none of its contents may ever be committed here**. CI checks both the working tree and the full commit history and fails if it appears. See Section 1(c) of the [LICENSE](LICENSE).

### Commit messages

Use Conventional Commits, `type(scope): description`, in either Chinese or English:

```
fix(storyboard): refresh shot thumbnails correctly
docs: add deployment notes
```

Common types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`, `revert`.

## Tests

### Prepare the test config

Unit tests only read `config_unit.yml` and force a dedicated test database:

```bash
cp config_unit.base.yml config_unit.yml
```

Edit `config_unit.yml` and fill in the test database connection. **The database name must end with `_test` or `_unittest`**, otherwise the tests fail immediately. You can also override the values with the `TEST_DB_HOST` / `TEST_DB_PORT` / `TEST_DB_USER` / `TEST_DB_PASSWORD` / `TEST_DB_NAME` environment variables.

### Running tests

```bash
# Full unit-test run: each test module runs in its own subprocess — slow, but isolated
export comfyui_env=unit                # Windows PowerShell: $env:comfyui_env = "unit"
python scripts/testing/run_unit_tests.py

# One category only (--services-only, --task-only, --llm-only, --drivers-only, ...)
python scripts/testing/run_unit_tests.py --services-only

# Day-to-day iteration: run a subset with pytest
python -m pytest tests/services/test_xxx.py -q

# Front-end tests
npm ci
npm run test                           # matches web/**/*.test.js
npx vitest run web/tests/xxx.test.js   # a single file
```

`tests/js/*.js` are standalone node assertion scripts; run them one at a time with `node tests/js/test_xxx.js`. For end-to-end tests see [docs/e2e_testing.md](docs/e2e_testing.md).

### Two things you must know

- **The repository has a set of long-standing failing tests** that have nothing to do with your change. Do not assume you broke something just because "the full run has failures", and do not ignore new failures either. The way to tell: run once on the commit before your change, once after, and diff the two failure lists — only failures that are **new** need your attention.
- **Do not run multiple test processes at the same time.** Tests share one test database and process-level global state; concurrent runs contaminate each other.

## Pre-submit Checks

Run these from the repository root (equivalent to CI; every script is dependency-free pure Python):

```bash
python scripts/lint_blocking_calls.py --allow-file scripts/lint_blocking_calls_allowlist.txt
python scripts/lint_migration_names.py
python scripts/lint_ai_tool_status_cas.py
python scripts/lint_tool_executor_signature.py --allow-file scripts/lint_tool_executor_signature_allowlist.txt
python scripts/lint_reference_images_overwrite.py --allow-file scripts/lint_reference_images_overwrite_allowlist.txt
python scripts/lint_commercial_leak.py --allow-file scripts/lint_commercial_leak_allowlist.txt
python scripts/lint_storyboard_render.py    # when touching web/js/storyboard/
python scripts/lint_frontend_xss.py         # when touching the front end; not wired into CI yet, so run it manually
```

## Submitting a Pull Request

1. Fork the repository and clone your fork.
2. Create a branch from `main`, named `fix/…`, `feat/…`, or `docs/…`.
3. Make your changes, add tests, and pass the checks above.
4. Commit and push to your fork.
5. Open a PR against this repository's `main` branch and fill in the template: what changed, why, the related issue (`Closes #number`), and which tests you ran.

CI runs the lints automatically. Once approved, the PR is merged into `main` and synced to the internal development trunk by a maintainer.

A few PR conventions:

- One PR does one thing; keep it small. New features should have an agreed issue first.
- Bug fixes should come with a test that reproduces the problem.
- If your PR is not ready for review, prefix the title with `WIP:`.

## Extension Tutorials

The repository ships step-by-step tutorials for a few common extension scenarios (originally written for AI coding assistants; the steps work just as well for human contributors):

| Scenario | Tutorial |
|---|---|
| Add a new LLM provider or model | [.agents/skills/add-llm-model/SKILL.md](.agents/skills/add-llm-model/SKILL.md) |
| Add a new video generation driver | [.agents/skills/add-video-driver/SKILL.md](.agents/skills/add-video-driver/SKILL.md) |
| Create or alter a database table | [.agents/skills/database-migration/SKILL.md](.agents/skills/database-migration/SKILL.md) |
| Storyboard automation API / CLI | [.agents/skills/storyboard-agent-api/SKILL.md](.agents/skills/storyboard-agent-api/SKILL.md) |

## License

This project is licensed under a modified Apache License 2.0; see [LICENSE](LICENSE) (Chinese reference: [LICENSE_ZH.md](LICENSE_ZH.md)). By submitting a contribution you agree that it is licensed under the same license and that you have the right to grant that license. For the differences between the Community Edition and the Enterprise Edition, see the [edition comparison](docs/版本差异说明.md).
