# -*- coding: utf-8 -*-
"""结论落库：ai_tools.extra_config.shot_conformity（JSON 键，不建表、无迁移）。

结论跟着「生成这张图的任务」走：同一分镜的每张候选图各有自己的结论，互不
覆盖。读-改-写一律走全量 extra_config、只覆盖 shot_conformity 一个键——
2026-11-22 机位隔离自检的事故教训：整体写回会覆盖掉 generation_snapshot
等兄弟键。
"""
import json
import logging
from typing import Any, Dict, List

from .constants import ShotConformityConstants as _C
from model.ai_tools import AIToolsModel, parse_extra_config_dict
from model.database import execute_query

logger = logging.getLogger(__name__)

EXTRA_KEY = _C.EXTRA_KEY


def read_report(tool: Any) -> Dict[str, Any]:
    """从 ai_tools 行读已存结论（无则空 dict）。"""
    extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
    stored = extra.get(EXTRA_KEY)
    return dict(stored) if isinstance(stored, dict) else {}


def write_report(tool_id: int, report: Dict[str, Any]) -> bool:
    """把结论写进 extra_config.shot_conformity，其余键原样保留。失败只打日志。"""
    try:
        tool = AIToolsModel.get_by_id(int(tool_id))
        if tool is None:
            return False
        extra = parse_extra_config_dict(getattr(tool, "extra_config", None))
        extra[EXTRA_KEY] = report
        AIToolsModel.update_only_fields(
            int(tool_id),
            extra_config=json.dumps(extra, ensure_ascii=False),
        )
        return True
    except Exception as exc:
        logger.warning("[shot-conformity] ai_tools=%s 结论回写失败: %s", tool_id, exc)
        return False


def load_selected_first_frame_rows(storyboard_id: int) -> List[Dict[str, Any]]:
    """一次查询取全故事板「当前选中首帧」的资产 id 与任务元数据原始 extra_config。

    返回 [{scene_id, asset_id, extra_config}]（extra_config 为 None / str，由
    read 侧归一）。
    """
    sql = """
        SELECT sc.id AS scene_id, ff.id AS asset_id, t.extra_config AS extra_config
        FROM storyboard_scene sc
        LEFT JOIN storyboard_scene_asset ff ON ff.id = sc.selected_first_frame_id
        LEFT JOIN ai_tools t ON t.id = ff.ai_tool_id
        WHERE sc.storyboard_id = %s
    """
    rows = execute_query(sql, (int(storyboard_id),), fetch_all=True) or []
    return list(rows)
