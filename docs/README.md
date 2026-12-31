# 🛠️ 开发者指南

> 如果你需要修改代码或参与开发，请阅读本文档。
> 想要提交贡献（报 Bug、提 PR、开发规范、测试与自检），请看[贡献指南](../CONTRIBUTING.md)。

## 环境要求

- Python 3.10（`pyproject.toml` 锁定 `==3.10.*`）
- MySQL 8.0.45+
- uv 包管理器（可选，也可直接用 pip）
- FFmpeg（视频处理）

## 安装依赖

```bash
# 方式 1：使用 conda
conda create --name zjt python=3.10
conda activate zjt
pip install -r requirements.txt

# 方式 2：使用 uv（推荐）
uv venv --python 3.10
uv pip install -r requirements.txt
```

> 注意：`pyproject.toml` 未声明运行时依赖，单独执行 `uv sync` 只会安装 dev 组的 pyarmor，装不上 FastAPI 等运行时依赖，请按上面的方式安装 `requirements.txt`。

如使用国内镜像，追加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。

---

## 启动方式

### Windows 批处理启动

**📌 详细说明：[Windows启动开发说明.md](Windows启动开发说明.md)**

```powershell
# 开发环境
$env:comfyui_env="dev"
uv run scripts/launchers/start_windows.py

# 生产环境（默认）
uv run scripts/launchers/start_windows.py
```

或直接双击 `start.bat`（显示日志，适合调试）。

终端用户推荐双击 `点我启动.bat` / `点我启动.exe`。该入口由项目内置 uv
基于 `bin/python`（包内预置；缺失时首次自动下载同版本）创建可迁移的持久化托盘环境，
再用环境中的 `pythonw.exe` 常驻；不依赖系统 Python，也不会把托盘进程
绑定到 uv 的临时 `--with-requirements` 环境。详见
[Windows 启动说明](Windows启动开发说明.md#uv-持久化-launcher-运行机制)。

`scripts/launchers/start_windows.py` 会自动：
1. 检查 Python 和 uv 环境
2. 启动本地 MySQL 服务（首次自动初始化）
3. 执行数据库迁移
4. 启动 Web 服务和定时任务
5. 监控服务状态，异常时自动重启

### Linux/macOS 启动

```bash
# 1. 复制配置文件（首次运行）
cp config.example.yml config_prod.yml

# 2. 修改数据库配置（重要！）
# 编辑 config_prod.yml，修改以下配置项：
#   - database.host: 数据库地址
#   - database.port: 数据库端口（默认 3306）
#   - database.user: 数据库用户名
#   - database.password: 数据库密码
#   - database.name: 数据库名称

# 3. 导入数据库基线（首次运行）
mysql -u root -p your_database < model/sql/baseline.sql

# 4. 启动服务
# 生产环境
python3 scripts/running/run_prod.py

# 或开发环境
python3 scripts/running/run_dev.py
```

### run_prod.py 与 run_dev.py 的区别

| 启动方式 | 配置文件 | 日志级别 | 用途 |
|----------|----------|----------|------|
| `scripts/running/run_prod.py` | `config_prod.yml` | WARNING | 生产环境，日志精简 |
| `scripts/running/run_dev.py` | `config_dev.yml` | DEBUG | 开发环境，日志详细 |

---

## 配置说明

配置文件位于项目根目录：
- `config.yml` - 生产环境配置
- `config_dev.yml` - 开发环境配置
- `config.example.yml` - 配置模板

### 核心配置项

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `server.host` | 服务地址 | `http://localhost:9003` |
| `server.port` | 服务端口 | `9003` |
| `server.is_local` | 是否本地环境 | `true` |
| `database.*` | MySQL 连接配置 | - |

### 外部服务配置

| 配置项 | 说明 |
|--------|------|
| `runninghub.*` | RunningHub 视频生成 API |
| `llm.qwen.*` | 阿里云百炼（通义千问，大模型与生图/生视频共用；base_url 只填基础地址，大模型自动追加 `/compatible-mode/v1`，生图/生视频自动追加 `/api/v1`） |
| `llm.google.*` | Google Gemini |
| `tts.*` | TTS 语音合成服务 |
| `duomi.*` | 多米 API（图生视频） |
| `vidu.*` | Vidu API（视频生成） |

### 功能配置

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `task_queue.max_retry_count` | 任务最大重试次数 | `30` |
| `task_queue.task_expire_days` | 任务过期天数 | `7` |
| `upload.max_image_size_mb` | 生视频参考图片上传大小限制 | `10` MB |
| `upload.max_video_size_mb` | 生视频参考视频上传大小限制 | `50` MB |
| `upload.max_audio_size_mb` | 营销 Agent 音频上传大小限制 | `20` MB |
| `upload.max_video_duration_seconds` | 生视频参考视频/音频总时长的平台级上限 | `30` 秒 |
| `workflow.poll_status_interval` | 工作流状态轮询间隔 | `30` 秒 |
| `alembic.auto_migrate` | 启动时自动迁移 | `true` |
| `edition.mode` | 版本模式 | `community` |

> 上传类配置的**实际生效值** = min(配置值, 安全硬上限)（图片 20MB / 视频 200MB / 音频 50MB，见 `config/constant.py` `MediaUploadSafetyConstants` 与 `utils/media_upload.py` `resolve_upload_limit_mb`）。`/api/system/server-config` 与 `/api/config/upload` 下发的就是生效值，前端提示与后端校验同源；配置非法或 <=0 时回退默认值。

角色参考音频上传后的自动裁剪阈值是常量 `config/constant.py` `CHARACTER_VOICE_MAX_DURATION`（当前 20 秒，非动态配置），经 `/api/system/server-config` 的 `character_voice_max_duration` 下发，画布裁剪提示读下发值。

### 文件存储配置

支持七牛云存储，配置 `file_storage.qiniu.*`：
- `access_key` / `secret_key` - 七牛云密钥
- `bucket_name` - 存储空间名称
- `cdn_domain` - CDN 加速域名

生成下载/公开链接的协议跟随 `server.https.enabled`：开启时生成 `https://` 链接，
否则 `http://`。HTTPS 站点若下发 `http://` 下载链接，浏览器会按混合内容下载
拦截（表现为点击导出/下载后看不到文件），站点启用 HTTPS 后务必同步置位该项。

---

## 数据库迁移

本项目使用 Alembic 进行数据库迁移管理。

**📌 详细说明：[database_migration.md](database_migration.md)**

### 常用命令

```bash
# 查看迁移历史
alembic history

# 查看当前版本
alembic current

# 升级到最新版本
alembic upgrade head

# 回滚一个版本
alembic downgrade -1

# 创建新迁移
alembic revision -m "描述信息"
```

### 初始化新数据库

1. 执行 `model/sql/baseline.sql` 创建基础表
2. 执行 `alembic stamp head` 标记为最新版本

---

## 测试模式

测试模式用于在不调用真实 API 的情况下测试业务流程。

**📌 详细说明：[test_mode_guide.md](test_mode_guide.md)**

```yaml
# config.yml
test_mode:
  enabled: true
  mock_videos:
    image_to_video: "http://example.com/test.mp4"
    text_to_video: "http://example.com/test.mp4"
  mock_images:
    image_edit: "http://example.com/test.png"
    text_to_image: "http://example.com/test.png"
```

---

## Debug 模式

前端 Debug 模式用于查看节点的完整数据结构。

**📌 详细说明：[debug_mode.md](debug_mode.md)**

1. 配置密码：`frontend.debug_password`
2. 点击页面顶部 **Debug** 按钮
3. 节点标题栏出现 🐛 按钮，点击查看控制台输出

---

## 打包工具

### Windows 托盘启动器打包

**📌 详细说明：[scripts/build/README.md](../scripts/build/README.md)**

本项目提供自动化打包工具，用于生成带托盘功能的 Windows 可执行文件：

```bash
# 方法一：使用批处理脚本（推荐）
scripts\build\build.bat

# 方法二：直接运行 Python 脚本
python scripts\build\build_launcher.py
```

打包工具会自动：
- 检查并安装必需的依赖（pystray、PIL、PyInstaller）
- 清理之前的构建文件
- 使用正确的参数打包
- 验证输出文件

**输出文件**：`点我启动.exe` - 包含完整托盘功能的可执行程序

**托盘功能**：
- 系统托盘图标显示启动状态
- 右键菜单（打开浏览器、查看日志、退出）
- 自动打开浏览器
- 单实例检测防止重复启动

---

## 目录结构

```
comfyui_server/
├─ 点我启动.exe               # Windows 托盘启动器（推荐）
├─ start.bat                  # Windows 启动脚本（显示日志）
├─ stop.bat                   # Windows 停止脚本
├─ start.command              # macOS 启动脚本
├─ stop.command               # macOS 停止脚本
├─ scripts/                   # 脚本目录
│  ├─ build/                  # 打包工具目录
│  │  ├─ build_launcher.py    # 主打包脚本
│  │  ├─ build.bat            # 批处理打包脚本
│  │  └─ README.md            # 打包工具说明
│  ├─ launchers/              # 启动器脚本
│  │  ├─ launcher.py          # Windows 托盘启动器源码
│  │  ├─ launcher_mac.py      # macOS 托盘启动器源码
│  │  ├─ start_windows.py     # Windows 启动逻辑
│  │  └─ start_mac.py         # macOS 启动逻辑
│  ├─ running/                # 运行脚本
│  │  ├─ run_prod.py          # 生产环境启动器
│  │  ├─ run_dev.py           # 开发环境启动器
│  │  ├─ run_scheduler.py     # 定时任务启动器
│  │  └─ run_unit_tests.py    # 单元测试启动器
│  ├─ testing/                # 测试脚本
│  │  ├─ run_migrations.sh   # 数据库迁移脚本
│  │  ├─ run_driver_tests.sh  # 驱动测试脚本
│  │  └─ run_tests.sh         # 测试脚本
│  ├─ tools/                  # 工具脚本
│  │  ├─ create_mac_app.sh    # macOS 应用创建脚本
│  │  ├─ create_shortcuts.vbs # Windows 快捷方式创建脚本
│  │  ├─ start_silent.vbs     # Windows 静默启动脚本
│  │  └─ obfuscate.sh         # 混淆脚本
│  └─ startup/                # 启动脚本
│     └─ linux_start_prod.sh  # Linux 生产启动脚本
├─ server.py                  # FastAPI 后端主入口
│
├─ api/                       # API 路由模块
├─ model/                     # 数据模型 & ORM
├─ task/                      # 后台任务（视频、音频、图片）
├─ llm/                       # LLM 集成（百度、阿里、Google）
├─ utils/                     # 工具函数
├─ script_writer_core/        # 剧本创作核心逻辑
├─ config/                    # 配置管理模块
│
├─ web/                       # 前端静态文件
├─ static/                    # 静态资源
├─ templates/                 # Jinja2 模板
│
├─ alembic/                   # 数据库迁移脚本
├─ bin/                       # 二进制工具（MySQL、FFmpeg）
├─ files/                     # 用户上传文件存储
├─ logs/                      # 日志目录
├─ tests/                     # 单元测试
├─ auto_test/                 # 自动化测试
└─ docs/                      # 文档
```

---

## Docker 部署

### 启动服务

```bash
# 进入 docker 目录
cd docker

# 启动所有服务（MySQL + 应用）
docker-compose up -d

# 查看日志
docker-compose logs -f
```

### 常用命令

```bash
# 停止服务
docker-compose down

# 重新构建镜像
docker-compose build

# 进入应用容器
docker-compose exec app bash

# 进入数据库
docker-compose exec mysql mysql -uroot -p3bTgThWP2xeX zjt
```

### 端口

| 服务 | 端口 |
|------|------|
| MySQL | 3306 |
| 应用 | 9003 |

---

## Docker 单元测试

### 方式一：一键脚本（推荐）

```bash
# Windows
scripts\testing\run_docker_tests.bat

# Linux/macOS
./scripts/testing/run_docker_tests.sh
```

脚本会自动：启动测试环境 → 输出测试日志 → 清理测试容器。

### 方式二：手动命令

```bash
# 进入 docker 目录
cd docker

# 启动测试环境（会自动运行测试）
docker-compose -f docker-compose-test.yml up -d

# 查看测试日志
docker-compose -f docker-compose-test.yml logs

# 清理测试环境
docker-compose -f docker-compose-test.yml down -v
```

### GitLab CI 镜像缓存（socket 直连宿主 dockerd）

CI `unit_tests` / `e2e_smoke` job 运行在 `jeffnas1-socket` runner（tag `docker-socket`）上，
build 容器挂载 `/var/run/docker.sock` 直连宿主机 dockerd，不再使用 DinD service。
镜像层缓存持久保留在宿主机 daemon 中，配套机制：

1. **依赖指纹跳过构建**：`unit_tests` 按 `requirements.txt + Dockerfile` 的 sha256 前 16 位
   作为镜像 tag（`TEST_IMAGE_TAG`，镜像名 `zjt_test_image`）。指纹镜像长期驻留宿主机，
   命中 `docker image inspect` 即跳过构建；源码通过 compose 卷 `${HOST_SRC_DIR:-..}:/app`
   挂载进容器运行，纯代码改动零构建。
2. **BuildKit cache mount**：`docker/Dockerfile`、`docker/Dockerfile.e2e` 的 pip/uv 安装层
   挂载 `/root/.cache` 缓存目录，依赖层因 requirements 变化重建时绝大多数 wheel 命中
   本地缓存，仅新增/升级的包走网络。
3. **bind mount 路径翻译**：compose CLI 跑在 build 容器内（源码位于 `/builds/...`），
   宿主 daemon 需要宿主侧绝对路径，CI 注入
   `HOST_SRC_DIR="/srv/gitlab-builds${CI_PROJECT_DIR#/builds}"`
   （依赖 runner 的 `/srv/gitlab-builds:/builds` 固定挂载）；本地 compose 不设置该变量，
   回退原相对路径，行为不变。
4. **并发隔离**：共享宿主 daemon 后，compose 通过 `COMPOSE_PROJECT_NAME`（按
   `CI_JOB_ID`/`CI_PIPELINE_ID` 命名）隔离容器/网络/卷；`docker-compose-test.yml` 已移除
   `container_name` 与 `ports`，容器句柄统一按 `docker compose ps -q <service>` 获取。
5. **镜像治理与逃生通道**：指纹 tag 保留 5 个（排除当前 job 使用的指纹）、e2e 的
   per-pipeline tag 按 pipeline ID 数值降序保留 8 条，防磁盘膨胀；手动流水线带
   `FORCE_REBUILD=1` 时丢弃指纹镜像强制重建；镜像使用前
   `docker run --rm --entrypoint pip <镜像> check` 冒烟验证依赖自洽。
   注意 GC 不能用 `docker images` 默认排序——全缓存构建的新 tag 是旧镜像的 retag，
   `CreatedAt` 不更新，最新 tag 会排到队尾被并发流水线的 GC 误删
   （MR !594 的 pipeline 2028 曾因此 `No such image`）。
6. **镜像源抖动重试**：daocloud 公共代理偶发 `502 Bad Gateway`（HEAD manifests），
   曾把 `e2e_smoke` 的 build 直接打挂且 job 级 retry 不覆盖 `script_failure`，只能
   人工重跑。现 `unit_tests`/`e2e_smoke` 的 `before_script` 预取基础镜像（本地已有
   秒过，缺失时 5 次线性退避重试），`docker compose build` 整体重试 3 次（幂等 +
   层缓存，代价低）。Playwright 预取 tag 与 `docker/Dockerfile.e2e` 的
   `PLAYWRIGHT_BASE_IMAGE` 默认值同步。

旧的 DinD 时代方案（每 job 全新 daemon、`docker save/load` 搬运 664MB 镜像包经 GitLab
cache 中转）已废弃——曾两次出现 20 字节坏包导致全量重建连锁，socket 直连后不再有
搬运式缓存。超时兜底 `timeout: 2 hours` 保留（冷缓存首跑全量构建仍可能 40-70 分钟）。

### MySQL 健康检查预算

CI 每个 job 末尾 `down -v`，MySQL 每次都是全新数据卷完整冷初始化。socket 直连后不再有
DinD overlay2 套 overlay2 的写放大，冷初始化预期 <60s；健康检查预算仍保留约 180s
（`start_period: 30s + interval: 5s × retries: 30`，healthy 后最多 5s 放行），并对测试库追加
`--innodb-flush-log-at-trx-commit=0 --sync-binlog=0 --innodb-doublewrite=0` 减少 fsync
停顿（数据可靠性由每次全新卷保证）。`./mysql/my.cnf` 挂载到 `/etc/mysql/my.cnf` 的
AppArmor 修复依旧保留：容器与宿主共享同一内核，`usr.sbin.mysqld` profile 约束仍在。

---

## 相关文档

| 文档 | 说明 |
|------|------|
| [CONTRIBUTING.md](../CONTRIBUTING.md) | **贡献指南** — 开发规范、测试、提交前自检、提 PR 流程 |
| [doc_index.md](doc_index.md) | **文档中心** — 所有文档总索引（含飞书在线链接） |
| [user_manual.md](user_manual.md) | **用户使用手册**（面向终端用户） |
| [scripts/build/README.md](../scripts/build/README.md) | Windows 托盘启动器打包工具使用指南 |
| [Windows启动开发说明.md](Windows启动开发说明.md) | Windows 启动流程详解 |
| [database_migration.md](database_migration.md) | 数据库迁移指南 |
| [test_mode_guide.md](test_mode_guide.md) | 测试模式使用指南 |
| [ci/ai_code_review.md](ci/ai_code_review.md) | MR 流水线大模型代码审查（vLLM jeffS7/jeffS10，失败不阻塞） |
| [debug_mode.md](debug_mode.md) | Debug 模式说明 |
| [mysql_startup.md](mysql_startup.md) | MySQL 启动说明 |
| [bin_path_config.md](bin_path_config.md) | 二进制路径配置 |
| [常量使用示例.md](常量使用示例.md) | 常量定义与使用 |
| [短信驱动架构说明.md](短信驱动架构说明.md) | 短信服务架构 |
| [frontend_static_version.md](frontend_static_version.md) | 前端静态资源版本号（`__VERSION__` 替换） |

---

## 常见问题

- **数据库迁移失败** - 检查迁移文件编码是否为 UTF-8，确保 `PYTHONUTF8=1` 环境变量已设置
- **MySQL 启动失败** - 确保 `bin/mysql` 目录存在且完整，检查端口 3306 是否被占用
- **ComfyUI 调用失败** - 检查 ComfyUI 服务是否运行，配置文件中地址是否正确
- **前端无法访问** - 检查端口是否被占用，查看 `logs/` 目录下的日志
- **视频生成失败** - 检查 RunningHub/Duomi/Vidu API 配置是否正确
- **TTS 合成失败** - 检查 `tts.api_url` 配置
