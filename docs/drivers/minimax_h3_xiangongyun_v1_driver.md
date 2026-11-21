# minimax_h3_reference_xiangongyun_v1 驱动

## 概述

仙宫云自托管 ComfyUI 的 MiniMax H3 参考生视频驱动（实现方 ID **112**，挂载任务类型 37
`MINIMAX_H3_REFERENCE_TO_VIDEO`，供应商 `TaskProvider.XIANGONGYUN`）。

与 AutoDL.Art 驱动的本质差异：AutoDL 是托管工作流 API（简单参数表），本驱动直接对接
**原生 ComfyUI**——上传素材到实例、打补丁 27 节点 ref2v 图、`/prompt` 提交、`/history`
轮询、`/view` 取片后**先转存七牛再报 SUCCESS**（实例空闲关机后 ComfyUI 地址即失效）。

供应商级信息（API 端点/鉴权/计费/已知限制）见 [xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md)。

## 驱动文件

- `task/visual_drivers/minimax_h3_xiangongyun_v1_driver.py` — 驱动本体
- `task/visual_drivers/xiangongyun_instance_manager.py` — 实例生命周期管理器（含一键开通
  `deploy_instance` / `probe_provision_status` / `register_provisioned_instance` 与
  `XiangongyunApiError`）
- `task/visual_drivers/templates/minimax_h3_xiangongyun_ref2v_api.json` — 工作流图模板（27 节点）
- `api/admin.py` — `POST /api/admin/xiangongyun/provision`（deploy 提交）/
  `POST /api/admin/xiangongyun/provision/{uuid}/confirm`（进度单步推进 + 就绪写配置，
  契约与时序见 [xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md) 一键开通章节）
- `tests/base/test_minimax_h3_xiangongyun_v1_driver.py` / `tests/base/test_xiangongyun_instance_manager.py` /
  `tests/api/test_admin_xgy_provision.py`

## 异步/同步形态（重要）

- `submit_task` 为 **async**（httpx.AsyncClient；实例保障经 `asyncio.to_thread` 进线程，
  R4/R5 合规；`visual_task.py` L575 按 `iscoroutinefunction` 分派）
- `check_status` 为**同步 def**（`visual_task.py` L912 无 async 分派，同 AutoDL 驱动口径）；
  SUCCESS 前在调度线程内完成 `/view` 下载 + 七牛转存（几秒级阻塞，与 AutoDL 阻塞口径一致）
- 生命周期管理器为**纯线程实现**（threading.RLock + daemon 看门狗）：调度器每次任务新建
  事件循环（`scheduler.py` `_run_async_task`），asyncio 锁/后台协程跨循环失效，禁用

## 素材槽位

| 槽位 | 来源 | 上限 | 说明 |
|---|---|---|---|
| 参考图 ref_image_0~8 | `get_all_images_by_mode`（MULTI_REFERENCE） | 9 | 槽 0~5 为模板固定节点，6~8 动态追加 LoadImage（id 9000+） |
| 参考音频 ref_audio_0~2 | `_resolve_prompt_and_audios`（无对白自动跳过，口径同 RunningHub/AutoDL） | 3 | 槽 0 模板节点 157；槽 1/2 动态追加 LoadAudio（id 9100+） |
| 参考视频 | — | — | **无视频槽**：带视频任务 `validate_input_compatibility` 判不兼容（口径同 AutoDL） |

素材通道：外网 URL 先下载临时文件（try/finally 清理），再 multipart 上传实例
（`overwrite=true` + 随机后缀文件名防并发覆盖）；本地/局域网路径直读上传。

## 工作流图补丁（_build_graph）

| 节点 | 补丁 |
|---|---|
| 132 PrimitiveFloat | `value = duration`（秒，钳制 4-10）；节点 131 ComfyMathExpression 折算帧数 |
| 138 PrimitiveStringMultiline | 提示词（pipeline 优化结果优先） |
| 136 MiniMaxH3ReferenceToVideo | `width/height` **直接写字面量**（绕过 ResolutionSelector 的 UI combo 字符串）；ref_image/ref_audio 引用按素材数增删 |
| 137/156/187/190/191/192 LoadImage | 参考图文件名；空槽连节点带引用移除 |
| 157 LoadAudio | 音频文件名；全无音频时连节点带引用移除 |

### 分辨率映射（24G 显存约束）

| 平台档位 | 9:16 | 16:9 | 1:1 |
|---|---|---|---|
| P480 | 480×864 | 864×480 | 640×640 |
| P720 | **704×1280** | 1280×704 | 960×960 |

**刻意不用 768×1376**（1.06MP）：实测 640×1152（0.74MP）@124帧 峰值 23.8G/24.5G 压线，
1.06MP 必 OOM。非原生比例（4:3/3:2/21:9→横、3:4/2:3→竖）按方向归并并留 warning。
时长收窄 4-10s（15s/360 帧同因 OOM 不开放）。

## 实例生命周期（XiangongyunInstanceManager）

- `task_started()`（submit 前计数 +1）/ `task_finished()`（check_status 终态 -1）：
  计数 > 0 时看门狗不关机；提交失败路径 finally 回收，提交成功后计数留给终态回收
- `ensure_running()`：30s 状态缓存 → 查状态 → 关机则 boot（超时 180s）→ 轮询 ComfyUI
  `/system_stats` 就绪（超时 120s）；并发任务在 RLock 串行，首任务开机后其余命中缓存
- **空闲看门狗**（daemon 线程，60s 一轮）：`活跃任务==0` **且** ComfyUI `/queue` 空
  （防计数丢失误杀）**且** 空闲超 `xiangongyun.idle_shutdown_minutes`（默认 10，热更新）
  → `shutdown_release_gpu`；失败发 Sentry 下轮重试
- 服务重启自愈：`last_activity` 从进程启动起算，接管已 running 实例，无任务到期自动关停
- **一键开通完成登记** `register_provisioned_instance(uuid)`：开通端点写配置后调用——清状态
  缓存 + 重置空闲计时（防看门狗把刚开通、暂无任务的实例立刻关停）；fork 子进程 no-op
- **fork 安全（pid 守卫，口径同 download_io_pool/model/database _pool_pid）**：sync worker
  可回退 fork 启动方式，fork 只复制调用线程——子进程不继承看门狗线程却继承 RLock
  （父进程 ensure_running 持锁可达分钟级，fork 后即"永远锁死的锁"）。管理器全部公开
  入口在触碰锁之前先做 pid 漂移检测：子进程内 `task_started/task_finished` no-op、
  `ensure_running` 直接抛错（生命周期只允许主调度进程管理，防子进程与父进程竞态
  boot/关机）、`query_instance_status` 绕过共享缓存直查 API、看门狗永不启动。
  事故范式参照 2026-10-18 zjt_trial task 1186 假超时
  （docs/backend/sync_worker_spawn_cutover.md）

## 算力

`MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER = {4:5, 5:6, 6:7, 7:8, 8:9, 9:10, 10:11}`
（≈¥0.044/秒：0.9MP 成本 ~0.032 + 冷启动/空闲摊销余量；比 AutoDL 便宜 ~12%）；
480P 实现级倍率 `0.5`（成本比 ≈ 0.41/0.90）。DB `implementation_power` 可覆盖。

## 错误处理

- `error_type="USER"`：无参考图、素材上传失败等参数类错误，retry=False
- `error_type="SYSTEM"` + `retry=True`：实例开机失败/超时（ensure_running RuntimeError）
- `error_type="SYSTEM"` + `retry=False`：HTTP 非 200、响应格式异常、工作流执行失败、无视频输出
- check_status 中实例不可达：`ensure_running()` 拉起一次再重试，仍失败保持 RUNNING
  （交下一轮，不误判 FAILED——同 AutoDL 429/5xx 口径）

## 测试

```bash
uv run --with-requirements pytest tests/base/test_minimax_h3_xiangongyun_v1_driver.py \
  tests/base/test_xiangongyun_instance_manager.py tests/api/test_admin_xgy_provision.py \
  -v --basetemp=.pytest_tmp/xgy
```

80 用例：图补丁（时长/宽高/槽位增删/动态节点）、分辨率映射、兼容性、输出挑选
（-audio 优先）、提交成功/USER/SYSTEM/测试模式、check_status 五态、注册链路四点（27）、
管理器（缓存复用/开机/就绪等待/计数平衡/看门狗五分支 + 一键开通 deploy 解析/
XiangongyunApiError/探测降级/登记与 fork 隔离，38）、开通端点（幂等 409/force/错误文案
映射/to_thread 隔离/就绪写配置/中间态不写，15）。

## 真实联调记录

- 2026-11-12 实例 u4w430fjwu5avcqw（4090D 24G）直连 ComfyUI 实测：v1 冒烟（占位图+正弦波）
  124 帧 313.55s 出片但无音频流（音色参考非真人语音 → 音频分支空输出，字幕烧录出现）；
  v2 修正（真实首帧图 + rh_voice mp3 + 无字幕约束）→ AAC 137kbps 有声、首帧像素级锁定、
  无字幕，~¥0.27/轮。两条测试片均在本地 temp/。
- 驱动层 E2E（admin 配置后提交 type 37 真实任务观察自动开关机）待发版后执行。
