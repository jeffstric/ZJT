"""ComfyUI history 失败原因提取：不得把 execution_start 当异常。"""

from module_runtime.comfyui import history_failed


def test_extracts_execution_error_after_execution_start():
    history = {
        "status": {
            "status_str": "error",
            "messages": [
                ["execution_start", {"prompt_id": "p1", "timestamp": 1}],
                ["execution_cached", {"nodes": ["137"], "prompt_id": "p1"}],
                [
                    "execution_error",
                    {
                        "node_id": "192",
                        "node_type": "LoadImage",
                        "exception_type": "av.error.IsADirectoryError",
                        "exception_message": "[Errno 21] Is a directory: '/input'",
                    },
                ],
            ],
        }
    }

    message = history_failed(history)

    assert message is not None
    assert "192" in message
    assert "LoadImage" in message
    assert "Is a directory" in message
    assert not message.startswith("['execution_start'")


def test_supports_prompt_id_wrapped_history():
    history = {
        "prompt-1": {
            "status": {
                "status_str": "failed",
                "messages": [
                    ["execution_start", {"prompt_id": "prompt-1"}],
                    [
                        "execution_error",
                        {
                            "node_id": "136",
                            "node_type": "MiniMaxH3ReferenceToVideo",
                            "exception_message": "missing ref image",
                        },
                    ],
                ],
            }
        }
    }

    assert "136" in (history_failed(history) or "")
    assert "MiniMaxH3ReferenceToVideo" in (history_failed(history) or "")


def test_failed_without_execution_error_uses_last_message():
    history = {
        "status": {
            "status_str": "error",
            "messages": [
                ["execution_start", {"prompt_id": "p1"}],
                ["execution_interrupted", {"prompt_id": "p1", "node_id": "136"}],
            ],
        }
    }

    message = history_failed(history)

    assert "136" in (message or "")
    assert "execution_start" not in (message or "")


def test_success_status_returns_none_even_with_start_message():
    history = {
        "status": {
            "status_str": "success",
            "messages": [["execution_start", {"prompt_id": "p1"}]],
        }
    }
    assert history_failed(history) is None
