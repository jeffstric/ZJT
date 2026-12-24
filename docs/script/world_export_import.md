# 世界导出与导入：5 类基础数据包（含场景 3D 空间）

## 功能口径

`GET /api/export-world?user_id=...&world_id=...` 只导出 5 类基础数据及其媒体文件：

- 世界（`worlds/`）
- 角色（`characters/`）
- 场景（`locations/`）
- 道具（`props/`）
- 剧本（`scripts/`）

除此之外，**场景（location）的 3D 空间数据**也会随场景 JSON 一起导出，并在提交入库时写回。

**已移除全量世界包（v2/v3 全量快照）导出与提交恢复**：不再打包故事板、分镜、分镜资产、对白、画布（`video_workflow`）、配音任务（`ai_audio`）、对话/任务历史等数据，也不再接受 `include_history` 参数。前端「导出世界数据」按钮无需改动，直接请求上述接口即可。

这样导出后通过「提交到数据库」（`POST /api/submit-to-database`）时，始终走 5 类基础数据入库分支（世界、角色、剧本、场景、道具），可提交到已有世界更新对应基础数据，**不要求目标必须是空白世界**，也不会把分镜/画布等数据写库。

## 场景 3D 空间的保留方式

3D 空间主要存储在数据库 `location` 表的以下字段（DB 权威），而日常磁盘草稿 `locations/*.json` 不一定包含这些键：

| 字段 | 说明 |
|---|---|
| `three_scene_code` | 3D 布景世界代码 |
| `three_scene_code_initial` | 3D 世界初始副本 |
| `glb_url` | 现成 3D 环境 GLB 地址 |
| `anchor_json` | 双锚点机位 JSON |
| `spatial_json` | 世界坐标空间元数据 JSON |
| `entrances` | 门位登记 JSON |

处理规则：

1. **导出**：`FileManager.export_world` 按场景名从 `LocationModel.list_by_world` 读取上述 6 个字段，将 DB 中非空值合并进对应 `locations/*.json`（草稿里已有的非空其他基础字段不变）。
   - `glb_url` 若指向本地 `<base_dir>/upload/` 下实际存在的 `.glb` 文件（如 `/upload/scene/glb/xxx.glb` 或站内完整 URL），会把 GLB 文件打包进 zip 的 `glbs/<filename>`，JSON 中的 `glb_url` 改写为 `glbs/<filename>`，并写入 `glb_mapping.json`（`filename → /upload/...`）。
   - 非本地 `/upload/` 路径的 `glb_url`（如内置 `/assets/scenes/...` 或外部 CDN URL）原样保留；本地文件缺失时同样保留原 URL，不中断导出。
2. **导入**：`FileManager.import_world` 将 zip 内 `glbs/<filename>` 按 `glb_mapping.json` 中的 `url_path` 安全解压到 `<base_dir>/upload/...`（经 `_safe_zip_entry_file` 做 Zip Slip 防护，已存在的文件不覆盖），并把 JSON 中的 `glbs/<filename>` 还原为 `/upload/...` 相对 URL。
3. **提交入库（`submit_to_database`）**：
   - 已存在场景：`build_location_publish_fields` 在原有所有权合并基础上并入 `build_location_spatial_publish_fields` 的结果——`three_scene_code` / `three_scene_code_initial` 非空字符串才写；`glb_url` 经 `normalize_env_glb_url` 校验合法才写；`anchor_json` / `spatial_json` / `entrances` 为 dict/list 时序列化为 JSON 字符串写入（含空列表 `[]`），缺键或空值不动 DB。
   - 新建场景：先 `LocationModel.create`（写入基础字段与 `glb_url`），再对其余非空 3D 空间字段调用一次 `LocationModel.update` 补齐。

## zip 包结构

```text
metadata.json             # export_version=1.0、image_count、audio_count、glb_count、subdirs（5类）
image_mapping.json        # 可选，图片 filename → 原 URL 路径
audio_mapping.json        # 可选，音频 filename → 原 URL 路径
glb_mapping.json          # 可选，GLB filename → 原 URL 路径
script_problem.json       # 可选
worlds/*.json
characters/*.json
locations/*.json
props/*.json
scripts/*.json
images/*                  # 参考图文件
audios/*                  # 角色默认音频文件
glbs/*                    # 场景 3D 环境本地 GLB 文件（如有）
```

导出 JSON 会清除顶层数据库 ID 字段（`id` / `user_id` 等），图片、角色默认音频和本地 GLB 引用改写为包内相对路径。

## 导入与旧暂存清理

- 导入接口与旧版一致：`POST /api/import-world` 或七牛直传 + `POST /api/import-world-from-cloud` 后台任务，最终调用 `FileManager.import_world`。
- `import_world` 每次导入开始时都会清理目标世界目录下可能残留的历史全量快照暂存文件/目录（`world_full_v3.json`、`world_full.json`、`snapshot/`、`full_assets/`），避免先导过全量包的世界在重新导入 5 类包后仍残留旧快照文件。
- 导入只是写入 `files/script_writer/<user_id>/<world_id>/` 草稿文件和 `upload/` 媒体文件；用户点击「提交」后才通过 `submit_to_database` 入库。

## 非阻塞说明

- `GET /api/export-world` 在异步接口内通过 `asyncio.to_thread(file_manager.export_world, ...)` 执行同步打包与 DB 读取，上传存储也通过异步 `storage.upload_file` 完成。
- 导入链路（直传后台任务与旧 `import-world` 兜底）均在协程内通过 `asyncio.to_thread` 调用同步 `file_manager.import_world`。

## 测试

- `tests/utils/test_file_manager_export.py`：`TestExportImportLocationSpatial` 覆盖 3D 字段合并导出、GLB 打包与导入还原、非 `/upload/` GLB 保留原 URL、路径穿越拒绝、导入时清理旧全量暂存残留；其余用例覆盖 5 类基础导出导入与 Zip Slip 防护。
- `tests/api/test_submit_to_database_location_publish.py`：覆盖 `build_location_spatial_publish_fields` 纯函数边界、已存在场景 Phase A 合并，以及新建场景写回 3D 空间字段。
