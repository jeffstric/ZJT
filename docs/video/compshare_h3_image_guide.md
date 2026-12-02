# Compshare 社区镜像使用指南（MiniMax H3 四合一 ComfyUI）

> 面向「拿到社区镜像 compshareImage-1y50vmx6jtie 的使用者」的操作文档。
> 发布用富文本版：`temp/compshare/publish_readme.html`（与本文同步维护）。
> 内部构建与 E2E 验证记录：`compshare_h3_deployment.md`。


# MiniMax H3 四合一 ComfyUI 环境（参考生 / 首帧参考 / 图生视频 / 数字人口型）
一套镜像跑通 MiniMax H3 视频生成的四种玩法，模型 143GB 全内置、开箱即跑。已在本平台 RTX 4090（48G 显存 / 96G 内存）实例上完成四种工作流的真实出片验证（124 帧 @24fps、含音轨）。
## 一、镜像内容

- ComfyUI 0.43.2（Python 3.12 / torch 2.13.0+cu132，conda 环境 `py312`）
- 官方 H3 节点（comfy_extras 内置，走 comfy-kitchen CUDA 内核）+ RH 图生视频节点族（已打软链补丁）+ 数字人音频驱动节点（VRGDG 12adc26 定版 + AudioCrop + ZJTAudioLengthSeconds）+ KJNodes / rgthree / VHS
- 模型 143GB 全内置（无需下载）：

- `diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors`（21G，**参考生 / 首帧参考 / 数字人统一用这份**）
- `diffusion_models/minimax_h3_ref2va_int8_convrot.safetensors`（34G 非 pruned，备用，**勿用于数字人**）
- `text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`（15.7G）
- `vae/minimax_h3_video_vae_fp16.safetensors` + `minimax_h3_audio_vae_fp32.safetensors`
- `MiniMax-H3/` 图生视频四件套（FL2VA DiT 34G + Qwen3-VL 27G + 双 VAE）与 `diffusers/MiniMax-H3/{FL2VA,Ref2VA}` 配置

- ffmpeg / ffprobe 已安装（PATH 内可用）
- 说明与补丁备份在实例内 `/root/zjt-image-notes/`

## 二、机型与部署

| 用途 | 显卡 | 主机内存 | 系统盘 |
|---|---|---|---|
| 参考生 / 首帧参考 / 数字人 | RTX 4090（24G 显存档即可） | ≥64G | ≥220G |
| 加图生视频（i2v） | 4090_48G 档（48G 显存） | **≥80G（选 96G 内存档）** | ≥300G |


</table>

- 部署时选本镜像，系统盘建议 300G；按量后付费，**关机不收计算费**（保留数据仅收存储费）。
- i2v 在 56G 内存的机器上会在约 7 分钟时被系统杀掉进程（文本编码器 25.6G 常驻 + DiT 卸载峰值约 80G 主机内存），务必选 96G 内存档。

## 三、登录与首次启动（重要）

- SSH 登录（平台提供命令，形如 `ssh -p 23 root@<公网IP>`，端口是 23）。
- 执行启动脚本：```
bash /root/start_comfy.sh
```
启动参数：`python main.py --enable-cors-header --listen 0.0.0.0 --mmap-torch-files --disable-pinned-memory`
- 浏览器访问 `http://<公网IP>:8188`。若打不开，在控制台防火墙/端口设置里放行 8188（TCP）。
- 首次加载模型约 1～3 分钟（21G DiT 从盘读入），日志在 `/workspace/ComfyUI/comfyui.log`。

## 四、四条工作流用法
所有工作流 5 秒档出片均为 124 帧 @24fps ≈ 5.17 秒，自带音轨。
</table>
分辨率提示：480P 竖屏档约 480×864；720P 参考生峰值显存 23.8G（24G 卡贴边，追求稳定用 48G 档）。
## 五、API 调用（自托管 /prompt 直提交）

- 上传素材到 `POST /upload/image`（表单字段名就叫 `image`；音频也走这个端点，0.43.2 的 /upload/audio 是 405）。
- 提交 `POST /prompt`：`{"prompt": {<节点图>}, "client_id": "任意ID"}`，返回 prompt_id。
- 轮询 `GET /history/{prompt_id}` 到 `status.completed=true`，从 outputs 取 mp4 文件名，`GET /view?filename=...&subfolder=...` 下载。
- 节点类清单 `GET /object_info`；显存/内存状态 `GET /system_stats`。

## 六、常见问题

- **i2v 进程消失/实例失联**：主机内存不足被 OOM 杀（56G 内存档必然发生），换 96G 内存档；崩溃后平台不会自动拉起 ComfyUI，重新执行 `bash /root/start_comfy.sh`。
- **数字人成片画面是噪声/雪花**：UNET 加载器选错权重，换回 pruned（21G）那份。
- **加载器下拉出现 UUID 文件名**：RH 包的软链补丁被覆盖（重装过该包），执行 `/root/zjt-image-notes/patches/` 下的 4 个补丁脚本后重启 ComfyUI。
- **transformers 版本**：已固定 5.8.1（RH 包上限 5.8.1），勿升级。
- **省费用**：用完在控制台关机（按量实例关机不收计算费，数据保留）；任务多时再开机。

## 七、来源与致谢

- 模型：ModelScope `Comfy-Org/MiniMax-H3`（官方）与 `Gluttony10/MiniMax-H3-INT8-CONVROT`；配置与 tokenizer 来自 `MiniMax/MiniMax-H3`。
- 节点：HM-RunningHub/ComfyUI_RH_MinMaxH3（Apache 2.0）、vrgamegirl19/comfyui-vrgamedevgirl、christian-byrne/audio-separation-nodes-comfyui（均开源）。
- 镜像由「英仙座自托管视频生成管线」构建与验证（2026-11-25）。

