"""Release regression for the implementation IDs shared by two development branches."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "no_171_20261201_remap_self_hosted_implementation_ids.py"
)
IMPLEMENTATION_COLUMNS = (
    ("ai_tools", "implementation"),
    ("ai_tools_log", "implementation"),
    ("async_tasks", "implementation"),
    ("implementation_attempts", "implementation"),
    ("user_module_task_binding", "implementation_id"),
)


class TestSelfHostedImplementationMigration(TestCase):
    def test_upgrade_and_downgrade_preserve_released_and_new_implementation_ids(self):
        spec = spec_from_file_location("implementation_id_migration", MIGRATION_PATH)
        migration = module_from_spec(spec)
        spec.loader.exec_module(migration)
        expected_ids = [*range(112, 126), *range(128, 138)]

        for direction in ("upgrade", "downgrade"):
            with self.subTest(direction=direction):
                engine = create_engine("sqlite://")
                self.addCleanup(engine.dispose)
                with engine.begin() as connection:
                    for table, column in IMPLEMENTATION_COLUMNS:
                        connection.execute(
                            text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, {column} INTEGER)")
                        )
                        connection.execute(
                            text(f"INSERT INTO {table} ({column}) VALUES (:implementation_id)"),
                            [{"implementation_id": implementation_id} for implementation_id in expected_ids],
                        )

                    # SQLite has no MySQL information_schema. Execute any migration DML
                    # against actual rows while supplying the metadata checks.
                    with (
                        Operations.context(MigrationContext.configure(connection)),
                        patch.object(migration, "_table_exists", return_value=True, create=True),
                        patch.object(migration, "_column_exists", return_value=True, create=True),
                    ):
                        getattr(migration, direction)()

                    for table, column in IMPLEMENTATION_COLUMNS:
                        with self.subTest(table=table):
                            actual_ids = connection.execute(
                                text(f"SELECT {column} FROM {table} ORDER BY id")
                            ).scalars().all()
                            self.assertEqual(actual_ids, expected_ids)
