#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
修正存量「自有 CDN 签名地址」数据（一键脚本）
=============================================

背景
----
私有 bucket 的签名 URL 只有 28 小时有效期（utils/cdn_util.py 的 expires=100800）。
画布节点里存的就是这种带 ``?e=<deadline>&token=...`` 的绝对地址，画布 → 故事板
转换曾把它原样写进 storyboard_scene_asset.result_url（现已改为落库前归一化，见
docs/storyboard/storyboard_workflow_conversion.md）。存量数据里的签名一旦过期，
页面 ``<img src>`` 直接打七牛就 401（响应头 ``x-error-detail: origin auth return
status: 401``），而文件在七牛其实还在。

本脚本把存量签名地址改写成站内相对路径 ``/upload/...``（分镜资产同时回填
media_mapping_id），之后每次请求都由 server.py 的 cdn_redirect_middleware 查映射
重新签名后 302，不再过期。

处理范围（--scope，默认全部）
----
assets    storyboard_scene_asset.result_url          分镜候选图/视频（401 的根因）
workflow  video_workflow.workflow_data               画布节点里的同一批地址
batch     storyboard_image_batch_item.result_url     批量生图任务项

不改 ai_tools.image_path / reference_images / video_path：这些是生成输入参考图，
使用前已由 utils/image_upload_utils.ensure_fresh_image_url 重新签名；改成相对路径
反而会让生成依赖本地文件存在（驱动侧 _upload_one_to_cdn 找不到本地文件即报错）。

安全性
------
- 默认 dry-run，只打印计划；``--apply`` 才写库。
- 写库前先把每行「改前 / 改后」完整备份成 JSON，``--rollback <文件>`` 可回滚。
- 每条 UPDATE 都带乐观锁条件（资产/批量项比对原 URL 字节，画布比对 content_version），
  期间被用户保存过的行会跳过并报告，不会覆盖别人的写入。
- 只改写「能确认 302 一定命中」的地址：映射查询与中间件完全同口径
  （local_path_hash + status='active' + cloud_path 非空）；查不到映射的原样保留并列出。
- ``--apply`` 要求 server.auto_upload_to_cdn=true，否则中间件不会 302，直接退出。
- 画布 JSON 改写后逐字段比对，确认除目标 URL 外没有任何差异才落库。

本地副本补回（默认开启，--no-restore-missing-local 关闭）
----
相对路径下，下游生成（驱动上传本地文件）要求本地文件存在。存量数据里有本地副本
已被清理的对象，本脚本用重新签发的地址把文件从七牛下载回 upload/ 原路径，并按
media_file_mapping.file_size 校验大小。已有本地文件的不动。

用法
----
    # 预览（不写库、不下载）
    comfyui_env=dev python scripts/tools/fix_stored_cdn_signed_urls.py

    # 执行（备份 → 改写 → 补回缺失的本地副本）
    comfyui_env=dev python scripts/tools/fix_stored_cdn_signed_urls.py --apply

    # 只处理分镜资产
    comfyui_env=dev python scripts/tools/fix_stored_cdn_signed_urls.py --apply --scope assets

    # 回滚
    comfyui_env=dev python scripts/tools/fix_stored_cdn_signed_urls.py \
        --rollback temp/db_fix_backup/fix_stored_cdn_signed_urls_<时间戳>.json
"""

import argparse
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 将项目根目录注入 sys.path（scripts/tools/ 回退两级到项目根）
# ---------------------------------------------------------------------------
_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(os.path.dirname(_CURRENT_DIR))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# 本脚本自带汇总输出；归一化函数对每个无映射地址都会打 warning（画布里有近千条），
# 收敛到 ERROR 避免淹没计划清单。
logging.basicConfig(level=logging.WARNING)
logging.getLogger('api.storyboard_conversion').setLevel(logging.ERROR)

from config.config_util import get_config, get_dynamic_config_value  # noqa: E402
from model.database import (  # noqa: E402
    execute_query,
    execute_update_in_transaction,
    transaction,
)
from utils.cdn_util import CDNUtil  # noqa: E402
# 复用落库口径的同一套归一化函数，保证脚本与业务代码不会漂移
from api.storyboard_conversion import (  # noqa: E402
    _lookup_media_mapping,
    _normalize_own_cdn_asset_url,
    _resolve_asset_url_and_mapping,
)

# 只匹配私有签名地址的形态（?e=<秒>&token=<签名>），且不允许跨引号/反斜杠，
# 避免把 JSON 里的其它内容截进来；命中后再交给 _normalize_own_cdn_asset_url
# 判定域名与映射，判定不过就原样保留。
_SIGNED_URL_RE = re.compile(r'https?://[^"\s\\]*\?e=\d+&token=[^"\s\\]*')

_SCOPES = ('assets', 'workflow', 'batch')

_TABLE_LABEL = {
    'storyboard_scene_asset': '分镜资产 storyboard_scene_asset.result_url',
    'video_workflow': '画布 video_workflow.workflow_data',
    'storyboard_image_batch_item': '批量项 storyboard_image_batch_item.result_url',
}


def _parse_args():
    parser = argparse.ArgumentParser(
        description='把存量自有 CDN 签名地址改写为站内相对路径 /upload/...（默认 dry-run）')
    parser.add_argument('--apply', action='store_true', help='真正写库（默认只预览）')
    parser.add_argument('--scope', default=','.join(_SCOPES),
                        help=f'处理范围，逗号分隔，可选 {"/".join(_SCOPES)}（默认全部）')
    parser.add_argument('--no-restore-missing-local', action='store_true',
                        help='不补回缺失的本地文件副本（默认 --apply 时补回）')
    parser.add_argument('--backup-dir', default=os.path.join(_PROJECT_ROOT, 'temp', 'db_fix_backup'),
                        help='备份目录（默认 <项目根>/temp/db_fix_backup）')
    parser.add_argument('--rollback', default='', help='按备份文件回滚，不做改写')
    parser.add_argument('--max-download-mb', type=int, default=1024,
                        help='补回本地副本时单个文件大小上限（MB，默认 1024）')
    return parser.parse_args()


# ---------------------------------------------------------------------------
# 计划：只读，产出「每行改前 / 改后」
# ---------------------------------------------------------------------------
def _plan_assets() -> Tuple[List[Dict], List[Dict]]:
    """分镜资产：签名地址 → 相对路径 + 回填 media_mapping_id。"""
    rows = execute_query(
        "SELECT id, result_url, media_mapping_id FROM storyboard_scene_asset "
        "WHERE result_url LIKE 'http%%' AND result_url LIKE '%%token=%%'",
        fetch_all=True) or []
    changes: List[Dict] = []
    unfixable: List[Dict] = []
    for row in rows:
        new_url, mapping_id = _resolve_asset_url_and_mapping(row['result_url'])
        if new_url == row['result_url']:
            unfixable.append({'id': row['id'], 'url': row['result_url'], 'reason': '无有效映射'})
            continue
        changes.append({
            'table': 'storyboard_scene_asset',
            'id': row['id'],
            'before': {
                'result_url': row['result_url'],
                'media_mapping_id': row['media_mapping_id'],
            },
            'after': {
                'result_url': new_url,
                'media_mapping_id': (
                    row['media_mapping_id'] if row['media_mapping_id'] is not None else mapping_id),
            },
        })
    return changes, unfixable


def _plan_batch_items() -> Tuple[List[Dict], List[Dict]]:
    """批量生图任务项：签名地址 → 相对路径（该表无 media_mapping_id 列）。"""
    rows = execute_query(
        "SELECT id, result_url FROM storyboard_image_batch_item "
        "WHERE result_url LIKE 'http%%' AND result_url LIKE '%%token=%%'",
        fetch_all=True) or []
    changes: List[Dict] = []
    unfixable: List[Dict] = []
    for row in rows:
        new_url, _ = _normalize_own_cdn_asset_url(row['result_url'])
        if new_url == row['result_url']:
            unfixable.append({'id': row['id'], 'url': row['result_url'], 'reason': '无有效映射'})
            continue
        changes.append({
            'table': 'storyboard_image_batch_item',
            'id': row['id'],
            'before': {'result_url': row['result_url']},
            'after': {'result_url': new_url},
        })
    return changes, unfixable


def _assert_only_url_changes(old_text: str, new_text: str, replacements: List[Tuple[str, str]]):
    """画布 JSON 改写校验：结构完全一致，只有预期的那几条 URL 字符串变了。"""
    old_obj = json.loads(old_text)
    new_obj = json.loads(new_text)
    expected = dict(replacements)

    def _walk(a: Any, b: Any, path: List[Any]):
        if type(a) is not type(b):
            raise ValueError(f'类型变化: {path}')
        if isinstance(a, dict):
            if set(a) != set(b):
                raise ValueError(f'键集合变化: {path}')
            for key in a:
                _walk(a[key], b[key], path + [key])
        elif isinstance(a, list):
            if len(a) != len(b):
                raise ValueError(f'数组长度变化: {path}')
            for i, (x, y) in enumerate(zip(a, b)):
                _walk(x, y, path + [i])
        elif isinstance(a, str):
            if a != b and expected.get(a) != b:
                raise ValueError(f'非预期字符串改动: {path}')
        elif a != b:
            raise ValueError(f'非预期值改动: {path}')

    _walk(old_obj, new_obj, [])


def _plan_workflows() -> Tuple[List[Dict], List[Dict], int]:
    """画布：workflow_data 里能命中映射的签名地址 → 相对路径。

    查不到映射的地址原样保留（可能是映射已删的历史文件），按出现次数统计返回。
    """
    rows = execute_query(
        "SELECT id, content_version, workflow_data FROM video_workflow "
        "WHERE workflow_data LIKE '%%token=%%'",
        fetch_all=True) or []
    changes: List[Dict] = []
    unfixable: List[Dict] = []
    unmapped = 0
    for row in rows:
        text = row['workflow_data']
        if not isinstance(text, str):
            unfixable.append({'id': row['id'], 'url': '', 'reason': 'workflow_data 不是字符串，跳过'})
            continue
        replacements: List[Tuple[str, str]] = []
        kept: List[str] = []

        def _sub(match):
            url = match.group(0)
            new_url, _ = _normalize_own_cdn_asset_url(url)
            if new_url != url:
                replacements.append((url, new_url))
            else:
                kept.append(url)
            return new_url

        new_text = _SIGNED_URL_RE.sub(_sub, text)
        unmapped += len(kept)
        if new_text == text:
            continue
        try:
            _assert_only_url_changes(text, new_text, replacements)
        except ValueError as e:
            unfixable.append({'id': row['id'], 'url': '', 'reason': f'改写校验失败: {e}'})
            continue
        changes.append({
            'table': 'video_workflow',
            'id': row['id'],
            'guard': {'content_version': row['content_version']},
            'before': {'workflow_data': text},
            'after': {'workflow_data': new_text},
            'replaced': len(replacements),
        })
    return changes, unfixable, unmapped


# ---------------------------------------------------------------------------
# 落库：每张表一个短事务，只含 DB 操作
# ---------------------------------------------------------------------------
def _apply_changes(changes: List[Dict]) -> Tuple[int, List[Dict]]:
    """按表分组落库，返回 (成功条数, 乐观锁跳过清单)。"""
    applied = 0
    skipped: List[Dict] = []
    by_table: Dict[str, List[Dict]] = {}
    for change in changes:
        by_table.setdefault(change['table'], []).append(change)

    for table, items in by_table.items():
        with transaction() as conn:
            for item in items:
                if table == 'storyboard_scene_asset':
                    sql = (
                        "UPDATE storyboard_scene_asset "
                        "SET result_url = %s, media_mapping_id = COALESCE(media_mapping_id, %s) "
                        "WHERE id = %s AND CAST(result_url AS BINARY) = CAST(%s AS BINARY)"
                    )
                    params = (
                        item['after']['result_url'], item['after']['media_mapping_id'],
                        item['id'], item['before']['result_url'],
                    )
                elif table == 'storyboard_image_batch_item':
                    sql = (
                        "UPDATE storyboard_image_batch_item SET result_url = %s "
                        "WHERE id = %s AND CAST(result_url AS BINARY) = CAST(%s AS BINARY)"
                    )
                    params = (item['after']['result_url'], item['id'], item['before']['result_url'])
                elif table == 'video_workflow':
                    sql = (
                        "UPDATE video_workflow SET workflow_data = %s "
                        "WHERE id = %s AND content_version = %s"
                    )
                    params = (
                        item['after']['workflow_data'], item['id'], item['guard']['content_version'],
                    )
                else:
                    raise ValueError(f'未知表: {table}')
                affected = execute_update_in_transaction(conn, sql, params)
                if affected == 1:
                    applied += 1
                else:
                    skipped.append({'table': table, 'id': item['id'], 'reason': '期间被其他写入改过，已跳过'})
    return applied, skipped


def _rollback(backup_path: str) -> int:
    """按备份把改过的行恢复成改前内容（同样带乐观锁，冲突行跳过并报告）。"""
    with open(backup_path, 'r', encoding='utf-8') as f:
        payload = json.load(f)
    changes = payload.get('changes') or []
    restored = 0
    skipped: List[Dict] = []
    by_table: Dict[str, List[Dict]] = {}
    for change in changes:
        by_table.setdefault(change['table'], []).append(change)

    for table, items in by_table.items():
        with transaction() as conn:
            for item in items:
                before, after = item['before'], item['after']
                if table == 'storyboard_scene_asset':
                    sql = (
                        "UPDATE storyboard_scene_asset SET result_url = %s, media_mapping_id = %s "
                        "WHERE id = %s AND CAST(result_url AS BINARY) = CAST(%s AS BINARY)"
                    )
                    params = (
                        before['result_url'], before['media_mapping_id'], item['id'], after['result_url'])
                elif table == 'storyboard_image_batch_item':
                    sql = (
                        "UPDATE storyboard_image_batch_item SET result_url = %s "
                        "WHERE id = %s AND CAST(result_url AS BINARY) = CAST(%s AS BINARY)"
                    )
                    params = (before['result_url'], item['id'], after['result_url'])
                elif table == 'video_workflow':
                    sql = (
                        "UPDATE video_workflow SET workflow_data = %s "
                        "WHERE id = %s AND CAST(workflow_data AS BINARY) = CAST(%s AS BINARY)"
                    )
                    params = (before['workflow_data'], item['id'], after['workflow_data'])
                else:
                    raise ValueError(f'未知表: {table}')
                if execute_update_in_transaction(conn, sql, params) == 1:
                    restored += 1
                else:
                    skipped.append({'table': table, 'id': item['id'], 'reason': '当前内容已不是备份里的改后值'})
    print(f'[回滚] 恢复 {restored} 行，跳过 {len(skipped)} 行')
    for item in skipped[:20]:
        print(f'  跳过 {item["table"]}#{item["id"]}: {item["reason"]}')
    return restored


def _write_backup(changes: List[Dict], backup_dir: str) -> str:
    os.makedirs(backup_dir, exist_ok=True)
    # 备份里有签名 token，禁止被 git 跟踪
    gitignore = os.path.join(backup_dir, '.gitignore')
    if not os.path.exists(gitignore):
        with open(gitignore, 'w', encoding='utf-8') as f:
            f.write('*\n')
    path = os.path.join(backup_dir, f'fix_stored_cdn_signed_urls_{time.strftime("%Y%m%d_%H%M%S")}.json')
    payload = {
        'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'comfyui_env': os.getenv('comfyui_env') or 'dev',
        'database': get_config().get('database', {}).get('database'),
        'changes': changes,
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------------------
# 本地副本补回
# ---------------------------------------------------------------------------
def _local_target(local_path: str) -> Optional[str]:
    """映射里的 local_path → 项目根下的绝对路径；越界（不在 upload/ 下）返回 None。"""
    if not local_path or not local_path.startswith('upload/'):
        return None
    root = os.path.realpath(_PROJECT_ROOT)
    target = os.path.realpath(os.path.join(root, local_path))
    upload_root = os.path.realpath(os.path.join(root, 'upload'))
    if not (target == upload_root or target.startswith(upload_root + os.sep)):
        return None
    return target


def _missing_local(changes: List[Dict]) -> List[Tuple[str, str]]:
    """返回 (改前的签名地址, 本地绝对路径) 列表：改写后本地没有副本的对象。"""
    missing: List[Tuple[str, str]] = []
    seen = set()
    for change in changes:
        if change['table'] == 'video_workflow':
            continue
        local_path = str(change['after']['result_url'] or '').lstrip('/')
        target = _local_target(local_path)
        if not target or target in seen:
            continue
        seen.add(target)
        if not os.path.isfile(target):
            missing.append((change['before']['result_url'], target))
    return missing


def _restore_missing_local(missing: List[Tuple[str, str]], max_bytes: int) -> Tuple[int, List[Dict]]:
    """用重新签发的地址把缺失文件从七牛下载回本地，按 file_size 校验后原子替换。"""
    import httpx

    restored = 0
    failed: List[Dict] = []
    for signed_url, target in missing:
        local_path = os.path.relpath(target, os.path.realpath(_PROJECT_ROOT)).replace(os.sep, '/')
        try:
            mapping = _lookup_media_mapping(local_path)
            expected_size = getattr(mapping, 'file_size', None) if mapping else None
            fresh_url = CDNUtil.refresh_cdn_signed_url(signed_url)
            if fresh_url == signed_url:
                raise RuntimeError('重新签名失败（CDN 配置不完整？）')
            os.makedirs(os.path.dirname(target), exist_ok=True)
            part_path = target + '.part'
            written = 0
            with httpx.Client(timeout=120, follow_redirects=False, trust_env=False) as client:
                with client.stream('GET', fresh_url) as response:
                    if response.status_code != 200:
                        raise RuntimeError(f'下载失败 HTTP {response.status_code}')
                    with open(part_path, 'wb') as f:
                        for chunk in response.iter_bytes(chunk_size=1 << 20):
                            written += len(chunk)
                            if written > max_bytes:
                                raise RuntimeError(f'超出大小上限 {max_bytes} 字节')
                            f.write(chunk)
            if expected_size and written != int(expected_size):
                raise RuntimeError(f'大小不符：下载 {written} 字节，映射记录 {expected_size} 字节')
            os.replace(part_path, target)
            restored += 1
            print(f'  已补回 {local_path}（{written} 字节）')
        except Exception as e:
            failed.append({'path': local_path, 'reason': str(e)})
            part_path = target + '.part'
            if os.path.exists(part_path):
                os.remove(part_path)
            print(f'  补回失败 {local_path}: {e}')
    return restored, failed


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------
def _print_plan(changes: List[Dict], unfixable: List[Dict]):
    by_table: Dict[str, List[Dict]] = {}
    for change in changes:
        by_table.setdefault(change['table'], []).append(change)
    print('=' * 78)
    for table in ('storyboard_scene_asset', 'video_workflow', 'storyboard_image_batch_item'):
        items = by_table.get(table) or []
        replaced = sum(item.get('replaced', 1) for item in items)
        label = _TABLE_LABEL[table]
        if table == 'video_workflow':
            print(f'{label}: {len(items)} 个画布，共 {replaced} 处签名地址可改写')
        else:
            print(f'{label}: {len(items)} 行可改写')
        for item in items[:3]:
            if table == 'video_workflow':
                print(f'  例: id={item["id"]} 改写 {item["replaced"]} 处')
            else:
                print(f'  例: id={item["id"]}')
                print(f'      改前 {item["before"]["result_url"][:110]}')
                print(f'      改后 {item["after"]["result_url"]}')
        if len(items) > 3:
            print(f'  ... 其余 {len(items) - 3} 行略')
    if unfixable:
        print(f'无法改写（保持原样）: {len(unfixable)} 条')
        for item in unfixable[:5]:
            print(f'  {item["id"]}: {item["reason"]} {item["url"][:90]}')
    print('=' * 78)


def _count_remaining() -> Dict[str, int]:
    return {
        'storyboard_scene_asset': (execute_query(
            "SELECT COUNT(*) AS n FROM storyboard_scene_asset "
            "WHERE result_url LIKE 'http%%' AND result_url LIKE '%%token=%%'", fetch_one=True) or {}).get('n', 0),
        'video_workflow': (execute_query(
            "SELECT COUNT(*) AS n FROM video_workflow WHERE workflow_data LIKE '%%token=%%'",
            fetch_one=True) or {}).get('n', 0),
        'storyboard_image_batch_item': (execute_query(
            "SELECT COUNT(*) AS n FROM storyboard_image_batch_item "
            "WHERE result_url LIKE 'http%%' AND result_url LIKE '%%token=%%'", fetch_one=True) or {}).get('n', 0),
    }


def main() -> int:
    args = _parse_args()

    if args.rollback:
        return 0 if _rollback(args.rollback) else 1

    scopes = [s.strip() for s in args.scope.split(',') if s.strip()]
    unknown = [s for s in scopes if s not in _SCOPES]
    if unknown:
        print(f'未知 scope: {unknown}，可选 {_SCOPES}')
        return 2

    env = os.getenv('comfyui_env') or 'dev'
    print(f'环境 comfyui_env={env}  数据库={get_config().get("database", {}).get("database")}')
    print(f'范围 scope={scopes}  模式={"执行" if args.apply else "预览(dry-run)"}')

    changes: List[Dict] = []
    unfixable: List[Dict] = []
    workflow_unmapped = 0
    if 'assets' in scopes:
        c, u = _plan_assets()
        changes += c
        unfixable += u
    if 'workflow' in scopes:
        c, u, workflow_unmapped = _plan_workflows()
        changes += c
        unfixable += u
    if 'batch' in scopes:
        c, u = _plan_batch_items()
        changes += c
        unfixable += u

    _print_plan(changes, unfixable)
    if workflow_unmapped:
        print(f'画布里查不到映射、保持原样的签名地址: {workflow_unmapped} 处'
              f'（映射已删的历史文件，改成相对路径会 404）')
    if not changes:
        print('没有需要改写的数据。')
        return 0

    missing = _missing_local(changes)
    print(f'改写后本地缺失副本的对象: {len(missing)} 个'
          f'（{"--apply 时会补回" if not args.no_restore_missing_local else "已关闭补回"}）')
    for signed_url, target in missing[:5]:
        print(f'  {os.path.relpath(target, _PROJECT_ROOT)}')

    if not args.apply:
        print('\n这是预览，未写库。确认无误后加 --apply 执行。')
        return 0

    if not get_dynamic_config_value('server', 'auto_upload_to_cdn', default=False):
        print('server.auto_upload_to_cdn 不为 true：cdn_redirect_middleware 不会 302 重签名，'
              '改写成相对路径没有意义，已中止。')
        return 2

    backup_path = _write_backup(changes, args.backup_dir)
    print(f'\n备份已写入: {backup_path}')

    applied, skipped = _apply_changes(changes)
    print(f'改写完成: 成功 {applied} 行，乐观锁跳过 {len(skipped)} 行')
    for item in skipped[:20]:
        print(f'  跳过 {item["table"]}#{item["id"]}: {item["reason"]}')

    if missing and not args.no_restore_missing_local:
        print(f'开始补回 {len(missing)} 个缺失的本地副本...')
        restored, failed = _restore_missing_local(missing, args.max_download_mb * 1024 * 1024)
        print(f'本地副本补回: 成功 {restored} 个，失败 {len(failed)} 个')

    remaining = _count_remaining()
    print('\n改写后仍含签名地址的行数（画布里无映射的历史地址保持原样，属预期）:')
    for table, count in remaining.items():
        print(f'  {_TABLE_LABEL[table]}: {count}')
    print(f'\n如需回滚: --rollback {backup_path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
