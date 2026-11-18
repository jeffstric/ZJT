# 仙宫云自托管 ComfyUI 接入配置

## 概述

仙宫云（xiangongyun.com）是按秒计费的 GPU 算力租赁平台。与 AutoDL.Art 的「托管工作流 API」不同，本项目对仙宫云采用**自托管 ComfyUI** 模式：租用固定实例、预装全套环境（ComfyUI 0.43.2 + MiniMax H3 模型 + 节点包），驱动通过 ComfyUI 原生 API（`/upload/image`、`/prompt`、`/history`、`/view`）直接提交工作流。

**核心优势**：出片成本约为 AutoDL.Art API 的 54%（实测 124 帧/640×1152 全片 313.55s ≈ ¥0.0268/视频秒 vs autodl 768p ¥0.05/秒），且支持 AutoDL 参考生系没有的**首帧锁定**（prompt 关键帧声明 + ref_image_0，2026-11-12 v2 实测第 0 帧与输入图几乎像素级一致）。

**生命周期约定**：固定实例模式——`xiangongyun.instance_uuid` 指向常驻实例，驱动按需开机、空闲 10 分钟自动 `shutdown_release_gpu` 关机停费，**不销毁实例**（关机后数据无限保留，随时再开机）。

## API 端点与鉴权

平台管理 API（实例生命周期）：

| 功能 | 方法 | 路径 |
|---|---|---|
| 实例状态 | GET | `{base_url}/open/instance/{uuid}` → `data.status` ∈ running / shutdown / shutdown_backing_up / booting |
| 开机 | POST | `{base_url}/open/instance/boot` body `{"id": uuid}`（gpu_model/gpu_count 省略则沿用关机前型号；**传空字符串会 Validate error**） |
| 关机释放 GPU | POST | `{base_url}/open/instance/shutdown_release_gpu` body `{"id": uuid}`（GPU 停费，磁盘按 ¥0.00003/GB/h 计费，数据保留） |
| 关机保留 GPU | POST | `{base_url}/open/instance/shutdown`（GPU 继续计费，仅重启用） |
| 关机销毁 | POST | `{base_url}/open/instance/shutdown_destroy`（数据全丢，本项目不用） |

- HOST：`https://api.xiangongyun.com`
- 鉴权：HTTP Header `Authorization: <token>`（裸 token，无 Bearer 前缀）
- Token 获取：登录 www.xiangongyun.com 控制台 → 账号管理 → 访问令牌 → 新增令牌
- 完整 API 文档：https://api-playground.xiangongyun.com （私有镜像 API 只有查/删，创建镜像走实例的 `saveimage`，且**必须先关机**，关机后经历 `shutdown_backing_up` 数据备份期才能操作）

ComfyUI 应用 API（任务执行，实例内自启，无鉴权）：

| 功能 | 方法 | 路径 |
|---|---|---|
| 就绪探测 | GET | `https://{uuid}-8188.container.x-gpu.com/system_stats` |
| 队列检查 | GET | `https://{uuid}-8188.container.x-gpu.com/queue` → `{"queue_running": [], "queue_pending": []}` |
| 素材上传 | POST | `https://{uuid}-8188.container.x-gpu.com/upload/image`（multipart，字段名 `image`，`overwrite=true`，音频同路） |
| 任务提交 | POST | `https://{uuid}-8188.container.x-gpu.com/prompt` body `{"prompt": graph, "client_id": ...}` → `prompt_id` |
| 历史查询 | GET | `https://{uuid}-8188.container.x-gpu.com/history/{prompt_id}`（空 dict = 尚未入历史） |
| 文件下载 | GET | `https://{uuid}-8188.container.x-gpu.com/view?filename=&subfolder=&type=output` |

容器公网地址公式：`https://{uuid}-{port}.container.x-gpu.com`（端口 8188 = ComfyUI）；实例内环境变量 `XGC_INSTANCE_ID`。

## 工作流与镜像

- **镜像**：私有镜像 `fec1c28f-8408-4a4e-bf2a-b943d581a1e6`（70GB）＝ ComfyUI_v0.43.2_纯净版 + KJNodes + rgthree + VideoHelperSuite + sageattention + H3 四模型（ref2va int8 21G / qwen3vl nvfp4 15.7G / video_vae fp16 5.2G / audio_vae fp32 0.6G）
- **工作流图**：`task/visual_drivers/templates/minimax_h3_xiangongyun_ref2v_api.json`（27 节点原生 ref2v 图，源自 RunningHub 工作流「全能参考+首帧+音频｜MiniMax H3声音角色双一致」的去 RunningHub 化转换，2026-11-11 实测）
- **模型再下载**（如需重建环境）：ModelScope `https://modelscope.cn/models/Comfy-Org/MiniMax-H3/resolve/master/<path>`（实测 324MiB/s，4100Mbps 端口跑满；**不要用 hf-mirror**——夜间限速 + aria2 长任务连接静默死亡）

## 计费

- GPU 按量按秒计费：4090D 24G ¥1.59/时（开机才计费，部署/开机过程不计费）
- 关机释放 GPU 后：磁盘 ¥0.00003/GB/h（约 61GB 已用 ≈ ¥1.6/月），镜像储存 30G 免费、超出同价
- **欠费自动销毁实例（不可恢复）**——注意账户余额
- 收费参考（2026-11-12 实测）：5s/640×1152 单条全流程 ~¥0.14；成本对比 autodl 768p ¥0.25/条

## 智剧通侧配置

| 配置键 | 说明 | 敏感 | 快速配置 |
|---|---|---|---|
| `xiangongyun.api_key` | 开发者 Token（访问令牌页创建） | 是 | 是 |
| `xiangongyun.base_url` | API 基础 URL（默认 https://api.xiangongyun.com） | 否 | 是 |
| `xiangongyun.instance_uuid` | 固定实例 UUID | 否 | 是 |
| `xiangongyun.idle_shutdown_minutes` | 空闲关机阈值分钟数（默认 10，热更新） | 否 | 否 |

涉及文件：`config.example.yml`、`config/default_configs.py`、`config_prod.base.yaml`、`config_dev.base.yml`、`config_unit.base.yml`（**三 base 文件必须同步，否则存量部署 init 导入 0 条**）、`web/js/admin.js`（PROVIDER_DEFINITIONS `xiangongyun_video` 卡，displayOrder 24）、`web/i18n/locales/{zh-CN,en}/admin.json`。

配置方式三选一：管理后台快速配置弹窗 / 后台 system_config 搜索 `xiangongyun.` / 本地 config.yml。

## 已知限制与红线

1. **运行期 ComfyUI 公网无鉴权**：`--enable-cors-header` 启动，实例 running 期间任何人可访问 8188 端口提交任务。空闲 10 分钟自动关机限制了暴露窗口；后续可改用带鉴权的启动命令
2. **24G 显存天花板**：640×1152@124帧 峰值 23.8G 压线；15s/360 帧或 768×1376（1.06MP）必 OOM——实现方已收窄为 4-10s / P480(0.41MP)/P720(0.90MP) 两档。长视频需 48G 卡（¥3.39/时，boot 接口可换卡）
3. **冷启动 ~2.5 分钟**（boot ~90s + ComfyUI 就绪 ~30s + 首次模型加载并入首次生成）
4. **单实例串行队列**：吞吐 ~11.5 条/时，并发需多实例
5. **欠费自动销毁**：调度侧应关注账户余额
6. `/usr/bin/shutdown`、boot 接口 `gpu_model/gpu_count` 传空字符串会 Validate error（省略字段即可）

## 后续待办

- [x] 配置层接入（api_key/base_url/instance_uuid/idle_shutdown_minutes）
- [x] 驱动 `minimax_h3_reference_xiangongyun_v1`（见 minimax_h3_xiangongyun_v1_driver.md）
- [x] 实例生命周期管理器（按需开机 + 空闲 10 分钟自动关机停费）
- [ ] 真实任务 E2E 验证（admin 填配置 → 提交 type 37 任务 → 观察自动开关机）
- [ ] 长视频/1344×768 在 48G 卡上的显存与时长适配
- [ ] ComfyUI 鉴权启动命令（消除公网暴露窗口）
