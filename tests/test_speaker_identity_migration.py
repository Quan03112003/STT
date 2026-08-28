import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _migration_module():
    path = (
        Path(__file__).parents[1]
        / "alembic/versions/20260829_0900_d4e5f6a7b8c9_speaker_identity_suggestions.py"
    )
    spec = importlib.util.spec_from_file_location("speaker_identity_migration", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_speaker_identity_migration_upgrade_and_downgrade_on_sqlite():
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    sa.Table("persons", metadata, sa.Column("id", sa.Uuid(), primary_key=True))
    sa.Table(
        "transcript_segments",
        metadata,
        sa.Column("id", sa.Uuid(), primary_key=True),
    )
    metadata.create_all(engine)
    migration = _migration_module()

    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()

        inspector = sa.inspect(connection)
        columns = {column["name"] for column in inspector.get_columns("transcript_segments")}
        assert "speaker_suggested_person_id" in columns
        assert "speaker_match_confidence" in columns
        assert any(
            fk["referred_table"] == "persons"
            and fk["constrained_columns"] == ["speaker_suggested_person_id"]
            for fk in inspector.get_foreign_keys("transcript_segments")
        )

        with Operations.context(context):
            migration.downgrade()

        columns = {
            column["name"]
            for column in sa.inspect(connection).get_columns("transcript_segments")
        }
        assert "speaker_suggested_person_id" not in columns
        assert "speaker_match_confidence" not in columns
