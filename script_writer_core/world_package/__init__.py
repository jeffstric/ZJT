from .exporter import FullWorldSnapshotBuilder, export_full_world
from .importer import (
    has_full_world_snapshot as _has_full_world_snapshot_v2,
    restore_full_world as _restore_full_world_v2,
    stage_full_world,
)
from .streaming_import import (
    has_full_world_snapshot_v3,
    restore_full_world_v3,
)


def has_full_world_snapshot(base_dir, user_id: str, world_id: str) -> bool:
    return has_full_world_snapshot_v3(base_dir, user_id, world_id) or _has_full_world_snapshot_v2(
        base_dir, user_id, world_id,
    )


def restore_full_world(base_dir, user_id: str, world_id: str, store=None):
    if has_full_world_snapshot_v3(base_dir, user_id, world_id):
        return restore_full_world_v3(base_dir, user_id, world_id, store=store)
    return _restore_full_world_v2(base_dir, user_id, world_id, store=store)


__all__ = [
    'FullWorldSnapshotBuilder',
    'export_full_world',
    'has_full_world_snapshot',
    'restore_full_world',
    'stage_full_world',
]
