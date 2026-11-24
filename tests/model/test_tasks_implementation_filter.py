"""tasks 查询的可选 implementation 分流。"""
from unittest.mock import patch

from model.tasks import TasksModel

MODULE = "model.tasks"


@patch(f"{MODULE}.execute_query", return_value=[])
def test_filter_only_xgy_joins_ai_tools_and_selects_task_columns(execute):
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1], implementation_id=112
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "SELECT t.* FROM tasks t" in sql
    assert "JOIN ai_tools a ON a.id = t.task_id" in sql
    assert "a.implementation = %s" in sql
    assert params == ("generate_video", 0, 1, 112)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_exclude_xgy_includes_null_and_unassigned_rows(execute):
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1], exclude_implementation_id=112
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "a.implementation <> %s OR a.implementation IS NULL" in sql
    assert params == ("generate_video", 0, 1, 112)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_no_filter_preserves_legacy_query_and_parameters(execute):
    TasksModel.list_by_type_and_status("generate_video", status_list=[0, 1])
    sql = execute.call_args.args[0]
    assert "JOIN ai_tools" not in sql
    assert "SELECT * FROM tasks" in sql
    assert execute.call_args.args[1] == ("generate_video", 0, 1)
