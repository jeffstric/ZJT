# -*- coding: utf-8 -*-
"""小工具：把 ai_tools 记录置为 COMPLETED（供营销发布回归用）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import db

_COMPLETED = None


def _completed_value():
    global _COMPLETED
    if _COMPLETED is None:
        sys.path.insert(0, r"D:/code/comfyui_server2")
        import os
        os.environ.setdefault("comfyui_env", "prod")
        from config.constant import AI_TOOL_STATUS_COMPLETED
        _COMPLETED = AI_TOOL_STATUS_COMPLETED
    return _COMPLETED


def set_completed(ai_tool_id, result_url="http://127.0.0.1:13099/upload/sec/test.mp4"):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE ai_tools SET status=%s, result_url=%s, video_path=%s, completed_time=NOW() WHERE id=%s",
                (_completed_value(), result_url, result_url, ai_tool_id))
        conn.commit()
    finally:
        conn.close()
