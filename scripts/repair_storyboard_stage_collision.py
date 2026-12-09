#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性运维脚本：存量分镜 three_scene_code 站位碰撞（穿模）收敛修复。

背景
----
2026-12-01 站位碰撞守卫判定升级（services/storyboard_spatial/three_collision.py：
躯干嵌入线 STAGE_TORSO_RADIUS=0.20m + 坐姿豁免收窄为坐具级矮块，案例=故事板3
分镜16 程婉 pose 0.8 手穿门板——站位中心在门板盒外 0.12m，躯干与前伸手穿进门
模型）。守卫写回挂点唯一（拆分落库前/发布终检），升级前已发布的故事板 DB 里
仍是坏站位：3D 预览与生图构图指令都按落库代码渲染，人物穿模肉眼可见，且不会
再经过发布终检——本脚本按发布终检同一守卫链（repair_code_sequence，
stage_diagnose_only=False）对存量分镜做一次性收敛修复并写回
prompt_json.three_scene_code（three_scene_code_initial「返回初始」副本不动）。

修复口径（与发布终检一致）
----
- 体块来源：composed 段取段头 location 布景世界（world_code）的 makeStage 体块，
  段内各镜代码自带的 makeStage 增量链式累积（startScene 重置）；legacy 段
  （段首带 startScene）从链上代码累积。
- 人-人碰撞推开、道具重合偏移随同一守卫链一并修复（既有语义，预览响应本就
  应用）；景别取景守卫不在本脚本范围（机位唯一真源=落库 setCamera，不改）。
- 幂等：守卫修复达到不动点后重复运行不再产生改动。

用法
----
    # 1. dry-run（默认）：只报告每镜碰撞与修复前后站位，不写库
    python scripts/repair_storyboard_stage_collision.py --storyboard-id 3

    # 2. 确认无误后写库
    python scripts/repair_storyboard_stage_collision.py --storyboard-id 3 --execute

    # 按世界+集数定位 / 全量故事板扫描
    python scripts/repair_storyboard_stage_collision.py --world-id 2 --episode-number 1
    python scripts/repair_storyboard_stage_collision.py --all

回滚
----
写库前脚本会把每镜原始 three_scene_code 备份到
data/runtime/stage_collision_backup_<storyboard_id>.json，误修复时按备份把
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
from model.storyboard import StoryboardModel  # noqa: E402
from model.storyboard_scene import StoryboardSceneModel  # noqa: E402
from api.storyboard import (  # noqa: E402
    compute_storyboard_stage_collision_repairs,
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
    """对单个故事板跑守卫链；返回统计。dry-run 只报告不写库。

    守卫计算与「世界保存后自动重守卫」共用 api.storyboard 的
    compute_storyboard_stage_collision_repairs（口径与预览渲染一致）。
    """
    stats = {"scenes": 0, "changed": 0, "written": 0}
    scenes = StoryboardSceneModel.list_by_storyboard(storyboard_id)
    if not scenes:
        return stats
    scene_by_id = {str(s.get("id")): s for s in scenes}
    stats["scenes"] = sum(
        1 for s in scenes
        if str((s.get("prompt_json") or {}).get("three_scene_code") or "").strip()
    )
    repairs = compute_storyboard_stage_collision_repairs(storyboard_id)
    if not repairs:
        return stats
    stats["changed"] = len(repairs)

    if execute:
        backup_path = os.path.join(
            BACKUP_DIR, f"stage_collision_backup_{storyboard_id}.json")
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

    print(f"故事板 {storyboard_id}：{stats['scenes']} 镜含 3D 代码，"
          f"{stats['changed']} 镜需修复" + (f"，已写库 {stats['written']} 镜" if execute else ""))
    for scene_id, repair in repairs.items():
        scene = scene_by_id.get(scene_id) or {}
        print(f"  分镜 scene_id={scene_id}（{scene.get('title') or ''}）：")
        for msg in repair["messages"]:
            print(f"    - {msg}")
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="存量分镜站位碰撞（穿模）收敛修复")
    parser.add_argument("--storyboard-id", type=int, action="append",
                        help="故事板 id，可重复传入多个")
    parser.add_argument("--world-id", type=int, help="按世界 id 筛选故事板")
    parser.add_argument("--episode-number", type=int, help="按集数筛选（配合 --world-id）")
    parser.add_argument("--all", action="store_true", help="扫描全部故事板")
    parser.add_argument("--execute", action="store_true",
                        help="真正写库（默认 dry-run 只报告）")
    args = parser.parse_args()

    ids = _list_storyboard_ids(args)
    if not ids:
        print("未指定故事板：请用 --storyboard-id / --world-id [--episode-number] / --all")
        return 1

    total = {"scenes": 0, "changed": 0, "written": 0}
    for storyboard_id in ids:
        sb = StoryboardModel.get_by_id(storyboard_id)
        if not sb:
            print(f"故事板 {storyboard_id} 不存在，跳过")
            continue
        try:
            stats = _repair_storyboard(storyboard_id, args.execute)
        except Exception as exc:  # 单个故事板失败不拖垮全量扫描
            print(f"故事板 {storyboard_id} 处理失败：{exc}")
            continue
        for key in total:
            total[key] += stats[key]

    mode = "写库" if args.execute else "dry-run"
    print(f"[{mode}] 合计：{total['scenes']} 镜含 3D 代码，"
          f"{total['changed']} 镜需修复" + (f"，已写库 {total['written']} 镜" if args.execute else ""))
    if not args.execute and total["changed"]:
        print("确认无误后加 --execute 写库（写库前自动备份原始代码到 data/runtime/）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
