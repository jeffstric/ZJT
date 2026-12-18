# VoxCPM2 服务端修改需求单：`/generate` 增加文字音色设计参数

> **状态：已关闭（2026-12-17）。** 服务端 v2 已上线：P0 `control_instruction` 落地（对接文档 §3.5）；P1 固化接口未单独立端点，以「`X-Seed` 回显复现 + 满意样本走 `/encode_latents`」官方建议路径替代，满足业务诉求；P2 metrics mode 标签未见，不阻塞。本文档留档。
>
> 提出方：智剧通业务侧 · 2026-12-17
> 关联对接文档：`G:/code/system_config/apis/voxcpm2-tts-api.md`（2026-12-17 版）
> 关联移交文档：`docs/audio/voxcpm2_reference_audio_migration_handoff.md`

## 1. 背景

智剧通的「角色参考音频生成」功能目前跑在 RunningHub 的 VoxCPM2 AI App（app id 2055657238609571841）上，使用的是 VoxCPM2 的**音色设计**能力：传入一段「声音特征描述」文字（60~100 字，含性别年龄/口音/音色质感/说话风格/录音质感），模型按描述创造音色并合成台词。该输入在 RunningHub 工作流中对应 `RunningHub_VoxCPM_Generate` 节点的 **`control_instruction`** 输入口。

自托管服务（nanovllm 引擎）当前 `/generate` 只支持：无参考的默认音色、以及三种参考音频克隆（prompt_wav / ref_audio / latents）。**文字音色设计入口缺失**，导致该功能无法迁移。

## 2. 能力依据（模型本身有此能力）

1. VoxCPM2 官方功能清单（见工作流内嵌说明）：「**音色设计：无需参考音频，仅用文字描述即可创造全新音色（年龄、性别、语气、情绪等）**」，另支持方言（[方言：四川话] 等标签）与情绪/语气控制标签。
2. RunningHub 同款工作流实现可作对照（提取件：`G:/下载/VoxCPM2语音生成.json`）：
   - `control_instruction`（STRING）←「声音特征描述」文字
   - `text`（STRING）← 要合成的台词
   - `reference_audio` + `reference_audio_text` ← 克隆模式（当前 HTTP 已有对应）
   - 其余：`cfg_value`、`inference_steps`、`seed`、`ultimate_clone`、`normalize_text`、`denoise_reference`、`max_len`、`retry_badcase`

即：引擎/模型侧能力现成，**本次改动预期是 HTTP 层新增参数并透传到推理调用**，无模型训练工作。

## 3. P0 需求：`/generate` 新增 `control_instruction`

| 项 | 要求 |
|----|------|
| 新参数 | `control_instruction`（string，可选，默认 null）——文字音色/情绪/方言描述，语义与 RunningHub 工作流同名输入一致 |
| 互斥规则 | `control_instruction` 与 `prompt_wav_*` / `prompt_latents_*` / `ref_audio_*` 任意组合**互斥**；同传返回 400，`detail` 说明冲突字段（与现有 `prompt_*` vs `ref_audio_*` 互斥规则同风格） |
| 兼容性 | 不传 `control_instruction` 时所有现有行为**完全不变**（默认音色/克隆路径零影响）；纯增量改动 |
| 其他参数生效 | `cfg_value`、`seed`、`max_generate_length`、`response_format` 在音色设计模式下照常生效；`seed` 固定时同描述可复现 |
| 输出 | 与现状一致：流式 `mp3`/`pcm`，无需新增响应字段 |
| 文档 | Swagger（`/docs`）与对接文档参数表同步更新 |

## 4. P1 需求（建议）：音色设计结果固化接口

参考音频克隆已有 `/encode_latents`（音频→latents，供固定音色批量复用）。音色设计模式同理需要一个**描述→固化音色表示**的接口，供业务侧搭建固定音色库（避免每次请求都由描述重新采样音色、漂移不可控）：

```
POST /encode_voice_design
{ "control_instruction": "一位六十岁左右的北方老先生，……", "seed": 12345 }
→ { "prompt_latents_base64": "...", "prompt_text": "<配套文稿或空>", ... }
```

产出可直接回填到现有 `/generate` 的 `prompt_latents_base64` 通道（与 latents 机制复用同一存储格式）。
若引擎层暂不支持把纯描述固化为 latents，请退而保证：**同一 `control_instruction` + 同一 `seed` 跨请求音色稳定**，并在响应里回显实际使用的 seed（业务侧按 seed 复现）。

## 5. P2（可选）：可观测

`/metrics` 增加按模式区分的调用量/时延标签（`mode=clone|design|default`），便于容量规划。

## 6. 验收标准

1. **功能**：以下三组描述（本仓五要素规范的真实用例）生成的音频听感与描述一致，中英文台词均可：
   - `一位六十岁左右的北方老先生，说话带明显的东北口音，声音低沉浑厚、略带沙哑，透着长者的沉稳和蔼，语速偏慢，字字清晰像在讲往事，录音干净清晰，像在耳边近距离说话。`
   - `用上海口音，带点俏皮感，女生`（RunningHub 工作流原始示例）
   - `专业新闻主播，声音清晰标准，语速适中，录音干净清晰，像在耳边近距离说话`
2. **复现**：同 `control_instruction` + 同 `seed` 两次生成音色一致（或 P1 接口可用）。
3. **兼容回归**：现有克隆/默认音色请求（不带新参数）行为与改动前一致。
4. **错误处理**：互斥校验 400 且 detail 明确；非 UTF-8 请求体仍按现有 400 处理。
5. **冷启动**：503 行为不变（加载期），新参数不影响启动时长。

## 7. 交付物

- 新版服务部署 + 更新后的 `voxcpm2-tts-api.md`（参数表增加 `control_instruction`，P1 接口如做则补 §文档）
- 验收音频样本（上述 3 组描述 × 中英文各 1 条）
