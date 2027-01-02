import importlib
import sqlalchemy as sa
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations

M=importlib.import_module("migrations.versions.0033_max_tbank_callback")


def test_0033_adopts_exact_existing_sqlite_callback_evidence():
    engine=sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE max_payment_invoices (id VARCHAR(36) NOT NULL PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO max_payment_invoices (id) VALUES ('fixture')")
        with Operations.context(MigrationContext.configure(conn)):
            M.upgrade()
        conn.exec_driver_sql("INSERT INTO max_tbank_callback_notices (invoice_id,status,evidence_digest,received_at) VALUES ('fixture','NEW','synthetic-test','2027-01-02 00:00:00')")
        with Operations.context(MigrationContext.configure(conn)):
            M.upgrade()
        assert conn.exec_driver_sql("SELECT invoice_id,status,evidence_digest FROM max_tbank_callback_notices").one()==("fixture","NEW","synthetic-test")
        assert M._existing_sqlite_table_matches(sa.inspect(conn))
    engine.dispose()


def test_0033_rejects_mismatched_existing_callback_table():
    engine=sa.create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE max_payment_invoices (id VARCHAR(36) NOT NULL PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE max_tbank_callback_notices (invoice_id VARCHAR(36) NOT NULL, status VARCHAR(16) NOT NULL, evidence_digest VARCHAR(64) NOT NULL, received_at DATETIME NOT NULL, PRIMARY KEY (invoice_id,status), FOREIGN KEY(invoice_id) REFERENCES max_payment_invoices (id))")
        with Operations.context(MigrationContext.configure(conn)):
            with pytest.raises(RuntimeError,match="does not match migration 0033"):M.upgrade()
        assert sa.inspect(conn).get_columns("max_tbank_callback_notices")[1]["type"].length==16
    engine.dispose()
