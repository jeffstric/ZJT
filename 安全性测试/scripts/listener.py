# -*- coding: utf-8 -*-
"""独立监听端 127.0.0.1:13098：充当"外部/内网目标主机"。
记录所有入站请求（方法/路径/Host/时间），按路径返回音频/视频/大文件/302 重定向。
与安全测试主脚本配合，验证服务端 SSRF/下载防护行为。
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LISTEN_PORT = 13098
LOG_FILE = Path(__file__).parent.parent / "results" / "listener_requests.jsonl"
AUDIO_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x3f" + b"\xff\xfb\x90\x00" * 512  # 伪 mp3 帧
VIDEO_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096  # 伪 mp4 头


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _log(self, extra=None):
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "method": self.command,
            "path": self.path,
            "host": self.headers.get("Host", ""),
            "extra": extra or {},
        }
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _send(self, code, body=b"", ctype="application/octet-stream", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        p = self.path
        if p.startswith("/redirect-to-public"):
            self._log({"note": "redirect_to_public_issued"})
            self._send(302, b"", headers={"Location": "http://203.0.113.10/secret.mp3"})
            return
        if p.startswith("/redirect"):
            # 302 到内网目标：验证服务端是否在跟随重定向后复核
            self._log({"note": "redirect issued"})
            self._send(302, b"", headers={"Location": "http://127.0.0.1:13098/secret.mp3"})
            return
        if p.startswith("/secret"):
            self._log({"note": "REACHED_PRIVATE_TARGET"})
            self._send(200, AUDIO_BYTES, "audio/mpeg")
            return
        if p.startswith("/big.mp3"):
            self._log({"note": "big_file_start"})
            body = b"\xff\xfb\x90\x00" * (60 * 1024 * 1024 // 4)  # 60MB
            self._send(200, body, "audio/mpeg")
            self._log({"note": "SENT_FULL", "bytes": len(body)})
            return
        if p.startswith("/huge.mp4"):
            self._log({"note": "huge_file_start"})
            body = VIDEO_BYTES + b"\x00" * (60 * 1024 * 1024)
            self._send(200, body, "video/mp4")
            self._log({"note": "SENT_FULL", "bytes": len(body)})
            return
        if p.startswith("/evil.mp4"):
            self._log({"note": "REACHED_PRIVATE_TARGET"})
            self._send(200, VIDEO_BYTES, "video/mp4")
            return
        if p.startswith("/voice_presets/"):
            self._log({"note": "voice_preset_hit"})
            self._send(200, AUDIO_BYTES, "audio/mpeg")
            return
        if p.endswith(".exe"):
            self._log({"note": "exe_download"})
            self._send(200, b"MZ" + b"\x00" * 1024, "application/octet-stream")
            return
        self._log()
        self._send(200, AUDIO_BYTES, "audio/mpeg")

    def do_POST(self):
        self._log()
        self._send(200, b"{}", "application/json")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.exists():
        LOG_FILE.unlink()
    server = ThreadingHTTPServer(("127.0.0.1", LISTEN_PORT), Handler)
    print(f"listener on 127.0.0.1:{LISTEN_PORT}, log={LOG_FILE}", flush=True)
    server.serve_forever()
