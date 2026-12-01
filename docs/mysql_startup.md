# Windows 启动脚本使用指南

本文档介绍如何使用 `start_windows.py` 启动和管理本地服务。

## 概述

`start_windows.py` 是一个 Windows 服务启动脚本，提供以下功能：

1. **MySQL 自动初始化** - 首次启动时自动执行 `--initialize-insecure`
2. **密码配置** - 从配置文件读取并设置 MySQL root 密码
3. **SQL 导入** - 首次初始化时自动导入 `baseline.sql`
4. **应用服务启动** - 通过 uv 启动 `run_{env}.py`（Web 服务 + 定时任务）
5. **服务监控** - 监控 MySQL 和应用服务状态，异常时自动重启

## 目录结构

```
comfyui_server/
├── bin/mysql/
│   ├── bin/
│   │   ├── mysqld.exe      # MySQL 服务端
│   │   └── mysql.exe       # MySQL 客户端
│   └── my.ini              # MySQL 配置文件
├── data/mysql/             # MySQL 数据目录
├── model/sql/
│   └── baseline.sql        # 初始化 SQL 文件
├── config_prod.yml         # 生产环境配置（默认）
├── config_dev.yml          # 开发环境配置
├── run_dev.py              # 开发环境启动器
├── run_prod.py             # 生产环境启动器
└── start_windows.py        # Windows 启动脚本
```

## 配置要求

### 1. MySQL 配置文件 (`bin/mysql/my.ini`)

```ini
[mysqld]
basedir=G:/code/comfyui_server/bin/mysql
datadir=G:/code/comfyui_server/data/mysql
port=3306
character-set-server=utf8mb4
collation-server=utf8mb4_0900_ai_ci
default-time-zone='+08:00'
# Keep binary logs for ~7 days (604800s); MySQL auto_purge cleans expired logs
binlog_expire_logs_seconds=604800

[client]
default-character-set=utf8mb4
```

#### binlog 保留策略（一体包 Windows / macOS）

- 配置项：`binlog_expire_logs_seconds=604800`（约 7 天）。
- **新装**：`scripts/package.py` 打包时写入 NAS 源与包内 `my.ini` / `my.cnf`（及 template）。
- **已部署**：`start_windows.py` / `start_mac.py` 启动写配置时会补写该项（仅改文件，无 `SET GLOBAL` / `PURGE`）；完整重启 mysqld 后生效，过期 binlog 由 MySQL 官方 auto_purge 清理。
- **Linux / 外置 MySQL**：不由一体包启动器改写，运维自行维护。
- 启动器侧补写为存量迁移逻辑，后续可删除（打包固化后）。

### 2. 应用配置文件 (`config_{env}.yml`)

```yaml
database:
  host: "localhost"
  port: 3306
  user: "root"
  password: "your_secure_password"
  database: "zjt"
  charset: "utf8mb4"
```

## 使用方法

### 基本启动

```bash
# 使用 uv 运行（推荐）
uv run start_windows.py
```

### 指定环境

通过环境变量 `comfyui_env` 指定配置环境：

```powershell
# Windows PowerShell - 开发环境
$env:comfyui_env="dev"
uv run start_windows.py

# Windows PowerShell - 生产环境（默认）
$env:comfyui_env="prod"
uv run start_windows.py
```

```cmd
# Windows CMD
set comfyui_env=dev
uv run start_windows.py
```

默认使用 `prod` 环境（`config_prod.yml`，启动 `run_prod.py`）。

## 启动流程

```
启动脚本
    │
    ├─ 加载配置文件 (config_{env}.yml)
    │
    ├─ 检查 MySQL 路径
    │   └─ bin/mysql/bin/mysqld.exe, mysql.exe, my.ini
    │
    ├─ 检查数据目录 (data/mysql)
    │   │
    │   ├─ 目录为空/不存在 → 首次初始化
    │   │   ├─ 执行 mysqld --initialize-insecure
    │   │   ├─ 启动 MySQL 服务
    │   │   ├─ 用空密码连接，设置新密码
    │   │   └─ 导入 baseline.sql
    │   │
    │   └─ 目录有数据 → 非首次启动
    │       └─ 直接启动 MySQL 服务
    │
    ├─ 启动应用服务
    │   └─ uv run run_{env}.py
    │
    └─ 进入服务监控模式
        └─ 检测 MySQL 和应用服务异常退出并自动重启（最多5次）
```

## 服务监控

脚本启动后会进入监控模式：

- **检测间隔**: 5 秒
- **最大重启次数**: 5 次
- **重启失败等待**: 10 秒

## 退出服务

使用 `Ctrl+C` 发送中断信号，脚本会：

1. 停止监控循环
2. 发送终止信号给 MySQL 进程
3. 等待进程退出（最多 10 秒）
4. 强制结束（如超时）

## 故障排查

### 常见问题

1. **配置文件不存在**
   ```
   配置文件不存在: config_prod.yml
   ```
   解决：创建对应的配置文件，参考 `config.example.yml`

2. **MySQL 路径检查失败**
   ```
   mysqld.exe不存在
   ```
   解决：确保 `bin/mysql/bin/mysqld.exe` 存在

3. **端口被占用**
   ```
   MySQL服务已经在端口 3306 运行
   ```
   解决：已有 MySQL 实例运行，无需重复启动

4. **密码连接失败**
   ```
   无法连接MySQL
   ```
   解决：检查 `config_{env}.yml` 中的密码配置

5. **锁文件写入被拒（受限环境 / 沙箱）**
   ```
   启动MySQL服务时发生错误: [Errno 13] Permission denied:
   'C:\Users\<用户>\AppData\Local\zjt\locks\mysql-port-<端口>.lock'
   ```
   原因：MySQL 启动采用跨进程文件锁（同一端口只允许一个实例启动），默认锁目录
   在用户级 `%LOCALAPPDATA%\zjt\locks`（Windows）/ `~/.local/share/zjt/locks`。
   沙箱、受控文件夹访问或受限账户下该目录可能不可写。
   处理（2026-12-01 起已内置）：`start_windows.py::resolve_runtime_lock_dir()` 会
   依次探测「`ZJT_LOCK_DIR` 显式覆盖 → 用户级目录 → 包内
   `data/runtime/zjt/locks` → 系统临时目录」，取第一个可写目录并打日志
   `使用备用运行期锁目录: ...`。无需手工处理；如需固定位置，启动前设置
   `ZJT_LOCK_DIR=<目录>` 即可。

### 日志输出

脚本使用标准日志格式输出：

```
2026-02-25 17:45:00 - INFO - MySQL路径检查成功
2026-02-25 17:45:01 - INFO - 正在启动MySQL服务...
2026-02-25 17:45:05 - INFO - MySQL服务已启动，端口: 3306
```

## 相关文件

| 文件 | 说明 |
|------|------|
| `start_windows.py` | Windows 启动脚本 |
| `run_dev.py` | 开发环境启动器（uvicorn + scheduler） |
| `run_prod.py` | 生产环境启动器（gunicorn + scheduler） |
| `bin/mysql/my.ini` | MySQL 配置文件 |
| `model/sql/baseline.sql` | 初始化 SQL 文件 |
| `config_{env}.yml` | 应用配置文件 |
