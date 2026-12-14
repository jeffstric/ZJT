# -*- coding: utf-8 -*-
"""故事板视频时长跟随生效实现方的回归测试。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from api.storyboard import (
    _get_effective_video_duration_options,
    _resolve_storyboard_video_duration_seconds,
)


def _task_config():
    return SimpleNamespace(
        key="minimax_h3_reference_to_video",
        supported_durations=list(range(4, 11)),
        _get_implementations_info=lambda: [
            {
                "name": "impl_long",
                "supported_durations": list(range(4, 16)),
            },
            {
                "name": "impl_short",
                "supported_durations": list(range(4, 11)),
            },
        ],
    )


def test_effective_duration_options_follow_preferred_impl():
    config = _task_config()
    with patch(
        "model.users.UsersModel.get_implementation_preference",
        return_value="impl_short",
    ):
        durations = asyncio.run(_get_effective_video_duration_options(config, 7))

    assert durations == list(range(4, 11))


def test_effective_duration_options_default_to_first_available_impl():
    config = _task_config()
    with patch(
        "model.users.UsersModel.get_implementation_preference",
        return_value=None,
    ):
        durations = asyncio.run(_get_effective_video_duration_options(config, 7))

    assert durations == list(range(4, 16))


def test_storyboard_auto_duration_can_select_impl_extended_15s():
    duration = _resolve_storyboard_video_duration_seconds(
        scene_duration=14.2,
        supported_durations=list(range(4, 16)),
        duration_mode="auto",
    )
    assert duration == 15
