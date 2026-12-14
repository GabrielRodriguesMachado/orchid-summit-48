from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from app.common import close_pool, connection, migrate


def test_req_s00_06_connection_commits_or_rolls_back(unique_user_id):
    insert = "INSERT INTO pii_vault(user_id,marker,pii_type,encrypted_value) VALUES (%s,%s,'email','encrypted')"
    try:
        with connection() as conn:
            conn.execute(insert, (unique_user_id, "first"))
        with pytest.raises(RuntimeError):
            with connection() as conn:
                conn.execute(insert, (unique_user_id, "second"))
                raise RuntimeError
        with connection() as conn:
            assert conn.execute("SELECT marker FROM pii_vault WHERE user_id=%s", (unique_user_id,)).fetchall() == [
                ("first",)
            ]
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM pii_vault WHERE user_id=%s", (unique_user_id,))


def test_req_s00_06_close_pool_then_new_connection_works():
    with connection() as before:
        assert before.execute("SELECT 1").fetchone() == (1,)
    close_pool()
    with connection() as after:
        assert before.closed and after is not before
        assert after.execute("SELECT 1").fetchone() == (1,)


@pytest.fixture
def migrations(tmp_path, unique_user_id):
    tables = ["t" + unique_user_id[5:].replace("-", "") + str(i) for i in (1, 2)]
    files = [tmp_path / f"{i:04}_{name}.sql" for i, name in enumerate(tables, 1)]
    for path, name in zip(files, tables):
        path.write_text(f"CREATE TABLE {name} (id int);")
    versions = [path.stem for path in files]
    try:
        yield versions, files, tables
    finally:
        with connection() as conn:
            for name in tables:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))
            conn.execute("DELETE FROM schema_migrations WHERE version=ANY(%s)", (versions,))


def test_req_s00_07_migrate_applies_pending_files_once(tmp_path, migrations):
    versions, _, _ = migrations
    (tmp_path / "ignored.sql").write_text("invalid")
    assert migrate(tmp_path) == versions
    assert migrate(tmp_path) == []


def test_req_s00_07_failed_file_rolls_back_and_keeps_earlier(tmp_path, migrations):
    versions, files, tables = migrations
    files[1].write_text(files[1].read_text() + "SELECT 1/0;")
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(tmp_path)
    with connection() as conn:
        assert conn.execute("SELECT tablename FROM pg_tables WHERE tablename=ANY(%s)", (tables,)).fetchall() == [
            (tables[0],)
        ]
        assert conn.execute("SELECT version FROM schema_migrations WHERE version=ANY(%s)", (versions,)).fetchall() == [
            (versions[0],)
        ]


def test_req_s00_08_concurrent_migrate_applies_each_file_once(tmp_path, migrations):
    barrier = Barrier(2)

    def run():
        barrier.wait()
        return migrate(tmp_path)

    with ThreadPoolExecutor(2) as workers:
        first, second = [workers.submit(run) for _ in range(2)]
        assert sorted([first.result(), second.result()]) == [[], migrations[0]]


TICKET = "INSERT INTO tickets(ticket_id,conversation_id,status,trigger,reason,route,agents,language) VALUES (%s,%s,'open',%s,'reason','support','{}','en')"
CONVERSATION = "INSERT INTO conversations VALUES (%s,%s,now(),now())"


def test_req_s00_09_schema_has_tables_and_constraints(unique_user_id):
    expected = set(
        "merchants terminals transactions receivables pending_actions service_requests rag_chunks rag_meta pii_vault conversations request_metrics tickets ticket_messages rate_limits idempotency_keys audit_log schema_migrations".split()
    )
    cid = uuid4()
    second = unique_user_id + "-2"
    with connection() as conn, conn.transaction(force_rollback=True):
        assert expected <= {
            row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()")
        }
        conn.execute(CONVERSATION, (cid, unique_user_id))
        conn.execute(TICKET, (unique_user_id, cid, "merchant_request"))
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute(TICKET, (second, cid, "merchant_request"))
        conn.execute("UPDATE tickets SET status='closed' WHERE conversation_id=%s", (cid,))
        conn.execute(TICKET, (second, cid, "merchant_request"))
        conn.execute("INSERT INTO ticket_messages(ticket_id,author,body) VALUES (%s,'agent','notice')", (second,))
        conn.execute(
            "INSERT INTO request_metrics(request_id,conversation_id,kind,latency_ms,input_tokens,output_tokens,steps) VALUES (%s,%s,'chat',1,1,1,'{}')",
            (uuid4(), cid),
        )
        conn.execute("DELETE FROM conversations WHERE conversation_id=%s", (cid,))
        assert not conn.execute("SELECT 1 FROM tickets WHERE conversation_id=%s", (cid,)).fetchone()
        assert not conn.execute("SELECT 1 FROM ticket_messages WHERE ticket_id=%s", (second,)).fetchone()
        assert not conn.execute("SELECT 1 FROM request_metrics WHERE conversation_id=%s", (cid,)).fetchone()
        pending = "INSERT INTO pending_actions VALUES (%s,gen_random_uuid(),'technical_visit','reason',gen_random_uuid(),now(),now())"
        conn.execute(pending, (unique_user_id,))
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute(pending, (unique_user_id,))
        request = "INSERT INTO service_requests VALUES (%s,%s,%s,'technical_visit','reason','requested',now())"
        action = uuid4()
        conn.execute(request, (unique_user_id, unique_user_id, action))
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute(request, (second, unique_user_id, action))


def test_req_s00_59_new_migrations_keep_existing_rows(unique_user_id):
    schema = sql.Identifier(unique_user_id)
    cid = uuid4()
    schema_sql, language, briefing, handoff = [
        p.read_bytes() for p in sorted(Path("db/migrations").glob("000[1-4]_*.sql"))
    ]
    with connection() as conn, conn.transaction(force_rollback=True):
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        conn.execute(sql.SQL("SET LOCAL search_path TO {},public").format(schema))
        conn.execute(schema_sql)
        conn.execute(CONVERSATION, (cid, unique_user_id))
        conn.execute(TICKET, (unique_user_id, cid, "supervisor"))
        conn.execute(
            "INSERT INTO rag_chunks VALUES (gen_random_uuid(),'url','title','cartões',current_date,array_fill(1.,ARRAY[1536])::vector)"
        )
        lexemes = conn.execute("SELECT lexemes::text FROM rag_chunks").fetchone()[0]
        assert lexemes
        conn.execute(language)
        conn.execute(briefing)
        assert conn.execute("SELECT config::text,lexemes::text FROM rag_chunks").fetchone() == ("portuguese", lexemes)
        assert conn.execute("SELECT briefing FROM tickets").fetchone() == (None,)
        conn.execute(
            "INSERT INTO rag_chunks VALUES (gen_random_uuid(),'url','title','running',current_date,array_fill(1.,ARRAY[1536])::vector,'english')"
        )
        assert conn.execute(
            "SELECT lexemes=to_tsvector('english','running') FROM rag_chunks WHERE content='running'"
        ).fetchone() == (True,)
        conn.execute(handoff)
        assert conn.execute("UPDATE tickets SET status='closed'").rowcount == 1
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(TICKET, (unique_user_id + "-2", cid, "supervisor"))
        conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
