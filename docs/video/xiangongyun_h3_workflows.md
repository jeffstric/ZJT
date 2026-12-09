# 仙宫云自托管 ComfyUI 四工作流支持（ref2v / i2v / kfref / dh）

> 2026-11-25 迁移：把 RunningHub 上 4 个 MiniMax H3 生视频 AI App 迁到仙宫云自托管
> ComfyUI 链路（原生 `/prompt` API 直提交），不再依赖 RunningHub AI App。
> 物料来源：`temp/runninghub_h3_workflows/runninghub_h3_workflows_in_use_20261125.tar.gz`
> （编辑器实时提取的线上生效版，manifest.md 有背景）。

## 一、四个实现方总览

| 实现方 | ID | 任务类型 | RunningHub webapp | 模板（原生 API 图） | 驱动文件 |
|---|---|---|---|---|---|
| `minimax_h3_reference_xiangongyun_v1` | 128 | 37 参考生 | 2086470155902734337（39 节点） | `minimax_h3_xiangongyun_ref2v_api.json`（27 节点，存量） | `minimax_h3_xiangongyun_v1_driver.py` |
| `minimax_h3_i2v_xiangongyun_v1` | 129 | 34 图生 | 2086436470516174849（19 节点） | `minimax_h3_xiangongyun_i2v_api.json`（15 节点） | `minimax_h3_i2v_xiangongyun_v1_driver.py` |
| `minimax_h3_keyframe_ref_xiangongyun_v1` | 130 | 37 参考生 | 2108549232725680129（31 节点） | `minimax_h3_xiangongyun_kfref_api.json`（27 节点） | `minimax_h3_keyframe_ref_xiangongyun_v1_driver.py` |
| `digital_human_minimax_h3_xiangongyun_v1` | 131 | 35 数字人 | 2111473047642398722（41 节点） | `minimax_h3_xiangongyun_dh_api.json`（25 节点） | `digital_human_minimax_h3_xiangongyun_v1_driver.py` |

公共机制（acquire/绑定/failover/上传/轮询/转存七牛/输出挑选）在
`task/visual_drivers/self_hosted_comfy_base_driver.py`（`SelfHostedComfyBaseDriver`，
2026-11-25 自参考生驱动抽取、2026-12-02 去 provider 化；仙宫云经
`XiangongyunComfyBaseDriver` 薄归属层继承，行为不变，存量测试全过）。

### 调度路由

- 仙宫云实现方使用 `128–131`。普通队列 `generate_video_task` 排除自托管 H3 全集
  `SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS`（`128–137`），自托管队列
  `generate_video_xgy_task` 只取全集内的行。
- `TasksModel.list_by_type_and_status` 的 `implementation_id` 和
  `exclude_implementation_id` 支持单值或集合。自托管实例池拥堵时任务回到 `QUEUED`，
  延迟重试并保留原 `try_count`。

## 二、RunningHub webapp → 自托管 API 图的转换结论

### 转换方法

RunningHub AI App 是 webapp nodeId 注入（`nodeInfoList`）；自托管是原生
`/prompt` API（`{"prompt": {nodeId: {class_type, inputs}}}`，UI 图经 graphToPrompt
的精简格式）。每个工作流：① 剥离 UI 专属节点（MarkdownNote/Label/GetNode/SetNode/
Preview*/Fast Groups Bypasser，并把 Set/Get 解析成直连）；② mode=4（bypass）节点
按旁路语义理顺连线；③ 死代码节点（输出无消费者的链）删除；④ 驱动加载模板后按
任务打补丁再提交。

### 参考生：27 节点模板 vs RunningHub 39 节点版 diff（能力核对结论）

| 差异点 | RunningHub 版 | 自托管模板 | 结论 |
|---|---|---|---|
| 视频参考槽 ×2 | ImpactSwitch(165/166, select=2 默认旁路) + VHS_LoadVideo(158/164) | 槽 0~2 模板固定 VHS_LoadVideo(196/197/198)，超出动态追加（id 9200+）；空槽移除节点与引用 | **2026-12-04 已补齐**：模板加 3 个视频槽（format='None'+force_rate 24），驱动 `_patch_media_slots` 支持视频分支，`validate_input_compatibility` 不再判视频不兼容 |
| 音频槽 | 2 路 LoadAudio(155/163) 经 ImpactSwitch(167/168, select=2 默认旁路) | 槽 0 固定节点 157 + 槽 1/2 动态 LoadImage 式追加；无音频时移除节点与引用 | 语义等价（默认态=无音频；有对白时动态挂载） |
| 模型链 | UNET→PathchSageAttentionKJ(144)→PainterVRAM(146)→Guider/Scheduler | UNET→PathchSageAttentionKJ(146)→ModelPatchTorchSettings(152)→Guider/Scheduler | 都是 24G 显存优化节点，裁剪调优版已实测出片（任务 559/560/562），不动 |
| 图片槽 | 9 槽全固定 LoadImage | 6 槽固定 + 7~9 动态追加 | 等价 |

**结论（2026-12-04 更新）：参考视频槽已补齐。** 原口径「不改模板」针对的缺口已由模板 196/197/198 三个 VHS_LoadVideo 槽 + 自托管基类视频补丁分支解决（见 docs/drivers/minimax_h3_xiangongyun_v1_driver.md 素材槽位表）。

### kfref：激活子图与 ref2v 模板逐节点一致（仅一处差异）

kfref webapp（31 节点）里 SaveVideo/CreateVideo/EasyCache 都是 mode=4 旁路，
Fast Groups Bypasser 是 UI 开关；剥掉后激活图恰好就是 ref2v 的 27 节点（节点 ID
逐一相同）。唯一图差异：**kfref 把 188（LoadAudio）接到 136.ref_audio_1**（ref2v
模板里 188 是死节点）。新模板 `minimax_h3_xiangongyun_kfref_api.json` = ref2v 模板
+ 该接线。槽位语义与 RunningHub KFR 驱动代码一致（`assign_h3_keyframe_ref_pictures`）：
首帧固定 P1(137)、尾帧固定 P6(192)——注意 RunningHub 驱动 docstring 里"187=尾帧"
是陈旧描述，代码行为是 P6。

### i2v：RHMiniMaxH3FL2VA 节点族（已开源）

FL2VA 系与 ref2v（单一 MiniMaxH3ReferenceToVideo 超级节点）完全不同源：加载器三件套
（DiT/Qwen3-VL/双 VAE）→ FirstFrameCondition（首帧必填、尾帧可选）→ Target →
EmptyAVLatent → Encode（提示词）→ DualSigmaSampler（音视频双 sigma 联合采样）→
DecodeAV → VHS_VideoCombine。节点包 **RunningHub 已开源**：
`HM-RunningHub/ComfyUI_RH_MinMaxH3`（Apache 2.0）。

模板相对 webapp 的等价简化（少装 2 个插件）：
- 143 `CR Text`（Comfyroll）→ 核心 `PrimitiveStringMultiline`（纯字符串透传）
- 136 `INTConstant` + 138 `SimpleMath+`（comfyui_essentials，表达式 "a" 直通）→
  核心 `PrimitiveFloat`（时长 float 秒）
- 分辨率：与 ref2v 相同直写 `6.width/height` 字面量（480p 0.41MP / 720p 0.90MP 档位表
  `RESOLUTION_DIMENSIONS`，规避 1.06MP OOM 档），模板 115 ResolutionSelector 保留悬空

### dh_locked：裁剪后 25 节点

原 webapp 41 节点迁移为 25 节点 API 图，裁掉的部分：
- **AILab_QwenVL 图片描述链（249→223 SetNode）是死代码**（`text_aijuxi` 无消费者），
  不迁移（省掉 AILab_Sensors 包依赖）
- **AudioCrop 起止时间的 Any To String(225/226) + MathExpression(235) 链**（comfy-mtb
  依赖）→ 驱动直写字符串秒数：`start_time=str(开始秒数)`、`end_time=str(开始秒数+时长)`；
  212（生成秒数）节点随之移除
- SetNode/GetNode ×4、PreviewAudio/PreviewImage、MarkdownNote：UI 专属，解析成直连

保留的功能链（与 RunningHub 版同语义）：
```
209 LoadImage(人台图) → 195 ImageResizeKJv2(最长边 213, lanczos, 32 对齐)
    → 247.ref_image_0（247.width/height 直接取缩放结果 → 成片跟随图片比例）
215 LoadAudio → 224 AudioCrop(开始秒数 ~ 开始+时长)
    → 217 ZJTAudioLengthSeconds(裁后音频实长秒数；原 SoundFlow_GetLength 仓库已删，
      自研等价节点) → 132 → 131 折算帧数 → 247.length
    （成片时长严格等于音频实长，保证口型同步）
224 → 172 VRGDG_MiniMaxH3AudioDrive(av_latent←247, source_audio, audio_vae)
    → audio_driven_av_latent → 125.latent_image（音频驱动口型）
174 UNETLoader → 236 EasyCache → 175 PathchSageAttentionKJ → 124/126
```

## 三、参数映射表（RunningHub 注入点 → 自托管补丁点）

| 参数 | i2v (RH → XGY) | kfref (RH → XGY) | dh (RH → XGY) |
|---|---|---|---|
| 提示词 | 143.text → 143.value(PrimitiveStringMultiline) | 138.value → 138.value | 214.value → 214.value |
| 首帧/主图 | 114.image → 114.image | — （reference_images 按槽分配） | 209.image → 209.image |
| 尾帧 | 145.image → 145.image（无则删节点+5.last_frame 引用） | — | — |
| 参考图槽 | — | 137/156/187/190/191/192.image（P1 首帧/P6 尾帧/P2~5 参考） | — |
| 音频 | 无（FL2VA 模型生成音频） | 157/188.audio（无台词两路都不传） | 215.audio → 215.audio |
| 时长 | 136.value → 136.value(float, 4-10 钳制) | 132.value → 132.value(float, 4-10 钳制) | 212.value → 224.end_time=开始+时长（4-15，非法回退 10） |
| 分辨率 | 115.megapixels → 6.width/height 字面量 | 115.megapixels → 136.width/height 字面量 | 213.value → 213.value(max_edge) |
| 比例 | 115.aspect_ratio → 方向归并进宽高档位表 | 同左 | 成片跟随图片比例（195） |
| 开始说话秒数 | — | — | 229.value → 224.start_time(str) |

kfref 提示词优化变体：`resolve_h3_prompt_variant` 已把
`minimax_h3_keyframe_ref_xiangongyun_v1` 与 RH KFR 同分支（点名首尾帧→KFRef、
未点名→Ref2VA），接同一 `optimized_prompt` 回读逻辑。i2v 走 I2VA/FL2VA 变体，
dh 不走提示词优化（动作提示词由 prepare 侧 VL 生成后经 confirm 透传）。

## 四、镜像依赖（2026-11-25 /object_info 实测）

实例：`u4w430fjwu5avcqw`（浙江一区，RTX 4090 D 24G，镜像按 `image_save=true`
关机自动快照；SSH/Jupyter 凭证经 `/open/instance/{id}` 现取，不落盘）。

### 已在镜像 ✅

ImageResizeKJv2、EasyCache（comfy-core 0.30+ 内建）、ResolutionSelector、
PathchSageAttentionKJ、ModelPatchTorchSettings、PrimitiveFloat/PrimitiveInt/
PrimitiveStringMultiline、ComfyMathExpression、VHS_VideoCombine、LoadAudio、
LoadImage、INTConstant、MiniMaxH3ReferenceToVideo、
MiniMaxH3MemoryEfficientSageAttentionPatch；模型：`minimax_h3_ref2va_pruned_int8_convrot`
+ `minimax_h3_video_vae_fp16` + `minimax_h3_audio_vae_fp32` + `qwen3vl_32b_nvfp4_awq`。

### 缺口与安装方案

| 依赖 | 用于 | 来源 | 状态 |
|---|---|---|---|
| `HM-RunningHub/ComfyUI_RH_MinMaxH3` 节点包（RHMiniMaxH3FL2VA* 9 类） | i2v | github.com/HM-RunningHub/ComfyUI_RH_MinMaxH3（Apache 2.0） | ✅ 已装（2026-11-25，transformers 随包降级到 5.8.1；core comfy H3 节点不依赖 transformers，ref2v 链路不受影响） |
| FL2VA 模型 4 件：`MiniMax-H3-FL2VA-int8_convrot`(~34G) + `qwen3-vl-32b-int8_convrot`(~27G) + `MiniMax-H3-video_vae`(5.2G) + `MiniMax-H3-audio_vae`(0.6G) + `models/diffusers/MiniMax-H3/{FL2VA,Ref2VA}` 配置(~68MB) | i2v | ModelScope `Gluttony10/MiniMax-H3-INT8-CONVROT`（权重+configs 同仓，`--include` 按文件名挑下；turbo LoRA 不下，Ref2VA DiT 见下一行）+ ModelScope `MiniMax/MiniMax-H3`（--exclude "*.safetensors" 只拉配置） | ✅ 已装入统一镜像（2026-11-25，ModelScope 直连约 15 分钟；构建盘 117G 配额足够，无需扩盘；平台 deploy 的 `system_disk_expand` 参数实测全量误报「扩容系统盘大小超过最大值」，不可用）  |
| `vrgamegirl19/comfyui-vrgamedevgirl`（VRGDG_MiniMaxH3AudioDrive） | dh | github.com/vrgamegirl19/comfyui-vrgamedevgirl | ✅ 已装（2026-11-25，裁掉 412MB 示例 Workflows 后上传；minimax 音频驱动子树零额外 pip 依赖） |
| `christian-byrne/audio-separation-nodes-comfyui`（AudioCrop） | dh | github.com/christian-byrne/audio-separation-nodes-comfyui | ✅ 已装（2026-11-25） |
| ~~`fredconex/ComfyUI-SoundFlow`（SoundFlow_GetLength）~~ → **自研 `zjt-audio-length` 包（`ZJTAudioLengthSeconds`）** | dh | 原仓库已从 GitHub 删除（404）；自研节点语义等价：秒数 = 样本数/采样率 | ✅ 已装（2026-11-25） |
| `minimax_h3_ref2va_int8_convrot`（非 pruned，33.98GB；即 Gluttony10 仓的 `MiniMax-H3-Ref2VA-int8_convrot.safetensors` 改名，放 `models/diffusion_models/`） | ~~dh~~ **已弃用（2026-11-27）**：实测出整片噪声废片 | 同 FL2VA 渠道 | ✅ 文件仍在统一镜像内，但模板/驱动已改回 pruned（见下） |

### dh 权重口径修正（2026-11-27）：pruned 正确，非 pruned 是噪声

dh 源 webapp（2111473047642398722）节点 174 原值是非 pruned
`minimax_h3_ref2va_int8_convrot.safetensors`（34G）。它与 ref2v / kfref 用的 pruned 版
不是同一份权重（两者与 FL2VA DiT 字节数相同，`cmp` 内容不同）。

**结论演进（重要，勿再反复）**：

1. 2026-11-25 白天曾据「相邻帧平均差 0.51 vs 2.76」判定 pruned 画面冻结、改模板用
   非 pruned——**该判据是误判**（固定机位口播的相邻帧差天然低，<1 ≠ 冻结；而
   非 pruned 的高帧差实为整片噪声）。
2. 2026-11-25 晚目视复核推翻：仙宫云 48G/24G、Compshare 48G 三条 pruned 成片
   **全部正常（口型同步）**；非 pruned 成片是**整片噪声废片**（不可用）。
   pruned 的真实短板只是保不住参考图的身体/服装细节（只保住脸），综合仍远优于
   非 pruned。
3. 2026-11-27 模板 `minimax_h3_xiangongyun_dh_api.json` 节点 174 改回
   pruned，`test_build_graph_unet_name_matches_template` 同步锁定 pruned 值。

镜像内非 pruned 权重文件（34G）暂保留不删（避免重做镜像；后续可评估移除省 34G）。

### 节点包装机步骤（实例内）

```bash
cd <ComfyUI>/custom_nodes
git clone https://github.com/HM-RunningHub/ComfyUI_RH_MinMaxH3.git
git clone https://github.com/vrgamegirl19/comfyui-vrgamedevgirl.git   # 建议裁掉 412MB 示例 Workflows/
git clone https://github.com/christian-byrne/audio-separation-nodes-comfyui.git
# xgcos 软链补丁 ×4（必打，否则部署出来的实例上 i2v 不可用，见第六节）
# 脚本：镜像内 /root/zjt-image-notes/patches/ 或仓库 temp/xgy_migration/patches/
python3 <补丁目录>/patch_rh_listing.py   # 及 patch_rh_validate / patch_rh_return / patch_rh_gate
# SoundFlow_GetLength 的原包已下架；自研 zjt-audio-length 包（__init__.py 单文件）随部署上传
pip install "transformers>=4.57.0,<=5.8.1" accelerate sentencepiece einops   # RH 包要求
# 重启 ComfyUI（镜像 screen 启动器：python main.py --enable-cors-header --enable-manager ...）
```

装机实录（2026-11-25，实例 u4w430fjwu5avcqw）：
- GitHub 实例侧被墙：本机 `git clone`/ghfast.top zip 归档下载 → SFTP 上传解包
- `custom_nodes/<包>/` 必须有 `__init__.py`（纯 .py 文件不会被加载，踩过）
- pkill ComfyUI 时 pattern 要避开自匹配（`main[.]py`），否则 SSH 执行 shell 会被
  自己的命令行误杀
- 镜像 transformers 5.15.0 → 5.8.1（RH 包上限；core comfy_extras/nodes_minimax_h3.py
  走 comfy-kitchen，不 import transformers，ref2v 生产链路无感）

模型（实例内 ModelScope 国内直连；无需扩盘）：

```bash
pip install modelscope
modelscope download --model Gluttony10/MiniMax-H3-INT8-CONVROT \
  --local_dir <ComfyUI>/models/MiniMax-H3
# dh 用的非 pruned UNET（34G）：下到 models/ 之外再 mv 进去
modelscope download --model Gluttony10/MiniMax-H3-INT8-CONVROT \
  --include "MiniMax-H3-Ref2VA-int8_convrot.safetensors" --local_dir /root/ms_np
mv /root/ms_np/MiniMax-H3-Ref2VA-int8_convrot.safetensors \
  <ComfyUI>/models/diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors
modelscope download --model MiniMax/MiniMax-H3 \
  --local_dir <ComfyUI>/models/diffusers/MiniMax-H3 \
  --include "FL2VA/*" "Ref2VA/*" --exclude "*.safetensors"
```

（RH 包 README：flat 权重放 `models/MiniMax-H3/`，分片 release 的 config/tokenizer
放 `models/diffusers/MiniMax-H3/`，两者都必需；`model_root` widget 值 `MiniMax-H3`
即指向前者。）

## 五、E2E 证据

### kfref（2026-11-25 03:02，驱动直驱 E2E，5s@480P 竖屏）

- prompt_id：`623abdd0-c022-4951-9d3e-45d73880b0b3`（实例 `u4w430fjwu5avcqw`）
- 提交 → SUCCESS 全程 2m21s；产物七牛转存：
  `http://cdn.perseids.cn/2026-11-25/03/1795547094_12e97fbf.mp4`（签名 1h 有效，
  本地留档 `G:/tmp/xgy_migration/e2e_artifacts/kfref_623abdd0.mp4`，1.40MB）
- 核验：124 帧 @24fps = 5.17s（132=5 → 131 折算 124 帧，与设计一致）；
  480×864（480P 竖屏档位表）；含音轨（soun handler）+ h264

### dh 固定镜头（2026-11-25 03:06，驱动直驱 E2E，5s@max_edge 720）

- prompt_id：`aa41c0d9-aa21-4b1c-903f-77beda80519e`（实例 `u4w430fjwu5avcqw`）
- 提交 → SUCCESS 全程 ~1m10s；产物七牛转存：
  `http://cdn.perseids.cn/2026-11-25/03/1795547220_16e24579.mp4`
  （本地留档 `G:/tmp/xgy_migration/e2e_artifacts/dh_aa41c0d9.mp4`，309KB）
- 核验：124 帧 @24fps = 5.17s（AudioCrop 0-5s 裁剪 → ZJTAudioLengthSeconds 读实长
  → 帧数严格跟随音频）；704×384（人台图为横图，max_edge=720 → 32 对齐 704）；
  含音轨
- 过程记录：首跑暴露模板 217 仍引用已下架的 SoundFlow_GetLength（HTTP 400
  missing_node_type，`submission_uncertain` 正确拒绝重试），改自研
  `ZJTAudioLengthSeconds` 后通过——错误路径同时得到一次真实验证

### ⚠️ 更正：上面两次 dh「通过」是假阳性

03:06 的 aa41c0d9 与下面 20:50 的 e0cdb941，节点 174 用的都是 pruned 版
`minimax_h3_ref2va_pruned_int8_convrot`。流程跑完、出了带音轨的 mp4，但成片画面
冻结（数字人不说话，量化对照见第四节「dh 必须用非 pruned UNET」）。这两次只能证明
「链路能跑完」，不能作为 dh 可用的证据。dh 的有效证据是第五节末尾 d85a8285 那次。

### dh 固定镜头（2026-11-25 20:50，构建实例 4lriquajkstbmuf3，4s@max_edge 1280）

- prompt_id：`e0cdb941-ce22-4f86-84c1-59a73f7e6c84`；提交 → SUCCESS ~2m，0.98MB 含音轨
- 174 为 pruned 版，属假阳性（见上）。保留此条只为记录「节点包/模型在全新实例上
  自足可用」这一事实

### i2v 在 24G/56G 档：主机内存不足，不是显存（2026-11-25）

构建实例 `4lriquajkstbmuf3`（RTX 4090 D 24G / 56G 内存）上 i2v 连续 4 次被系统
OOM kill：bash 回显 `Killed`、python 无 traceback。实例本身没有重启——后台内存采样
进程跨这几次一直在记录、`/tmp` 日志连续追加、SSH 通道始终可用。每次死亡的时刻主机
内存都顶到 49–55G（共 56G，容器无 swap：zfs 不支持 swapfile、无 loop 设备）。

| 项 | 占用（ComfyUI 日志实测） | 说明 |
|---|---|---|
| TE bank（qwen3-vl int8 materialized） | 25.6G | RH 包 text_encoder 句柄常驻至队列结束 |
| DiT int8 权重 | 32G | 24G 显存只装得下 18.6G，其余 13.7G offload 到主机 |
| denoise 结束后的卸载/解码 | 追加约 18G | 死亡点固定在 `telemetry stage=denoise_loop` 之后 |

**缺的是主机内存，不是显存。** 显存没溢出：采样期间显存占用约 22.6G（24G 卡放得下），
采样循环完整跑完，日志里没有 CUDA 显存溢出；进程死在解码节点刚开始的时刻。那一刻
主机内存里同时存在两大块：

| 项 | 占用 | 为什么这一刻在 |
|---|---|---|
| 文本编码器（Qwen3-VL-32B int8）权重 | 25.6G | 加载后常驻，编码完不释放（`MiniMaxH3TextEncoder` 只有 GPU↔CPU 搬运接口，没有从内存释放的接口） |
| 被赶出显存的 DiT 权重 | 24G 卡上约 18.6G | 解码节点开头 `model_management.unload_all_models()` 给 VAE 腾显存 |

采样期间主机内存已用约 40G（其中文本编码器 25.6G），解码一开始被顶到 49G 以上，撞上
56G 上限。48G 卡档是同一机制、只是 DiT 整个 32G 被赶下来，所以那边峰值 73–79G。
准确的说法是 **i2v 需要约 80G 主机内存**，仙宫云只有 48G 卡这一档配得到（120G）。
RunningHub 的「24G」指显存，其主机内存应远高于 56G——这是推断，没有实测，但 RH 包
README 原文即称「除显存外还需要较大的主机内存」。

「现状跑不了」不等于「必然跑不了」：最大的可削减项是编码后仍常驻的 25.6G 文本编码器，
若在编码完成后释放、下个任务再加载，峰值可降到约 30G，56G 档就放得下。开源包没有
现成的释放/重载路径，需要改 `api/conditioning.py` 与 `runtime/qwen_encoder/encoder.py`
并上机实测，**尚未尝试**。代价是每个任务重新加载文本编码器（约多一分钟）；收益主要
是摆脱对长期缺货的 48G 档的依赖，按单计算成本与 48G 档相近。

两次都没救回来的尝试（结论：**都不要做**，已全部回退）：

- 模板 sampler `accel` 改 `off`：denoise 50 步完整跑完（230s），仍在最后的卸载处 OOM。
- RH 包 `DIT_LAYERWISE_PIN_MEMORY = False`：同样 OOM。

所以 i2v 模板保持源 webapp 的 `accel = manual-velocity`，`h3_settings.py` 不改
（pinned memory 保持上游默认 `True`）。这两项在 48G 档都实测通过。i2v 要可用只能换
更大内存的档位。

### 部署态全量验证（2026-11-25 09:43–10:06，RTX 4090 D 48G / 120G 内存）

实例 `q4asap986a15bew1`：由镜像 `6129d92b` 部署，再打上 4 个 xgcos 软链补丁、补入
非 pruned UNET、把 `DIT_LAYERWISE_PIN_MEMORY` 恢复为上游默认——这个磁盘状态随后被
原样保存为最终镜像 `10dce1bb`（第六节）。

验证方式：`temp/xgy_image_build/e2e_probe.py`。直接调用真实驱动的
`_parse_extra_config` / `_prepare_materials` / `_material_uploads` /
`_upload_media_to_comfyui` / `_build_submission_graph`，把驱动真正会提交的图投给实例
ComfyUI，轮询 `/history`，成片下载到本地 `e2e_out/` 留档。**不走**池调度
acquire/release、任务绑定落库、七牛转存、Sentry 告警——验证镜像不需要，也不该碰。

全部 5s @480P 竖屏（dh 为 max_edge 720），7 条全部出片：

| 用例 | prompt_id 前缀 | 耗时 | 成片 | 相邻帧平均差 / 最大 |
|---|---|---|---|---|
| ref2v（参考生：2 图 + 音色参考） | df0756f5 | 111s | 480×864，124 帧 @24fps，AAC | 6.40 / 11.9 |
| kfref（首帧参考混合） | 0a55f223 | 81s | 同上 | 6.07 / 12.5 |
| i2v 仅首帧（横图 1920×1080） | ce8cf767 | 343s | 480×864，124 帧，AAC 32k 立体声 | 5.16 / 107.7 |
| i2v 首帧+尾帧 | 90bb9e3b | 235s | 同上 | 3.72 / 101.5 |
| i2v 仅首帧（9:16 竖图） | e90e2327 | 305s | 同上 | 见下 |
| **dh（非 pruned，源取值）** | d85a8285 | 65s | 704×384，124 帧，AAC 48k | **2.76 / 15.2** |
| dh（pruned，对照组） | b15e5cc6 | 51s | 同上，仅 0.31MB | **0.51 / 1.9（冻结）** |

i2v 首帧保真度（SSIM，成片帧 vs 输入图缩放到 480×864）：

- 9:16 竖图首帧：**首帧 0.978**、中段帧 0.652、尾帧 0.613、无关图对照 0.428。首帧被
  忠实还原后画面正常演化——FL2VA DiT / 视频 VAE / Qwen TE 经软链补丁加载后接线正确。
- 首尾帧：尾帧 vs 尾帧输入 0.835，同一尾帧对首帧输入图 0.407（对照），尾帧条件生效。
- 横图首帧只得到 0.672（仅参考图工作流的首帧 0.55–0.57）：横图进竖屏画布时节点内部
  的裁切方式未知，对不齐时 SSIM 绝对值没有意义，只能算方向性证据，所以才补了竖图那次。

资源峰值（5s 采样）：i2v 主机内存 73–79G、显存 35–46G；dh 非 pruned 冷启动显存
47.1G、主机内存 4G。其余用例是连续跑的，RH 包会把上一个任务的模型驻留内存，峰值
含残留，不作数。

### 最终镜像 24G 档复验（2026-11-25 10:40–10:57，RTX 4090 D 24G / 56G 内存）

实例 `081u41a6a62sfso0`：**由最终镜像 `10dce1bb` 直接部署**，平台原生启动方式（没有
人为重启过 ComfyUI）。部署后校验：6 个模型文件齐全（均为 xgcos 软链、可读、大小正确）、
RH 加载器下拉项为原始文件名、所需节点类无缺失、`/root/zjt-image-notes/` 在位。

| 用例 | prompt_id 前缀 | 耗时 | 成片 | 相邻帧平均差 / 最大 |
|---|---|---|---|---|
| dh（非 pruned，模板取值，冷启动） | 035a9313 | 63s | 704×384，124 帧，AAC 48k | 2.76 / 15.2 |
| ref2v | 919444ba | 101s | 480×864，124 帧，AAC | 6.40 / 12.0 |
| kfref | 43a3c186 | 101s | 同上 | 6.07 / 12.5 |
| i2v | ccca152 | 404s 后 ComfyUI 被杀 | 无 | — |

三条成片的指标与 48G 档逐项相同（固定种子，跨档位可复现）。**dh 用非 pruned 在 24G/56G
档可用**（此前「该档 dh 通过」的记录都是 pruned 假阳性，这次才是有效证据）。

**i2v 在原生 24G 实例上的失败形态**（每 15 秒采样一次存活状态）：

| 时刻（实例时钟） | 现象 |
|---|---|
| 02:47:14 | 提交，可用内存 51G |
| 02:52:47 | 可用内存降到 10G；日志已走完 `denoise_loop`（108s）、停在 `residency park` |
| 02:53:02 | ComfyUI HTTP 无响应 |
| 02:53:17 | python 进程消失，可用内存回到 55G，启动器 screen 会话结束 |
| 02:53:17 → 02:58 | 崩溃后连续采样 20 次（约 5 分钟）：ComfyUI 始终无响应、python 进程数始终为 0、容器 PID 1 启动时间未变。平台**没有**重启容器，也**没有**拉起 ComfyUI；实例状态始终 `running`（GPU 照常计费） |

也就是说 i2v 误落到 24G 档实例，不只是这一单失败，而是把该实例打瘫：之后提交到它的
任务全部连不上，直到实例被重启。应用侧空闲看门狗（默认 10 分钟无任务 → 关机释放 GPU）
下次开机时会重新拉起 ComfyUI，算是兜底，但期间这台实例的 GPU 费用是白花的。
i2v 在最终镜像上走到的是和构建实例相同的死亡点（文本编码 → DiT 加载 → 采样循环
跑完），说明软链补丁后的加载路径在部署实例上工作正常；完整的 i2v 出片见上一小节。

### 成片机器质检方法（判定「真出片」而非「跑完出文件」）

`temp/xgy_image_build/media_check.py` + `ssim_portrait.py`（本地 `bin/ffmpeg`）：

- 逐帧亮度 `signalstats YAVG` 范围：抓全黑/全白。
- 相邻帧平均绝对差 `tblend=all_mode=difference,signalstats`：抓静帧。经验上 < 1
  基本是冻结，有运动的画面在 2.5 以上。
- 成片首/尾帧对输入图的 SSIM：抓条件帧不对应。务必用与成片同比例的输入图做一次。
- 局限：抓不了口型、画质、语义偏差，这些要人看。成片在 `e2e_out/`，建议过目。

### RH 包已知坑（E2E 过程实证）

- **encode cache 同图 keyframe 串线**：`media_conditioning/_impl.py` 的
  `encode_visual_condition_rows` 缓存键只含 `material_fingerprint`（不含
  `semantic_frame_index`）——首尾帧用同一张图时，第 2 帧命中第 1 帧缓存条目，
  contract 校验报 `condition_blocks[1] 的 semantic_frame_index 串线`。
  规避：i2v 首尾帧不能传同一张图（真实业务本就不同）。
- **`/upload/audio` 端点 405**（ComfyUI 0.43.2）：音频经 `/upload/image` 通用
  上传器落 `input/` 即可（LoadAudio/AudioCrop 按文件名读）。驱动本来就是这么上传的。
- 实例上 `pkill -f <模式>` 会连执行它的 SSH shell 一起杀（命令行里含同样的字符串），
  模式要写成 `memwatch_prob[e]` 这类不自匹配的形式，且命令其余部分不能再出现原串。

### E2E 方式说明

并行会话那几条（623abdd0 / aa41c0d9）是**驱动全链路直驱**：独立进程实例化驱动 →
真实 acquire/开机 → 上传 → /prompt → 轮询 → 转存七牛，与调度器同口径调用
`_apply_instance_binding` + `check_status`（脚本 `temp/xgy_migration/e2e_driver.py`）。
不走本地 13009 HTTP 服务：该服务由用户自启且运行旧代码，重启需用户配合。调度回写与
实现方选择逻辑由 `tests/task/` 路由单测覆盖；ref2v 同基类链路已有完整服务端 E2E
（任务 559/560/562）。

本会话的部署态验证用的是上面介绍的 `e2e_probe.py`，比前者少了池调度与落库，多了
成片机器质检。

## 六、全工作流统一镜像（2026-11-25 构建）

**镜像 ID：`10dce1bb-da11-47b0-b8ce-89e1485a6ae9`**（私有，173.7GB）。由实例
`q4asap986a15bew1` 清理后关机、`saveimage` 产出；该实例盘上的状态就是第五节
「部署态全量验证」里 7 条全部出片的那个状态。

### 镜像内容

- 底座：平台官方 ComfyUI 0.43.2 + KJNodes / rgthree / VHS（沿用 fec1c28f）
- 节点包（`custom_nodes/`）：`ComfyUI_RH_MinMaxH3`（d6c5f7b，含 4 个软链补丁）+
  `comfyui-vrgamedevgirl`（12adc26）+ `audio-separation-nodes-comfyui`（ac33956）+
  `ComfyUI-SoundFlow`（a84992b，huixingyun fork，原仓库已删）+ 自研
  `zjt-audio-length`（`ZJTAudioLengthSeconds`）；transformers 固定 5.8.1；
  新增的四个包已裁掉 `.git`（仅 vrgamedevgirl 的就有 369MB）；RH 包的
  `h3_settings.py` 未改动（pinned memory 为上游默认）
- 模型（部署后大文件均为 xgcos 软链，不占实例盘）：
  - `diffusion_models/minimax_h3_ref2va_pruned_int8_convrot`（ref2v / kfref）
  - `diffusion_models/minimax_h3_ref2va_int8_convrot`（dh，非 pruned，33.98GB）
  - `MiniMax-H3/`：`MiniMax-H3-FL2VA-int8_convrot` + `qwen3-vl-32b-int8_convrot` +
    `MiniMax-H3-video_vae` + `MiniMax-H3-audio_vae`（i2v，共 67G）
  - `diffusers/MiniMax-H3/{FL2VA,Ref2VA}` 配置（68MB）；共用 qwen3vl nvfp4 + 双 VAE
- 镜像内自带说明与补丁备份：`/root/zjt-image-notes/`（README.md + patches/）——RH 包
  没有 .git 元数据，不留这份说明就没人知道它被改过。

### xgcos 软链层：部署后模型都是软链，RH 包必须打 4 个补丁（已烘焙进本镜像）

平台部署实例时把 `models/` 下的大文件替换成指向 `/.xgcos/.links/<uuid>.safetensors`
的软链。ComfyUI 核心节点按目录项名列出模型，不受影响（ref2v/kfref/dh 的模型一直是
软链）。但 `ComfyUI_RH_MinMaxH3` 按 `resolve()` 之后的文件名判定组件类型与分区，
软链下拿到的是 uuid 名：加载器下拉项变成 `38f5d9ea-….safetensors`，按文件名选择被拒，
**i2v 完全不可用**。中间镜像 `6129d92b` 就是没有这组补丁的版本，部署出来的实例上
i2v 跑不了。

| 补丁 | 文件 | 函数 | 作用 |
|---|---|---|---|
| patch_rh_listing | runtime/components/_impl.py | `list_h3_weight_files` | 列表保留目录项名（去重仍按 resolve） |
| patch_rh_validate | runtime/components/_impl.py | `validate_weight_partition` | 命名校验先看入口名 |
| patch_rh_return | runtime/components/_impl.py | `validate_weight_partition` | 返回入口路径而非 uuid 路径 |
| patch_rh_gate | api/_shared.py | `_resolve_selected_component` | gate 后不再 `.resolve()` |

补丁脚本：镜像内 `/root/zjt-image-notes/patches/`，仓库内
`temp/xgy_migration/patches/`（temp 目录不入库）。**重烘焙镜像或升级/重装该包后必须
重打**，否则 i2v 会在下拉项校验处静默失效。验证办法：`/object_info/
RHMiniMaxH3FL2VAModelLoader` 的 `transformer_path` 首项应是
`MiniMax-H3-FL2VA-int8_convrot.safetensors`。

### 镜像状态

- 保存前的实例盘上 7 条全部出片（第五节）。
- **镜像本身已成功部署并复验**（2026-11-25 10:38，24G 档，实例 `081u41a6a62sfso0`）：
  部署态校验全绿，dh / ref2v / kfref 真实出片，i2v 的失败形态也已记录（第五节）。
- 尚未在 48G 档用最终镜像重跑 i2v：保存镜像后 48G 档一直缺货（公开部署页「暂无可用」）。
  i2v 的完整出片证据来自保存前的那块盘（与镜像内容一致），不是来自镜像的再次部署。
  48G 到货后用
  `comfyui_env=prod uv run --with-requirements requirements.txt python temp/xgy_image_build/e2e_probe.py <实例UUID> i2vfl`
  补一次即可闭环。

### 构建过程平台坑（复用价值）

- 平台 deploy 的 `system_disk_expand` / `system_disk_expand_size` 参数**全量误报**
  「扩容系统盘大小超过最大值」（10G/30G/50G/64G/200G 全拒，公共镜像同样）。实际
  不需要扩盘：构建实例上落盘 81G/117G 即可容纳全部权重。
- 「可用GPU不足」至少有四种成因：缺 `data_center_id`（历史事故）、该档真缺货、
  机房库存瞬时波动、账号层面限制。2026-11-25 10:17–10:34 的实测：两个档位对三个不同
  镜像一律被拒（包括最初能部署的基础镜像），公开部署页显示 24G 有货，约 17 分钟后
  同样的请求在 24G 档成功——账号侧没有任何变化，所以是浙江一区的库存波动。排查顺序：
  先用最初能部署的镜像试同一档位 → 被拒说明不是镜像问题 → 看公开部署页
  https://www.xiangongyun.com/deploy 的 GPU 状态（不需登录）→ 隔一两分钟重试。
- **计费规则**：先使用后扣费，欠费后平台自动销毁容器且不可恢复；镜像空间 30G 免费，
  超出 0.00003 元/GB/小时。本镜像与中间镜像合计 313GB，本次构建留下的三台实例的保留盘再各约
  140–175GB，全部闲置时账号存储费约 ¥0.6/天（构建前约 ¥0.14/天）。
- SSH：paramiko 第二次快速连接会被网关拒绝（AuthenticationException，密码并没变），
  用 OpenSSH + `SSH_ASKPASS` 稳定。Windows 下经 subprocess 管道送脚本要走字节流，
  text 模式会把 `\n` 变 `\r\n`。
- 实例侧 GitHub 直连不稳（fetch-pack 断流），ghproxy.net / gh-proxy.com 可用；
  开机后 zfs clone 恢复是异步的，`du`/`df` 因共享块偏小，以文件存在为准。
- 本地 MySQL（13315）由手动起的 mysqld 承载，跨会话会退出；驱动读不到库配置时
  E2E 脚本会在 `_validate_required` 处抛 `DriverConfigError`。

### 关于「长任务约 8–11 分钟后被平台打断」——两种观察并列，未定论

- **并行会话**（旧实例 `u4w430fjwu5avcqw`）：每次开机约 8–11 分钟实例被关机 / 容器
  重启、ComfyUI 队列清空，GPU 满载与 SSH 心跳都挡不住，判断为平台自动关机，并建议
  跑 i2v 前在控制台关掉自动关机（脚本 `temp/xgy_migration/e2e_i2v_heartbeat.py`）。
- **本会话**（构建实例 `4lriquajkstbmuf3`，同一基础镜像 fec1c28f、同为 24G/56G 档）：
  实例从 02:20 连续运行到 04:56 主动关机，其间 4 次 i2v 都是 python 进程被系统 OOM
  kill——采样进程与 `/tmp` 日志跨这几次连续，容器没有重启、实例没有关机；每次死亡
  时主机内存都顶到 49–55G。
- 两者时间窗吻合（FL2VA 冷加载 + 采样约 8–10 分钟）。更统一的解释是：56G 档跑 i2v
  必然 OOM → ComfyUI 主进程死亡 → 平台拉起容器或看门狗重新开机 → 表现为「实例被
  关机 / 重启、队列清空」。**这是推断，没有在旧实例上复核**；复核办法是复现时看
  ComfyUI 日志尾部有无 `Killed`，并同步记录 `free -g`。此前记录（2026-11-19）的
  账号级自动关机是「GPU 闲置 1h30m → 关机释放 GPU」，与 8–11 分钟对不上。

### 档位矩阵（实测）

| 档位 | ref2v / kfref（128/130） | dh（131，非 pruned） | i2v（129） |
|---|---|---|---|
| RTX 4090 D 24G / 56G 内存（¥1.59/h） | ✅ 生产在用（任务 559/560/562、kfref 623abdd0）；最终镜像复验 101s / 101s | ✅ 63s（非 pruned，最终镜像复验） | ❌ 约 7 分钟后 ComfyUI 被杀且不自恢复 |
| RTX 4090 D 48G / 120G 内存（¥2.59/h） | ✅ 111s / 81s | ✅ 65s | ✅ 235–343s（冷启动含加载） |

对生产的影响：

- 一键开通（`XGY_PROVISION_GPU_MODEL`）默认 24G 档。该档用最终镜像可跑 ref2v / kfref /
  dh 三条；i2v（129）任务若落到该档实例，会在约 7 分钟后把 ComfyUI 进程 OOM 掉，实例
  瘫到下次重启，期间 GPU 照常计费。所以换镜像之前必须有 i2v 的准入保护（第七节）。

## 七、遗留

1. **i2v 准入保护待决策（换默认镜像的前置条件）**：i2v 落到 24G 档实例必然把实例打瘫。
   可选做法：驱动提交前读实例 `/system_stats` 的 `ram_total`，不足（48G 档为 120G）直接
   判不兼容，让实现方选择跳过该实例；或池成员按档位登记、按实现方路由。
2. 一键开通默认部署的仍是仅支持 ref2v 的公开镜像 `fec1c28f`。**换镜像已经不需要改代码**：
   机型 / 机房 / 镜像 / 镜像类型是后台动态配置 `xiangongyun.provision.*`（2026-11-25 去硬编码，
   用法见 `docs/drivers/xiangongyun_comfyui_api_config.md`「换镜像 / 换机型」）。切换的两个
   前置条件不变：① 新镜像是私有的，而一键开通用的是终端用户自己的 Token，必须先在网页
   控制台把它分享为社区镜像（开放 API 没有这个端点）；② 先落地上一条的 i2v 准入保护。
3. 48G 档缺货，最终镜像上的 i2v 没有再跑一遍（见第六节「镜像状态」）。
4. **本次构建的临时资源已清理完毕**（2026-11-25，按用户指示）：中间镜像 `6129d92b`
   （`POST /open/image/destroy {"id": <镜像ID>}`，接口文档把参数标签误写成「实例ID」，实际传
   镜像 ID）与三台构建实例 `4lriquajkstbmuf3` / `q4asap986a15bew1` / `081u41a6a62sfso0`
   （`POST /open/instance/shutdown_destroy {"id": <实例ID>}`）均已销毁。关机实例的保留盘无法
   单独释放，只能销毁实例；三台的内容都已在镜像里，没有数据丢失。账号内现存：生产实例
   `u4w430fjwu5avcqw`（全程未动）、镜像 `10dce1bb`（最终，私有）与 `fec1c28f`（社区公开，
   一键开通的默认镜像）。闲置存储费约 ¥0.25/天（生产实例盘约 ¥0.095 + 两个镜像约 ¥0.16）。
5. **让 i2v 挤进 56G 档的改造未尝试**：编码完成后释放 25.6G 文本编码器、下个任务
   懒加载（见第五节）。做成后 i2v 不再依赖缺货的 48G 档；需改 RH 包并重烘焙镜像。
6. kfref 沿用 4-10s 钳制（RunningHub 版 4-15s）：同一张 27 节点图在 24G 显存的
   实测红线，与 ref2v 收窄口径一致。
7. dh 11-15s 长档在 24G 显存未实测（配置先保持开放，由 implementation_power 兜底）。
8. `RHMiniMaxH3FL2VAEncode` 的「自行生成视频」widget 经 /object_info 确认为前端专属
   （节点无该输入），模板已按实际 schema 裁剪。
9. 仓库里另有一套非本方案的模板 `minimax_h3_i2v_api.json` /
   `minimax_h3_dh_locked_api.json`（无驱动引用），来源待与用户确认后决定去留。
10. 构建与验证脚本都在未入库的 `temp/` 下（`temp/xgy_image_build/`、
   `temp/xgy_migration/`）。镜像的 4 个补丁只有 `temp/xgy_migration/patches/` 和镜像
   内 `/root/zjt-image-notes/patches/` 两份，建议择一入库。
11. **局域网 jeffS7 上的数字人模板同样是冻结的**（2026-11-25 实测）：S7 的
    `task/visual_drivers/templates/minimax_h3_dh_locked_api.json` 节点 174 也用了 pruned 版，
    成片相邻帧差 0.96、逐帧亮度范围仅 64.4–65.2。S7 机器文档里「四条工作流冒烟 4/4 通过」的
    数字人一条是假阳性（判据只有 h264 + aac 双流），kfref 那条与 ref2v 用了相同输入、成片逐字节
    相同，没有验证它自己的槽位语义。i2v 在 S7 上走的是 ComfyUI 0.46 官方原生节点
    `MiniMaxH3ImageToVideo`（18 节点），与本文的 RH 节点包实现是两条不同路线。
    S7 执行历史快照、界面提交的 33 节点完整参考生工作流原样导出件和五条成片的质检结果在
    `temp/s7_api_json_export/`（见其中 PROVENANCE.md），后续任务说明见
    `temp/s7_comfyui_api_json_prompt.md`。
