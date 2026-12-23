# 世界导出与导入：v3 流式全量快照

## 功能口径

`GET /api/export-world` 默认导出“当前作品”v3 世界包，包含世界、角色、场景、道具、剧本、画布、故事板、分镜、分镜资产、对白、3D 数据和被引用的媒体文件。

需要同时迁移任务执行记录和剧本智能体聊天历史时，使用：

```text
GET /api/export-world?user_id=...&world_id=...&include_history=true
```

`include_history=true` 额外包含：

- 故事板图片批次、场景多角度任务；
- 剧本拆分任务与分段检查点、异步 3D 任务；
- 剧本智能体会话、消息、摘要、任务和验证记录。

宫格生图任务（`grid_image_tasks`）不属于世界内容，任何模式下都不进包：产物已回写到角色、场景、道具和分镜资产，任务记录只被轮询与 7 天清理使用。

v1 老包继续走基础草稿导入。v2 的单一 `world_full.json` 包和 v3 的分表 NDJSON 包均可恢复。v1 包没有画布、故事板、分镜和 3D 环境，完整迁移需要重新导出。

## v3 性能设计

### 分页与流式写入

`script_writer_core/world_package/streaming.py` 先建立轻量 ID 关系索引，再按表、按主键游标分批读取：

```sql
SELECT * FROM storyboard_scene
WHERE storyboard_id IN (...) AND id > %s
ORDER BY id
LIMIT 1000
```

每批记录序列化后立即写入 `snapshot/<table>.ndjson`，不再把全部表和完整快照 JSON 同时放入内存。分页大小由 `WORLD_FULL_DB_BATCH_SIZE` 控制，默认 1000。

### 媒体去重

ZIP 中只保留一份 `full_assets`。v1 的 `images/`、`audios/` 不再重复打包；导入时从同一份全量资产恢复 v1 兼容目录，保证提交前的草稿图片和音频仍可使用。相同源路径只登记一个资产 ID。

### 本地缺失资产兜底与降级

导出登记资产时，若本地 `<base_dir>/upload/` 下找不到对应文件（例如远端 TTS 落盘的配音仅存在于远端磁盘/共享目录），不再直接抛 `FileNotFoundError` 中断导出，而按以下顺序处理：

1. 按 `local_path`（`upload/...` 或 `/upload/...`）查询 `media_file_mapping`，对非空 `cloud_path` 通过七牛存储（`qiniu_long_term` / `qiniu`）生成下载 URL 并尝试下载；
2. 若云端下载不可用，且引用本身是 `http(s)://` 源 URL，则尝试从该源 URL 流式下载；
3. 兜底下载成功：文件仍打包进 `full_assets`，保留原 `upload_dir` 与文件名生成 `asset://` / `asset-path://` 引用，包保持自包含，导入流程不变。下载临时目录在导出结束（`AssetCollector.close()`）时统一清理；单次下载超时与大小上限由 `config/constant.py` 的 `WORLD_FULL_ASSET_DOWNLOAD_*` 常量控制；
4. 所有兜底均失败：记录 warning 日志并保留原始 URL（不替换为 `asset://`），导出继续进行，对应资产不进入 `assets.json`。

非法路径（绝对路径穿越、`..` 等）仍抛 `ValueError`，不做降级。

### 精简二次写回

恢复时先在首轮 INSERT 解析已有引用，仅把存在前后向引用、确实需要延迟回填的记录放入第二阶段。第二阶段重新计算目标数据，并且只在结果与首轮数据不同时执行 UPDATE，避免对所有记录进行约 2N 次写入。

## 包结构

```text
manifest.json                 # format/version/include_history/counts
assets.json                   # 资产大小、SHA-256、目标目录
snapshot/
  world.ndjson
  location.ndjson
  video_workflow.ndjson
  storyboard.ndjson
  storyboard_scene.ndjson
  ...
full_assets/                  # 唯一一份全量媒体
characters/ ... worlds/       # v1 兼容草稿 JSON，不含重复媒体
metadata.json                 # 已脱敏的 v1 元数据
```

NDJSON 每行一条记录，导入恢复时逐行读取。`include_history=false` 时，分镜中的 `script_split_task_id` 会置空，避免当前作品包引用未导出的执行任务。

## 身份与安全

压缩包不携带源 `user_id`、`world_id` 或其嵌套 JSON 变体。嵌套身份位置使用 `target://user`、`target://world` 占位，导入时替换为当前登录用户和目标世界。世界草稿统一命名为 `worlds/world.json`，包内路径不包含源用户/世界目录。

其他内部主键转换为 `ref://<table>/<old_id>`，业务 UUID 转换为 `key://...`。`business.py` 额外建立业务逻辑 ID 别名表：通过 `db_id`、`character_db_id`、`props_db_id`、`location_db_id` 将 `char_xxx`、`loc_xxx`、`prop_xxx` 映射到对应数字 ID；相关辅助字段同步重映射。`db_id: null` 的临时实体保留业务 ID，不强制创建数据库实体。恢复时生成目标主键和 UUID，重建：

- 场景父子关系；
- 画布、故事板、剧本、分镜关联；
- 分镜选中资产、对白、配音和角色关联；
- AI 生成记录与媒体映射；
- 智能体会话、任务、消息、验证和摘要；
- `workflow_data`、`prompt_json`、任务配置等嵌套 JSON。

`auth_token`、API Key、Cookie、Worker 租约和活跃幂等键不进入压缩包。运行中的任务以取消/失败终态恢复。`character.name_key` 等数据库生成列由目标数据库重新生成。

资产使用 `asset://`（URL）和 `asset-path://`（相对路径）引用。导入暂存时校验路径、大小和 SHA-256，异常会清除整份暂存快照。恢复 URL 时按资产 ID 长度倒序替换，避免 `asset_2` 误匹配 `asset_20` 等多位编号前缀。

## 导出与恢复流程

主要模块：

- `streaming.py`：v3 ID 索引、分页读取、NDJSON 流式导出和历史分级；
- `streaming_import.py`：v3 暂存校验、逐行恢复和延迟引用回填；
- `exporter.py` / `importer.py`：v2 兼容导出与恢复、公共序列化和资产处理；
- `schema.py`：表关系、身份字段、敏感字段、生成列和任务状态规则；
- `store.py`：MySQL 一致性读取、游标分页和事务写入。

`FileManager.export_world_full` 使用 v3 流式导出。Web 接口通过 `asyncio.to_thread` 调用同步导出/恢复函数，不阻塞事件循环。

点击「提交」时，`POST /api/submit-to-database` 自动识别 v2/v3 暂存快照：

1. 校验目标世界为空；已有角色、场景、剧本、画布、故事板或相关生成任务时返回 409，并提示“请先创建空白世界并完成导入，再新建画布”。导入确认框会提前展示同一操作顺序。
2. 将资产复制到目标 `upload`，生成新文件名和 URL。
3. 锁定目标世界，在一个事务中恢复全部记录。
4. 替换空白世界打开页面时生成的占位智能体历史。
5. 重算 `media_file_mapping.local_path_hash`，清空源 `cloud_path`。
6. 成功后清理暂存；失败回滚数据库并删除本次复制的资产。

世界偏好按 `user_id + world_id + pref_type` upsert。恢复全量包后不再走 v1 逐文件提交，也不触发场景 3D 自动重建。

## 验证

- `tests/utils/test_world_package.py`：v2/v3 round-trip、2 条一批的游标分页、历史分级、GLB 与嵌套引用、业务 ID 别名与临时实体、超过 20 个资产的编号前缀替换、媒体去重、精简 UPDATE、异常清理、非空世界拒绝。
- `tests/api/test_world_full_export.py`：`include_history` 参数传递。
- `tests/api/test_world_full_submit.py`：提交入口全量恢复和 409 分支。
- `tests/utils/test_file_manager_export.py`、`tests/utils/test_file_manager_zip_slip.py`：v1 兼容与 Zip Slip 防护。
- `tests/api/test_openvuln_cvss8_owner_guards.py`：导入属主权限回归。

真机验证应覆盖 v3 导出、空白世界导入提交、故事板 3D、画布导演台、刷新后重新打开，以及 v1/v2 老包导入。

2026-12-21 世界 19 真实问题包已完成修复验证：62 个分镜、3 个画布、2 个故事板及 353 个资产成功恢复，共 407 条记录；数据库中无 `ref://` 残留、无失效选中资产，实际引用的 277 个本地 URL 文件全部存在。
