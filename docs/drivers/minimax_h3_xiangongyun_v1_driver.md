# minimax_h3_reference_xiangongyun_v1 驱动

## 概述

仙宫云自托管 ComfyUI 的 MiniMax H3 参考生视频驱动（实现方 ID **128**，挂载任务类型 37
`MINIMAX_H3_REFERENCE_TO_VIDEO`，供应商 `TaskProvider.XIANGONGYUN`）。

与 AutoDL.Art 驱动的本质差异：AutoDL 是托管工作流 API（简单参数表），本驱动直接对接
**原生 ComfyUI**——上传素材到实例、打补丁 27 节点 ref2v 图、`/prompt` 提交、`/history`
轮询、`/view` 取片后**先转存七牛再报 SUCCESS**（实例空闲关机后 ComfyUI 地址即失效）。

供应商级信息（API 端点/鉴权/计费/已知限制）见 [xiangongyun_comfyui_api_config.md](xiangongyun_comfyui_api_config.md)。

## 驱动文件

- `task/visual_drivers/self_hosted_comfy_base_driver.py` — 自托管 ComfyUI 通用机制基类
  `SelfHostedComfyBaseDriver`（acquire/绑定/failover/上传/轮询/转存机制；2026-11-25
  自本驱动抽取、2026-12-02 去 provider 化为中立基类，仙宫云/优云智算/AutoDL Pro 共用）
- `task/visual_drivers/xiangongyun_comfy_base_driver.py` — 仙宫云 provider 归属薄层
  `XiangongyunComfyBaseDriver`（provider 类属性 + 实例管理器，机制零差异）
- `task/visual_drivers/minimax_h3_xiangongyun_v1_driver.py` — 驱动本体（参考生特有
  素材解析 + 图构建；同族实现方见
  [xiangongyun_h3_workflows.md](../video/xiangongyun_h3_workflows.md)）
- `task/visual_drivers/comfyui_instance_pool.py` — 通用实例池基类（选择/熔断/绑定/看门狗）
- `task/visual_drivers/comfyui_instance_pool_registry.py` — provider 注册表（管理页/API 按 provider 泛化）
- `task/visual_drivers/xiangongyun_instance_manager.py` — 仙宫云平台 hook（一键开通
  `deploy_instance` / `probe_provision_status` / `register_provisioned_instance` 与
  `XiangongyunApiError`）
- `services/comfyui_instance_pool_db.py` — 调度预留与管理端池变更的跨进程命名锁
- `task/visual_drivers/templates/minimax_h3_xiangongyun_ref2v_api.json` — 工作流图模板（27 节点）
- `api/admin_comfyui_instance_pool.py` — 仙宫云 `provision/confirm/destroy` 端点 + 通用
  `/api/admin/comfyui-instance-pools*` 实例池管理端点（从 `api/admin.py` 拆出）
- `tests/base/test_comfyui_instance_pool.py`（通用池 fake adapter）/
  `tests/base/test_comfyui_instance_pool_registry.py` / `tests/api/test_admin_comfyui_instance_pool.py` /
  `tests/base/test_minimax_h3_xiangongyun_v1_driver.py` / `tests/base/test_xiangongyun_instance_manager.py` /
  `tests/api/test_admin_xgy_provision.py` / `tests/task/test_visual_task_uncertain_submission.py` /
  `tests/base/test_comfyui_instance_pool_db_lock.py`（真实测试库执行池锁；其余池测试把锁
  替换为 `nullcontext`）/ `web/tests/admin_self_hosted_instance_pool.test.js`
  排查入口见 [self_hosted_comfyui_instance_pool.md](self_hosted_comfyui_instance_pool.md) 的「故障排查」。

## 异步/同步形态（重要）

- `submit_task` 为 **async**（httpx.AsyncClient；通用池 acquire 经 `asyncio.to_thread` 进线程，
  R4/R5 合规；`visual_task.py` 按 `iscoroutinefunction` 分派）。acquire 内部已有平台/ComfyUI
  超时，不再套外层 `asyncio.wait_for`，避免后台线程完成预留但结果超时被丢弃
- `check_status` 为**同步 def**（`visual_task.py` 无 async 分派，同 AutoDL 驱动口径）；
  SUCCESS 前在调度线程内完成 `/view` 下载 + 七牛转存（几秒级阻塞，与 AutoDL 阻塞口径一致）
- 实例池运行态为**纯线程实现**（池锁 + 每实例锁 + daemon 看门狗）：调度器每次任务新建
  事件循环（`scheduler.py` `_run_async_task`），asyncio 锁/后台协程跨循环失效，禁用

## 素材槽位

| 槽位 | 来源 | 上限 | 说明 |
|---|---|---|---|
| 参考图 ref_image_0~8 | `get_all_images_by_mode`（MULTI_REFERENCE） | 9 | 槽 0~5 为模板固定节点，6~8 动态追加 LoadImage（id 9000+） |
| 参考音频 ref_audio_0~2 | `_resolve_prompt_and_audios`（无对白自动跳过，口径同 RunningHub/AutoDL） | 3 | 槽 0 模板节点 157；槽 1/2 动态追加 LoadAudio（id 9100+） |
| 参考视频 ref_video_0~2 | `ai_tool.video_path`（逗号分隔多路） | 3 | 2026-12-04 新增：槽 0~2 为模板固定 VHS_LoadVideo(196/197/198)，槽位超出动态追加（id 9200+）；空槽移除节点与引用；`validate_input_compatibility` 不再判视频不兼容（仙宫云/AutoDL Pro/Compshare 三池 ref2v 同步生效） |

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

## 实例池与绑定（通用 BaseComfyUIInstanceManager + XGY adapter）

- `acquire_instance(task_key, exclude=(), on_reserved=None)` 在 provider DB 命名锁内原子
  选择并预留实例，随后立即调用 `on_reserved(instance_id)` 同步持久化
  `extra_config.comfyui_instance`；网络开机/就绪在释放锁后执行。单实例配置保留旧排队
  行为，多实例默认每台一个活跃生成任务
- `release_instance(task_key, instance_id)` 只扣减该任务自己的预留，重复终态/跨实例
  释放为 no-op；恢复绑定只计数一次，避免重启后的旧任务扣减新任务计数
- `ensure_running(instance_uuid="")` / `comfyui_base_url(instance_uuid="")` 为旧公开入口
  兼容包装；状态缓存 30s，boot 超时 180s，ComfyUI 就绪超时 120s
- **空闲看门狗**（daemon 线程，60s 一轮）逐实例独立判断：无活跃/预留计数 **且**
  ComfyUI `/queue` 空 **且** 空闲超 `xiangongyun.idle_shutdown_minutes`（默认 10，热更新）
  → `shutdown_release_gpu`；关机前复查计数，单实例异常不阻断其他实例
- **熔断与拥堵**：连续基础设施失败 3 次熔断，冷却后半开单探测、失败指数退避封顶；
  `/queue` 忙碌只设置 short busy cooldown。实例就绪不会提前清零 fail_count，只有驱动
  获得有效 `prompt_id` 才 `report_instance_success`
- **failover**：目标实例上传失败/建连失败最多换一台并重新上传全部素材；HTTP 响应、
  读写超时或已获 prompt_id 后绝不换机，防止重复生成
- **轮询恢复**：`_apply_instance_binding(task_id, project_id, extra_config.comfyui_instance)`
  恢复内存绑定并按原实例轮询 `/history`、`/view`；服务重启后不能跨实例查 prompt_id。
  多实例缺绑定或绑定已摘池直接 FAILED；旧单实例任务可回退成员 0
- **一键开通登记** `register_provisioned_instance(uuid)`：清该实例状态缓存 + 重置独立
  空闲计时；fork 子进程 no-op
- **fork 安全（pid 守卫，口径同 download_io_pool/model/database _pool_pid）**：所有碰锁
  公开入口先 pid 漂移检测；子进程 acquire/ensure 抛错、release/report no-op、看门狗
  永不启动。事故范式参照 2026-10-18 zjt_trial task 1186 假超时
  （docs/backend/sync_worker_spawn_cutover.md）

## 算力

`MINIMAX_H3_XIANGONGYUN_720P_COMPUTING_POWER = {4:5, 5:6, 6:7, 7:8, 8:9, 9:10, 10:11}`
（≈¥0.044/秒：0.9MP 成本 ~0.032 + 冷启动/空闲摊销余量；比 AutoDL 便宜 ~12%）；
480P 实现级倍率 `0.5`（成本比 ≈ 0.41/0.90）。DB `implementation_power` 可覆盖。

## 错误处理

- `error_type="USER"`：无参考图等参数类错误，retry=False，不换实例
- `error_type="SYSTEM"` + `retry=True`：实例开机失败/超时（含目标实例上传、建连失败且仍
  有备选实例），最多换机一次
- `InstancePoolBusyError`：池内实例全部忙碌/冷却，返回 `retry_reason="UPSTREAM_CONGESTED"`，
  上层延迟重试且不消耗任务失败次数
- `submission_uncertain=True`：读写超时、HTTP 非 200/异常体、JSON 解析失败等上游可能已
  受理场景；驱动不换实例，`_handle_task_failure(..., allow_implementation_retry=False)`
  也禁止企业版切换实现方
- `result_uncertain=True`：prompt 已提交后成片下载/转存失败；终态 FAILED 同样禁止跨实现方
  重试，避免仙宫云与其他供应商重复计费
- 明确工作流执行失败、无视频输出或节点校验拒绝可按既有失败/企业版重试链路处理
- check_status 中实例不可达：只拉起绑定实例再重试，仍失败保持 RUNNING
  （交下一轮，不误判 FAILED——同 AutoDL 429/5xx 口径）

## 测试

```bash
uv run --no-python-downloads --python bin/python/cpython-3.10.20-windows-x86_64-none/python.exe \
  --with-requirements requirements.txt -m pytest \
  tests/base/test_comfyui_instance_pool.py \
  tests/base/test_minimax_h3_xiangongyun_v1_driver.py \
  tests/base/test_xiangongyun_instance_manager.py \
  tests/api/test_admin_xgy_provision.py \
  tests/task/test_visual_task_uncertain_submission.py \
  -v --basetemp=.pytest_tmp/xgy
```

覆盖图补丁、分辨率、素材槽位、acquire/release、原子并发分配、熔断/半开、busy 独立、
预留回调顺序、一次 failover、不确定提交/下载禁止重试、绑定持久化与重启恢复、同实例
轮询、独立看门狗、开通/销毁池化及跨进程活跃保护。测试数量以实际 `pytest -q` 输出为准。

## 真实联调记录

- 2026-11-12 实例 u4w430fjwu5avcqw（4090D 24G）直连 ComfyUI 实测：v1 冒烟（占位图+正弦波）
  124 帧 313.55s 出片但无音频流（音色参考非真人语音 → 音频分支空输出，字幕烧录出现）；
  v2 修正（真实首帧图 + rh_voice mp3 + 无字幕约束）→ AAC 137kbps 有声、首帧像素级锁定、
  无字幕，~¥0.27/轮。两条测试片均在本地 temp/。
- 驱动层 E2E（admin 配置后提交 type 37 真实任务观察自动开关机）待发版后执行。
