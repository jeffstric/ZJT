# 2026-12-08 H3 参考生视频走本地 ComfyUI 全量失败（尺寸非 32 倍数）

## 现象

- 用户侧：H3 参考生视频（image_to_video）默认实现方报「上游返回失败:
  ComfyUI 工作流执行失败: `['execution_start', 'prompt_id': '9c4c1dc9-…', 'timestamp': 1796720819061]`」，
  报错内容里没有任何真实原因。
- `logs/app.2026-12-08.log`：`Task 15392 / 15394 failed: ComfyUI 工作流执行失败: …`，
  实现方为 `user_module:vendor.test_i2v_api:image_to_video`（本地 ComfyUI `192.168.10.112:8188`），
  随后 `implementation_retry` 兜底切到 `minimax_h3_reference_autodl_v1`（id=108，AutoDL 云端）。
- 本地 ComfyUI `/history`：2026-12-08 14:28~17:06 共 **48 次提交全部失败**，
  报错完全一致（`status_str=error`，节点 10 `SamplerCustomAdvanced` 抛 `RuntimeError`）。

## 根因

`MiniMaxH3ImageToVideo` / `MiniMaxH3ReferenceToVideo` 节点在 ComfyUI 里声明
`width/height` 的 **step=32**（视频 VAE 空间下采样 16 倍再 patch 2），
而用户模块把 720p 档位写成了 `1280×720` / `720×1280`——720 不是 32 的倍数。

运行期：宽 1280 → latent 80 ✓；高 720 → latent 45（奇数），
而模型 patchify 栅格按 `floor(720/32)*2 = 44` 计算，44 ≠ 45 → 元素数对不上：

```
RuntimeError: shape '[1, 24, 1, 1, 22, 2, 40, 2]' is invalid for input of size 86400
  comfy/ldm/minimax/model.py:54 patchify_video → _cond_video_rows → _embed_and_pack
```

ComfyUI 把该节点标为 `execution_error`，工作流终态 `status_str=error`。

两个放大问题的因素：

1. **真实原因被吞**：`module_runtime/comfyui.py::history_failed()` 取 `status.messages[0]`，
   而 `messages[0]` 永远是 `execution_start`，真正的 `execution_error` 在第 3 条。
   界面上只剩一段无意义的 `['execution_start', {...}]`。
2. **同样的错在两个模块里**：`vendor.test_i2v_api`（图生视频）与 `vendor.ref2v_api`（参考图生视频）
   都写死了 720p = 720 档（ref2v_api 的 README 甚至写着「均为 32 的倍数」，但表里就是 720）。
   只有 `vendor.test_ref2v` 用工作流自带的 `ResolutionSelector(multiple=32)`，所以 12-03/12-04 的
   17 次手工验证全部成功。

## 证据

1. ComfyUI `/history` 全量统计：12-08 之后 48 次驱动提交 100% 失败，报错一字不差；
   12-03/12-04 走 `ResolutionSelector` 的 17 次全部 success。
2. 对照实验（在 192.168.10.112 上提交 5 帧 2 步的最小任务）：

   | height | 结果 |
   | --- | --- |
   | 704（32 倍数） | success |
   | 720（现行写法） | 同样的 shape 报错 |
   | 480（480p 档，32 倍数） | success |

   → 只有 720 档坏，480p 档（864×480 / 480×864）本身合法。

## 修复

1. **尺寸改回 32 的倍数**（两个模块各发一个 Release）：

   | 档位 | 16:9 | 9:16 |
   | --- | --- | --- |
   | `480p` | 864 × 480 | 480 × 864 |
   | `720p` | 1280 × 704 | 704 × 1280 |

   720p 档仍是 ~0.9MP（1280×704 = 0.90MP，与平台 MiniMax H3 0.9MP 档对齐），
   比例偏离 16:9 约 2%（节点官方默认 1344×768 本身也是 1.75）。
   `vendor.ref2v_api` 的 9:16 档改回需求脚本原本的 `704×1280`。

2. **提交前拦截**：两个模块新增 `invalid_size_reason()`，宽高非 32 倍数直接
   `Rejected(INVALID_SIZE)`，不再白烧一次推理。

3. **错误摘要不再吞原因**：`module_runtime/comfyui.py` 新增 `execution_error_detail()`，
   扫描 `status.messages` 找 `execution_error`，输出 `节点 + 异常信息`；
   `history_failed()` 改用它。

4. **Release 发布**（不可变发布，按 `docs/backend/user_modules.md` 的流程）：
   - `vendor.test_i2v_api` → `2.6.8+fix.size32-ea49c88a5d7de5df`（release_id=5）
   - `vendor.ref2v_api` → `2.6.8+fix.size32-39b3e1492d3e4de2`（release_id=6）
   - 两者均 `register_release` → `mark_release_ready` → `activate_release`，
     并触发 Supervisor `POST /v1/reload` 重启 Runner（旧 Release 转 draining）。

## 验证

- 单测：模块自带用例（`vendor.test_i2v_api` 27 项、`vendor.ref2v_api` 16 项）全绿；
  `tests/module_runtime/` 311 项全绿；CI lint（blocking_calls / migration_names /
  tool_executor_signature / frontend_xss）通过。
- 端到端：用新 Release 的真实驱动代码跑本地 ComfyUI（720p / 16:9 / 4 秒），
  ComfyUI 产出 `zjt_h3_i2v_00004-audio.mp4`，ffprobe 实测 **1280×704、107 帧、4.46 秒**，
  与新尺寸表一致（此前同参数秒失败）。

## 防复发

- MiniMax H3 尺寸节点的 32 倍数约束已写进两个模块的 README、`src/mapping.py` 常量
  （`SIZE_MULTIPLE`）与 manifest 的 `resolution` 描述。
- 任何新增/改尺寸的本地 ComfyUI 模块，改完必须先跑一次真实 `/prompt` 冒烟；
  ComfyUI 对 `step` 只做 UI 提示，不会拦截非法值。

## 相关文件

- `module_runtime/comfyui.py`（`history_failed` / `execution_error_detail`）
- `data/user_modules/modules/vendor.test_i2v_api/releases/2.6.8+fix.size32-ea49c88a5d7de5df/`
- `data/user_modules/modules/vendor.ref2v_api/releases/2.6.8+fix.size32-39b3e1492d3e4de2/`
- `tests/module_runtime/test_comfyui.py`（错误摘要用例）
