"""驱动提交阶段「请求未送达」声明的测试辅助。

调度器只在驱动声明 request_sent=False 时才对提交失败快速判失败并允许切换实现方。
判错的代价不对称：把「可能已送达」误判成未送达 → 跨供应商重提 → 重复生成、重复扣费。
所以 SubmitNotDeliveredTests 两头都锁：
1. 建连阶段的三类失败（DNS / 连接被拒 / 连接超时）必须标记为未送达；
2. 读超时、拿不到原始异常 → 一律不标记，返回值保持原样。

网络异常按 requests/urllib3 的真实结构构造，并按 BaseVideoDriver._request 的口径转成
内置异常（requests 异常挂在 __cause__ 上）。判定逻辑本身（含走真实 _request 的用例）见
tests/drivers/test_base_video_driver_request_delivery.py。

用法：驱动测试类混入 SubmitNotDeliveredTests，并在 setUp 里提供
self.driver（已完成初始化）与 self.ai_tool（提交参数）。
"""
import socket

import requests
import urllib3
import urllib3.exceptions as urllib3_exc

POOL = urllib3.HTTPSConnectionPool("duomiapi.com")


def _as_raised_by_request(requests_exception):
    """模拟 _request 的转换：requests 异常 → 内置异常，原始异常挂在 __cause__ 上。"""
    builtin_type = (
        TimeoutError if isinstance(requests_exception, requests.exceptions.Timeout)
        else ConnectionError
    )
    error = builtin_type(str(requests_exception))
    error.__cause__ = requests_exception
    return error


def dns_resolution_failure():
    """2026-12-20 生产 DNS 故障的真实形态。"""
    reason = urllib3_exc.NameResolutionError(
        POOL, "Failed to resolve 'duomiapi.com'",
        socket.gaierror(-2, "Name or service not known"),
    )
    return _as_raised_by_request(requests.exceptions.ConnectionError(
        urllib3_exc.MaxRetryError(POOL, "/v1/tasks", reason)
    ))


def connection_refused_failure():
    reason = urllib3_exc.NewConnectionError(
        POOL, "Failed to establish a new connection: [Errno 111] Connection refused"
    )
    return _as_raised_by_request(requests.exceptions.ConnectionError(
        urllib3_exc.MaxRetryError(POOL, "/v1/tasks", reason)
    ))


def connect_timeout_failure():
    reason = urllib3_exc.ConnectTimeoutError(POOL, "Connection to duomiapi.com timed out")
    return _as_raised_by_request(requests.exceptions.ConnectTimeout(
        urllib3_exc.MaxRetryError(POOL, "/v1/tasks", reason)
    ))


def read_timeout():
    """请求已写出、读响应超时：上游可能已受理。"""
    return _as_raised_by_request(
        requests.exceptions.ReadTimeout("Read timed out. (read timeout=30)")
    )


CONNECT_STAGE_FAILURES = {
    "dns": dns_resolution_failure,
    "connection_refused": connection_refused_failure,
    "connect_timeout": connect_timeout_failure,
}


def submit_with_network_error(driver, ai_tool, network_error):
    """让驱动的 _request 抛出给定的网络异常，返回 submit_task 的结果。"""
    def _raise(**kwargs):
        raise network_error

    driver._request = _raise
    return driver.submit_task(ai_tool)


class SubmitNotDeliveredTests:
    """submit_task 对「请求未送达」的声明（混入 unittest.TestCase 子类）。

    子类在 setUp 里提供 self.driver 与 self.ai_tool。
    """

    def test_submit_connect_stage_failure_flags_request_not_sent(self):
        """建连阶段失败：请求没到上游，标记 request_sent=False 供调度器快速判失败。"""
        for name, build in CONNECT_STAGE_FAILURES.items():
            with self.subTest(connect_stage=name):
                result = submit_with_network_error(self.driver, self.ai_tool, build())

                self.assertFalse(result["success"])
                self.assertTrue(result["retry"])
                self.assertIs(result["request_sent"], False)

    def test_submit_read_timeout_does_not_claim_request_not_sent(self):
        """读超时：请求可能已被上游受理，不得标记未送达（否则切换实现方会重复计费）。"""
        result = submit_with_network_error(self.driver, self.ai_tool, read_timeout())

        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assertIsNot(result.get("request_sent"), False)

    def test_submit_network_error_without_cause_keeps_legacy_shape(self):
        """拿不到原始异常（内置异常没有 __cause__）：不猜成未送达，返回值保持原样。"""
        result = submit_with_network_error(
            self.driver, self.ai_tool, ConnectionError("timeout")
        )

        self.assertFalse(result["success"])
        self.assertTrue(result["retry"])
        self.assertNotIn("request_sent", result)
