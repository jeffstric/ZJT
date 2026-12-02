"""管理页「自托管实例池」的 ComfyUI 服务就绪列（静态模板 + i18n 一致性）。

背景（2026-12-01 事故）：平台接口 status=running 只代表实例开机，实例内 ComfyUI
可能根本没启动；旧页面直接把 status_cache 当状态展示，运营看到 "running" 却 GPU
利用率 0%。新增列把「平台状态」与「ComfyUI 服务」分开，comfyui_ready 由后端
get_instance_runtime（comfyui_base 是否已探活成功）提供。
"""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ADMIN_HTML = ROOT / "web" / "admin.html"
ADMIN_JS = ROOT / "web" / "js" / "admin.js"
ZH = ROOT / "web" / "i18n" / "locales" / "zh-CN" / "admin.json"
EN = ROOT / "web" / "i18n" / "locales" / "en" / "admin.json"

REQUIRED_I18N = ["shp_col_comfyui", "shp_comfyui_ready", "shp_comfyui_not_ready"]

IDLE_SWITCH_I18N = [
    "shp_idle_shutdown",
    "shp_idle_shutdown_on",
    "shp_idle_shutdown_off",
    "shp_idle_shutdown_minutes",
    "shp_idle_shutdown_warning",
]


def test_admin_pool_table_has_comfyui_status_column():
    html = ADMIN_HTML.read_text(encoding="utf-8")
    assert "{{ t('shp_col_comfyui') }}" in html
    # 就绪判据来自 runtime.comfyui_ready，而不是平台状态 status_cache
    assert "item.runtime.comfyui_ready" in html
    assert "{{ t('shp_comfyui_ready') }}" in html
    assert "{{ t('shp_comfyui_not_ready') }}" in html
    # 空表占位列数随新增列同步（10 列）
    assert 'colspan="10"' in html


def test_admin_pool_has_idle_shutdown_switch():
    """空闲自动关机开关 + 阈值输入（关闭后必须给出持续计费告警文案）。"""
    html = ADMIN_HTML.read_text(encoding="utf-8")
    js = ADMIN_JS.read_text(encoding="utf-8")
    assert "selfHostedPools.idleShutdownEnabled" in html
    assert "selfHostedPools.idleShutdownMinutes" in html
    assert "{{ t('shp_idle_shutdown_warning') }}" in html
    # 保存时把开关/阈值一起提交到通用 settings 端点
    assert "idle_shutdown_enabled: !!state.idleShutdownEnabled" in js
    assert "idle_shutdown_minutes: Number(state.idleShutdownMinutes) || 10" in js


def test_admin_pool_table_i18n_keys_exist_in_both_locales():
    for path in (ZH, EN):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in REQUIRED_I18N + IDLE_SWITCH_I18N:
            assert key in data, f"{path.name} 缺少 {key}"
            assert str(data[key]).strip(), f"{path.name}.{key} 为空"
