#!/usr/bin/env python3
"""
剧本分段拆分独立 worker 进程（分片消费）。

只消费 script_split_task 队列中 id MOD total = index 的任务，不启动完整 APScheduler。
多个 worker 进程分片互不重叠，任务领取由 claim_next_task 的 DB 行锁（FOR UPDATE）
+ 租约双重保证不会重复消费。

由 run_prod.py / run_dev.py 在 worker_total>0 时统一拉起（index 0..N-1），
随主进程 cleanup 自动清理；也可手动单独启动用于调试。

用法：
    python scripts/running/run_script_split_worker.py <index> <total>
      index: 本进程分片下标（0-based，必须满足 0 <= index < total）
      total:  总进程数（必须与 config script_split.worker_total 一致）

文件锁：每个 index 占用 <root>/script_split_worker_<index>.lock，防止同 index
重复启动。进程被强制 kill 后，OS 级锁（msvcrt/fcntl）会自动释放；残留的锁文件
会在下次启动时被无害截断覆盖（与 scheduler.lock 同机制）。
"""
import argparse
import asyncio
import logging
import os
import signal
import sys
import time

# 添加项目根目录到 Python 路径
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
sys.path.insert(0, project_root)

# 日志：import 时自动配置 root logger 写入 logs/app.YYYY-MM-DD.log + 控制台
import utils.logger_config  # noqa: F401

from config.config_util import get_dynamic_config_value
from config.constant import (
    Edition,
    LICENSE_REBOOTSTRAP_INTERVAL_SECONDS,
)
from task.license_rebootstrap_task import rebootstrap_commercial_license

# 防孤儿看门狗与 scheduler 同源：Windows 无 re-parent，需探活而非比较 getppid
# 锁持有者探活复用 scheduler.py 的实现——曾在此处拷贝出语义相反的 _is_stale_lock
# （True=已死，却在 True 分支"诚实退出"）：持有者已死不重试、持有者活着反重试；
# PermissionError（进程存在但无权限发信号）也被误判为已死。单一实现杜绝再抄错。
from task.scheduler import (
    parent_process_dead,
    _is_lock_holder_alive,
    _reset_forked_child_signals,
    _os_close_inherited_lock_fd,
)

logger = logging.getLogger(__name__)

# 本 worker 的 per-index 文件锁句柄与路径
_lock_fd = None
_LOCK_FILE = None
_atfork_hook_installed = False


def _after_fork_in_child():
    """at_fork after_in_child：关锁 fd + 重置继承的 SIGTERM cleanup（与 scheduler 同款）。"""
    global _lock_fd
    _reset_forked_child_signals()
    _lock_fd = _os_close_inherited_lock_fd(_lock_fd)


def _acquire_worker_lock(worker_index):
    """获取本 worker index 的文件锁，防止同 index 重复启动。

    与 scheduler 锁同款修复：'a' 模式打开（不截断）、flock 排他、永不删除重建锁文件；
    持有者死亡时内核自动释放文件锁（重试 flock 即可获取），无需强制抢占。
    """
    global _lock_fd, _LOCK_FILE, _atfork_hook_installed
    _LOCK_FILE = os.path.join(project_root, f"script_split_worker_{worker_index}.lock")

    for _ in range(2):
        _lock_fd = open(_LOCK_FILE, 'a')
        try:
            if sys.platform == 'win32':
                import msvcrt
                _lock_fd.seek(1048576)
                msvcrt.locking(_lock_fd.fileno(), msvcrt.LK_NBLCK, 1)
                _lock_fd.seek(0)
                _lock_fd.truncate(0)
                _lock_fd.write(str(os.getpid()))
                _lock_fd.flush()
            else:
                import fcntl
                fcntl.flock(_lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                _lock_fd.seek(0)
                _lock_fd.truncate(0)
                _lock_fd.write(str(os.getpid()))
                _lock_fd.flush()
            # 阻断 fork 继承：子进程不持锁 fd，也不继承 SIGTERM cleanup
            if hasattr(os, "register_at_fork") and not _atfork_hook_installed:
                os.register_at_fork(after_in_child=_after_fork_in_child)
                _atfork_hook_installed = True
            logger.info("worker lock acquired: %s (PID %s)", _LOCK_FILE, os.getpid())
            return True
        except (IOError, OSError):
            if _lock_fd:
                _lock_fd.close()
                _lock_fd = None
            if _is_lock_holder_alive(_LOCK_FILE):
                # 持有者仍存活：诚实退出（不抢占），由 run_prod 决定后续
                logger.error("worker index %d already running (lock held): %s", worker_index, _LOCK_FILE)
                return False
            # 持有者已死亡：内核文件锁已随进程释放，重试一次即可获取
            logger.info("worker %s lock was held by dead process, retrying...", worker_index)
    logger.error("worker index %d lock could not be acquired", worker_index)
    return False


def _release_worker_lock():
    """释放本 worker 的文件锁。"""
    global _lock_fd
    if _lock_fd:
        try:
            if sys.platform == 'win32':
                import msvcrt
                # 加锁时锁的是 1MB 处的字节；解锁前必须 seek 回同一位置，
                # 否则 msvcrt.locking 解的是当前文件位置的 1 字节，解锁必然失败
                _lock_fd.seek(1048576)
                msvcrt.locking(_lock_fd.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(_lock_fd, fcntl.LOCK_UN)
            _lock_fd.close()
            logger.info("worker lock released: %s", _LOCK_FILE)
        except Exception as e:
            logger.error("error releasing worker lock: %s", e)
        finally:
            _lock_fd = None


def cleanup(signum=None, frame=None):
    """清理并退出。"""
    print(f"[ScriptSplitWorker] Shutting down (index={WORKER_INDEX})...")
    _release_worker_lock()
    sys.exit(0)


def _run_one_tick(coro_func):
    """跑一次单步推进：新建事件循环执行传入的协程函数。

    每次 tick 用独立事件循环（与 scheduler._run_async_task 同款），不复用，
    避免 LLM 客户端连接等资源跨 tick 泄漏。
    """
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(coro_func())
    finally:
        loop.close()
        # 线程上不留已关闭的 loop 引用（与 scheduler._run_async_task 同款卫生）
        asyncio.set_event_loop(None)


# 模块级，供 cleanup 日志引用
WORKER_INDEX = 0
WORKER_TOTAL = 0

# 上次许可证续租触发时刻（time.monotonic()）；初始 0 使首次 tick 后立即续租一次，
# 尽早暴露授权服务器不可达等问题
_last_license_rebootstrap_at = 0.0


def _maybe_rebootstrap_license():
    """主循环周期续租商业许可证（补齐 2026-09-20 事故缺口）。

    scheduler 进程由 task/scheduler.py 的 commercial_license_rebootstrap job
    周期续租，但本 worker 不启动 APScheduler，进程内 LicenseStateStore 在
    启动 bootstrap 拿到的 24h 租约到期后无人续租，require_commercial_license
    持续抛「商业授权租约已经过期」，拆分段生成后处理（空间修复）与 quality
    策略实例化全部失败（2026-09-20 storyboard 连续拆分失败事故）。

    这里复用 scheduler 同一续租门面（动态开关 license_rebootstrap.enabled、
    Web 进程判重、异常自吞、Sentry 告警限频均由门面/Provider 内置），按
    license_rebootstrap.interval_seconds（数据库优先 + YAML 兜底，默认
    LICENSE_REBOOTSTRAP_INTERVAL_SECONDS=6h）节流触发；社区版直接跳过。
    """
    global _last_license_rebootstrap_at
    if Edition.is_community():
        return
    try:
        interval_seconds = int(get_dynamic_config_value(
            'license_rebootstrap', 'interval_seconds',
            default=LICENSE_REBOOTSTRAP_INTERVAL_SECONDS,
        ))
    except Exception:
        interval_seconds = LICENSE_REBOOTSTRAP_INTERVAL_SECONDS
    now = time.monotonic()
    if now - _last_license_rebootstrap_at < interval_seconds:
        return
    _last_license_rebootstrap_at = now
    logger.info(
        "script split worker license rebootstrap triggered (index=%d, interval=%ds)",
        WORKER_INDEX, interval_seconds,
    )
    try:
        rebootstrap_commercial_license()
    except Exception:
        # 门面实现自身异常自吞，此处兜底防续租异常拖垮 worker 主循环
        logger.exception(
            "script split worker license rebootstrap failed (index=%d)",
            WORKER_INDEX,
        )


def _bootstrap_worker_services():
    """后台进程引导：主仓用户模块绑定 + 商业版 Provider/许可证 runtime。"""
    # 用户模块（接口模块）主仓恒为 owner，社区/商业版均加载、不看商业许可证，
    # 与 task/sync_task_executor.py 一致放在商业版判断之前。
    try:
        from services.user_module_bootstrap import bootstrap_user_modules_background

        bootstrap_user_modules_background()
    except Exception:
        logger.exception(
            "script split worker user module bootstrap failed (index=%d)",
            WORKER_INDEX,
        )

    # 独立 worker 不 import server：无 enterprise.register / FastAPI lifespan。
    # 注入进程级 Provider + 许可证 runtime，否则 quality 拆分会报
    # 「许可证尚未启动」，且相关门面回落社区实现。
    # 复用 Web 已落盘的 installation_id + JWT + zjt.token，不要求再输 token。
    if Edition.is_community():
        return
    try:
        import enterprise

        # 迁移期 shim：enterprise 侧绑定加载会"先全量清空共享注册表 + 按商业许可证
        # 门禁决定"，会抹掉上方主仓刚加载的绑定并误报「商业许可证未激活」。
        # 必须先 import enterprise 再中和（shim 经 sys.modules 探测）。
        from services.user_module_bootstrap import (
            neutralize_enterprise_user_module_binding_load,
        )

        neutralize_enterprise_user_module_binding_load()
        enterprise.bootstrap_background_process(
            enable_background_refresh=False,
            include_failure_retry=False,
            include_marketing_tools=False,
        )
        logger.info(
            "script split worker enterprise background bootstrap done "
            "(index=%d)",
            WORKER_INDEX,
        )
    except Exception:
        logger.exception(
            "script split worker enterprise bootstrap failed "
            "(index=%d)；quality 模式拆分可能不可用",
            WORKER_INDEX,
        )


def main():
    global WORKER_INDEX, WORKER_TOTAL

    # 防孤儿看门狗必须最先安装（与 run_scheduler 同理）：拿锁 / enterprise
    # bootstrap 可达数秒，PDEATHSIG 不补发安装前已发生的父死亡，装晚了
    # 窗口内父死就永久孤儿
    if sys.platform.startswith('linux'):
        import ctypes
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG = 1
    # 注意：不能加"ppid==1 即孤儿退出"判断——官方 Docker 入口里 run_prod 是
    # PID 1，本 worker 的 getppid() 恒为 1，会启动即退（见 run_scheduler 同款注释）
    initial_ppid = os.getppid()

    parser = argparse.ArgumentParser(description='剧本分段拆分独立 worker 进程')
    parser.add_argument('index', type=int, help='本进程分片下标（0-based）')
    parser.add_argument('total', type=int, help='总进程数')
    args = parser.parse_args()

    if args.total <= 0:
        print(f"[ERROR] total 必须 > 0，收到 {args.total}")
        sys.exit(2)
    if args.index < 0 or args.index >= args.total:
        print(f"[ERROR] index 必须满足 0 <= index < total，收到 index={args.index} total={args.total}")
        sys.exit(2)

    WORKER_INDEX = args.index
    WORKER_TOTAL = args.total

    # 文件锁防同 index 重复启动
    if not _acquire_worker_lock(WORKER_INDEX):
        sys.exit(3)

    # 注入分片参数：claim_next_task 读取这两个类属性做 id MOD N = index 过滤
    from config.constant import ScriptSplitConstants
    ScriptSplitConstants.WORKER_TOTAL = WORKER_TOTAL
    ScriptSplitConstants.WORKER_INDEX = WORKER_INDEX

    _bootstrap_worker_services()

    # 延迟 import，确保分片常量先注入（process_script_split_tasks 内部 claim 时读取）
    from task.script_split_task import process_script_split_tasks

    # 信号处理
    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)
    if hasattr(signal, 'SIGHUP'):
        signal.signal(signal.SIGHUP, cleanup)

    interval = ScriptSplitConstants.SCHEDULER_INTERVAL_SECONDS
    logger.info(
        "script split worker 启动：index=%d total=%d (id%%%d=%d)，tick间隔=%ds，PID=%s",
        WORKER_INDEX, WORKER_TOTAL, WORKER_TOTAL, WORKER_INDEX, interval, os.getpid(),
    )

    # 主循环：每 tick 推进一个任务的一个步骤，单次异常不拖垮进程
    # （防孤儿看门狗已提前到 main 开头安装，这里只做轮询判定）
    try:
        while True:
            try:
                _run_one_tick(process_script_split_tasks)
            except Exception:
                # process_script_split_tasks 内部已有完整异常处理并写库，
                # 这里兜底防止单次未知异常导致 worker 整体退出。
                logger.exception("worker tick 未捕获异常，跳过本轮")
            # 许可证周期续租巡检（节流在函数内部，未到间隔直接返回）
            _maybe_rebootstrap_license()
            if parent_process_dead(initial_ppid):
                # Windows 上 getppid() 恒不变，parent_process_dead 内部改用探活
                print("[Worker] Parent process died, exiting to avoid becoming an orphan...")
                cleanup()
            time.sleep(interval)
    except KeyboardInterrupt:
        cleanup()


if __name__ == "__main__":
    main()
