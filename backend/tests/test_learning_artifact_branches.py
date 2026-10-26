"""Storage identity prerequisites; this does not implement fork projection."""

import hashlib
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from app.core.commands import CorrectArtifact
from app.core.events import event_digest
from app.db import Database
from app.evidence import EvidenceService
from app.learning_domain import DomainError, Principal
from app.learning_service import LearningService
from app.measurements import MeasurementService
from app.outcome_review import OutcomeReview
from app.state_derivation import StateDerivationService
from test_learning_facts import USER, core, learning_database, running, save  # noqa: F401


MIGRATIONS = Path(__file__).parents[1] / "app" / "migrations"


def legacy_database(core, tmp_path):
    """Copy synthetic facts into the actual 053 schema, using its old columns."""
    database = Database(tmp_path / "legacy.sqlite3", MIGRATIONS, migration_floor=11, migration_ceiling=53)
    database.connection.execute("PRAGMA foreign_keys=OFF")
    with database.transaction() as connection:
        tables = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name!='schema_migrations'"
        )]
        for table in tables:
            columns = [r[1] for r in connection.execute(f"PRAGMA table_info({table})")]
            rows = core.database.fetchall(f"SELECT {','.join(columns)} FROM {table}")
            connection.executemany(
                f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                [tuple(row) for row in rows],
            )
    database.connection.execute("PRAGMA foreign_keys=ON")
    assert database.fetchall("PRAGMA foreign_key_check") == []
    return database


def test_053_upgrade_preserves_all_rows_hashes_and_event_positions(core, running, tmp_path):
    artifact = save(core, running)
    core.execute(USER, CorrectArtifact(artifact_id=artifact["id"], content="Second synthetic fact", expected_version=4), "correct")
    database = legacy_database(core, tmp_path)
    before = {}
    for table, in database.connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns = [r[1] for r in database.connection.execute(f"PRAGMA table_info({table})")]
        before[table] = (columns, [tuple(r) for r in database.fetchall(f"SELECT * FROM {table}")])
    database.connection.execute("UPDATE sqlite_sequence SET seq=1000 WHERE name='learning_event'")
    database.migration_ceiling = 54
    database._migrate(MIGRATIONS)
    for table, (columns, rows) in before.items():
        actual = [tuple(r) for r in database.fetchall(f"SELECT {','.join(columns)} FROM {table}")]
        if table == "schema_migrations":
            assert actual[:-1] == rows
        else:
            assert actual == rows
    current = database.fetchone("SELECT * FROM learning_artifact")
    raw = database.fetchone("SELECT * FROM learning_raw_artifact WHERE content_version=2")
    assert current["fact_event_id"] == raw["fact_event_id"]
    assert database.fetchone("SELECT seq FROM sqlite_sequence WHERE name='learning_event'")[0] == 1000
    assert database.fetchone("PRAGMA foreign_keys")[0] == 1
    assert database.fetchall("PRAGMA foreign_key_check") == []
    for statement in ("UPDATE learning_event SET aggregate_version=99", "DELETE FROM learning_event", "UPDATE learning_raw_artifact SET content='changed'", "DELETE FROM learning_raw_artifact"):
        with pytest.raises(sqlite3.IntegrityError):
            database.connection.execute(statement)
    assert database.fetchone("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='learning_delayed_source_erased'")
    database.close()


@pytest.mark.parametrize("bad_sql", [
    "INSERT INTO nonexistent VALUES (1);",
    "INSERT INTO learning_projection_position VALUES ('owner-a','synthetic-invalid','missing',1,1,'missing-event');",
])
def test_054_migration_failure_rolls_back_and_restores_foreign_keys(core, running, tmp_path, bad_sql):
    save(core, running)
    database = legacy_database(core, tmp_path)
    before_schema = [tuple(r) for r in database.fetchall("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name")]
    before_events = [tuple(r) for r in database.fetchall("SELECT * FROM learning_event")]
    staged = tmp_path / "staged"
    staged.mkdir()
    migration = MIGRATIONS / "054_learning_artifact_branches.sql"
    (staged / migration.name).write_text(migration.read_text() + "\n" + bad_sql)
    database.migration_ceiling = None
    with pytest.raises(sqlite3.DatabaseError):
        database._migrate(staged)
    assert database.fetchone("PRAGMA foreign_keys")[0] == 1
    assert database.fetchall("PRAGMA foreign_key_check") == []
    assert [tuple(r) for r in database.fetchall("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name")] == before_schema
    assert [tuple(r) for r in database.fetchall("SELECT * FROM learning_event")] == before_events
    assert not database.fetchone("SELECT 1 FROM schema_migrations WHERE version='054_learning_artifact_branches'")
    database.close()


def add_parallel_raw_fact(core, artifact, content_version, content):
    database = core.database
    original = dict(database.fetchone("SELECT * FROM learning_event WHERE event_id=?", (artifact["event_id"],)))
    original.pop("position")
    original["event_id"] = str(uuid4())
    payload = json.loads(original["payload_json"])
    payload["content_hash"] = hashlib.sha256(content.encode()).hexdigest()
    payload["content_version"] = content_version
    original["payload_json"] = json.dumps(payload)
    original["event_hash"] = event_digest(original)
    with database.transaction() as connection:
        connection.execute(f"INSERT INTO learning_event ({','.join(original)}) VALUES ({','.join('?' for _ in original)})", tuple(original.values()))
        connection.execute("INSERT INTO learning_raw_artifact VALUES (?,?,?,?,?,?,?,'private',?,NULL)", (
            artifact["id"], content_version, original["owner_id"], payload["session_id"], original["event_id"], content,
            payload["content_hash"], original["occurred_at"],
        ))
    return original["event_id"]


def test_same_numbered_raw_facts_coexist_and_reads_use_exact_selection(core, running):
    artifact = save(core, running)
    branch_event = add_parallel_raw_fact(core, artifact, 1, "Parallel synthetic fact")
    assert core.database.fetchone("SELECT COUNT(*) FROM learning_event WHERE aggregate_type='action' AND aggregate_id=? AND aggregate_version=4", (running["action"]["id"],))[0] == 2
    assert core.artifact(USER, artifact["id"])["fact_event_id"] == artifact["event_id"]
    assert core.artifact(USER, artifact["id"], content_version=1, fact_event_id=branch_event)["content"] == "Parallel synthetic fact"
    with pytest.raises(DomainError, match="artifact_version_ambiguous"):
        core.artifact(USER, artifact["id"], content_version=1)
    learning = LearningService(core.database)
    evidence = EvidenceService(learning)
    assert evidence._artifact(USER, artifact["id"], None)["fact_event_id"] == artifact["event_id"]
    with core.database.transaction() as connection:
        connection.execute("UPDATE learning_artifact SET fact_event_id=? WHERE id=?", (branch_event, artifact["id"]))
    assert core.artifact(USER, artifact["id"])["fact_event_id"] == branch_event
    assert evidence._artifact(USER, artifact["id"], None)["content"] == "Parallel synthetic fact"
    with pytest.raises(DomainError, match="artifact_version_ambiguous"):
        evidence._artifact(USER, artifact["id"], 1)
    # A stored, unselected later raw fact must not determine the next local number.
    add_parallel_raw_fact(core, artifact, 9, "Unselected later branch")
    corrected = core.execute(USER, CorrectArtifact(artifact_id=artifact["id"], content="Local correction", expected_version=4), "correct-selected")
    current = core.artifact(USER, artifact["id"])
    assert current["content_version"] == 2
    assert current["fact_event_id"] == corrected["event_id"]
    assert core.database.fetchall("PRAGMA foreign_key_check") == []


@pytest.mark.asyncio
async def test_evidence_claims_keep_exact_fact_and_analysis_retry_identity(client):
    from test_evidence_claims import authorize, create_standard_chain

    identity = authorize(client)
    chain = create_standard_chain(client)
    artifact = chain["artifact"]
    learning = client.app.state.learning
    core = learning.core
    evidence = client.app.state.evidence
    evidence.semantic_analyzer = None
    owner = identity["id"]
    first = await evidence.analyze(identity, artifact["id"], "same-request")
    assert first["run"]["status"] == "succeeded"
    # Existing 053 analysis keys continue to replay their original result.
    with core.database.transaction() as connection:
        connection.execute("UPDATE learning_analysis_run SET request_key=? WHERE id=?", (
            f"{artifact['id']}:1:same-request", first["run"]["id"],
        ))
    retried = await evidence.analyze(identity, artifact["id"], "same-request")
    assert retried["run"]["id"] == first["run"]["id"]
    assert retried["created"] is False

    branch_event = add_parallel_raw_fact(core, artifact, 1, "regex: ^Nautilus\\d+$\nsample: Nautilus43")
    with core.database.transaction() as connection:
        connection.execute("UPDATE learning_artifact SET fact_event_id=? WHERE id=?", (branch_event, artifact["id"]))
    second = await evidence.analyze(identity, artifact["id"], "same-request")
    assert second["run"]["status"] == "succeeded"
    assert second["run"]["id"] != first["run"]["id"]
    assert second["run"]["fact_event_id"] == branch_event
    claim_rows = MeasurementService(learning)._claim_rows(owner)
    assert len(claim_rows) == 2
    assert all(row["fact_event_id"] == row["artifact_fact_event_id"] for row in claim_rows)
    review_rows = OutcomeReview._claims(core.database.connection, owner, chain["standard"]["outcome_id"])
    assert {row["id"] for row in review_rows} == {first["claims"][0]["id"], second["claims"][0]["id"]}
    states = StateDerivationService(learning)
    principal = Principal.user(owner)
    _, recipe = states._criterion(principal, chain["standard"]["id"])
    recipe_dimension = next(d for d in recipe.dimensions if d.id == first["claims"][0]["dimension_id"])
    dimension = states._derive_dimension(recipe_dimension, states._claims(principal, chain["standard"]["id"]))
    assert {"claim_id": first["claims"][0]["id"], "reason": "stale_version"} in dimension["excluded_claim_reasons"]


def test_exact_artifact_fact_is_reachable_through_authorized_api(client):
    from test_learning_facts_api import authorize, create_fact_chain

    authorize(client)
    chain = create_fact_chain(client)
    artifact = chain["artifact"]
    core = client.app.state.learning.core
    branch_event = add_parallel_raw_fact(core, artifact, 1, "Parallel API fact")
    path = f"/api/learning/artifacts/{artifact['id']}"
    assert client.get(path).json()["fact_event_id"] == artifact["event_id"]
    ambiguous = client.get(path, params={"content_version": 1})
    assert ambiguous.status_code == 409
    assert ambiguous.json()["detail"]["kind"] == "artifact_version_ambiguous"
    exact = client.get(path, params={"content_version": 1, "fact_event_id": branch_event})
    assert exact.status_code == 200
    assert exact.json()["content"] == "Parallel API fact"
    assert client.get(path, params={"fact_event_id": "missing-fact"}).status_code == 404
