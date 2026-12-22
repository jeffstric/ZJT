"""request_never_reached_upstream：网络异常是否发生在建连阶段（请求确定未送达上游）。

调度器只在驱动声明 request_sent=False 时才对提交失败快速判失败并允许切换实现方。
判错的代价不对称：把「可能已送达」误判成未送达 → 跨供应商重提 → 重复生成、重复扣费。
所以本文件两头都锁：
1. 建连阶段的三类失败（DNS / 连接被拒 / 连接超时）必须识别为未送达；
2. 读超时、复用连接中断、TLS 失败、无原始异常 → 一律视为「可能已送达」。

异常对象按 requests/urllib3 的真实结构构造，并有一条用例走真实的 _request 转换，
防止以后有人去掉 `raise ... from e` 导致原始异常丢失、判定永远为 False。
"""
import http.client
import socket
from unittest.mock import patch

import pytest
import requests
import urllib3
import urllib3.exceptions as urllib3_exc

from task.visual_drivers.base_video_driver import (
    BaseVideoDriver,
    request_never_reached_upstream,
)

POOL = urllib3.HTTPSConnectionPool("duomiapi.com")
SUBMIT_URL = "https://duomiapi.com/v1/images/generations"


def _dns_failure():
    """2026-12-20 生产 DNS 故障的真实形态。"""
    reason = urllib3_exc.NameResolutionError(
        POOL, "Failed to resolve 'duomiapi.com'",
        socket.gaierror(-2, "Name or service not known"),
    )
    return requests.exceptions.ConnectionError(
        urllib3_exc.MaxRetryError(POOL, SUBMIT_URL, reason)
    )


def _connection_refused():
    reason = urllib3_exc.NewConnectionError(
        POOL, "Failed to establish a new connection: [Errno 111] Connection refused"
    )
    return requests.exceptions.ConnectionError(
        urllib3_exc.MaxRetryError(POOL, SUBMIT_URL, reason)
    )


def _connect_timeout():
    reason = urllib3_exc.ConnectTimeoutError(POOL, "Connection to duomiapi.com timed out")
    return requests.exceptions.ConnectTimeout(
        urllib3_exc.MaxRetryError(POOL, SUBMIT_URL, reason)
    )


def _read_timeout():
    return requests.exceptions.ReadTimeout("Read timed out. (read timeout=30)")


def _reused_connection_aborted():
    """请求已写出，读响应时对端关闭连接：上游可能已受理。"""
    return requests.exceptions.ConnectionError(urllib3_exc.ProtocolError(
        "Connection aborted.",
        http.client.RemoteDisconnected("Remote end closed connection without response"),
    ))


def _tls_handshake_failure():
    return requests.exceptions.ConnectionError(urllib3_exc.MaxRetryError(
        POOL, SUBMIT_URL, urllib3_exc.SSLError("SSL: TLSV1_ALERT_ACCESS_DENIED")
    ))


class DummyVideoDriver(BaseVideoDriver):
    def __init__(self):
        super().__init__("dummy", 0)

    def submit_task(self, ai_tool):
        return {}

    def check_status(self, project_id):
        return {}

    def build_create_request(self, ai_tool):
        return {}

    def build_check_query(self, project_id):
        return {}


def _request_error_from(requests_exception):
    """跑真实的 _request：requests 异常 → 内置异常，验证 `from e` 保留了原始异常。"""
    driver = DummyVideoDriver()
    with patch.object(requests, "request", side_effect=requests_exception), \
            patch.object(DummyVideoDriver, "_mask_sensitive_headers", return_value=None), \
            patch.object(DummyVideoDriver, "_mask_sensitive_payload", return_value=None):
        with pytest.raises((ConnectionError, TimeoutError)) as exc_info:
            driver._request(SUBMIT_URL, method="POST", json={"prompt": "x"}, timeout=30)
    return exc_info.value


CONNECT_STAGE_CASES = [
    ("dns", _dns_failure, ConnectionError),
    ("connection_refused", _connection_refused, ConnectionError),
    ("connect_timeout", _connect_timeout, TimeoutError),
]

MAYBE_DELIVERED_CASES = [
    ("read_timeout", _read_timeout, TimeoutError),
    ("reused_connection_aborted", _reused_connection_aborted, ConnectionError),
    ("tls_handshake_failure", _tls_handshake_failure, ConnectionError),
]


@pytest.mark.parametrize(
    "name, build, builtin_type", CONNECT_STAGE_CASES, ids=[c[0] for c in CONNECT_STAGE_CASES]
)
def test_connect_stage_failure_through_real_request_is_not_delivered(name, build, builtin_type):
    error = _request_error_from(build())

    assert type(error) is builtin_type, "走的是真实 _request，应转成对应的内置异常"
    assert request_never_reached_upstream(error) is True


@pytest.mark.parametrize(
    "name, build, builtin_type", MAYBE_DELIVERED_CASES, ids=[c[0] for c in MAYBE_DELIVERED_CASES]
)
def test_failures_that_may_have_been_delivered_stay_ambiguous(name, build, builtin_type):
    error = _request_error_from(build())

    assert type(error) is builtin_type
    assert request_never_reached_upstream(error) is False


def test_plain_builtin_error_without_cause_is_treated_as_maybe_delivered():
    """没有原始异常可查时不得猜成未送达。"""
    assert request_never_reached_upstream(ConnectionError("网络连接异常，请稍后重试")) is False
    assert request_never_reached_upstream(TimeoutError("Read timed out.")) is False


def test_non_exception_input_is_treated_as_maybe_delivered():
    assert request_never_reached_upstream(None) is False
    assert request_never_reached_upstream("boom") is False


def test_cyclic_exception_chain_does_not_hang():
    first = ConnectionError("a")
    second = ConnectionError("b")
    first.__cause__ = second
    second.__cause__ = first
    second.args = (first,)

    assert request_never_reached_upstream(first) is False
