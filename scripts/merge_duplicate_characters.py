#!/usr/bin/env python3
"""合并「只差标点/空白」的重复角色（name_key 相同）。

背景：剧本拆分发布时按名精确查库，名字只差一个分隔符（「伊诺克.德雷伯」U+002E vs
「伊诺克·德雷伯」U+00B7）会当成新角色自动入库，得到一个无参考图的空壳，遮住真角色。
`character.name_key` 生成列（迁移 no_178）让这类重复可被一次性查出来。

用法:
    python scripts/merge_duplicate_characters.py            # dry-run，只打印计划
    python scripts/merge_duplicate_characters.py --apply    # 先备份再执行

合并口径:
  - 只处理「一边 manual、一边 script_split」的配对：主行 = manual，壳 = script_split。
    两边都是 manual（如引号差异）的同名对不动，留给人工判断。
  - 引用改到主行：storyboard_dialogue.character_id、video_voice_replace_segment.character_id。
  - 分镜文本改到主行名：storyboard_scene.prompt_json（JSON 文本内替换）与 video_prompt，
    替换后重新解析 JSON 校验，解析失败即回滚。
  - 删除壳行。执行前把受影响行整行备份到 temp/character_merge_backup_<时间戳>.json。
  - 不动 script_split_task / script_split_segment 的历史 JSON：它们只是任务存档，
    重新发布时按 name_key 查库同样落到主行。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.constant import CharacterConstants  # noqa: E402
from model.database import (  # noqa: E402
    execute_query,
    execute_query_in_transaction,
    execute_update_in_transaction,
    transaction,
)

_BACKUP_DIR = Path(__file__).resolve().parent.parent / "temp"

_PAIR_SQL = """
SELECT a.id AS a_id, a.world_id AS world_id, a.name AS a_name, a.source AS a_source,
       a.reference_image AS a_ref, a.create_time AS a_created,
       b.id AS b_id, b.name AS b_name, b.source AS b_source,
       b.reference_image AS b_ref, b.create_time AS b_created
FROM `character` a
JOIN `character` b
  ON a.world_id = b.world_id AND a.id < b.id AND a.name_key = b.name_key
ORDER BY a.world_id, a.id
"""


def _classify(row: dict) -> tuple[dict, dict] | None:
    """返回 (主行, 壳)；两边同源时返回 None（不自动合并）。"""
    manual, split = None, None
    for side in ("a", "b"):
        item = {
            "id": row[f"{side}_id"],
            "name": row[f"{side}_name"],
            "source": row[f"{side}_source"],
            "reference_image": row[f"{side}_ref"],
            "created": row[f"{side}_created"],
        }
        if item["source"] == CharacterConstants.SOURCE_SCRIPT_SPLIT:
            split = item
        elif item["source"] == CharacterConstants.SOURCE_MANUAL:
            manual = item
    if manual is None or split is None:
        return None
    return manual, split


def _scenes_of_world(world_id: int) -> list[dict]:
    return execute_query(
        "SELECT s.id AS id, CAST(s.prompt_json AS CHAR) AS prompt_json, s.video_prompt AS video_prompt "
        "FROM storyboard_scene s JOIN storyboard b ON b.id = s.storyboard_id "
        "WHERE b.world_id = %s",
        (world_id,),
        fetch_all=True,
    ) or []


def _count(sql: str, params: tuple) -> int:
    row = execute_query(sql, params, fetch_one=True) or {}
    return int(row.get("c") or 0)


def build_plan() -> tuple[list[dict], list[dict]]:
    """返回 (可自动合并的计划, 需人工判断的同名对)。"""
    plan, skipped = [], []
    for row in execute_query(_PAIR_SQL, fetch_all=True) or []:
        classified = _classify(row)
        if classified is None:
            skipped.append(row)
            continue
        primary, shell = classified
        world_id = int(row["world_id"])
        scenes = []
        for scene in _scenes_of_world(world_id):
            prompt_text = scene.get("prompt_json") or ""
            video_text = scene.get("video_prompt") or ""
            if shell["name"] in prompt_text or shell["name"] in video_text:
                scenes.append(scene)
        plan.append({
            "world_id": world_id,
            "primary": primary,
            "shell": shell,
            "dialogue_count": _count(
                "SELECT COUNT(*) AS c FROM storyboard_dialogue WHERE character_id = %s",
                (shell["id"],),
            ),
            "voice_replace_count": _count(
                "SELECT COUNT(*) AS c FROM video_voice_replace_segment WHERE character_id = %s",
                (shell["id"],),
            ),
            "scenes": scenes,
        })
    return plan, skipped


def print_plan(plan: list[dict], skipped: list[dict]) -> None:
    print(f"可自动合并: {len(plan)} 对")
    for item in plan:
        primary, shell = item["primary"], item["shell"]
        print(
            f"  world {item['world_id']}: 主行 {primary['id']} {primary['name']!r}"
            f"（参考图={'有' if primary['reference_image'] else '无'}）"
            f" ← 壳 {shell['id']} {shell['name']!r}"
            f" | 对话 {item['dialogue_count']} 条 | 配音替换 {item['voice_replace_count']} 条"
            f" | 待改写分镜 {len(item['scenes'])} 个"
        )
    if skipped:
        print(f"需人工判断（同源同名对，不自动合并）: {len(skipped)} 对")
        for row in skipped:
            print(
                f"  world {row['world_id']}: {row['a_id']} {row['a_name']!r}({row['a_source']})"
                f" / {row['b_id']} {row['b_name']!r}({row['b_source']})"
            )


def _backup(plan: list[dict]) -> Path:
    _BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = _BACKUP_DIR / f"character_merge_backup_{datetime.now():%Y%m%d_%H%M%S}.json"
    shell_ids = [item["shell"]["id"] for item in plan]
    primary_ids = [item["primary"]["id"] for item in plan]
    scene_ids = [scene["id"] for item in plan for scene in item["scenes"]]
    payload = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "characters": execute_query(
            f"SELECT * FROM `character` WHERE id IN ({','.join(['%s'] * len(primary_ids + shell_ids))})",
            tuple(primary_ids + shell_ids),
            fetch_all=True,
        ) or [],
        "dialogues": execute_query(
            f"SELECT * FROM storyboard_dialogue WHERE character_id IN ({','.join(['%s'] * len(shell_ids))})",
            tuple(shell_ids),
            fetch_all=True,
        ) or [] if shell_ids else [],
        "voice_replace_segments": execute_query(
            f"SELECT * FROM video_voice_replace_segment WHERE character_id IN ({','.join(['%s'] * len(shell_ids))})",
            tuple(shell_ids),
            fetch_all=True,
        ) or [] if shell_ids else [],
        "scenes": execute_query(
            f"SELECT id, storyboard_id, CAST(prompt_json AS CHAR) AS prompt_json, video_prompt "
            f"FROM storyboard_scene WHERE id IN ({','.join(['%s'] * len(scene_ids))})",
            tuple(scene_ids),
            fetch_all=True,
        ) or [] if scene_ids else [],
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, default=str, indent=1), encoding="utf-8",
    )
    return path


def _rename_map(plan: list[dict], world_id: int) -> list[tuple[str, str]]:
    """该世界内 壳名 -> 主行名，按壳名长度降序（短名先替换会吃掉长名）。"""
    pairs = [
        (item["shell"]["name"], item["primary"]["name"])
        for item in plan if item["world_id"] == world_id
    ]
    return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)


def _rewrite_text(text: str | None, renames: list[tuple[str, str]]) -> str | None:
    if not text:
        return text
    for shell_name, primary_name in renames:
        text = text.replace(shell_name, primary_name)
    return text


def apply_plan(plan: list[dict]) -> dict:
    backup_path = _backup(plan)
    print(f"备份已写入: {backup_path}")
    stats = {"dialogues": 0, "voice_replace": 0, "scenes": 0, "deleted": 0}
    world_ids = sorted({item["world_id"] for item in plan})
    with transaction() as conn:
        for item in plan:
            primary, shell = item["primary"], item["shell"]
            stats["dialogues"] += execute_update_in_transaction(
                conn,
                "UPDATE storyboard_dialogue SET character_id = %s WHERE character_id = %s",
                (primary["id"], shell["id"]),
            ) or 0
            stats["voice_replace"] += execute_update_in_transaction(
                conn,
                "UPDATE video_voice_replace_segment SET character_id = %s WHERE character_id = %s",
                (primary["id"], shell["id"]),
            ) or 0
        # 分镜文本按世界一次性替换：一个分镜常同时含多个壳名，逐对改写会拿事务前
        # 抓取的旧文本把前一对的修改覆盖回去（真机踩过：分镜1 的伊诺克被约瑟夫那对
        # 写回旧值）。同一分镜只 UPDATE 一次，全部壳名一起替换。
        for world_id in world_ids:
            renames = _rename_map(plan, world_id)
            scenes = {
                scene["id"]: scene
                for item in plan if item["world_id"] == world_id
                for scene in item["scenes"]
            }
            for scene in scenes.values():
                prompt_text = scene.get("prompt_json")
                video_text = scene.get("video_prompt")
                new_prompt = _rewrite_text(prompt_text, renames)
                if new_prompt and new_prompt != prompt_text:
                    json.loads(new_prompt)  # 替换后必须仍是合法 JSON，否则回滚
                new_video = _rewrite_text(video_text, renames)
                execute_update_in_transaction(
                    conn,
                    "UPDATE storyboard_scene SET prompt_json = CAST(%s AS JSON), video_prompt = %s "
                    "WHERE id = %s",
                    (new_prompt, new_video, scene["id"]),
                )
                stats["scenes"] += 1
        for item in plan:
            deleted = execute_update_in_transaction(
                conn, "DELETE FROM `character` WHERE id = %s", (item["shell"]["id"],),
            )
            if deleted != 1:
                raise RuntimeError(f"删除壳行 id={item['shell']['id']} 影响行数异常: {deleted}")
            stats["deleted"] += 1
    return stats


def verify(plan: list[dict]) -> None:
    shell_ids = [item["shell"]["id"] for item in plan]
    remaining = execute_query(
        f"SELECT COUNT(*) AS c FROM `character` WHERE id IN ({','.join(['%s'] * len(shell_ids))})",
        tuple(shell_ids),
        fetch_one=True,
    ) or {}
    dangling = execute_query(
        f"SELECT COUNT(*) AS c FROM storyboard_dialogue WHERE character_id IN ({','.join(['%s'] * len(shell_ids))})",
        tuple(shell_ids),
        fetch_one=True,
    ) or {}
    leftover_names = 0
    for world_id in sorted({item["world_id"] for item in plan}):
        shell_names = [shell for shell, _ in _rename_map(plan, world_id)]
        for scene in _scenes_of_world(world_id):
            text = (scene.get("prompt_json") or "") + (scene.get("video_prompt") or "")
            if any(name in text for name in shell_names):
                leftover_names += 1
    print(
        f"校验: 残留壳行 {remaining.get('c')} | 悬空对话 {dangling.get('c')}"
        f" | 仍含壳名的分镜 {leftover_names}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="备份后执行合并（默认只 dry-run）")
    args = parser.parse_args()

    plan, skipped = build_plan()
    print_plan(plan, skipped)
    if not args.apply:
        print("\n(dry-run) 加 --apply 执行合并")
        return 0
    if not plan:
        print("没有可自动合并的配对")
        return 0
    stats = apply_plan(plan)
    print(f"已执行: {stats}")
    verify(plan)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
