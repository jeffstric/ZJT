#!/usr/bin/env python3
"""存量角色外观锚点回填：给已有参考图但没有锚点（或锚点已过期）的角色补提取。

用法（在项目根目录）:
    python scripts/backfill_character_anchors.py --world-id 311
    python scripts/backfill_character_anchors.py --all --limit 200
    python scripts/backfill_character_anchors.py --world-id 311 --force   # 强制重算

说明:
  - 只读 character 表挑出待处理角色，逐个调 VL 提取并写回 appearance_anchor；
  - 并发受 CHARACTER_ANCHOR_BACKFILL_CONCURRENCY 限制，避免打满供应商；
  - 单个角色失败不影响其余角色，结尾打印汇总。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.constant import (  # noqa: E402
    CHARACTER_ANCHOR_BACKFILL_CONCURRENCY,
    CHARACTER_ANCHOR_DB_TIMEOUT,
    CHARACTER_ANCHOR_TOTAL_TIMEOUT,
)
from model.character import CharacterModel  # noqa: E402
from model.database import execute_query  # noqa: E402
from services.character_appearance_anchor_service import (  # noqa: E402
    normalize_reference_url,
    refresh_character_anchor,
    resolve_primary_reference_url,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("backfill-character-anchors")


def _fetch_candidates(world_id: int | None, limit: int) -> list[dict]:
    where = ["(reference_image IS NOT NULL AND reference_image <> '' "
             "OR reference_images IS NOT NULL)"]
    params: list = []
    if world_id is not None:
        where.append("world_id = %s")
        params.append(int(world_id))
    sql = (
        "SELECT id, world_id, name, reference_image, reference_images, appearance_anchor "
        f"FROM `character` WHERE {' AND '.join(where)} ORDER BY id LIMIT %s"
    )
    params.append(int(limit))
    return execute_query(sql, tuple(params), fetch_all=True) or []


def _needs_refresh(row: dict, force: bool) -> bool:
    if force:
        return True
    url = resolve_primary_reference_url(row)
    if not url:
        return False
    raw = row.get("appearance_anchor")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = None
    if not isinstance(raw, dict) or not str(raw.get("features") or "").strip():
        return True
    return normalize_reference_url(raw.get("source_url")) != normalize_reference_url(url)


async def _run(world_id: int | None, limit: int, force: bool) -> int:
    rows = _fetch_candidates(world_id, limit)
    todo = [r for r in rows if _needs_refresh(r, force)]
    logger.info("候选 %d 个角色，其中 %d 个需要提取", len(rows), len(todo))
    if not todo:
        return 0

    sem = asyncio.Semaphore(max(1, int(CHARACTER_ANCHOR_BACKFILL_CONCURRENCY)))
    ok = failed = 0

    async def _one(row: dict) -> None:
        nonlocal ok, failed
        async with sem:
            result = await asyncio.wait_for(
                refresh_character_anchor(int(row["id"]), force=force, reason="backfill"),
                timeout=CHARACTER_ANCHOR_TOTAL_TIMEOUT + CHARACTER_ANCHOR_DB_TIMEOUT,
            )
        if result.get("success"):
            ok += 1
            logger.info("角色 %s(%s) -> %s", row.get("name"), row["id"],
                        result.get("features") or result.get("skipped"))
        else:
            failed += 1
            logger.warning("角色 %s(%s) 失败: %s", row.get("name"), row["id"], result.get("error"))

    await asyncio.gather(*(_one(r) for r in todo))
    logger.info("完成：成功 %d，失败 %d", ok, failed)
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--world-id", type=int, default=None, help="只处理某个世界")
    ap.add_argument("--all", action="store_true", help="处理全部世界（缺省行为）")
    ap.add_argument("--limit", type=int, default=500, help="最多处理多少个角色")
    ap.add_argument("--force", action="store_true", help="忽略已有锚点，强制重算")
    args = ap.parse_args()
    if args.world_id is None and not args.all:
        ap.error("请传 --world-id <N> 或 --all")
    return asyncio.run(_run(args.world_id, args.limit, args.force))


if __name__ == "__main__":
    raise SystemExit(main())
