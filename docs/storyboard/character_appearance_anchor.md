# 角色生图外观锚点

分镜生图提示词里**刻意不写角色外貌**（`_compose_image_prompt` 的设计：外貌交给角色参考图），
于是「哪张参考图 = 哪个角色 = 哪套外观」这条链路全靠生图模型自己跨模态对齐。
两个体型相近、同穿深蓝保安制服的角色（赵志高 / 王小胖）区分点只有帽子、袖长、眼镜，
模型一旦对不上，最省力的退路就是把两人画成同一套外观——**身份串味**。

锚点的作用：在模型最容易「偷懒归并」的地方，用文字把必须区分的最小特征集钉死，
并明确禁止那条归并路径。

## 实测依据（2026-12-08，3 分镜 × 4 臂 × 4 次 = 48 张）

同一镜、同一模型、同一批参考图，只改提示词：

| 臂 | 站位 | 视角 | 场景结构 | 人偶残留 | **身份** | 人数/宫格 |
|---|---|---|---|---|---|---|
| 原样 | 12/12 | 12/12 | 11/12 | 12/12 | **8/12** | 12/12 |
| 原样 + 锚点 | 12/12 | 12/12 | 12/12 | 12/12 | **12/12** | 12/12 |

- 身份串味 8/12 → 12/12，三个分镜方向一致（分镜3 最典型：原样 0/4，加锚点 4/4）；
- 其余五项指标零变化——锚点只作用于外观维度，不干扰构图与视角；
- 原样本来就对的镜头（分镜1/分镜4）加锚点后无变化也无副作用，说明它是**修复**而非增强。

## 三层结构，只有第一层调模型

| 层 | 频率 | 做什么 | 调模型 |
|---|---|---|---|
| ① 提取 | 每个角色一次（参考图变更时重算） | VL 读角色参考图 → 判别式外观特征串 | ✅ |
| ② 拼装 | 每次生成分镜图 | 按本镜参考图顺序（图N）机械拼装 | ❌ |
| ③ 负向约束 | 每次生成分镜图 | `CHARACTER_ANCHOR_TAIL` 固定句式 | ❌ |

锚点内容**只取决于角色参考图，不取决于分镜**，因此 VL 调用按角色缓存，
不是每张分镜图都调。

## 存储

`character.appearance_anchor`（text，JSON），迁移 `no_175_20261208_add_character_appearance_anchor.py`：

```json
{"features": "戴大檐帽、深蓝长袖制服、系领带",
 "source_url": "/upload/character/pic/xxx.png",
 "model": "doubao-seed-2-0-lite",
 "extracted_at": "2026-12-08T11:20:00"}
```

- 字段只由 `services/character_appearance_anchor_service.py` 维护，**不在**
  `CharacterModel.update()` 的 `allowed_fields` 里，避免被角色编辑接口误改；
- `features` 必须与参考图一致：角色库 `appearance` 字段是给剧本用的描述性文字，
  口径与图不符（例：王小胖库写「袖子太长需要卷两圈」，参考图实际是**短袖、袖口挽起**），
  直接拿它当锚点会让模型画成长袖——**锚点写错比不写更糟**，所以必须读图。

## 提取提示词

`CHARACTER_ANCHOR_SYSTEM_PROMPT`（config/constant.py）要求只输出**判别式**特征：
帽子/发型/眼镜/上衣与袖长/领带/配件；明确禁止体型、脸型、肤色、年龄、气质、表情、
姿态等多人容易共有的特征——写共同点会反过来强化「这两人一样」。
结果清洗后超过 `CHARACTER_ANCHOR_MAX_CHARS`（60 字）即视为未按格式返回，不入库。

## 拼装规则

`build_anchor_block(reference_items, world_id)`，图号取 `reference_items` 的 **1-based 位置**，
与 `append_reference_legend` 的编号严格一致——调用方必须传「最终用于图例的那份清单」。

```
角色外观（以角色参考图为准）：图4赵志高——戴大檐帽、深蓝长袖制服、系领带；图5王小胖——戴黑框眼镜、不戴帽子、深蓝短袖衬衫（袖口挽起）。两个角色外观必须区分开，不得画成同一个人；每个角色只穿自己参考图里的服装，不得借用其他角色的帽子、眼镜或服装。
```

注入位置：画面描述之后、「参考图说明」之前。

不注入的情况（返回空串，提示词与改动前完全一致）：

- 有锚点的在画角色数 < `CHARACTER_ANCHOR_MIN_CHARACTERS`（2）——单人镜头无串味风险；
- 锚点的 `source_url` 与本镜该角色的参考图不是同一张（**宁可不加，不能指错图**）；
- 世界内没有任何角色锚点，或 DB 读取失败（迁移未执行时走这条降级路径）。

同一角色有多张参考图时只取首张，避免重复与图号歧义。

## 触发与失效

触发（全部异步、不阻塞接口）：

| 入口 | 时机 |
|---|---|
| `POST /api/characters` | 新建且带参考图 |
| `PUT /api/characters/{id}` / `POST /api/characters/update` | `reference_image` / `reference_images` 出现在更新字段里 |
| `POST`/`DELETE /api/characters/{id}/reference-images` | 参考图增删 |
| `api/script_writer.py` 剧本拆分入库 | `create_or_update` 带参考图 |
| `scripts/backfill_character_anchors.py` | 存量回填（`--world-id` / `--all` / `--force`） |

- **不在生成分镜图时触发**——那正是缓存要避免的；
- 失效判断用 `source_url` 的 upload 路径段（`normalize_reference_url`，兼容图例补 host 的情况），
  不用时间戳；同一角色并发触发按 `_REFRESHING` 去重；
- 提取失败时保留旧锚点（若 `source_url` 仍匹配则继续可用），只记 warning；
  参考图被清空则清空锚点。

## 已知差异（未 A/B 验证）

实测验证过的锚点尾部是**针对性**负向约束（「王小胖不戴帽子、不穿长袖」），
自动版换成了**通用**负向约束（点名帽子/眼镜/服装三类历史易错属性）。
两者措辞不同，自动版**尚未做等效性验证**。若后续发现身份串味率高于实测，
优先怀疑这一句。

## 代码入口

- `services/character_appearance_anchor_service.py`：提取 / 重算 / 触发 / 拼装；
- `model/character.py`：`update_appearance_anchor()`、`list_appearance_anchors_by_world()`；
- `services/storyboard_agent_cli_service.py` `generate_image()` 的 image_edit 分支：拼装注入；
- `config/constant.py`：`CHARACTER_ANCHOR_*` 常量；
- `scripts/backfill_character_anchors.py`：存量回填；
- `tests/services/test_character_appearance_anchor_service.py`：单测。
