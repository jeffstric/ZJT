# reference_images 字段所有权与桥接写入规则

> 2026-12-14 定稿（故事板 25 事故修复）。本文是 `location.reference_images` /
> `character.reference_images` 字段所有权的唯一真源；实施依据
> `temp/reference_images_overwrite_fix_design_20261214.md`（不入库，本文自包含）。

## 0. 背景一句话

`reference_images` 从 2026-11 起变成**混合所有权容器**：里面既混着草稿条目
（用户手传多角度图 / 多角度生图任务产物 / 角色变体图，没有 `source` 字段，
真源是文件仓 JSON），又混着运行时条目（顶视图 `scene_photo_top_view`、
对面图 `scene_plate_t2i`、宽幅环境图 `scene_photo_wide`，带系统 `source`，只写 DB）。「提交入库」桥原来把
文件仓 JSON **整字段覆盖**进 DB，运行时条目每次提交被清空——2026-12-14
故事板 25 整批生图缺场景参考即此事故（覆盖每 60~90 秒一次的自动提交，
顶视图自愈 80~155 秒追不上）。

**一句话记法：键缺失 = 不表态，不动 DB；`[]` = 显式清空；系统条目永远保留。**

## 1. 条目所有权表

| 条目 | 识别方式 | 所有者 | 真源 |
|---|---|---|---|
| 草稿条目（手传多角度图、多角度任务产物、角色变体图） | 无 `source` 字段 | 草稿（文件仓） | 文件仓 JSON |
| 场景顶视图 | `source = "scene_photo_top_view"` | 运行时（DB） | DB，服务生成 |
| 对面图桶图 | `source = "scene_plate_t2i"` | 运行时（DB） | DB，服务生成 |
| 3D 俯视鸟瞰图 | `source = "scene_top_view"`（预留位，全仓无写入者） | 运行时（DB） | DB |
| 场景宽幅环境图 | `source = "scene_photo_wide"` | 运行时（DB） | DB，服务生成 |

系统 `source` 清单统一在 `config/reference_images_constants.py`
（`ReferenceImagesConstants.SYSTEM_ENTRY_SOURCES`）；新增系统条目类型时必须
同步加进该集合，否则入库发布会把它当草稿条目覆盖掉（事故同款）。

## 2. 桥接写入规则

### 2.1 提交入库（文件仓 → DB，`POST /script_writer/submit-to-database`）

场景段（Phase A 已存在场景分支，`build_location_publish_fields` 纯函数）：

| 字段 | 规则 |
|---|---|
| `description` | 照常覆盖（草稿所有） |
| `reference_image` | **有值才覆盖**，空值 / 缺键不动 DB（默认照片派生顶视图 / 对面图 / 3D 世界，清空代价高；清空走专用删除接口） |
| `reference_images` | 文件仓给出列表（含 `[]`）才做条目级合并：**合并结果 = 草稿条目（文件仓顺序）在前 + 系统条目（DB 内相对顺序）在后**；键缺失不动；合并结果无变化不写 |

角色段：`CharacterModel.create_or_update` 资产字段「没给值不覆盖」——
`reference_image` / `reference_images` / `default_voice` 没给值（NULL / ''）
保留库值；`reference_images=[]` 显式清空；`emotion_voices` / `sora_character`
发布永不触碰（草稿不持有，已从 ON DUPLICATE 更新列表移除）。

### 2.2 新会话同步（DB → 文件，`sync_database_to_files` / `/api/sync-files`）

角色段重建 JSON 时带 `reference_images`（DB 有变体图才写）——否则文件仓副本
被销毁，之后任意一次提交把 DB 变体图也清空。场景段既有行为不变。

### 2.3 草稿进 DB 的通道不能断

手传多角度图、多角度任务产物、单图生成主图**只写文件仓**，入库是它们进 DB
的唯一通道——所以不能让入库「不传这些字段」，只能按所有权合并。

## 3. 写入者全景

| 类别 | 位置 |
|---|---|
| 桥：提交入库（文件→DB） | `api/script_writer.py::submit_to_database`（手动 + 自动提交 60~90s） |
| 桥：新会话同步（DB→文件） | `api/script_writer.py::sync_database_to_files` |
| DB 直写：顶视图 / 对面图 / 宽幅图落库 | `scene_photo_topview_service::generate_photo_top_view_sync`、`scene_photo_wide_service::generate_scene_wide_sync`、`scene_plate_angle_service`（经 `merge_scene_photo_topview` / `merge_scene_photo_wide` / `merge_bucket_plate` 只动自己的 source） |
| DB 直写：资产库 / 画布（读-合并-写） | `server.py` PUT/PATCH 场景、增删场景/角色参考图、`poll_workflow_node_status` 自愈回写 |
| DB 直写：变体图双写 | `task/grid_image_task.py::_handle_task_success` |
| 文件仓独写 | 单图生成回写、多角度任务（`task/location_multi_angle_task.py`）、暂存编辑器保存 |

Model 层 `LocationModel.update` / `CharacterModel.update` 的 `None = 清空`
契约**保持不变**（8 处调用点有意依赖，含两个删除参考图接口）；给这两类方法
传 `reference_images=` 的新调用点由 CI lint
`scripts/lint_reference_images_overwrite.py`（R8）拦截，豁免登记在
`scripts/lint_reference_images_overwrite_allowlist.txt`。

## 4. 已知边界（第三批待办，单独立项）

| # | 问题 | 位置 |
|---|---|---|
| S1 | 资产库/画布只写 DB 的条目，下次提交被文件仓列表替换掉 | `server.py` 增删参考图等接口 |
| S2 | TTS 异步回调只写 DB，提交时被文件仓旧音色回滚 | `task/runninghub_async_task.py` |
| S3 | 资产库删光角色变体不生效（字段 undefined 被 exclude_unset 跳过） | `web/js/script_writer_library.js` |
| S4 | 保存角色表单会清空 `sora_character` | `server.py` characters/update |

## 5. 相关代码与测试

- 常量：`config/reference_images_constants.py`
- 合并原语：`services/reference_images_merge.py`（纯函数、零 IO）
- 入库合并：`api/script_writer.py::build_location_publish_fields`
- 角色模型：`model/character.py::CharacterModel.create_or_update`
- 测试：`tests/services/test_reference_images_merge.py`、
  `tests/api/test_submit_to_database_location_publish.py`、
  `tests/model/test_character_create_or_update_asset_fields.py`、
  `tests/reference_images/test_character_create_or_update_asset_fields.py`、
  `tests/api/test_sync_files_character_variants.py`、
  `web/tests/script_writer_character_reference_images.test.js`、
  `tests/scripts/test_lint_reference_images_overwrite.py`
