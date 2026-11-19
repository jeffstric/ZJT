# quality 首帧「3D 批整批单镜直出」方案（消除双路竞态）

> 移交文档 ｜ 2026-11-19 ｜ 决策人：用户
> 一句话：**开启 3D 的故事板（批内存在 three_scene_code 镜）跑 quality 首帧时，
> 不再提交首帧宫格（item_type=8），整批单镜直出——用"消灭第二条路径"根治双路竞态。**

> ✅ **已实施（2026-11-19）**。落地形态与 §4 一致：
> - 分流判定 `_collect_three_scene_ids(job)` 非空 → 不调 `grid_service.process_job`，整批落单镜循环；为空 → `return grid_service.process_job(job)`（纯宫格批含降级链不变）。
> - 开关 `StoryboardFeatureFlags.QUALITY_3D_SINGLE_DIRECT_ONLY = True`（False = 回退 2026-11-03 按镜分流旧行为，旧分流保留 skip_scene_ids + 重拉）；`QUALITY_GRID_FIRST_FRAME_ENABLED` 语义收窄为纯宫格批总开关。
> - 补丁 A（宫格后重拉）随旧分流一起移出默认路径（仅回滚态保留）；补丁 B（`allow_single_fallback` + 单镜 chunk 跳过）整体移除。
> - 测试：`test_quality_first_frame_three_split.py` 三用例（3D 批零宫格 + 前一镜参考 / 纯宫格批回归 / 回滚开关），FakeGridService 签名同步；grid service 测试删补丁 B 用例、保留单镜 chunk 纯宫格回归。全量 5 文件 pytest 与 stash 基线对比零新增失败（存量 12 例许可证 + 1 例 tmp_path 权限坑不变）。
> - 真机验收（§6.6 故事板12 existing_policy=regenerate 重跑分镜13/14）待用户执行。

---

## 1. 决策记录

- 2026-11-03（§13.2 按镜分流）：有 3D 的镜单镜直出，**无 3D 的镜保持宫格**（E2 实验：宫格多格拼图构图服从度随格子序号衰减）。
- 2026-11-19（本方案，**推翻上一条的后半句**）：用户拍板——**开启 3D 时整批都不需要宫格生图**。
  无 3D 的镜走单镜循环既有路径（前一镜成图作参考 + 角色/道具/场景库参考图），
  与速度/均衡模式的单图链路同构。宫格只保留给**整批无 3D** 的故事板。

## 2. 背景：2026-11-19 真机事故（故事板12，为什么必须动）

quality 批（job=106）里分镜13/14（无 three_scene_code）**同时走了两条路径**，每镜生成两张图：

| 时间 | 事件 | 证据 |
|---|---|---|
| 09:13:32 | 宫格路径提交"1 实镜 + 3 黑占位"2×2（分镜13，ai_tools 1093 / grid 664） | app 日志 `[GRID] submit_grid_image_task` |
| 09:13:36 | 单镜路径又提交同镜（ai_tools 1094，asset 597 绑定成功） | 日志 `[batch-submit] item=#1237 scene=662 …已用前一分镜作参考` |
| 之后 | 宫格图几何校验必败（黑占位格无纹理 → separator coverage 0.56~0.68 < 0.75），两任务各重试 12 次、共 6 次提交全部白烧算力 | `grid_image_tasks` 664/666：`try_count=12`、error=`宫格图片几何校验失败` |

根因是**两个叠加缺陷**：

1. **双路竞态**：`_process_one_image_batch_job` 的按镜分流中，`grid_service.process_job`
   已把无 3D 镜 item 置 RUNNING（DB），但下方单镜循环用的是 tick 开始时拉取的旧列表
   （内存仍 PENDING）——依赖已完成的无 3D 镜被再交一张单图。
2. **黑占位宫格必败**：1 实镜 + 3 黑占位的 2×2 宫格必然过不了 `validate_grid_image`
   的分割线检测（黑格无纹理），重试全废。

**当天已打的两个临时补丁**（本方案落地后的归宿见 §4.3）：
- 补丁 A：宫格调用后重拉 `list_by_job` 再进单镜循环（`storyboard_agent_cli_service.py` 分流分支内）。
- 补丁 B：`grid_service.process_job` 新增 `allow_single_fallback` 参数，单镜 chunk 不交黑占位宫格
  （`storyboard_first_frame_grid_service.py`，调用方在分流分支传 True）。

## 3. 竞态分析：为什么"整批单镜"是根治而不是补丁

竞态的本质：**两条独立提交链路（宫格 chunk / 单镜循环）基于同一份快照各自决策，
且"看到 PENDING → 去提交"之间没有原子占位**。今天靠"重拉快照"修补，只是把已知
的一处窗口关掉；未来任何在 tick 内改 item 状态的代码、或调度器并发化，都会复发。

本方案把分流批的提交方收敛为**唯一一个**（单镜循环）：
- 宫格路径在分流批中不再被调用 → 不存在第二个写者 → 同 tick / 跨 tick 均无竞态；
- 单镜循环本身是串行的依赖链（`[batch-dep]` 等待前一镜完成），天然顺序提交；
- 纯宫格批（整批无 3D）保持单一宫格路径，同样单写者。

残余窗口（不在本方案范围，见 §8）：用户在批次运行中手动点同一镜的"生图"
（手动路径 `/scene/{id}/generate-image` 完全不经过批次条目，与批次无协调）。

## 4. 方案设计

### 4.1 判定条件与行为

判定复用现有 `_collect_three_scene_ids(job)`（`storyboard_agent_cli_service.py`，
返回本批故事板中带 `three_scene_code` 的 scene id 集合）：

| 批形态 | 判定 | 行为 |
|---|---|---|
| **3D 批**（开启 3D） | `three_scene_ids` 非空 | **整批单镜直出**：不调用 `grid_service.process_job`；3D 镜带 3D 截图参考（`three_shot_ref_image`），无 3D 镜挂前一镜依赖、用前一镜成图作参考——全部由现有单镜循环处理 |
| **纯宫格批**（整批无 3D） | `three_scene_ids` 为空 | 保持现状：`return grid_service.process_job(job)`（含降级链） |

### 4.2 改动点清单（按文件）

**`services/storyboard_agent_cli_service.py`**（`_process_one_image_batch_job` quality 分支，锚点：`QUALITY_GRID_FIRST_FRAME_ENABLED` 分支内、`_grid_single_fallback_enabled_for_job` 块之后）：

```python
three_scene_ids = self._collect_three_scene_ids(job)
if not three_scene_ids:
    # 整批无 3D：保持首帧宫格（含降级链），到此为止不再走单镜循环。
    return grid_service.process_job(job)
# 3D 批（决策 2026-11-19）：整批单镜直出，宫格路径整体退出。
# 不调用 grid_service → 单写者（单镜循环）→ 双路竞态按构造消除。
# 落到下方单镜循环，全部场景按既有依赖链与参考图规则提交。
```

即：把现有"`three_scene_ids` 非空 → 调宫格(带 skip + allow_single_fallback) + 重拉；为空 → return 宫格"
改为"非空 → 什么都不做落入单镜循环；为空 → return 宫格"。

**`services/storyboard_first_frame_grid_service.py`**：
- 移除 `process_job` 的 `allow_single_fallback` 参数及单镜 chunk 跳过逻辑（补丁 B，
  在新方案下成为死代码——分流批不再调宫格，纯宫格批不传该参数）。
- 其余（chunk 划分、黑占位填充、降级、几何校验）**一律不动**——纯宫格批仍依赖。

**`config/constant.py`**（`StoryboardFeatureFlags`）：
- 新增 `QUALITY_3D_SINGLE_DIRECT_ONLY = True`（带注释：3D 批整批单镜直出，
  False = 回退 2026-11-03 按镜分流旧行为，即回滚开关）。
- `QUALITY_GRID_FIRST_FRAME_ENABLED` 语义收窄为"纯宫格批总开关"（注释同步改）。
- 分流分支的行为受新开关控制：`QUALITY_3D_SINGLE_DIRECT_ONLY=False` 时保留旧分流
  （调宫格 + skip_scene_ids + 重拉），供紧急回滚。

### 4.3 临时补丁的归宿

| 补丁 | 归宿 |
|---|---|
| 补丁 A（宫格后重拉 `list_by_job`） | 分流分支中**随旧分流代码一起移除**（不再调宫格，无窗口可补）；`_submit_grid_fallback_items` 之后的那处重拉**保留**（纯宫格批降级仍需要） |
| 补丁 B（`allow_single_fallback` + 单镜 chunk 跳过） | **整体移除**（参数、grid service 内 skip 分支、调用方传参、日志） |

### 4.4 明确不动的部分（防误伤）

- **空镜底图宫格**（item_type=9，`scene_background_plate` / `scene_plate_batch.py`）：不是本方案对象；
  13.4 决策（场景库有照片不再生成空镜）与朝向分桶缓存
  （`scene_plate_angle_cache`，docs/storyboard/scene_plate_angle_cache.md）均不受影响。
- **降级机制**（`_prepare_grid_fallback_items` / `_submit_grid_fallback_items` /
  `_grid_single_fallback_enabled_for_job`）：纯宫格批仍需要，保留。
- **速度/均衡模式**：本来就全单图，无宫格，不受影响。
- 依赖规划（无 3D 镜挂前一镜依赖、3D 镜不挂）：规划侧已如此，不改。

## 5. 测试要点

pytest 侧（vitest 不涉及，前端无改动）：

1. **分流批零宫格**（核心新用例）：quality 批 + `three_scene_ids` 非空 →
   FakeGridService 的 `process_job` **未被调用**（断言调用次数为 0）；
   全部场景经 `generate_image` 提交；无 3D 镜的提交带前一镜参考图
   （`source_image` / `_with_source_image_legend` 路径）。
2. **纯宫格批回归**：`three_scene_ids` 为空 → `process_job` 被调用一次且行为不变。
3. **回滚开关**：`QUALITY_3D_SINGLE_DIRECT_ONLY=False` 时恢复旧分流行为（宫格被调用、skip 生效）。
4. **清理连带**：
   - 移除 `allow_single_fallback` 后，同步更新所有 FakeGridService 的 `process_job`
     签名（红线 13，鸭子类型——`tests/services/test_quality_first_frame_three_split.py`、
     `tests/services/test_scene_plate_batch.py` 已有现成 fake 需改）；
   - 删除/改造 2026-11-19 为补丁 B 写的两个用例
     （`test_single_scene_chunk_skips_placeholder_grid_when_single_fallback_allowed` /
     `test_single_scene_chunk_still_submits_grid_without_fallback`，
     `tests/services/test_storyboard_first_frame_grid_service.py` 末尾）。
5. 存量环境失败勿误判：本机 `LicenseAccessDenied`（许可证未启动，约 12 例，
   需按 `tests/services/test_storyboard_first_frame_grid_service.py` 头部方式打桩）
   与 pytest tmp_path 权限坑（`test_collect_three_scene_ids_mixed`）为已知存量。

## 6. 验收标准

1. 开启 3D 的故事板（如故事板12）跑 quality 首帧批：时间线**每镜只有一条 ai_tools**，
   无任何 item_type=8 宫格任务、无宫格重试扣费记录。
2. 无 3D 镜（分镜11-14 形态）由单镜直出：提示词带"前一分镜"图例，构图连续性正常。
3. 有 3D 的镜：仍带 3D 截图参考（`three_shot_ref_image`）与构图指令，行为与现状一致（零回归）。
4. 整批无 3D 的故事板：仍走宫格 + 降级链（行为不变）。
5. 全量 pytest 绿（排除 §5.5 存量环境失败）；本文档与
   `docs/storyboard/spatial_3d_preview_design.md` §13.6 状态同步。
6. 真机：故事板12 用 `existing_policy=regenerate` 重跑分镜13/14，时间线无双图。

## 7. 移交实施注意事项

- **服务重启**（bundled python 裸装无依赖，禁止直接 `-m uvicorn`）：
  先 `taskkill` 旧 PID（端口 13003），再
  `comfyui_env=prod uv run --no-python-downloads --python bin/python/cpython-3.10.20-windows-x86_64-none/python.exe --with-requirements requirements.txt -m uvicorn server:app --host 0.0.0.0 --port 13003 --timeout-keep-alive 600`（后台）。
  **补丁/修复不重启 = 不生效**（本事故的批量预热缺失正是旧页面+旧进程导致）。
- 改完先跑：`python -m pytest tests/services/test_quality_first_frame_three_split.py tests/services/test_storyboard_first_frame_grid_service.py tests/services/test_scene_plate_batch.py tests/storyboard/test_storyboard_agent_cli_service.py -q`，
  对比基线确认零新增失败（本机有 12 例存量许可证失败，可用 `git stash` 基线法核对）。
- 相关文档（实施后同步）：本文档、`docs/storyboard/spatial_3d_preview_design.md` §13.2/§13.6。
- 事故现场数据（复现/对照用）：`ai_tools` 1093~1100、`grid_image_tasks` 664/666、
  `storyboard_image_batch_job` 105/106、故事板 id=12（world 3 / script 4）。

## 8. 已知限制与后续（不在本方案范围）

1. **手动生图并发窗口**：批次运行中用户手动点同一镜"生图"仍会双图
   （手动路径不经过批次条目）。可选加固：`generate_scene_image` API 在该 scene
   有 RUNNING 批次条目时返回 409（需产品确认是否允许强制绕行）。
2. **原子占位（claim）**：若未来调度器并发化（多 worker），可给批次条目加
   `UPDATE … SET status=RUNNING WHERE id=? AND status=PENDING` 原子占位，
   四个提交点统一先占位再提交。单写者架构下暂无必要，留作并发化前置项。
3. **纯宫格批的黑占位校验**：2~4 实镜 + 黑占位的宫格仍可能因分割线检测失败而
   重试白烧算力（本方案只消除了分流批的 1 实镜形态）。可选：校验器对占位格放宽，
   或纯宫格批的单镜 chunk 也转单图直出。
4. **宫格重试早停**：单图已就绪时停掉同批宫格重试（省算力）。
