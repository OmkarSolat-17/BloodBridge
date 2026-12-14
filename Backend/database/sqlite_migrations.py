"""Versioned, additive compatibility migrations for legacy SQLite databases.

Fresh/shared deployments use Flask-Migrate/Alembic. This ledger remains the
upgrade bridge for existing local SQLite databases and demo-mode startup.
"""
import hashlib

from sqlalchemy import text


SECURITY_AND_PROVENANCE_REVISION = "2026_10_22_security_consent_provenance_v2"
CONSENT_REVISION = "2026_10_22_explicit_donor_alert_consent"
HISTORICAL_INDICATOR_REVISION = "2026_10_22_historical_indicator_v1"


def table_column_names(connection, table_name):
    return {column[1] for column in connection.execute(text(f"PRAGMA table_info({table_name})")).fetchall()}


def add_column_if_missing(connection, table_name, column_name, column_sql):
    if column_name not in table_column_names(connection, table_name):
        connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_sql}"))


def migrate_legacy_capability_tokens(connection, table_name, old_column, hash_column):
    columns = table_column_names(connection, table_name)
    if old_column not in columns or hash_column not in columns:
        return
    rows = connection.execute(text(
        f"SELECT id, {old_column} FROM {table_name} WHERE {old_column} IS NOT NULL"
    )).fetchall()
    for row_id, raw_token in rows:
        if raw_token:
            token_hash = hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()
            connection.execute(text(
                f"UPDATE {table_name} SET {hash_column} = :token_hash WHERE id = :row_id AND {hash_column} IS NULL"
            ), {"token_hash": token_hash, "row_id": row_id})
    connection.execute(text(f"UPDATE {table_name} SET {old_column} = NULL WHERE {old_column} IS NOT NULL"))


def _revision_applied(connection, revision):
    return connection.execute(text(
        "SELECT version FROM bloodbridge_schema_migrations WHERE version = :version"
    ), {"version": revision}).first() is not None


def _record_revision(connection, revision):
    connection.execute(text(
        "INSERT INTO bloodbridge_schema_migrations(version) VALUES (:version)"
    ), {"version": revision})


def run_sqlite_migrations(connection, demo_mode=False):
    """Apply each registered schema/data revision once, inside the caller's transaction."""
    connection.execute(text(
        "CREATE TABLE IF NOT EXISTS bloodbridge_schema_migrations (version VARCHAR(80) PRIMARY KEY)"
    ))

    if not _revision_applied(connection, SECURITY_AND_PROVENANCE_REVISION):
        for name, sql in (
            ("requester_name", "requester_name VARCHAR(100)"),
            ("requester_phone", "requester_phone VARCHAR(20)"),
            ("raw_text", "raw_text TEXT"),
            ("matched_bank_id", "matched_bank_id INTEGER"),
            ("matched_donor_id", "matched_donor_id INTEGER"),
            ("request_token_hash", "request_token_hash VARCHAR(64)"),
            ("request_token_version", "request_token_version INTEGER NOT NULL DEFAULT 1"),
            ("idempotency_key_hash", "idempotency_key_hash VARCHAR(64)"),
            ("idempotency_payload_hash", "idempotency_payload_hash VARCHAR(64)"),
        ):
            add_column_if_missing(connection, "emergency_requests", name, sql)
        add_column_if_missing(connection, "donors", "access_token_hash", "access_token_hash VARCHAR(64)")
        add_column_if_missing(connection, "stock", "source", "source VARCHAR(120) NOT NULL DEFAULT 'bank-submitted; unverified'")
        add_column_if_missing(connection, "stock", "observed_at", "observed_at DATETIME")
        add_column_if_missing(connection, "stock", "verification_state", "verification_state VARCHAR(30) NOT NULL DEFAULT 'unverified'")
        connection.execute(text(
            "UPDATE stock SET observed_at = COALESCE(last_updated, CURRENT_TIMESTAMP) WHERE observed_at IS NULL"
        ))
        connection.execute(text(
            "UPDATE stock SET source = 'bank-submitted; unverified' "
            "WHERE source = 'partner-submitted (unverified)'"
        ))
        if demo_mode:
            connection.execute(text(
                "UPDATE stock SET source = 'simulated demo data', verification_state = 'simulated' "
                "WHERE blood_bank_id IN (SELECT id FROM blood_banks WHERE name LIKE 'Demo %')"
            ))
        add_column_if_missing(connection, "blood_banks", "owner_user_id", "owner_user_id INTEGER")
        add_column_if_missing(connection, "demand_history", "data_source", "data_source VARCHAR(120) DEFAULT 'user-submitted historical data (unverified)'")
        add_column_if_missing(connection, "predictions", "data_source", "data_source VARCHAR(120) DEFAULT 'user-submitted historical data (unverified)'")
        migrate_legacy_capability_tokens(connection, "emergency_requests", "request_token", "request_token_hash")
        migrate_legacy_capability_tokens(connection, "donors", "access_token", "access_token_hash")
        try:
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_emergency_request_token_hash "
                "ON emergency_requests(request_token_hash)"
            ))
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_emergency_request_idempotency_hash "
                "ON emergency_requests(idempotency_key_hash)"
            ))
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_donor_access_token_hash ON donors(access_token_hash)"
            ))
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_response_request_donor "
                "ON donor_responses(emergency_request_id, donor_id)"
            ))
            connection.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_bank_group ON stock(blood_bank_id, blood_type)"
            ))
        except Exception as exc:
            raise RuntimeError(
                "Legacy stock or donor-response rows violate a new uniqueness rule; reconcile before startup"
            ) from exc
        _record_revision(connection, SECURITY_AND_PROVENANCE_REVISION)

    if not _revision_applied(connection, CONSENT_REVISION):
        if "opted_in_for_alerts" in table_column_names(connection, "donors"):
            connection.execute(text(
                "UPDATE donors SET opted_in_for_alerts = 0 WHERE opted_in_for_alerts = 1 "
                "AND NOT EXISTS (SELECT 1 FROM donor_consent_events e "
                "WHERE e.donor_id = donors.id AND e.action = 'granted')"
            ))
            connection.execute(text(
                "UPDATE donor_alerts SET status = 'expired' WHERE status = 'sent' "
                "AND donor_id IN (SELECT id FROM donors WHERE opted_in_for_alerts = 0)"
            ))
        _record_revision(connection, CONSENT_REVISION)

    if not _revision_applied(connection, HISTORICAL_INDICATOR_REVISION):
        # Prior future-dated heuristic outputs are derived cache, not trustworthy history.
        if "predictions" in {row[0] for row in connection.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table'"))}:
            connection.execute(text("DELETE FROM predictions"))
        _record_revision(connection, HISTORICAL_INDICATOR_REVISION)
