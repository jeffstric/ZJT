# 角色名匹配键 name_key（按名查角色不再受标点/空白影响）

## 背景（真机：故事板 155 分镜 3）

分镜里的角色名与世界角色库只差一个分隔符时，按名查库互相查不到：

| 位置 | 名字 | 分隔符 | 来源 | 参考图 |
|---|---|---|---|---|
| 世界角色库真角色 | `伊诺克.德雷伯` | U+002E 句点 | manual | 有 |
| 剧本拆分自动入库的空壳 | `伊诺克·德雷伯` | U+00B7 间隔号 | script_split | 无 |

链路：生图参考图解析按名精确查库（`CharacterModel.get_by_name` 旧实现是
`name = %s`）→ 命中空壳 → 日志 `[storyboard-ref] tagged character has no usable
reference image` → 该镜生图不带角色参考图。空壳本身由发布期 bootstrap 造出来：
它按名精确查不到就新建（`services/storyboard_character_bootstrap_service.py`）。

MySQL `utf8mb4_unicode_ci` 已折叠大小写、全角字母、全角句点，但**不折叠**
`.` / `·` / `・` / 空格 / 下划线，`uk_world_name` 也拦不住这类近重复。

## 设计

### 1. 生成列 name_key（迁移 `no_178_20261211_add_character_name_key`）

```sql
`name_key` varchar(255) COLLATE utf8mb4_unicode_ci
GENERATED ALWAYS AS (
  IF(REGEXP_REPLACE(`name`, '[^\\p{L}\\p{N}]', '') = '', `name`,
     REGEXP_REPLACE(`name`, '[^\\p{L}\\p{N}]', ''))
) STORED
KEY `idx_world_name_key` (`world_id`, `name_key`)   -- 普通索引，唯一索引待存量清干净后再上
```

- **只保留字母/数字**（`\p{L}\p{N}`），其余一律去掉：间隔号、句点、空格、下划线、
  零宽字符，以及任何没见过的分隔符——不枚举"要删的字符"，所以以后出现新分隔符
  不用改代码。
- **空键兜底**：纯符号/emoji 名键为空串，退回原名，否则同世界的纯符号角色会互相撞键。
- **同步由数据库保证**：STORED 生成列改名自动重算，不依赖任何写入路径
  （`create` / `create_or_update` / `update` 改 name / 导入 / 迁移）。
- 需要 MySQL ≥ 8.0.4（`REGEXP_REPLACE`），迁移里有版本守卫。

### 2. 查库：完整匹配，不做子段匹配

`CharacterModel.list_by_name_key(world_id, name)` / `get_by_name(world_id, name)`
（`model/character.py`）：

- 入参用**同一个 SQL 表达式**算键再与 `name_key` 等值比较——库里不存在第二套归一化实现；
- **不做子段/前缀匹配**：`张三` 与 `张三丰` 键不同、互不命中；
- 一键多行（只差标点的重复角色并存）按固定优先级取主行并记 warning：
  有参考图 > `source=manual` > id 小。

### 3. 写入：近重复复用，不改名

`CharacterModel.create_or_update` 先按键查：命中"键相同、name 不同"的既有角色时
复用该行并更新资料，**不改名**（避免破坏分镜里已有的名字引用），不再插一个同名空壳；
完全同名仍走 `INSERT ... ON DUPLICATE KEY UPDATE` 兜并发。
`CharacterModel.create` 保持纯插入（手动建角色仍可建近重复，靠唯一索引阶段收口）。

### 4. 存量合并脚本

`scripts/merge_duplicate_characters.py`（默认 dry-run，`--apply` 才执行）：

- 只合并「一边 manual、一边 script_split」的配对；两边同源（如仅引号差异）留给人工判断；
- 引用改到主行：`storyboard_dialogue.character_id`、`video_voice_replace_segment.character_id`；
- 分镜文本改到主行名：`storyboard_scene.prompt_json` 与 `video_prompt`，
  **按世界一次性替换**（一个分镜常同时含多个壳名，逐对改写会用旧文本覆盖前一对的修改），
  替换后重新解析 JSON 校验，失败即回滚；
- 删除壳行；执行前把受影响行整行备份到 `temp/character_merge_backup_<时间戳>.json`；
- 不动 `script_split_task` / `script_split_segment` 的历史 JSON（任务存档，重新发布时按键查同样落主行）。

## 影响面

按名查角色的调用点行为随入口一起变（都从"精确等值"变为"name_key 完整匹配"）：

`services/storyboard_character_bootstrap_service.py`、`services/storyboard_agent_cli_service.py`、
`services/storyboard_first_frame_grid_service.py`、`services/script_split_character_variant_service.py`、
`utils/media_mapping_util.py`、`task/grid_image_task.py`、`api/script_writer.py`（配音/音色）。

单测：`tests/model/test_character_name_key.py`（SQL 形态、优先级、多命中告警、
`create_or_update` 复用/不改名、模型与迁移表达式同口径）。

## 未做 / 待办

- **唯一索引** `UNIQUE(world_id, name_key)`：等存量清干净、观察一周后再上；上之前
  手动建角色仍可建近重复（会被按键查库自动落到主行，不会遮住真角色）。
- **契约索引**（`services/script_split_character_contract.py` `_contract_indexes`）
  仍是按 canonical_name 精确比较：库里若再出现重复角色，合并期"旧名与库内另一角色
  完整名冲突"的保护分支仍会跳过归一化。
- **三处包含匹配**不受本设计影响，仍会把 `张三` 认成 `张三丰`：
  `services/storyboard_spatial/three_framing.py` `match_actor_names`、
  `services/storyboard_reference_prompt_service.py` 的 `key in haystack`、
  前端 `web/js/storyboard/render.js` `tagPlainRolesOutsideProps`。
- **简称/别名/错别字/繁简**不是分隔符问题，name_key 不解决；仍靠契约层要求
  canonical name（当前 `CHARACTER_CONTRACT_STRICT_MODE=False` 放行）与 bootstrap 告警。

## 验证（dev 库，2026-12-11）

- `get_by_name(316, '伊诺克·德雷伯')` → 9326（有参考图）；`get_by_name(316, '伊诺克')`、
  `get_by_name(316, '夏朋捷')` → 空（不做子段匹配）。
- 存量 10 对重复已合并（27 条对话、10 个壳行删除、386 分镜次改写后补修 122 个分镜），
  合并后仅剩 world 161 一对同源同名（`"血手"厉天` / `血手厉天`）待人工判断。
- 故事板 155 分镜 3 的提示词与 3D 代码已全部指向 `伊诺克.德雷伯`。
