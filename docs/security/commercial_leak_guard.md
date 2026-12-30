# 商业实现泄露防护（社区主仓 ↔ 企业仓）

> 2026-12-08 安全审计建立。三层防护：① 堵当前口（资产改址）② 清历史
> （重写 git 历史）③ 建机制（CI 拦截，防复发）。
>
> 判据见企业包 `enterprise/doc/spatial_docs_migration.md`。
>
> **⚠️ 2026-12-13 范围收缩**：3D 空间实现（`services/storyboard_spatial/` 与
> `services/shot_conformity/` 两包 + `commercial_provider.py`）已按用户决策
> **整体回迁社区仓**（维护者无 enterprise 仓权限；经 enterprise bootstrap 注册
> `EnterpriseStoryboardSpatialProvider`，商业许可证门控不变）。自此：
> ① 下文 §1.1 的 26 条历史路径在社区仓**重新出现属合法**，不再是泄露；
> ② `scripts/lint_commercial_leak.py` 已将两包及其提示词常量/正文特征、
> 历史路径全部移出管辖清单，继续守卫其余企业包商业特性；
> ③ 本文其余部分（历史重写记录、其余特性的防护机制）仍然有效。

## 1. 为什么需要这层防护

商业实现（修复算法、阈值参数、提示词资产原文、商业编排步骤）随私有仓
`zjt_enterprise` 交付，社区主仓 `comfyui_server` 只保留**数据契约、几何测量
口径、预览与手动编辑、普通生图链路、接口语义**。

但 git 历史是**追加**的：文件一旦被提交过，即使后来删除，其完整内容仍留在
历史里，`git show <commit>^:<path>` 就能读出来。所以"迁移到企业包"只解决了
**当前工作树**的问题，历史里的泄露需要单独处理。

### 1.1 2026-12-08 审计结论

| 泄露面 | 范围 | 状态 |
| --- | --- | --- |
| 当前工作树 | `config/location_world_generate_constants.py` 含 4 段提示词正文（`GENERATE_SYSTEM_PROMPT` 等，共约 2040 字符） | 已修：提示词迁入企业包，主仓只留生成参数 |
| git 历史 | `5adac370`（2026-12-05「3D 空间商业实现整体迁入 enterprise 包」）一次性删除 26 个商业实现文件，其源码留在已推送的 `origin/develop_f1124b` 历史中 | 已修：重写历史剔除 |
| 远程分支 | 106 个远程分支中仅 `develop_f1124b` 含该 commit，其余 105 个干净；0 个 tag | 影响面仅 1 个分支 |

被剔除的 26 条历史路径：

```
llm/desc_side_reconciler.py
services/shot_conformity/__init__.py
services/shot_conformity/api.py
services/shot_conformity/inputs.py
services/shot_conformity/judge.py
services/shot_conformity/service.py
services/shot_conformity/store.py
services/storyboard_spatial/location_world_generate.py
services/storyboard_spatial/mannequin_landmarks.json
services/storyboard_spatial/photo_camera_solver.py
services/storyboard_spatial/plate_chirality_check.py
services/storyboard_spatial/plate_isolation_check.py
services/storyboard_spatial/prop_build_registry.py
services/storyboard_spatial/scene_plate_angle_cache.py
services/storyboard_spatial/scene_plate_angle_service.py
services/storyboard_spatial/scene_plate_batch.py
services/storyboard_spatial/scene_plate_job.py
services/storyboard_spatial/scene_plate_prompt.py
services/storyboard_spatial/scene_plate_views.py
services/storyboard_spatial/shot_three_scene_generate.py
services/storyboard_spatial/three_collision.py
services/storyboard_spatial/three_composition.py
services/storyboard_spatial/three_framing_repair.py
services/storyboard_spatial/three_orbit.py
services/storyboard_spatial/three_slot_anchor.py
services/storyboard_spatial/three_space_review.py
```

### 1.2 不属于泄露（不要动）

- `module_runtime/`、`api/user_module_*.py`、`services/user_module_*.py`、
  `task/user_module_*.py` —— 2026-11-19 `ab41a92f` 主动从企业包**迁入开源
  主仓**（开源化方向，与泄露方向相反）。
- `services/storyboard_spatial/{three_code,three_framing,three_axis,provider,
  community,scene_ref_images,exceptions,scene_plate_store,three_scene}.py` ——
  社区公共测量层，主仓是唯一真源。
- `services/storyboard_quality_sequence.py` —— 纯 `importlib` 门面，无实现。

## 2. 提示词资产的正确归属

| 内容 | 归属 | 读取方式 |
| --- | --- | --- |
| 提示词正文（条款原文、system/user prompt 模板） | 企业包 | 主仓经 `services/storyboard_spatial/provider.py` 白名单读取 |
| 生成参数（温度、token 上限、重试次数、尺寸上限） | 主仓 `config/` | 直接 import |
| 超时常量 | 主仓 `config/constant.py`（`LOCATION_WORLD_GEN_*`） | 直接 import |

主仓**不得**保留提示词副本。`llm/script_parser.py` 读提示词走
`_spatial_prompt_asset(name)`，对老商业包缺资产做 `getattr` 兜底（取不到就
不注入，拆分照常），不得因 `AttributeError` 让接口 500。2026-12-22 起实现
同源到 `services/storyboard_spatial/three_code_gate.py` 的 `provider_asset`
（取不到返回 `None`，解析器侧归一成空串），调用点统一走 `_call_spatial_asset`
——资产缺失不再出现 `""(...)` 抛 `TypeError` 把段解析打成 500。是否要求注入
该字段也由同模块的 `three_code_gate()` 三态判定。

企业包侧新增商业模块/提示词资产时，**同步**更新
`scripts/lint_commercial_leak.py` 顶部的清单，否则拦不住它被误放进社区仓。

## 3. CI 拦截：`scripts/lint_commercial_leak.py`

error 级。**GitLab CI 侧的 `lint:commercial_leak` job 已于 2026-12-15 移除**：
L2/L3/L4 三张清单自 2026-12-13 起为空、永远不会命中，只剩 L1 路径清单在生效，
而该 job 每条流水线要占用约 20 分钟（其中 10 分钟以上是给 `python:3.10-slim`
装 git，另有全历史检出与全历史 `git log` 扫描对着空清单）。脚本保留，供 §5
提交前自查使用；GitHub Actions 侧仍接入
`.github/workflows/lint-commercial-leak.yml`。

| 规则 | 级别 | 含义 |
| --- | --- | --- |
| L1 | error | 主仓出现企业包独有的商业实现文件（95 个文件名的目录级清单） |
| L2 | error | 主仓**定义**商业提示词资产常量（`GENERATE_SYSTEM_PROMPT` 等）。只判定义式赋值 `CONST = ...`，**引用**不算 |
| L3 | error | 主仓出现商业提示词正文特征片段（比逐个常量名更通用，新加提示词也拦得住） |
| L4 | error | 商业实现路径重新出现在**本分支历史**里 |

`from enterprise.xxx import yyy` 这类**调用**企业包的 facade 写法是合法的，
不报错。

### 3.0 L4 的作用域：只看本分支，不看 `--all`

L4 扫的是 `git log HEAD -m`，**不是** `git log --all`。原因：

- `--all` 会把**其它 ref** 的历史也算进来 —— 包括 GitLab 为 MR 保留的
  `refs/merge-requests/N/head`（关闭前的 MR 仍指向当时的旧历史）、别人的
  功能分支、以及本地遗留的备份分支。那些是**别的 ref 的责任**，让本分支的
  lint 因之报错并阻断属于误报（2026-12-09 实际发生过：CI 报 25 处 L4，
  源头是重写历史前遗留的 MR 921/944 的 ref，与本分支内容无关）。
- `-m` 让 merge commit 也参与 diff —— 否则「通过 merge 引入」的文件查不出来
  （`git log --name-only` 默认不对 merge commit 出 diff）。

判定「某路径是否在历史里出现过」时，务必用能捕获 merge 的方法：

```bash
git rev-list --objects <ref> | grep '<path>'    # ✓ 能捕获 merge 引入
git log --diff-filter=ACMR --name-only <ref>    # ✗ 漏掉 merge 引入的
```

### 3.1 环境要求：git

L1 靠 `git ls-files` 拿跟踪文件、L4 靠 `git log` 扫历史，都依赖 git。
**GitLab CI 的 `python:3.10-slim` 镜像不含 git**（Runner 的 checkout 阶段用宿主
机的 git 完成，但 job 脚本阶段在容器里跑），直接在容器里调 `git` 会报
`git: command not found`。原 `lint:commercial_leak` job 的 `before_script` 会
先装 git（同 `ai_code_review` job 的做法，走阿里云源加速）——该 job 已于
2026-12-15 移除。

脚本侧另有**无 git 兜底**：环境没有 git 时，
- `iter_tracked_files` 退化为**文件系统遍历**（含未跟踪文件，额外排除本地
  噪声目录 `data/`、`logs/`、`temp/`、`script/`、`gui-test-screenshots/` 等），
  L1/L2/L3 照常生效；
- `scan_history` 跳过 L4 并打印 `环境无 git，L4（git 历史）检查已跳过` 提示。

即：缺 git 只会让纵深防御的 L4 退化为「不检查」，**不会让整个 lint 崩溃或
失效**。GitHub Actions 的 `ubuntu-latest` runner 自带 git，`actions/checkout`
配 `fetch-depth: 0` 即可拿全历史，无需额外安装。

豁免登记在 `scripts/lint_commercial_leak_allowlist.txt`，格式：

```
<相对路径>            —— 整文件豁免
<RULE>:<相对路径>     —— 仅豁免某条规则的该文件
```

当前仅一条豁免：`L2:tests/llm/test_script_parser_three_prompt.py` —— 该文件对
商业拆分提示词做**断言锚点**（摘 10~40 字符短片段验证条款顺序与措辞），
提示词本体从企业包 Provider 白名单读取，未内嵌全文。

## 4. 历史重写操作手册

> 破坏性操作：所有 commit hash 变更，MR 需要重建，协作者必须重新对齐。

```bash
# 0. 备份（务必放在主仓目录之外，作为回滚保险）
git clone --mirror ssh://git@gitlab.perseids.cn:2333/aigc/comfyui_server.git \
    /home/appuser/comfyui_server_dev2.git-backup

# 1. 重写（只重写目标分支，其余 105 个远程分支不受影响）
git filter-repo --force --invert-paths \
    --path services/storyboard_spatial/three_composition.py \
    ...（26 条，见 1.1）... \
    --refs develop_f1124b

# 2. 清掉本地 filter-branch 遗留的 cascades ref 与 reflog，让旧对象不可达
git for-each-ref --format='delete %(refname)' refs/cascades/ | git update-ref --stdin
git reflog expire --expire=now --all && git gc --prune=now --aggressive

# 3. filter-repo 会移除 origin，需重新添加后强推
git remote add origin ssh://git@gitlab.perseids.cn:2333/aigc/comfyui_server.git
git push --force origin develop_f1124b
```

### 4.1 协作者需要做什么

```bash
git fetch origin
git reset --hard origin/develop_f1124b     # 或直接重新 clone
```

**不要**用 `git pull`（会尝试 merge 两条已分叉的历史）。本地若存在旧对象，
执行 `git reflog expire --expire=now --all && git gc --prune=now` 清理。

### 4.2 GitLab 侧

- 旧 MR（如 !944）因 hash 变更失效，需**重新创建**；旧 MR 的 diff 缓存可能
  仍持有旧 commit 内容，须在 GitLab 上删除旧 MR。
- 已合并 MR 的 source branch ref 会保留旧 commit，需在 GitLab 上删除对应
  分支。
- dangling objects 靠 GitLab 侧 GC 回收（默认周期内清理）；如需立即彻底
  清除，需联系 GitLab 支持清理 repository objects。

#### 4.2.1 MR ref 是独立于分支的历史残留

GitLab 为每个 MR 维护 `refs/merge-requests/<iid>/head` 与 `/merge` 两个
**隐藏 ref**，它们**不随源分支 force push 而更新**，会一直指向该 MR 当时的
历史。任何有仓库读权限的人都能直接取回：

```bash
git fetch origin refs/merge-requests/944/head      # 旧历史照单全收
```

**2026-12-09 实测**：106 个 MR ref 中有 3 个仍含商业实现路径 ——
MR **921**（`head` + `merge`）与 MR **944**（`merge`）。

git 协议**删不掉**这些 ref（`deny deleting a hidden ref`），只能在 GitLab
上关闭/删除对应 MR 让平台回收：

1. 在 GitLab 上关闭并删除 MR **921** 与 MR **944**；
2. 确认 ref 已回收：`git ls-remote origin 'refs/merge-requests/*'` 里不再
   出现这两个编号；
3. 复查全量是否还有残留（能捕获 merge 引入）：

```bash
git fetch origin '+refs/merge-requests/*:refs/remotes/mr/*'
for r in $(git for-each-ref --format='%(refname)' refs/remotes/mr/); do
  git rev-list --objects "$r" | grep -q 'three_composition.py' && echo "⚠ $r"
done
```

## 5. 提交前自查

```bash
python3 scripts/lint_commercial_leak.py --allow-file scripts/lint_commercial_leak_allowlist.txt
```

`L4` 报错说明**本分支历史**里又有商业实现路径——**不要**简单删掉当前文件了
事，必须重写历史（或确认该路径本就是公共层，并同步更新
`LEAKED_HISTORY_PATHS`）。

其它 ref（别的分支、残留 MR ref）的历史问题**不会**被这条 lint 拦到，
需按 §4.2.1 单独核查。

