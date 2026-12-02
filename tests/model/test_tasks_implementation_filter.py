"""tasks 查询的可选 implementation 分流，以及按主键重查 / 条件更新。"""
from unittest.mock import patch

import pytest

from model.tasks import TasksModel

MODULE = "model.tasks"


def _flat(sql):
    """多行 SQL 归一化成单空格分隔，便于断言子句与先后顺序。"""
    return " ".join(sql.split())


@patch(f"{MODULE}.execute_query", return_value=[])
def test_filter_only_xgy_joins_ai_tools_and_selects_task_columns(execute):
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1], implementation_id=128
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "SELECT t.* FROM tasks t" in sql
    assert "JOIN ai_tools a ON a.id = t.task_id" in sql
    assert "a.implementation = %s" in sql
    assert params == ("generate_video", 0, 1, 128)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_exclude_xgy_includes_null_and_unassigned_rows(execute):
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1], exclude_implementation_id=128
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "a.implementation <> %s OR a.implementation IS NULL" in sql
    assert params == ("generate_video", 0, 1, 128)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_no_filter_preserves_legacy_query_and_parameters(execute):
    TasksModel.list_by_type_and_status("generate_video", status_list=[0, 1])
    sql = execute.call_args.args[0]
    assert "JOIN ai_tools" not in sql
    assert "SELECT * FROM tasks" in sql
    assert execute.call_args.args[1] == ("generate_video", 0, 1)


# ---------------------------------------------------------------------------
# record_id：调度循环认领后按主键重查单行
# ---------------------------------------------------------------------------


@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_without_filter_limits_single_row_by_primary_key(execute):
    TasksModel.list_by_type_and_status("generate_video", status_list=[0, 1], record_id=7)
    sql = _flat(execute.call_args.args[0])
    assert execute.call_args.args[1] == ("generate_video", 0, 1, 7)
    assert "JOIN ai_tools" not in sql
    # 类型 / 活跃状态 / 到期（数据库时钟）/ 主键 四个条件缺一不可
    assert "WHERE task_type = %s AND status IN (%s,%s) AND next_trigger <= NOW() AND id = %s ORDER BY created_at ASC" in sql


@pytest.mark.parametrize("implementation_id", [128, (128, 136), frozenset({128, 136})],
                         ids=["single", "tuple", "frozenset"])
@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_with_include_filter_uses_qualified_column_and_keeps_params(execute, implementation_id):
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1], implementation_id=implementation_id, record_id=7
    )
    sql = _flat(execute.call_args.args[0])
    assert "JOIN ai_tools a ON a.id = t.task_id" in sql
    # JOIN 后主键列必须带 t. 前缀（a.id 与 t.id 同名）
    assert "t.next_trigger <= NOW() AND t.id = %s AND a.implementation" in sql
    assert " AND id = %s" not in sql
    assert execute.call_args.args[1] == ("generate_video", 0, 1, 7) + tuple(
        [implementation_id] if isinstance(implementation_id, int) else implementation_id
    )


@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_with_exclude_filter_keeps_unassigned_rows_in_plain_queue(execute):
    """普通队列按主键重查时仍须纳入 implementation 为 0（未分配）或 NULL 的行。"""
    TasksModel.list_by_type_and_status(
        "generate_video", status_list=[0, 1],
        exclude_implementation_id=frozenset(range(128, 138)), record_id=7,
    )
    sql = _flat(execute.call_args.args[0])
    params = execute.call_args.args[1]
    assert "(a.implementation NOT IN (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) OR a.implementation IS NULL)" in sql
    assert "t.id = %s" in sql
    assert params[:4] == ("generate_video", 0, 1, 7)
    assert params[4:] == tuple(range(128, 138))


# ---------------------------------------------------------------------------
# update：按主键的条件写入（expected_statuses / due_only）
# ---------------------------------------------------------------------------


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_without_conditions_keeps_legacy_sql(execute):
    affected = TasksModel.update(7, status=1, next_trigger=None)
    assert affected == 1
    sql = _flat(execute.call_args.args[0])
    assert sql == "UPDATE tasks SET status = %s, next_trigger = %s WHERE id = %s"
    assert execute.call_args.args[1] == (1, None, 7)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_expected_statuses_adds_parameterized_status_predicate(execute):
    TasksModel.update(7, status=1, expected_statuses=(0, 1))
    sql = _flat(execute.call_args.args[0])
    assert sql == "UPDATE tasks SET status = %s WHERE id = %s AND status IN (%s,%s)"
    assert execute.call_args.args[1] == (1, 7, 0, 1)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_single_int_status_is_normalized(execute):
    TasksModel.update(7, status=1, expected_statuses=0)
    sql = _flat(execute.call_args.args[0])
    assert "WHERE id = %s AND status IN (%s)" in sql
    assert execute.call_args.args[1] == (1, 7, 0)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_due_only_appends_database_clock_predicate(execute):
    TasksModel.update(7, next_trigger=None, expected_statuses=[0], due_only=True)
    sql = _flat(execute.call_args.args[0])
    assert sql == "UPDATE tasks SET next_trigger = %s WHERE id = %s AND status IN (%s) AND next_trigger <= NOW()"
    # NOW() 不占参数位
    assert execute.call_args.args[1] == (None, 7, 0)


@pytest.mark.parametrize("empty", [(), [], set(), frozenset()], ids=["tuple", "list", "set", "frozenset"])
@patch(f"{MODULE}.execute_update")
def test_update_with_empty_expected_statuses_touches_nothing(execute, empty):
    """显式空集合 = 没有可满足的前置状态：返回 0 且不发 SQL，避免生成非法 IN ()。"""
    assert TasksModel.update(7, status=1, expected_statuses=empty) == 0
    execute.assert_not_called()


@patch(f"{MODULE}.execute_update")
def test_update_ignores_unknown_fields_and_conditions_never_reach_set_clause(execute):
    TasksModel.update(7, status=1, expected_statuses=(0,), due_only=True, bogus="x")
    sql = _flat(execute.call_args.args[0])
    assert sql == "UPDATE tasks SET status = %s WHERE id = %s AND status IN (%s) AND next_trigger <= NOW()"
    assert execute.call_args.args[1] == (1, 7, 0)


@patch(f"{MODULE}.execute_update")
def test_update_with_no_settable_fields_returns_zero_without_sql(execute):
    assert TasksModel.update(7, expected_statuses=(0,), due_only=True) == 0
    execute.assert_not_called()
