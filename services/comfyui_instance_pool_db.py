"""自托管 ComfyUI 实例池的跨进程配置互斥。

调度器在预留并持久化绑定期间持锁；Admin 在活跃检查及销毁/换绑期间持锁。
锁只覆盖短 DB 临界区（销毁端点例外的平台调用也由管理员串行化），不覆盖实例开机。
"""
from contextlib import contextmanager
from typing import Optional

from fastapi import HTTPException

from config.config_util import invalidate_dynamic_cache
from config.constant import XGY_POOL_CONFIG_LOCK_TIMEOUT_SECONDS
from model.database import transaction


def _lock_result(row) -> Optional[int]:
    """GET_LOCK 结果：1=获锁，0=等待超时，None=锁服务出错或无返回行。

    连接池固定 DictCursor，结果行是 dict 且键为列名，必须按别名取值；
    下标访问会抛 KeyError（任务 561 事故）。
    """
    if not row:
        return None
    return row.get("acquired") if isinstance(row, dict) else row[0]


@contextmanager
def comfyui_instance_pool_db_lock(provider: str = "xiangongyun"):
    """按 provider 串行化池配置变更；调用方负责用 to_thread 隔离 Web/事件循环。"""
    lock_name = f"{provider}_instance_pool_config"
    with transaction() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT GET_LOCK(%s, %s) AS acquired",
            (lock_name, XGY_POOL_CONFIG_LOCK_TIMEOUT_SECONDS),
        )
        acquired = _lock_result(cursor.fetchone())
        # 未获锁时本会话不持有命名锁，直接抛 503，不进入下方释放分支。
        if acquired != 1:
            raise HTTPException(status_code=503, detail="实例池配置变更繁忙，请稍后重试")
        try:
            # 获得锁后必须绕过本进程动态配置缓存，读取其他 Worker 的最新写入。
            invalidate_dynamic_cache()
            yield
        finally:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
            cursor.fetchone()
