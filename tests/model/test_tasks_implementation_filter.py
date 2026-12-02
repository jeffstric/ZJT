"""tasks 查询的可选 implementation 分流，以及按主键重查 / 条件更新。"""
from unittest.mock import patch

import pytest

from config.constant import (
    SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS,
    TASK_STATUS_PROCESSING,
    TASK_STATUS_QUEUED,
    TASK_TYPE_GENERATE_VIDEO,
)
from config.unified_config import DriverImplementationId
from model.tasks import TasksModel

MODULE = "model.tasks"

# 仙宫云 / AutoDL Pro 各取一个参考生实现方，代表自托管队列的两个 provider
XGY_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_XIANGONGYUN_V1
AUTODL_PRO_REF2V = DriverImplementationId.MINIMAX_H3_REFERENCE_AUTODL_PRO_V1
HOSTED_IDS = SELF_HOSTED_COMFYUI_IMPLEMENTATION_IDS
ACTIVE_STATUSES = [TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING]
RECORD_ID = 7  # 任意一条 tasks 行的主键


def _flat(sql):
    """多行 SQL 归一化成单空格分隔，便于断言子句与先后顺序。"""
    return " ".join(sql.split())


def _placeholders(values):
    return ",".join(["%s"] * len(values))


@patch(f"{MODULE}.execute_query", return_value=[])
def test_filter_only_xgy_joins_ai_tools_and_selects_task_columns(execute):
    TasksModel.list_by_type_and_status(
        TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES, implementation_id=XGY_REF2V
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "SELECT t.* FROM tasks t" in sql
    assert "JOIN ai_tools a ON a.id = t.task_id" in sql
    assert "a.implementation = %s" in sql
    assert params == (TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, XGY_REF2V)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_exclude_xgy_includes_null_and_unassigned_rows(execute):
    TasksModel.list_by_type_and_status(
        TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES, exclude_implementation_id=XGY_REF2V
    )
    sql = execute.call_args.args[0]
    params = execute.call_args.args[1]
    assert "a.implementation <> %s OR a.implementation IS NULL" in sql
    assert params == (TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, XGY_REF2V)


@patch(f"{MODULE}.execute_query", return_value=[])
def test_no_filter_preserves_legacy_query_and_parameters(execute):
    TasksModel.list_by_type_and_status(TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES)
    sql = execute.call_args.args[0]
    assert "JOIN ai_tools" not in sql
    assert "SELECT * FROM tasks" in sql
    assert execute.call_args.args[1] == (
        TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING,
    )


# ---------------------------------------------------------------------------
# record_id：调度循环认领后按主键重查单行
# ---------------------------------------------------------------------------


@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_without_filter_limits_single_row_by_primary_key(execute):
    TasksModel.list_by_type_and_status(
        TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES, record_id=RECORD_ID
    )
    sql = _flat(execute.call_args.args[0])
    assert execute.call_args.args[1] == (
        TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, RECORD_ID,
    )
    assert "JOIN ai_tools" not in sql
    # 类型 / 活跃状态 / 到期（数据库时钟）/ 主键 四个条件缺一不可
    assert (
        "WHERE task_type = %s "
        f"AND status IN ({_placeholders(ACTIVE_STATUSES)}) "
        "AND next_trigger <= NOW() AND id = %s ORDER BY created_at ASC"
    ) in sql


@pytest.mark.parametrize("implementation_id", [XGY_REF2V, (XGY_REF2V, AUTODL_PRO_REF2V),
                                               frozenset({XGY_REF2V, AUTODL_PRO_REF2V})],
                         ids=["single", "tuple", "frozenset"])
@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_with_include_filter_uses_qualified_column_and_keeps_params(execute, implementation_id):
    TasksModel.list_by_type_and_status(
        TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES,
        implementation_id=implementation_id, record_id=RECORD_ID,
    )
    sql = _flat(execute.call_args.args[0])
    assert "JOIN ai_tools a ON a.id = t.task_id" in sql
    # JOIN 后主键列必须带 t. 前缀（a.id 与 t.id 同名）
    assert "t.next_trigger <= NOW() AND t.id = %s AND a.implementation" in sql
    assert " AND id = %s" not in sql
    expected_filter = (
        (implementation_id,) if isinstance(implementation_id, int) else tuple(implementation_id)
    )
    assert execute.call_args.args[1] == (
        TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, RECORD_ID,
    ) + expected_filter


@patch(f"{MODULE}.execute_query", return_value=[])
def test_record_id_with_exclude_filter_keeps_unassigned_rows_in_plain_queue(execute):
    """普通队列按主键重查时仍须纳入 implementation 为 0（未分配）或 NULL 的行。"""
    TasksModel.list_by_type_and_status(
        TASK_TYPE_GENERATE_VIDEO, status_list=ACTIVE_STATUSES,
        exclude_implementation_id=HOSTED_IDS, record_id=RECORD_ID,
    )
    sql = _flat(execute.call_args.args[0])
    params = execute.call_args.args[1]
    assert (
        f"(a.implementation NOT IN ({_placeholders(HOSTED_IDS)}) OR a.implementation IS NULL)"
    ) in sql
    assert "t.id = %s" in sql
    assert params[:4] == (
        TASK_TYPE_GENERATE_VIDEO, TASK_STATUS_QUEUED, TASK_STATUS_PROCESSING, RECORD_ID,
    )
    # 同一个 frozenset 两次迭代顺序一致；不假设集合内部的编号顺序
    assert params[4:] == tuple(HOSTED_IDS)


# ---------------------------------------------------------------------------
# update：按主键的条件写入（expected_statuses / due_only）
# ---------------------------------------------------------------------------


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_without_conditions_keeps_legacy_sql(execute):
    affected = TasksModel.update(RECORD_ID, status=TASK_STATUS_PROCESSING, next_trigger=None)
    assert affected == 1
    sql = _flat(execute.call_args.args[0])
    assert sql == "UPDATE tasks SET status = %s, next_trigger = %s WHERE id = %s"
    assert execute.call_args.args[1] == (TASK_STATUS_PROCESSING, None, RECORD_ID)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_expected_statuses_adds_parameterized_status_predicate(execute):
    TasksModel.update(RECORD_ID, status=TASK_STATUS_PROCESSING, expected_statuses=ACTIVE_STATUSES)
    sql = _flat(execute.call_args.args[0])
    assert sql == (
        "UPDATE tasks SET status = %s "
        f"WHERE id = %s AND status IN ({_placeholders(ACTIVE_STATUSES)})"
    )
    assert execute.call_args.args[1] == (TASK_STATUS_PROCESSING, RECORD_ID, *ACTIVE_STATUSES)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_single_int_status_is_normalized(execute):
    TasksModel.update(RECORD_ID, status=TASK_STATUS_PROCESSING, expected_statuses=TASK_STATUS_QUEUED)
    sql = _flat(execute.call_args.args[0])
    assert "WHERE id = %s AND status IN (%s)" in sql
    assert execute.call_args.args[1] == (TASK_STATUS_PROCESSING, RECORD_ID, TASK_STATUS_QUEUED)


@patch(f"{MODULE}.execute_update", return_value=1)
def test_update_with_due_only_appends_database_clock_predicate(execute):
    TasksModel.update(RECORD_ID, next_trigger=None, expected_statuses=[TASK_STATUS_QUEUED], due_only=True)
    sql = _flat(execute.call_args.args[0])
    assert sql == (
        "UPDATE tasks SET next_trigger = %s "
        "WHERE id = %s AND status IN (%s) AND next_trigger <= NOW()"
    )
    # NOW() 不占参数位
    assert execute.call_args.args[1] == (None, RECORD_ID, TASK_STATUS_QUEUED)


@pytest.mark.parametrize("empty", [(), [], set(), frozenset()], ids=["tuple", "list", "set", "frozenset"])
@patch(f"{MODULE}.execute_update")
def test_update_with_empty_expected_statuses_touches_nothing(execute, empty):
    """显式空集合 = 没有可满足的前置状态：返回 0 且不发 SQL，避免生成非法 IN ()。"""
    affected = TasksModel.update(RECORD_ID, status=TASK_STATUS_PROCESSING, expected_statuses=empty)
    assert affected == 0
    execute.assert_not_called()


@patch(f"{MODULE}.execute_update")
def test_update_ignores_unknown_fields_and_conditions_never_reach_set_clause(execute):
    TasksModel.update(RECORD_ID, status=TASK_STATUS_PROCESSING,
                      expected_statuses=(TASK_STATUS_QUEUED,), due_only=True, bogus="x")
    sql = _flat(execute.call_args.args[0])
    assert sql == (
        "UPDATE tasks SET status = %s "
        "WHERE id = %s AND status IN (%s) AND next_trigger <= NOW()"
    )
    assert execute.call_args.args[1] == (TASK_STATUS_PROCESSING, RECORD_ID, TASK_STATUS_QUEUED)


@patch(f"{MODULE}.execute_update")
def test_update_with_no_settable_fields_returns_zero_without_sql(execute):
    affected = TasksModel.update(RECORD_ID, expected_statuses=(TASK_STATUS_QUEUED,), due_only=True)
    assert affected == 0
    execute.assert_not_called()
