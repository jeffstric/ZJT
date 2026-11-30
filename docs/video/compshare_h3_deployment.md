# 优云智算（Compshare）MiniMax H3 四工作流部署与镜像

> **⚠️ 已搁置（2026-11-27）**：优云智算方向已放弃（镜像不自启 ComfyUI + 无平台命令
> 通道，只能 SSH 密码拉起，多实例密码不一致导致运维复杂度过高）。实现方注册已摘除，
> 代码/镜像/本文档保留 dormant，不再维护。详见
> `docs/drivers/compshare_comfyui_api_config.md` 顶部说明。

> 2026-11-25：把仙宫云上验证过的 MiniMax H3「四合一」ComfyUI 环境
>（ref2v / kfref / i2v / dh，见 `xiangongyun_h3_workflows.md`）在优云智算上重建、
> 真实出片验证，并保存为镜像共享。驱动与模板与仙宫云完全同一套
>（`task/visual_drivers/*xiangongyun*`，出图逻辑与平台无关，换平台只换「实例地址从哪来」）。

## 一、平台摸底结论（移交文档第七节 8 项逐条）

| 项 | 结论 |
|---|---|
| API | UCloud 系开放 API：`https://api.compshare.cn`，`ucloud-sdk-python3`（`client.ucompshare()`），凭据为控制台「账户中心 → API 密钥」创建的公钥/私钥对（`org-weg4nc` 默认项目）。部分接口参数名大小写不统一（价格接口收 `Gpu`，创建接口收 `GPU`）。SDK 里**没有** `RunCompShareInstanceCommand`（文档页提到但 SDK 未实现），实例内操作走 SSH。 |
| 可用区 | 5 个：华北二A `cn-wlcb-01`（镜像类型无限制）、上海二B `cn-sh2-02`（不支持 Community 镜像）、华北一C `cn-bj2-03`、上海二A/C（不支持 System/Other 镜像）。构建实例在 `cn-wlcb-01`。 |
| 预选镜像 | `compshareImage-1t1vuerl80np` = `cuda132_torch2130_py312`（官方 App 镜像，Container 型，torch 2.13.0+cu132 / CUDA 13.2 / conda env `py312`（Python 3.12.11，`/usr/local/miniconda3/envs/py312`）/ Ubuntu 22.04 / 系统 python3 是 3.10（无 torch，别用））。**裸 PyTorch 镜像，无 ComfyUI、无 git、无 ffmpeg**，需要自装。平台另有 ComfyUI 0.43.0 纯净镜像（`compshareImage-1x98m25rrumc`），但仙宫云验证组合是 0.43.2，故选裸镜像自装对齐。 |
| 机型 | 4090（24G 显存）单卡 CPU16/内存 64–94G 区间；**4090_48G** 单卡 CPU16/内存固定 96G；5090（32G）单卡内存 96G 固定档。i2v 需约 80G 主机内存：仙宫云 48G 档（48G 显存 + 120G 内存）的对应档就是 4090_48G + 96G——本次采用。抢占式（Spot）不支持 4090_48G/H20/P40/2080。 |
| 网络 | 实例侧 **GitHub 直连 200**（仙宫云被墙）、ModelScope 通、PyPI 官方（pypi.org）**被墙**、清华 PyPI 镜像通（个别新包同步缺失）、`download.pytorch.org` 通、带宽 150Mbps（aria2 -x16 实测吃满 ~14-15MiB/s）。 |
| SSH | `ssh -p 23 root@<公网IP>`，密码登录（创建实例时传 base64 编码的 `Password`；`SshLoginCommand` 字段直接给出命令行）。公网 IP 创建时自动分配（BGP，150M 带宽）。 |
| 存储 | 系统盘（CLOUD_SSD，最大 1000G，本次 300G）+ 可挂数据盘（最大 1500G）+ 云存储 US3/CFS。关机数据保留（Postpay 关机不收计算费）。 |
| 保存镜像 | `CreateCompShareCustomImage`（打系统盘）+ `GetCompShareImageCreateProgress` 查进度 + `PublishCompShareImage` **发布到社区**（官方接口，比仙宫云只能网页手动分享强）+ `ModifyCompShareImageShareAccount` 定向共享。 |
| 计费 | Postpay 按小时后付费（4090_48G 档实例 ¥3.61/h + 系统盘 ¥0.09/h，2026-11-25 实测价），关机不收计算费。抢占式（Spot）为独占式 7 折，4090_48G 不支持。 |

## 二、实例与镜像信息

- 构建实例：`uhost-1y4vc7ap3cu8`（`compshare-h3-build`），4090_48G（48G 显存）×1 / 16C / 96G 内存 / 300G 系统盘 / cn-wlcb-01 / Postpay
  - **注意：按量计费实例欠费 12h 回收、连续关机 7 天回收**——控制台显示释放时间
    2026-12-02 22:42（创建 +7 天）；到期未处理会连盘回收（镜像在即可随时重新部署）
- 底座镜像：`compshareImage-1t1vuerl80np`（cuda132_torch2130_py312）
- 产出镜像：见第六节（`compshareImage-1y50vmx6jtie` + 守护化固化版 `compshareImage-1y7cc1543q2f`）

## 三、环境搭建（可复现）

### 3.1 系统与 Python 环境（实例内）

```bash
apt-get update && apt-get install -y ffmpeg git aria2
source /usr/local/miniconda3/bin/activate py312   # 必须；系统 python3 是 3.10 无 torch
```

### 3.2 ComfyUI 0.43.2（对齐仙宫云验证版本）

```bash
cd /workspace
git clone --depth 1 --branch v0.43.2 https://github.com/comfyanonymous/ComfyUI.git
cd ComfyUI
# 注意：requirements.txt 里 comfyui-workflow-templates==0.11.100 的子依赖
# comfyui-workflow-templates-media-assets-02==0.1.26 清华源缺，官方 pypi.org 被墙——
# 去掉该行装其余，再宽松补装：
grep -v 'comfyui-workflow-templates' requirements.txt > /tmp/req2.txt
pip install -r /tmp/req2.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
pip install comfyui-workflow-templates        # 装到清华源同步的最新版（0.11.63），启动时有版本提示不影响功能
python -c "import torch; print(torch.__version__)"        # 必须 2.13.0+cu132（requirements 的 torch 行无 pin，不会重装）
python -c "import comfy_aimdo"                # 0.43.2 新增的 VRAM 控制子系统（pip 包 comfy-aimdo==0.6.0）
```

### 3.3 节点包（`custom_nodes/`）

| 包 | 版本 | 来源 | 备注 |
|---|---|---|---|
| ComfyUI-KJNodes / rgthree-comfy / ComfyUI-VideoHelperSuite | latest | GitHub | 裁掉 `.git` |
| `ComfyUI_RH_MinMaxH3` | latest | GitHub | i2v 的 RHMiniMaxH3FL2VA* 节点族；装后**必须打 4 个软链补丁**（见 3.5；Compshare 上模型虽不是软链，补丁照打无副作用） |
| `comfyui-vrgamedevgirl` | **12adc26（必须 checkout 这个 commit）** | `codeload.github.com/vrgamegirl19/comfyui-vrgamedevgirl/zip/12adc26` | dh 的 VRGDG_MiniMaxH3AudioDrive。**上游最新版已进化成 AI Video Builder（无该节点），不要 clone main**；裁掉 412MB `Workflows/` 示例 |
| `audio-separation-nodes-comfyui` | latest | GitHub | dh 的 AudioCrop |
| `zjt-audio-length`（自研单文件） | — | 见 `xiangongyun_h3_workflows.md` 3.2 | dh 的 ZJTAudioLengthSeconds |

```bash
cd /workspace/ComfyUI/custom_nodes
git clone --depth 1 https://github.com/kijai/ComfyUI-KJNodes.git
git clone --depth 1 https://github.com/rgthree/rgthree-comfy          # owner 是 rgthree 不是 rg3
git clone --depth 1 https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git
git clone --depth 1 https://github.com/HM-RunningHub/ComfyUI_RH_MinMaxH3.git
git clone --depth 1 https://github.com/christian-byrne/audio-separation-nodes-comfyui.git
curl -L -o vrgdg.zip https://codeload.github.com/vrgamegirl19/comfyui-vrgamedevgirl/zip/12adc26
python3 -m zipfile -e vrgdg.zip . && mv comfyui-vrgamedevgirl-12adc26 comfyui-vrgamedevgirl && rm vrgdg.zip
rm -rf comfyui-vrgamedevgirl/Workflows */.git
# vrgamedevgirl 的 requirements 里 llama-cpp-python 编译失败可跳过（dh 链路不需要）；
# torchaudio 必须装（见 3.4）
pip install torchaudio==2.11.1+cu132 --index-url https://download.pytorch.org/whl/cu132
```

### 3.4 torchaudio 缺口（Compshare 特有坑）

`vrgamedevgirl/minimax/nodes.py` import torchaudio；镜像的 torch 是 2.13.0+cu132，而
**torchaudio 2.12/2.13 从未发布**（官方已停更，最后一个版本 2.11.1）。清华源和
pytorch.org cu132 源都只有 2.11.1。实测 `2.11.1+cu132` 配 `torch 2.13.0+cu132`
import 正常（该包只用 `torchaudio.functional.resample`，无 ABI 冲突）。

### 3.5 RH 包软链补丁 ×4

与仙宫云同一组补丁（`temp/xgy_migration/patches/`，把脚本里 `/root/ComfyUI` 路径换成
`/workspace/ComfyUI`）。Compshare 部署实例时 models/ 下的文件**不是软链**（与仙宫云
不同），按理不需要；但「不管模型是不是软链，打了都没有副作用，建议直接打」——本次
已打，验证 `/object_info/RHMiniMaxH3FL2VAModelLoader.transformer_path` 首项为原始
文件名 ✅。

### 3.6 启动

```bash
cd /workspace/ComfyUI
setsid nohup python main.py --enable-cors-header --listen 0.0.0.0 \
  --mmap-torch-files --disable-pinned-memory > comfyui.log 2>&1 < /dev/null &
```

仙宫云验证过的参数（不带 `--enable-manager`：未装 ComfyUI-Manager，驱动链路只走
`/prompt` `/history` `/upload/image` `/object_info` `/system_stats`，用不到）。

### 3.7 模型（`models/`，ModelScope aria2 直抓）

模型清单与目录与仙宫云完全一致（见 `xiangongyun_h3_workflows.md` 第四节；
143GB；**文件名不能改**）。Compshare 实例侧 ModelScope CLI 单连接只有 ~6.5MB/s
（全量要 6 小时+），**aria2c -x16 直抓 resolve URL 吃满带宽（~14-15MiB/s，约 3 小时）**：

```bash
MS=https://www.modelscope.cn/models
aria2c -c -x16 -s16 -k1M --file-allocation=none \
  -d /workspace/ComfyUI/models/diffusion_models -o minimax_h3_ref2va_pruned_int8_convrot.safetensors \
  "$MS/Comfy-Org/MiniMax-H3/resolve/master/diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors"
# ……其余文件同法（完整脚本：构建实例 /root/aria2_models.sh，含大小与 safetensors 头完整性校验）
```

下载完校验（9 个权重文件的大小 + safetensors 头部可读），结果见第五节。

## 四、踩坑记录（Compshare 特有，与仙宫云不同的部分）

1. **容器无 git**（裸 torch 镜像），apt 装；无 ffmpeg，apt 装。
2. **pypi.org 被墙**（`-i https://pypi.org/simple` 挂起超时），只能走清华源；清华源
   缺个别新包（comfyui-workflow-templates-media-assets-02 / torchaudio 2.13）。
   `pip install -q` + `| tail` 会**吞掉安装失败**——装完必须 import 验证。
3. **torchaudio 从 2.12 起停更**：torch 2.13 只能配 torchaudio 2.11.1（实测兼容）。
4. **vrgamedevgirl 上游已变形**：最新版是 AI Video Builder 产品（VRGDG_MiniMaxH3*
   节点已不在 main），必须用仙宫云验证过的 commit `12adc26`（codeload zip 按
   commit 下载最稳）。
5. **ComfyUI 0.43.2 新增 pip 依赖 `comfy-aimdo`**（VRAM 控制子系统）；requirements
   安装失败时 main.py 第 79 行 `import comfy_aimdo.control` 直接炸。
6. **pkill 自匹配自杀**：`bash -c "pkill -f 'xxx'; ... nohup python main.py xxx &"`
   一条命令里 pkill 的模式会匹配同一条 bash 命令行里的 nohup 字符串，把自己整个会话
   杀掉且无输出。**重启类操作必须放进脚本文件**，pkill 模式写成
   `'enable-cors-heade[r]'` 双保险。
7. mv 目标目录已存在时语义变为「移入其内部」——保目录换本体的操作要先挪走再挪回。
8. SSH 长连接偶发 `Connection closed by ... port 23`（构建实例 150M 带宽打满时），
   重连即可，后台任务用 nohup 不受影响。
9. UCloud API 参数大小写不统一：`GetCompShareInstancePrice` 收 `Gpu`，
   `CreateCompShareInstance` 收 `GPU`；部分接口必须带 `ProjectId`。
10. Git Bash 调 ssh 传 POSIX 绝对路径参数会被 MSYS 路径转换改写成
    `C:/Program Files/Git/...`——本地包装脚本须 `MSYS_NO_PATHCONV=1`。

## 五、验证记录

### 5.1 模型完整性（下载后逐件校验）

9 件权重全部 `safetensors` 头可读、大小与官方一致：pruned 20.97G / 非 pruned 33.98G /
FL2VA 33.98G / qwen3-vl 27.14G / video_vae×2 5.21G / audio_vae×2 0.61G / TE 15.69G。

### 5.2 部署态校验（模型就位后，`temp/compshare/check_deploy.py`）

- 四个模板（ref2v/kfref/i2v/dh）的 **35 个 class_type 全部存在**
- `UNETLoader.unet_name` 含 pruned 与非 pruned 两个文件名 ✅
- `RHMiniMaxH3FL2VAModelLoader.transformer_path` 首项 = `MiniMax-H3-FL2VA-int8_convrot.safetensors` ✅
- `RHMiniMaxH3FL2VATextEncoderLoader.text_encoder_path` / `RHMiniMaxH3FL2VAVAELoader.{video,audio}_vae_path` ✅
- **RESULT: ALL OK**（软链补丁生效：下拉项全为原始文件名，无 UUID 名）

### 5.3 真实驱动 E2E（`temp/xgy_image_build/e2e_probe.py --url=http://127.0.0.1:18188`，SSH 隧道）

实例驱动直驱（上传→/prompt→轮询→下载成片），不走池调度。全部 5s @480P 竖屏
（dh 为 max_edge 720），**五条全部 SUCCESS**：

| 用例 | prompt_id 前缀 | 耗时 | 成片 | 相邻帧平均差 / 最大 |
|---|---|---|---|---|
| ref2v（2 图 + 音色参考，冷启动） | af091716 | 283s | 480×864，124 帧 @24fps，AAC | 5.89 / 10.8 |
| kfref（首帧参考混合） | 4c252c40 | 91s | 同上 | 5.99 / 13.0 |
| **dh（非 pruned，模板取值）** | 35764cef | **41s** | 704×384，124 帧，AAC 48k | **2.77 / 15.2** |
| i2vfl（首尾帧） | 030d237d | 434s | 480×864，124 帧，AAC | 3.70 / 100.2 |
| i2vp（9:16 竖图首帧） | 54de7c48 | 152s | 同上 | 5.51 / 79.7 |

- ref2v 283s 为冷启动（重启后首条，含模型从盘加载）；稳态参考 kfref 91s / dh 41s。
  dh/i2vp 比仙宫云 48G 档更快（41s vs 65s；152s vs 305s），kfref 基本持平（91s vs 81s）。
- 逐帧亮度 YAVG 全部正常范围（无全黑/全白）。

### 5.4 机器质检判定（`temp/xgy_image_build/media_check.py` + SSIM）

与仙宫云 48G 档基线逐项对照：

| 指标 | Compshare 本次 | 仙宫云基线 | 判定 |
|---|---|---|---|
| 帧数 / 帧率 / 时长 | 全部 124 帧 @24fps = 5.17s | 同 | ✅ |
| 音轨 | 全部含 AAC 流 | 同 | ✅ |
| dh 相邻帧差 | **2.77 / 15.2** | 2.76 / 15.2（非 pruned 有效证据） | ✅ **有运动，非冻结**（pruned 假阳性是 0.51/1.9） |
| ref2v / kfref 相邻帧差 | 5.89 / 5.99 | 6.40 / 6.07 | ✅ |
| i2vfl 相邻帧差 | 3.70 / 100.2 | 3.72 / 101.5 | ✅ |
| i2vp 首帧 SSIM | **0.978** | 0.978 | ✅ 首帧保真完全复现 |
| i2vp 中段 / 尾帧 SSIM | 0.650 / 0.614 | 0.652 / 0.613 | ✅ 画面正常演化 |
| i2vp 无关图对照 | 0.428 | 0.428 | ✅ |
| i2vfl 尾帧 SSIM | 0.826（vs 尾帧输入；对照 0.406） | 0.835 / 0.407 | ✅ 尾帧条件生效 |

局限同仙宫云：机器指标抓不了口型/画质/语义，成片在 `temp/xgy_image_build/e2e_out/*_cs48g_*.mp4`
留档，需人过目。

### 5.5 i2v 内存档位结论

**96G 内存（4090_48G 档）可跑 i2v**：i2vfl/i2vp 两条全程无 OOM（此前仙宫云 56G 档
约 7 分钟 OOM 的失败未复现）。实例 ram_total 实测 88GiB，与 i2v 峰值（约 73-79G）的
余量不大但足够；系统监控未发现内存压力异常。

## 六、镜像与共享

- 自制镜像：`compshareImage-1y50vmx6jtie`（`minimax-h3-4in1-comfyui-0432`，
  由构建实例 `uhost-1y4vc7ap3cu8` 系统盘快照产出，**190GB**，22:09 受理 22:39 Available，
  制作耗时 30 分钟）
- **守护化固化版（2026-11-27）**：`compshareImage-1y7cc1543q2f`
  （`minimax-h3-4in1-comfyui-0432-guard`，同实例重打，含幂等守护启动脚本，见第八节）
- 镜像内说明与补丁备份：`/root/zjt-image-notes/`（README + 4 个 RH 补丁 + aria2 下载脚本）
- 凭据扫描：实例上无私钥/AccessKey 残留（保存镜像前已 grep 确认并清理日志/缓存）
- 社区发布：2026-11-25 22:40 `PublishCompShareImage` **RetCode=0 受理成功**（免费
  Price=0，社区名「MiniMax-H3四合一ComfyUI(参考生/首帧/图生/数字人)」，标签
  ComfyUI/MiniMax-H3/视频生成，VersionName=v1）。**坑：SDK 的
  `publish_comp_share_image()` 封装会丢弃 `VersionName` 字段**（API 必填）→ 必须
  `sub.invoke('PublishCompShareImage', {...})` 裸调用绕过 schema。发布后有平台审核
  期，社区可见性以控制台 https://console.compshare.cn 镜像页为准。




## 七、遗留事项

1. **~~优云智算接入产品实例池调度~~ 2026-11-26 已接入（阶段二完成）**：池化 provider
   注册 + SSH 拉起 ComfyUI + 端口自愈 + 一键开通/销毁三端点 + 快速配置卡片全量落地，
   驱动/实现方注册留二期；接入文档 `docs/drivers/compshare_comfyui_api_config.md`
   （含未验证清单：公网 8188 直连、State 枚举、IP 漂移待首次真实开机确认）。
2. **部署实例是否会把 models/ 大文件转软链未验证**：保存镜像后没有再部署一次验证。
   若 Compshare 部署也会转软链，RH 包 4 补丁已烘焙在镜像内（补丁无副作用），i2v 不受
   影响；部署后跑一次 `check_deploy.py` 即可确认。
3. **~~一键开通口径~~ 已实现（2026-11-26）**：运营方 AccessKey ID/Secret 创建 Postpay 实例
   （无用户 token 环节），默认 4090 24G 档 + 94G 内存（产品以参考生为主；i2v 改
   `compshare.provision.gpu_type=4090_48G`），社区镜像 compshareImage-1y50vmx6jtie。
4. **i2v 稳态耗时偏慢**：i2vfl 434s（冷加载）vs 仙宫云 48G 档 235-343s。第二条
   （i2vp，模型驻留后）152s 已正常。若生产 i2v 单量大，建议预热或保持实例常驻。
5. **构建脚本未入库**：`temp/compshare/`（cs.py/check_deploy.py/setup 脚本/aria2 脚本）
   与 `temp/xgy_migration/patches/` 一样是构建物料，建议择机把补丁与部署脚本迁入仓库。
6. **构建实例去留**：E2E 完成后实例仍在运行（¥3.70/h）。镜像已产出的话可关机
   （Postpay 关机不收计算费）；是否销毁由用户决定。

## 八、镜像守护化（2026-11-27）

### 8.1 背景与目标

仙宫云 4090D 24G 实例 2026-11-27 上午实测：i2v 去噪完成后死于 residency park
（权重回主机内存的峰值），Linux OOM killer 直接 SIGKILL毙掉 ComfyUI（overcommit
机制：申请总成功、物理页首次写入才真分配，此时内核只能杀进程；不可捕获、Python
接不到 MemoryError）。**镜像的 ComfyUI 自启只在开机跑一次，进程死了没人拉起** →
实例 running 空烧、在途任务永远 RUNNING、调度器被拖垮。Compshare 镜像同构
（`start_comfy.sh` 只在被管理器 SSH 调用时拉起，无进程级守护）。

### 8.2 幂等守护版 `/root/start_comfy.sh`（已固化进 `compshareImage-1y7cc1543q2f`）

设计（与仙宫云 start.d while 循环同构，另加幂等入口——Compshare 的管理器
`_ensure_comfyui_started` 会反复 SSH 该脚本，仙宫云只开机跑一次，无此要求）：

- 无参调用 = **幂等入口**：pid 文件（`/root/comfyui_guard.pid`）+ `kill -0`
  探测守护循环，活着直接 `GUARD_ALIVE` exit 0；死了清孤儿 ComfyUI
  （`pkill 'enable-cors-heade[r]'`，`[r]` 防自匹配）后 `setsid nohup bash
  /root/start_comfy.sh --loop &` 后台拉起循环，立即返回（秒回，paramiko 60s
  超时内）。重复 SSH 执行**不会打断运行中的服务**（旧重启式脚本靠「先探测
  refused 才允许 SSH」保护，幂等版即使误判重复调用也安全）
- `--loop` = **守护循环体**：写 pid 文件 → ComfyUI **前台**执行（退出码自然回落）
  → 死亡记 `/root/comfyui_guard.log` → sleep 5 重启
- **bash 坑（实测踩到）**：`echo "$(date ...) ... code=$? ..."` 里命令替换
  `$(date)` 先于 `$?` 展开，`$?` 被 date 的退出码（0）污染——必须先 `rc=$?`
  再展开。首轮验证记录成 code=0，修复后正确记录

### 8.3 验证记录（实例 uhost-1y4vc7ap3cu8，48G 档）

| 验证 | 结果 |
|---|---|
| kill -9 ComfyUI（第一轮） | guard.log 记 `code=137`，~25s 内 `/system_stats` 回 200 ✅ |
| kill -9（第二轮连续） | 04:39:54 `code=137`，恢复 200 ✅ |
| **真实整机 OOM**（3×10G 占位进程 `oom_score_adj=-800` 把 avail 压到 59GiB ≈ 64G 档水位，提交 i2v 480P） | ComfyUI RSS 爬到 **58.7G** 时被真实 OOM killer SIGKILL（04:54:28），guard.log 记 `code=137`，守护 5s 重启，实例不空烧 ✅ |
| 守护版镜像 E2E 回归 | i2vfl 436s SUCCESS（基线 434s）/ ref2v 265s SUCCESS / dh 33s SUCCESS（pruned）✅ |

### 8.4 与管理器语义对齐

`compshare_instance_manager._ensure_comfyui_started` 无需改动：三态探测 ready
跳过 / refused→SSH 拉起（幂等入口安全）/ filtered→放行端口；60s 冷却闸门保留
（减少无效 SSH）。模块注释已同步幂等语义。

## 九、swap 与内存韧性调查（2026-11-27，结论：整体不可行）

背景：i2v 主机内存峰值 73~79G，死因构成 = text_encoder 25.6G（编码后不再访问
的冷页）+ DiT offload 13.7G + activation_reserve 4G + VAE/杂项。swap 理论对症点
是冷页换出。三关卡实测：

| 关卡 | 实测 | 结果 |
|---|---|---|
| swapon 权限 | `fallocate -l 32G` ✓ `mkswap` ✓ `swapon` ✗ | **Operation not permitted**。根因：容器 `CapEff=0xa80425fb` **缺 CAP_SYS_ADMIN**（bit21=0）。Compshare uhost 实例是容器化沙箱（非完整 VM），与仙宫云同级限制 |
| cgroup 限额 | `/sys/fs/cgroup` v2 **只读**，无法建子组限内存 | `memory.max = memory.swap.max = 94489280512`（88GiB，容器边界值）；无 swap 设备时 `memory.swap.max` 形同虚设；`vm.swappiness=60` |
| 64G 档推论+实测 | 24G+64G 真实档当天开不出（见下），用占位进程把 88GiB 可用压到 **59GiB ≈ 64G 档水位**实测 | i2v 480P RSS 爬到 **58.7G 即被 OOM**（还没到峰值 73-79G）→ **64G 档跑不了 i2v**；94G 档（88GiB 可用）实测可跑（两次 434s/436s 出片） |

**结论**：
1. **swap 在 Compshare 容器内不可用**（缺 CAP_SYS_ADMIN，swapon 被内核拒绝），
   「小内存档 + swap 跑 i2v」路线不存在。i2v 的机型底线是 **94G 内存档**
   （一键开通默认 4090 24G + 96256MB 恰好满足）。
2. **64G 档（若有货）只够 ref2v/kfref/dh**（产品主力），i2v 需指定
   `compshare.provision.gpu_type=4090_48G` 或 24G+94G 档。
3. 通用内存韧性的落点回到**实例内守护循环**（8.2 已做）：进程死了 5s 拉起，
   在途任务由驱动侧判死逻辑善后（仙宫云 `xiangongyun_comfy_base_driver.check_status`
   的 queue/history 双查判死已真实验证；**Compshare 二期产品对接时应把该判死
   逻辑泛化过去**——当前 Compshare 无驱动接入，判死不覆盖）。

### 附：24G+64G 真实档尝试记录（2026-11-27，全部走不通）

| 尝试 | 结果 |
|---|---|
| `resize_comp_share_instance`（4090_48G→4090 24G+64G） | 拒绝：`8333: cpu memory ratio not in 2:1 - 1:12`（GPU 实例 CPU:内存比例白名单，16C:64G=1:4 不在允许集合） |
| `create_comp_share_instance` 4090 24G+64G @ cn-wlcb-01 | 拒绝：`226604: This GPU type is currently out of resources`（24G 档无货） |
| 其他可用区（cn-sh2-01/02/03、cn-bj2-03） | `230: Params [Zone] not available`（账号仅开通 cn-wlcb-01） |
| `update_comp_share_instance_ports` 放行公网 8188 | 拒绝：`230: only supported for pod instances`（**uhost 型实例无官方端口放行途径**；公网 8188 直连实测不通，服务器侧调度需要 SSH 隧道或控制台手动放行防火墙——二期产品对接的阻塞性事实，见 docs/drivers/compshare_comfyui_api_config.md） |

### 开销留痕（2026-11-27 本次执行）

| 项 | 数值 |
|---|---|
| 实例运行（12:21 开机 → 13:45 关机确认 Stopped） | ~1.4h × (¥3.61 计算 + ¥0.09 盘) ≈ **¥5.2** |
| 新镜像存储（13:43 起） | 190GB × 0.008 元/GB/日 ≈ **¥1.52/天**（关机不停止，持续计费） |
| 存量镜像存储 | `1y50vmx6jtie` + `1y60eicjfwjd` 两份 190GB ≈ ¥3.04/天（**是否清理/合并待用户决策**） |
| E2E 测试消耗 | 实例内生成 3 条（i2vfl/ref2v/dh）+ 1 条 OOM 实验 i2v（被杀，无成片） |
| 旧社区发布审核 | 11-25 22:40 提交，11-27 12:20 仍「审核中」（平台侧无查询接口，控制台可见）；新守护版镜像暂**不发社区**（旧审核结果落地后再定发布或替代说明，避免双镜像混淆） |

