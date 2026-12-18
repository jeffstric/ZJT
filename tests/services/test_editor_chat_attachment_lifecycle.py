# -*- coding: utf-8 -*-
"""网页编辑器「对话改建模」附图生命周期 + 协程磁盘 IO 守卫（editor_chat）。

附图（img_N.*）只在规划（_collect_images → VLM）时读一次，读入内存后磁盘上
再没有任何读者；不删则 upload/editor_chat/ 随对话条数无限增长。守护点：
- 正常路径：读入内存后即删，message.images 同步清空；
- 失败路径：规划前失败（无可用模型）、VLM 多次非法、处理中抛异常 → 终态时删；
- 巡检兜底（reset_stale_processing）：已终态请求、超过保留期仍没终态的遗弃
  请求（进程被杀、旧版本遗留）附图删除；新鲜的 pending / 在途 processing 不动；
- 只删 message.images 登记过的裸文件名：目录里的 spec.json / shot.png / 未登记
  文件不碰，含路径分隔符 / 点目录 / 空字节的登记项原样保留（不会删到请求目录
  之外），且判定与平台无关——Windows / Linux / macOS 结论一致；
- 单个文件删不掉只记日志（fail-open），登记项保留待下次巡检；
- AST 守卫：后台协程体里的同步磁盘 IO 只许交给 asyncio.to_thread
  （AGENTS.md 规则 1，process_request 跑在事件循环上）；
- 接口层同口径源码守卫（server.py）：create_request / read_request /
  read_message / save_shot 只许以函数引用交给 asyncio.to_thread——CI 单测按
  tests/ 子目录分类发现，tests/api 不在分类内，守卫放这里才会被 CI 跑到。
"""
import ast
import asyncio
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from config.constant import EDITOR_CHAT_ATTACHMENT_TTL_SECONDS
from services.storyboard_spatial import editor_chat as ec

PNG_DATA_URL = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
                "AAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
JPEG_DATA_URL = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEAYABgAAD/2Q=="
PICKED = {"name": "qwen-vl-test", "vendor_id": 7, "model_id": 9}
SPEC_OUT = json.dumps({
    "room": {"width": 4.0, "depth": 5.0, "height": 2.8},
    "objects": [{"name": "床", "type": "box", "size": [1.5, 0.5, 2.0],
                 "position": [0.0, 0.25, -1.0], "color": "#a08060"}],
    "summary": "卧室已调整"}, ensure_ascii=False)
TWO_IMAGES = [{"name": "a.png", "data": PNG_DATA_URL},
              {"name": "b.jpg", "data": JPEG_DATA_URL}]

_DAY_SECONDS = 24 * 60 * 60
# 进程被杀的遗弃请求：创建时间超过保留期（TTL 按天配置，留一天余量）
_ABANDONED_AGE_SECONDS = EDITOR_CHAT_ATTACHMENT_TTL_SECONDS + _DAY_SECONDS


def _location():
    return SimpleNamespace(id=10, name="保安更衣室", reference_image=None)


def _img_path(root, msg, index):
    return os.path.join(root, msg["id"], msg["images"][index])


def _exists(path):
    return os.path.exists(path)


class EditorChatAttachmentLifecycleTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zjt_editor_chat_")
        self.root = os.path.join(self._tmp.name, "editor_chat")

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _create(root, images=TWO_IMAGES, text="照这张图生成一个书房"):
        return ec.create_request(root, location_id=10, text=text,
                                 images=images, spec=None, new_scene=True)

    def _assert_purged(self, msg):
        for name in msg["images"]:
            self.assertFalse(_exists(os.path.join(self.root, msg["id"], name)), name)
        stored = ec.read_message(self.root, msg["id"])
        self.assertEqual(stored["images"], [])

    # ==================== 正常 / 失败路径 ====================

    def test_attachments_sent_to_vlm_then_deleted(self):
        msg = self._create(self.root)
        self.assertTrue(all(_exists(_img_path(self.root, msg, i)) for i in range(2)))

        with patch.object(ec, "pick_generation_model", AsyncMock(return_value=PICKED)), \
                patch.object(ec, "call_vl", AsyncMock(return_value=(True, SPEC_OUT, None))) as vl:
            asyncio.run(ec.process_request(self.root, msg["id"], _location()))

        self.assertEqual(ec.read_message(self.root, msg["id"])["status"], "done")
        # VLM 拿到的是读入内存的 data URL：首图作主图、其余作附加图
        self.assertEqual(vl.call_args.args[2], PNG_DATA_URL)
        self.assertEqual([item["data_url"] for item in vl.call_args.kwargs["extra_images"]],
                         [JPEG_DATA_URL])
        # 用完即删；产物与状态文件不受影响
        self._assert_purged(msg)
        self.assertTrue(_exists(os.path.join(self.root, msg["id"], "spec.json")))
        self.assertTrue(_exists(os.path.join(self.root, msg["id"], "message.json")))

    def test_attachments_deleted_when_no_model(self):
        """规划前就失败（附图从未被读）：终态照样删。"""
        msg = self._create(self.root)
        with patch.object(ec, "pick_generation_model", AsyncMock(return_value=None)):
            asyncio.run(ec.process_request(self.root, msg["id"], _location()))
        self.assertEqual(ec.read_message(self.root, msg["id"])["status"], "failed")
        self._assert_purged(msg)

    def test_attachments_deleted_when_vlm_output_invalid(self):
        msg = self._create(self.root)
        with patch.object(ec, "pick_generation_model", AsyncMock(return_value=PICKED)), \
                patch.object(ec, "call_vl", AsyncMock(return_value=(False, "这不是 JSON", None))) as vl:
            asyncio.run(ec.process_request(self.root, msg["id"], _location()))
        self.assertEqual(vl.call_count, 2)   # 重试复用内存里的 urls，不再读盘
        self.assertEqual(ec.read_message(self.root, msg["id"])["status"], "failed")
        self.assertTrue(_exists(os.path.join(self.root, msg["id"], "error_log.txt")))
        self._assert_purged(msg)

    def test_attachments_deleted_on_unexpected_exception(self):
        """处理中抛漏网异常（后台 task 兜底成 failed）：附图不能留在磁盘。"""
        msg = self._create(self.root)
        boom = patch.object(ec, "pick_generation_model", AsyncMock(side_effect=RuntimeError("boom")))
        with boom:
            asyncio.run(ec.process_request(self.root, msg["id"], _location()))
        self.assertEqual(ec.read_message(self.root, msg["id"])["status"], "failed")
        self._assert_purged(msg)

    # ==================== 巡检兜底（存量 / 遗弃请求） ====================

    def _seed(self, *, status, images=TWO_IMAGES, age_seconds=0):
        """造一条「旧版本遗留」请求：有附图、状态与创建时间可控。"""
        msg = self._create(self.root, images=images)
        stored = ec.read_message(self.root, msg["id"])
        stored["status"] = status
        stored["created_ts"] = time.strftime(
            ec._TS_FORMAT, time.localtime(time.time() - age_seconds))
        if status == "processing":
            stored["started_ts"] = stored["created_ts"]
        ec.write_message(self.root, stored)
        return msg

    def test_sweep_purges_settled_requests_left_by_old_version(self):
        done = self._seed(status="done")
        failed = self._seed(status="failed")

        ec.reset_stale_processing(self.root)

        self._assert_purged(done)
        self._assert_purged(failed)
        # 只删附图：状态与其余文件不动
        self.assertEqual(ec.read_message(self.root, done["id"])["status"], "done")

    def test_sweep_purges_abandoned_requests_past_ttl(self):
        """进程被杀 / 旧版本遗留：创建超过保留期仍没终态 → 附图删除。"""
        pending = self._seed(status="pending", age_seconds=_ABANDONED_AGE_SECONDS)
        crashed = self._seed(status="processing", age_seconds=_ABANDONED_AGE_SECONDS)

        ec.reset_stale_processing(self.root)

        self._assert_purged(pending)
        self._assert_purged(crashed)
        # 卡死的 processing 仍按原逻辑卡回 pending
        self.assertEqual(ec.read_message(self.root, crashed["id"])["status"], "pending")

    def test_sweep_keeps_fresh_unsettled_requests(self):
        """新鲜的 pending（还没轮到规划）与在途 processing：附图必须留着。"""
        pending = self._seed(status="pending")
        processing = self._seed(status="processing")

        ec.reset_stale_processing(self.root)

        for msg in (pending, processing):
            self.assertTrue(all(_exists(_img_path(self.root, msg, i)) for i in range(2)))
        self.assertEqual(ec.read_message(self.root, pending["id"])["images"],
                         pending["images"])
        self.assertEqual(ec.read_message(self.root, processing["id"])["status"],
                         "processing")

    def test_sweep_only_removes_registered_plain_file_names(self):
        msg = self._create(self.root, images=TWO_IMAGES[:1])
        rid_dir = os.path.join(self.root, msg["id"])
        # 未登记文件与产物：不登记就不删
        for name in ("notes.txt", "spec.json", "shot.png"):
            with open(os.path.join(rid_dir, name), "wb") as f:
                f.write(b"keep")
        outside = os.path.join(self.root, "outside.txt")
        with open(outside, "wb") as f:
            f.write(b"keep")
        stored = ec.read_message(self.root, msg["id"])
        # 非法登记项：两种路径分隔符、点目录、空字节、非字符串、空串——不猜，原样保留
        illegal = ["../outside.txt", "..\\outside.txt", ".", "..", "a\x00b", 5, ""]
        stored["images"] = ["img_0.png"] + illegal
        ec.write_message(self.root, stored)

        removed = ec.purge_attachments(self.root, msg["id"], stored)

        self.assertEqual(removed, 1)
        self.assertFalse(_exists(os.path.join(rid_dir, "img_0.png")))
        self.assertTrue(_exists(outside))
        for name in ("notes.txt", "spec.json", "shot.png"):
            self.assertTrue(_exists(os.path.join(rid_dir, name)), name)
        # 登记项就地收敛为没删掉的；写回 message.json 由调用方负责
        self.assertEqual(stored["images"], illegal)

    def test_registered_name_check_is_platform_independent(self):
        """「裸文件名」判定不能随平台漂移（AGENTS.md 规则 6）。

        CI 跑在 Linux：首版用 os.path.basename(name) == name 判断，反斜杠在
        Linux 上不是分隔符，'..\\\\x' 被当成合法文件名，本文件上一条用例在
        Windows 过、CI 实挂（MR !995）。
        """
        for bad in ("../x.png", "..\\x.png", "dir/x.png", "dir\\x.png",
                    ".", "..", "", "a\x00b", 5, None):
            self.assertFalse(ec._is_plain_file_name(bad), repr(bad))
        for good in ("img_0.png", "img_12.jpeg", "img_3.webp", "图片.png"):
            self.assertTrue(ec._is_plain_file_name(good), repr(good))

    def test_purge_keeps_registration_when_file_unremovable(self):
        msg = self._create(self.root, images=TWO_IMAGES[:1])

        with patch("os.remove", side_effect=PermissionError("locked")):
            removed = ec.purge_attachments(self.root, msg["id"])

        self.assertEqual(removed, 0)
        self.assertEqual(ec.read_message(self.root, msg["id"])["images"], ["img_0.png"])

    def test_sweep_is_idempotent_without_rewrite(self):
        self._seed(status="done", images=TWO_IMAGES[:1])
        ec.reset_stale_processing(self.root)

        with patch.object(ec, "write_message", wraps=ec.write_message) as write:
            ec.reset_stale_processing(self.root)

        self.assertEqual(write.call_count, 0)   # images 已空：不重复写 message.json

    def test_sweep_missing_root_is_noop(self):
        ec.reset_stale_processing(os.path.join(self._tmp.name, "not_exists"))

    def test_ttl_is_positive_days(self):
        """保留期是兜底口径（天级）：配成 0 / 负数会把在途请求的附图当场删掉。"""
        self.assertGreaterEqual(EDITOR_CHAT_ATTACHMENT_TTL_SECONDS, _DAY_SECONDS)


# ==================== 磁盘 IO 不占事件循环（AGENTS.md 规则 1） ====================

# editor_chat 里的同步磁盘 IO：只许作为 asyncio.to_thread 的首个实参出现
_SYNC_IO_FUNCS = frozenset({
    "open", "read_message", "write_message", "read_request", "create_request",
    "save_shot", "reset_stale_processing", "purge_attachments",
    "_attached_image_urls", "_append_text", "_write_json", "_data_url_from_file",
})


class EditorChatDiskIoOffloadedTest(unittest.TestCase):

    def test_async_path_offloads_disk_io_to_thread(self):
        """后台协程体里不许直接做磁盘 IO（AST 守卫）。

        process_request 跑在事件循环上：读 / 写 message.json、读附件、删附件、写
        spec.json 与日志若同步执行，会卡住同进程所有接口。同步函数只许以函数
        引用形式交给 asyncio.to_thread。
        """
        tree = ast.parse(Path(ec.__file__).read_text(encoding="utf-8"))
        offloaded = set()   # id()：作为 asyncio.to_thread 首个实参的调用节点
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "to_thread" and node.args
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "asyncio"):
                offloaded.add(id(node.args[0]))

        offenders = []
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call) or id(node) in offloaded:
                    continue
                name = node.func.id if isinstance(node.func, ast.Name) else ""
                if name in _SYNC_IO_FUNCS:
                    offenders.append(f"{fn.name}:{node.lineno}:{name}")
        self.assertEqual(offenders, [])


# ==================== 接口层（server.py）同一口径 ====================

# editor_chat 的同步磁盘 IO：建请求（全量扫队列目录 + 解码落盘最多 4 张约
# 8MB 附图）、轮询读盘、截图回传落盘——在 async 接口里直接调用会阻塞整个事件循环
_API_IO_FUNCS = ("create_request", "read_request", "read_message", "save_shot")


class EditorChatEndpointDiskIoOffloadedTest(unittest.TestCase):

    def test_server_offloads_editor_chat_disk_io(self):
        """只读 server.py 源码（不 import server：避免拉起整个应用）。"""
        source = (Path(ec.__file__).resolve().parents[2] / "server.py").read_text(
            encoding="utf-8")
        for name in _API_IO_FUNCS:
            self.assertRegex(source, rf"asyncio\.to_thread\(\s*ec\.{name},")
        direct_call = re.compile(r"\bec\.(?:%s)\s*\(" % "|".join(_API_IO_FUNCS))
        self.assertIsNone(
            direct_call.search(source),
            "editor_chat 同步 IO 不许在接口里直接调用")


if __name__ == "__main__":
    unittest.main()
