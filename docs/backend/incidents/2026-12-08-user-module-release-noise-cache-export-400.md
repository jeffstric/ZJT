# 2026-12-08 用户模块 Release 夹带 .pytest_cache 导致导出 400

## 现象

后台「接口模块」页点**导出** Release 失败：

```
HTTP 400
{
  "success": false,
  "error_code": "user_module_operation_failed",
  "error": "压缩包内存在与接口模块无关的内容: '.pytest_cache'；Release 顶层只允许:
            README.md / manifest.json / src / tests / vendor。请只打包 Release 目录
            （modules/<模块>/releases/<版本>/）内的文件，若把外层文件夹一起打包，
            请确保压缩包内只有这一个顶层目录"
}
Request URL: /api/admin/user-modules/vendor.ref2v_api/releases/6/export?format=zip
```

## 根因

发布 Release 时把**工具缓存目录**一起拷进了 Release 目录。

`.pytest_cache` 是跑单元测试留下的产物（`v/cache/nodeids`、`CACHEDIR.TAG` 等），
在 Release 顶层属于「与接口模块无关的内容」。而 Release 内容的校验
（`services/user_module_import_service.py::validate_release_content`）对顶层做**白名单**，
只放行 `README.md / manifest.json / src / tests / vendor`，
白名单之外的名字一律拒绝 → 导出（`create_release_export` 先跑 `validate_release_dir`）直接 400。

本次的触发路径：命令行发布新 Release 时，用 `shutil.copytree` 整目录拷贝，
拷贝源目录里刚跑过 pytest，带着 `.pytest_cache`。

这不是个案——平台自己的发布流程（`module_runtime/generation.py` 的 staging→release 拷贝）
同样是把 staging 目录整个拷过去，AI 生成模块时跑过测试的 staging 一样会带缓存目录。

## 修复

1. **内容校验放行工具缓存目录**：新增 `USER_MODULE_RELEASE_NOISE_DIRNAMES`
   （`.pytest_cache` / `.mypy_cache` / `.ruff_cache` / `.tox` / `.ipynb_checkpoints`），
   `_is_release_noise()` 判定「路径任一段是噪声目录」即视为噪声 →
   顶层白名单检查放行、rglob 扫描跳过，导出/导入不再被杂物挡住。
2. **摘要忽略工具缓存目录**：`compute_release_digest(..., ignore_noise_dirs=True)`（默认）
   跳过缓存目录下的文件，同一份代码在不同机器上得到同一摘要。
   兼容存量：把「含缓存目录」的旧算法保留为 `release_digest_matches` 的兜底候选，
   早期把缓存算进摘要的 Release 仍能校验通过（本次的 release 5/6 就是这种）。
   未升级的平台不认识噪声目录，但新发布的 Release 目录里没有缓存目录，
   两边算出的摘要仍然一致 → 跨版本兼容不受影响。
3. **发布拷贝剔除缓存目录**：`generation.py` 的 staging→release 拷贝跳过噪声目录，
   以后的 Release 产物天然干净（发布流程与摘要规则一致）。
4. **重发干净 Release**：`vendor.test_i2v_api` → `2.6.8+fix.cleanpkg-6d954eb23f547a66`
   （release_id=7）、`vendor.ref2v_api` → `2.6.8+fix.cleanpkg-92d86cf920324881`（release_id=8），
   均已激活；含缓存的 5/6 转 draining，导出同样可用（校验放行）。

## 关联发现（非本次改动引入）

发布后 17:59~18:03 有 3 个平台任务在本地 ComfyUI 上排队 15 分钟后
`MODULE_JOB_TIMEOUT`（模块 `operation_timeout_seconds=900`）。查 ComfyUI 侧：

- 修复后的尺寸**已生效**——任务没有再秒失败，而是正常排队/执行
  （prompt `367b0576` 一直在 ComfyUI 的 running 队列里）；
- 超时原因是**单卡排队 + 时长**：10 秒档在 720p 下约 245 帧，本机实测 107 帧就要 ~10 分钟，
  15 分钟 deadline 装不下。

→ 本地 ComfyUI 路径的 `operation_timeout_seconds`（900）对长视频偏紧，需要按
时长档位放宽，或让平台按 duration 动态给 deadline。属独立待办。

## 防复发

- 发布命令/脚本必须排除工具缓存目录（`shutil.copytree(..., ignore=...)`）；
  平台的发布流程已按此规则剔除。
- 模块自带的 `tests/` 目录跑测试时，pytest 缓存落在 **Release 根目录**；
  在 Release 目录内跑测试要加 `-p no:cacheprovider` 或把 rootdir 指到别处。
- `docs/backend/user_modules.md` 已补「Release 产物不得夹带工具缓存目录」的约束。

## 相关文件

- `config/constant.py`（`USER_MODULE_RELEASE_NOISE_DIRNAMES`）
- `module_runtime/manifest.py`（`compute_release_digest` / `release_digest_matches`）
- `module_runtime/generation.py`（发布拷贝剔除噪声目录）
- `services/user_module_import_service.py`（`_is_release_noise`）
- `tests/module_runtime/test_manifest.py`、`test_generation.py`、`test_user_module_export.py`
