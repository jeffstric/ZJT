#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性运维脚本：存量分镜 three_scene_code 站位-槽位锚定收敛修复。

背景
----
2026-12-01 站位-槽位锚定守卫上线（services/storyboard_spatial/
three_slot_anchor.py，真机案=故事板8 分镜15/16：程婉指派「309门体表面/
猫眼外侧」，代码写在 (1.42, 1.02) 走廊侧墙边；同板分镜18 同槽位
(0.18, 0.92) 正确；同两镜还把门上布景道具「黄铜猫眼」抓进程婉手里）。
守卫写回挂点唯一（拆分守卫链/发布终检/补建/世界保存重守卫），上线前已
落库的故事板 3D 预览与生图构图指令仍按坏代码渲染——本脚本按同一守卫
（api/storyboard.compute_storyboard_slot_anchor_repairs）对存量分镜做
一次性收敛修复并写回 prompt_json.three_scene_code（three_scene_code_initial
「返回初始」副本不动）。

修复口径（与发布终检一致）
----
- 触碰类槽位锚定（贴猫眼/门把/门铃）：可见角色偏离指派装置期望站位
  （装置面前 TOUCH_REACH 米、唯一匹配才成立）时，增量 moveActor 挪回。
- 布景道具抓持撤销：moveProp 把世界 makeProp 定义的布景固定件写上
  hold 的，撤销 hold 并还原世界落点。
- 幂等：修复达到不动点后重复运行不再产生改动。

用法
----
    # 1. dry-run（默认）：只报告每镜诊断与修复前后代码，不写库
    python scripts/repair_storyboard_slot_anchor.py --storyboard-id 8

    # 2. 确认无误后写库
    python scripts/repair_storyboard_slot_anchor.py --storyboard-id 8 --execute

    # 按世界+集数定位 / 全量故事板扫描
    python scripts/repair_storyboard_slot_anchor.py --world-id 2 --episode-number 3
    python scripts/repair_storyboard_slot_anchor.py --all

回滚
----
写库前脚本会把每镜原始 three_scene_code 备份到
data/runtime/slot_anchor_backup_<storyboard_id>.json，误修复时按备份把
prompt_json.three_scene_code 改回即可。
"""
import argparse
import json
import os
import sys
from typing import Dict, List

# 允许从仓库根目录直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from model.database import execute_query  # noqa: E402
from model.storyboard_scene import StoryboardSceneModel  # noqa: E402
from api.storyboard import (  # noqa: E402
    compute_storyboard_slot_anchor_repairs,
)

BACKUP_DIR = os.path.join("data", "runtime")


def _list_storyboard_ids(args: argparse.Namespace) -> List[int]:
    if args.all:
        rows = execute_query("SELECT id FROM storyboard ORDER BY id", (), fetch_all=True)
        return [int(r["id"]) for r in rows]
    ids: List[int] = list(args.storyboard_id or [])
    if args.world_id is not None:
        sql = "SELECT id FROM storyboard WHERE world_id = %s"
        params: tuple = (args.world_id,)
        if args.episode_number is not None:
            sql += " AND episode_number = %s"
            params = (args.world_id, args.episode_number)
        rows = execute_query(sql + " ORDER BY id", params, fetch_all=True)
        ids.extend(int(r["id"]) for r in rows)
    # 去重保序
    seen = set()
    unique: List[int] = []
    for sid in ids:
        if sid not in seen:
            seen.add(sid)
            unique.append(sid)
    return unique


def _repair_storyboard(storyboard_id: int, execute: bool) -> Dict[str, int]:
    """对单个故事板跑站位-槽位锚定守卫；返回统计。dry-run 只报告不写库。"""
    stats = {"scenes": 0, "changed": 0, "written": 0}
    scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id)
    if not scenes:
        return stats
    scene_by_id = {str(s.get("id")): s for s in scenes}
    stats["scenes"] = sum(
        1 for s in scenes
        if str((s.get("prompt_json") or {}).get("three_scene_code") or "").strip()
    )
    repairs = compute_storyboard_slot_anchor_repairs(storyboard_id)
    if not repairs:
        return stats
    stats["changed"] = len(repairs)

    print(f"storyboard {storyboard_id}: {len(repairs)} 镜需要修复")
    for scene_id, repair in repairs.items():
        scene = scene_by_id.get(scene_id)
        title = str((scene.get("title") if isinstance(scene, dict) else "") or scene_id)
        print(f"  镜 {title} (scene={scene_id}):")
        for message in repair["messages"]:
            print(f"    - {message}")
        print(f"    原代码: {repair['original'][:200]}")
        print(f"    新代码: {repair['code'][:300]}")

    if execute:
        backup_path = os.path.join(
            BACKUP_DIR, f"slot_anchor_backup_{storyboard_id}.json")
        os.makedirs(BACKUP_DIR, exist_ok=True)
        with open(backup_path, "w", encoding="utf-8") as fh:
            json.dump({sid: r["original"] for sid, r in repairs.items()},
                      fh, ensure_ascii=False, indent=1)
        for scene_id, repair in repairs.items():
            scene = scene_by_id.get(scene_id)
            if scene is None:
                continue
            prompt = scene.get("prompt_json")
            prompt = dict(prompt) if isinstance(prompt, dict) else {}
            prompt["three_scene_code"] = repair["code"]
            StoryboardSceneModel.update(int(scene_id), prompt_json=prompt)
            stats["written"] += 1
        print(f"  已写库 {stats['written']} 镜（备份: {backup_path}）")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="存量分镜站位-槽位锚定收敛修复（默认 dry-run）")
    parser.add_argument("--storyboard-id", type=int, action="append",
                        help="故事板 ID（可多次传入）")
    parser.add_argument("--world-id", type=int,
                        help="按世界 ID 定位故事板")
    parser.add_argument("--episode-number", type=int,
                        help="配合 --world-id 按集数过滤")
    parser.add_argument("--all", action="store_true",
                        help="全量故事板扫描")
    parser.add_argument("--execute", action="store_true",
                        help="确认 dry-run 输出后写库（写前备份）")
    args = parser.parse_args()

    storyboard_ids = _list_storyboard_ids(args)
    if not storyboard_ids:
        print("未匹配到故事板（请传 --storyboard-id/--world-id/--all）")
        return
    total = {"scenes": 0, "changed": 0, "written": 0}
    for storyboard_id in storyboard_ids:
        try:
            stats = _repair_storyboard(storyboard_id, args.execute)
        except Exception as exc:  # 单板失败不拖垮全量扫描
            print(f"storyboard {storyboard_id}: 修复失败 {exc}")
            continue
        for key in total:
            total[key] += stats[key]
    mode = "写库" if args.execute else "dry-run"
    print(
        f"[{mode}] 共扫描 {len(storyboard_ids)} 个故事板："
        f"有 3D 代码分镜 {total['scenes']}，需修复 {total['changed']}，"
        f"已写库 {total['written']}"
    )


if __name__ == "__main__":
    main()
