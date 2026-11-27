"""提交前图片 URL 存在性校验：本站路径映射与缺失检测。

背景（2026-11-26 会话 ae0435d2 事故）：营销 agent（LLM）调用 image_to_video 时
编造了 /upload/asset_library/campfire_anime.png 等不存在的幻觉路径，提交端点未做
校验直接建任务扣费，任务拖到驱动层上传图床才失败，用户只看到"服务异常"。
/api/ai-app-run-image 现在提交前用 find_missing_local_image_urls 拦截缺失文件。
"""

import asyncio
import os

from utils.image_upload_utils import (
    find_missing_local_image_urls,
    resolve_upload_url_to_local_path,
)

CONFIG = {"server": {"host": "http://localhost:12000"}}


def test_maps_relative_upload_path(tmp_path):
    local = resolve_upload_url_to_local_path("/upload/a/b.png", CONFIG, str(tmp_path))
    assert local == os.path.realpath(os.path.join(str(tmp_path), "upload", "a", "b.png"))


def test_maps_files_prefix(tmp_path):
    local = resolve_upload_url_to_local_path("/files/tmp/pic/x.png", CONFIG, str(tmp_path))
    assert local == os.path.realpath(os.path.join(str(tmp_path), "files", "tmp", "pic", "x.png"))


def test_maps_proxy_image_inner_relative_path(tmp_path):
    # 前端结果卡片 data-modal-src 形态：/api/proxy-image?url=<编码后的内层 URL>
    local = resolve_upload_url_to_local_path(
        "/api/proxy-image?url=%2Fupload%2Fcache%2Fx.png", CONFIG, str(tmp_path)
    )
    assert local == os.path.realpath(os.path.join(str(tmp_path), "upload", "cache", "x.png"))


def test_maps_same_host_absolute_url(tmp_path):
    local = resolve_upload_url_to_local_path(
        "http://localhost:12000/upload/x.png", CONFIG, str(tmp_path)
    )
    assert local == os.path.realpath(os.path.join(str(tmp_path), "upload", "x.png"))


def test_external_url_not_mapped(tmp_path):
    # 外链 CDN 不映射（交由驱动层下载），即使路径长得像上传目录
    assert resolve_upload_url_to_local_path(
        "https://cdn.example.com/upload/x.png", CONFIG, str(tmp_path)
    ) is None
    # server.host 未配置时，完整 URL 一律不映射
    assert resolve_upload_url_to_local_path(
        "http://localhost:12000/upload/x.png", {}, str(tmp_path)
    ) is None


def test_non_upload_path_not_mapped(tmp_path):
    assert resolve_upload_url_to_local_path("/api/get-status/1", CONFIG, str(tmp_path)) is None
    assert resolve_upload_url_to_local_path("not-a-url", CONFIG, str(tmp_path)) is None
    assert resolve_upload_url_to_local_path("", CONFIG, str(tmp_path)) is None


def test_path_traversal_rejected(tmp_path):
    assert resolve_upload_url_to_local_path(
        "/upload/../../etc/passwd", CONFIG, str(tmp_path)
    ) is None


def test_find_missing_returns_only_missing(tmp_path):
    upload_dir = tmp_path / "upload" / "cache"
    upload_dir.mkdir(parents=True)
    (upload_dir / "exists.png").write_bytes(b"png")

    urls = [
        "/upload/cache/exists.png",                       # 存在 → 通过
        "/upload/asset_library/hallucinated.png",         # 幻觉路径 → 拦截
        "https://cdn.example.com/upload/whatever.png",    # 外链 → 不校验
    ]
    missing = asyncio.run(
        find_missing_local_image_urls(urls, CONFIG, str(tmp_path))
    )
    assert missing == ["/upload/asset_library/hallucinated.png"]


def test_find_missing_empty_input():
    assert asyncio.run(find_missing_local_image_urls([], CONFIG)) == []
    assert asyncio.run(find_missing_local_image_urls(None, CONFIG)) == []
