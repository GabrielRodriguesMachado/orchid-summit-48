from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest

from app import accounts
from app.accounts import queries
from app.common import TransactionTotal, connection, get_settings, local_today

DAY = date(2026, 4, 10)
NEXT = DAY + timedelta(days=1)
STAMP = datetime(2026, 4, 11, 1, 30, tzinfo=UTC)


@pytest.fixture
def user(unique_user_id):
    users = [unique_user_id, unique_user_id + "-other"]
    with connection() as conn:
        conn.execute("INSERT INTO merchants VALUES (%s), (%s)", users)
    try:
        yield unique_user_id
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM service_requests WHERE user_id = ANY(%s)", (users,))
            conn.execute("DELETE FROM pending_actions WHERE user_id = ANY(%s)", (users,))
            conn.execute("DELETE FROM receivables WHERE user_id = ANY(%s)", (users,))
            conn.execute("DELETE FROM transactions WHERE user_id = ANY(%s)", (users,))
            conn.execute("DELETE FROM terminals WHERE user_id = ANY(%s)", (users,))
            conn.execute("DELETE FROM merchants WHERE user_id = ANY(%s)", (users,))


def terminal(user, prefix="a"):
    with connection() as conn:
        conn.execute("INSERT INTO terminals VALUES (%s,%s,'Get Smart','online',%s)", (prefix + user, user, STAMP))


def sale(user, index=0, stamp=STAMP, status="approved"):
    key = f"{user}-{index}"
    with connection() as conn:
        conn.execute(
            """INSERT INTO transactions (transaction_id,user_id,amount,payment_method,status,created_at)
                        VALUES (%s,%s,100,'credit',%s,%s)""",
            (key, user, status, stamp),
        )
    return key


def deposit(user, amount, due=DAY, *, sold=DAY, transaction=None, status="scheduled"):
    with connection() as conn:
        conn.execute(
            "INSERT INTO receivables VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (f"{user}-{amount}-{due}", user, transaction, sold, due, amount, status),
        )


def propose(user):
    return accounts.put_pending_action(user, "technical_visit", "offline", str(uuid4()))


def test_req_s02_01_user_exists(user):
    assert accounts.user_exists(user)
    assert not accounts.user_exists(user + "-unknown")


def test_req_s02_02_rows_of_one_merchant_only(user):
    for i, owner in enumerate((user, user + "-other")):
        terminal(owner)
        deposit(owner, 90 + i, transaction=sale(owner))
        accounts.add_service_request(propose(owner), owner)
    assert [t.terminal_id for t in accounts.terminal_status(user)] == ["a" + user]
    assert [r.amount for r in accounts.receivables_schedule(user, start_date=DAY)] == [90]
    assert [t.transaction_id for t in accounts.recent_transactions(user)] == [user + "-0"]
    assert accounts.transaction_totals(user) == [TransactionTotal(DAY, "approved", 1, Decimal("100.00"))]
    assert [r.user_id for r in accounts.service_requests(user)] == [user]
    assert accounts.pending_action(user).user_id == user
    attack = "x' OR '1'='1"
    assert not accounts.user_exists(attack)
    assert accounts.pending_action(attack) is None
    assert accounts.receivables_schedule(attack, start_date=DAY) == []
    for read in (
        accounts.recent_transactions,
        accounts.transaction_totals,
        accounts.terminal_status,
        accounts.service_requests,
    ):
        assert read(attack) == []


def test_req_s02_03_fees_require_a_single_sale_of_this_merchant(user):
    key = sale(user)
    deposit(user, 95)
    deposit(user, 97, transaction=key)
    other = user + "-other"
    deposit(other, 98, transaction=key)
    missing, owned = accounts.receivables_schedule(user, start_date=DAY)
    (foreign,) = accounts.receivables_schedule(other, start_date=DAY)
    assert (missing.amount, missing.gross_amount, missing.fees) == (95, None, None)
    assert (owned.amount, owned.gross_amount, owned.fees) == (97, 100, 3)
    assert (foreign.amount, foreign.gross_amount, foreign.fees) == (98, None, None)


def test_req_s02_03_split_before_filters(user):
    key = sale(user)
    deposit(user, 48, transaction=key, status="paid")
    deposit(user, 48, NEXT, transaction=key)
    for filters, count in [({}, 2), ({"end_date": DAY}, 1), ({"status": "scheduled"}, 1)]:
        rows = accounts.receivables_schedule(user, start_date=DAY, **filters)
        assert [(r.amount, r.gross_amount, r.fees) for r in rows] == [(48, None, None)] * count


def test_req_s02_03_receivables_default_window(user, monkeypatch):
    monkeypatch.setattr(queries, "local_today", lambda: DAY)
    deposit(user, 10, DAY - timedelta(days=31))
    deposit(user, 11, DAY - timedelta(days=30))
    deposit(user, 14, NEXT)
    deposit(user, 13, NEXT)
    deposit(user, 15, NEXT, sold=DAY - timedelta(days=1))
    assert [r.amount for r in accounts.receivables_schedule(user)] == [11, 15, 13, 14]


def test_req_s02_03_receivables_filters(user, monkeypatch):
    monkeypatch.setattr(queries, "local_today", lambda: DAY)
    old = DAY - timedelta(days=60)
    deposit(user, 1, DAY - timedelta(days=50), sold=old)
    deposit(user, 2, DAY - timedelta(days=40), sold=old)
    deposit(user, 3, sold=DAY - timedelta(days=1), status="paid")
    deposit(user, 4)
    deposit(user, 5, NEXT)

    def amounts(**filters):
        return [r.amount for r in accounts.receivables_schedule(user, **filters)]

    assert amounts() == [3, 4, 5]
    assert amounts(start_date=DAY, end_date=DAY) == [3, 4]
    assert amounts(status="paid") == [3]
    assert amounts(start_date=DAY - timedelta(days=40)) == [2, 3, 4, 5]
    assert amounts(sale_date=DAY - timedelta(days=1)) == [3]
    assert amounts(sale_date=old) == [1, 2]
    assert amounts(sale_date=old, end_date=DAY - timedelta(days=51)) == []


def test_req_s02_03_schedule_has_no_transaction_limit(user):
    for amount in range(21):
        deposit(user, amount)
    assert len(accounts.receivables_schedule(user, start_date=DAY)) == 21


def test_req_s02_04_transactions_order_limit_and_filters(user):
    keys = [sale(user, i, STAMP - timedelta(minutes=i), "declined" if i == 2 else "approved") for i in range(12)]

    def ids(**filters):
        return [r.transaction_id for r in accounts.recent_transactions(user, **filters)]

    assert ids() == keys[:10]
    assert ids(limit=3) == keys[:3]
    assert ids(start_date=DAY, end_date=DAY, limit=20) == keys
    assert ids(start_date=NEXT) == []
    assert ids(status="declined") == [keys[2]]
    midnight = sale(user, 12, STAMP.replace(hour=3, minute=0))
    assert ids(end_date=DAY) == keys[:10]
    assert ids(start_date=NEXT) == [midnight]


def test_req_s02_19_totals_cover_every_filtered_row(user):
    for i in range(21):
        sale(user, i)
    sale(user, 21, status="declined")
    assert len(accounts.recent_transactions(user, limit=20)) == 20
    approved = TransactionTotal(DAY, "approved", 21, Decimal("2100.00"))
    declined = TransactionTotal(DAY, "declined", 1, Decimal("100.00"))
    assert accounts.transaction_totals(user) == [approved, declined]
    assert accounts.transaction_totals(user, status="declined") == [declined]
    sale(user, 22, STAMP + timedelta(days=1))
    later = TransactionTotal(NEXT, "approved", 1, Decimal("100.00"))
    assert accounts.transaction_totals(user) == [later, approved, declined]
    assert accounts.transaction_totals(user, start_date=NEXT) == [later]
    assert accounts.transaction_totals(user, end_date=DAY) == [approved, declined]


def test_req_s02_05_limit_outside_range_raises(user, monkeypatch):
    sale(user)
    for limit in (1, 20):
        assert len(accounts.recent_transactions(user, limit=limit)) == 1
    monkeypatch.setattr(queries, "connection", lambda: pytest.fail("unexpected database access"))
    for limit in (0, 21):
        with pytest.raises(ValueError):
            accounts.recent_transactions(user, limit=limit)


def test_req_s02_06_terminals_ordered_by_id(user):
    terminal(user, "b")
    terminal(user)
    assert [t.terminal_id for t in accounts.terminal_status(user)] == ["a" + user, "b" + user]


def test_req_s02_07_types_and_empty_results(user):
    for read in (
        accounts.recent_transactions,
        accounts.transaction_totals,
        accounts.terminal_status,
        accounts.service_requests,
        accounts.receivables_schedule,
    ):
        assert read(user) == []
    deposit(user, Decimal("1212.50"))
    (row,) = accounts.receivables_schedule(user, start_date=DAY)
    assert row.amount.as_tuple() == Decimal("1212.50").as_tuple()
    sale(user)
    (tx,) = accounts.recent_transactions(user)
    assert tx.created_at.utcoffset() == timedelta(0)
    assert tx.amount.as_tuple() == Decimal("100.00").as_tuple()


def test_req_s02_08_today_comes_from_local_today(user, monkeypatch):
    past = local_today() - timedelta(days=100)
    deposit(user, 10, past, sold=past)
    assert accounts.receivables_schedule(user) == []
    monkeypatch.setattr(queries, "local_today", lambda: past)
    assert len(accounts.receivables_schedule(user)) == 1


def test_req_s02_09_new_proposal_replaces_old(user):
    first = propose(user)
    request_id = str(uuid4())
    before = datetime.now(UTC)
    second = accounts.put_pending_action(user, "technical_visit", "broken", request_id)
    assert first.action_id != second.action_id
    assert UUID(second.action_id).version == 4
    assert (second.reason, second.request_id) == ("broken", request_id)
    assert before <= second.created_at <= datetime.now(UTC)
    assert second.expires_at - second.created_at == timedelta(minutes=get_settings().action_expiry_minutes)
    assert accounts.pending_action(user) == second


def test_req_s02_10_pending_action_survives_expiry(user):
    assert accounts.pending_action(user) is None
    action = propose(user)
    expired = action.created_at - timedelta(days=1)
    with connection() as conn:
        conn.execute("UPDATE pending_actions SET expires_at=%s WHERE user_id=%s", (expired, user))
    assert accounts.pending_action(user).expires_at == expired


def test_req_s02_11_delete_pending_action_reports_existence(user):
    propose(user)
    assert accounts.delete_pending_action(user) is True
    assert accounts.delete_pending_action(user) is False


def test_req_s02_12_service_request_once_per_action(user):
    action = propose(user)
    before = datetime.now(UTC)
    row = accounts.add_service_request(action, user)
    assert accounts.add_service_request(action, user + "-new") == row
    assert accounts.service_requests(user) == [row]
    assert (row.protocol, row.user_id, row.kind, row.reason, row.status) == (
        user,
        user,
        action.kind,
        action.reason,
        "requested",
    )
    assert before <= row.created_at <= datetime.now(UTC)


def test_req_s02_13_service_requests_newest_first(user):
    first = accounts.add_service_request(propose(user), user)
    second = accounts.add_service_request(propose(user), user + "-new")
    assert accounts.service_requests(user) == [second, first]


def test_req_s02_20_conn_joins_the_caller_transaction(user):
    action = propose(user)
    with pytest.raises(RuntimeError, match="rollback"), connection() as conn:
        accounts.add_service_request(action, user, conn=conn)
        assert accounts.delete_pending_action(user, conn=conn)
        raise RuntimeError("rollback")
    assert accounts.service_requests(user) == []
    assert accounts.pending_action(user) == action
    with connection() as conn:
        row = accounts.add_service_request(action, user, conn=conn)
        assert accounts.delete_pending_action(user, conn=conn)
    assert accounts.service_requests(user) == [row]
    assert accounts.pending_action(user) is None


def test_req_s02_14_delete_requests_keeps_account_rows(user):
    terminal(user)
    deposit(user, 97, transaction=sale(user))
    accounts.add_service_request(propose(user), user)
    other = user + "-other"
    action = propose(other)
    row = accounts.add_service_request(action, other)
    accounts.delete_requests(user)
    assert accounts.pending_action(user) is None
    assert accounts.service_requests(user) == []
    assert accounts.pending_action(other) == action
    assert accounts.service_requests(other) == [row]
    assert accounts.terminal_status(user)
    assert accounts.receivables_schedule(user, start_date=DAY)[0].gross_amount == 100


@pytest.fixture
def sample_db(monkeypatch):
    with connection() as conn, conn.transaction(force_rollback=True):
        monkeypatch.setattr(queries, "connection", lambda: nullcontext(conn))
        monkeypatch.setattr(queries, "local_today", lambda: DAY)
        monkeypatch.setattr(queries, "local_now", lambda: local(12))
        yield conn


def local(hour, minute=0, second=0):
    return datetime(2026, 4, 10, hour, minute, second, tzinfo=ZoneInfo("America/Sao_Paulo"))


def check_sales(user, method, sales):
    transactions = accounts.recent_transactions(user, status="approved")
    assert [
        (t.transaction_id, t.created_at, t.amount, t.payment_method, t.card_last4, t.error_code) for t in transactions
    ] == [
        (f"sale-{i}-{user}", local(hour) - timedelta(days=1), Decimal(amount), method, None, None)
        for i, (hour, amount, _) in reversed(list(enumerate(sales)))
    ]
    deposits = accounts.receivables_schedule(user)
    assert [(r.sale_date, r.expected_deposit_date, r.amount, r.status, r.gross_amount) for r in deposits] == [
        (DAY - timedelta(days=1), NEXT, Decimal(net), "scheduled", Decimal(amount)) for _, amount, net in sales
    ]
    with queries.connection() as conn:
        assert conn.execute(
            "SELECT receivable_id FROM receivables WHERE user_id=%s ORDER BY receivable_id", (user,)
        ).fetchall() == [(f"deposit-sale-{i}-{user}",) for i in range(len(sales))]


def check_smart(user):
    (terminal_row,) = accounts.terminal_status(user)
    assert (
        terminal_row.terminal_id,
        terminal_row.model,
        terminal_row.connection_status,
        terminal_row.last_seen_at,
    ) == ("terminal-" + user, "Get Smart", "offline", local(9))
    check_sales(user, "credit", [(12, 500, "485.00"), (13, 400, "388.00"), (14, 350, "339.50")])
    (declined,) = accounts.recent_transactions(user, status="declined")
    assert (
        declined.transaction_id,
        declined.created_at,
        declined.amount,
        declined.payment_method,
        declined.error_code,
        declined.card_last4,
    ) == ("declined-" + user, local(8, 59), Decimal("89.90"), "credit", "ADQ 4-91", None)


def check_classic(user):
    (terminal_row,) = accounts.terminal_status(user)
    assert (
        terminal_row.terminal_id,
        terminal_row.model,
        terminal_row.connection_status,
        terminal_row.last_seen_at,
    ) == ("terminal-" + user, "Get Clássica", "online", local(12))
    check_sales(user, "debit", [(15, 100, "99.00")])
    assert not accounts.recent_transactions(user, status="declined")


def test_req_s02_15_seed_cliente1988(sample_db):
    accounts.seed()
    check_smart("cliente1988")
    assert sum(r.amount for r in accounts.receivables_schedule("cliente1988")) == Decimal("1212.50")


def test_req_s02_16_seed_cliente2024(sample_db):
    accounts.seed()
    check_classic("cliente2024")


@pytest.mark.parametrize(
    ("now", "contact", "decline"),
    [
        (local(3, 0, 30), local(0, 0, 30), local(0)),
        (local(12), local(9), local(8, 59)),
        (local(1, 30), local(0), local(0)),
    ],
)
def test_req_s02_15_seed_respects_local_midnight(sample_db, monkeypatch, now, contact, decline):
    monkeypatch.setattr(queries, "local_now", lambda: now)
    accounts.seed()
    assert accounts.terminal_status("cliente1988")[0].last_seen_at == contact
    (row,) = accounts.recent_transactions("cliente1988", start_date=DAY, end_date=DAY)
    assert (row.status, row.created_at) == ("declined", decline)


def test_req_s02_15_seed_crosses_midnight(sample_db, monkeypatch):
    midnight = local(0)
    clock = iter([midnight - timedelta(microseconds=1), midnight])
    monkeypatch.setattr(queries, "local_now", lambda: next(clock))
    monkeypatch.setattr(queries, "local_today", lambda: next(clock, midnight).date())
    accounts.seed()
    (declined,) = accounts.recent_transactions("cliente1988", status="declined")
    assert declined.created_at == midnight
    assert accounts.terminal_status("cliente2024")[0].last_seen_at == midnight
    check_sales("cliente2024", "debit", [(15, 100, "99.00")])


def test_req_s02_17_seed_copies(sample_db):
    accounts.seed()
    check_smart("cliente1988-e3")
    check_classic("cliente2024-e7")
    assert accounts.user_exists("cliente1988-e24")
    assert accounts.user_exists("cliente2024-e24")
    assert not accounts.user_exists("cliente1988-e25")
    assert sample_db.execute(
        "SELECT count(*) FROM merchants WHERE user_id LIKE 'cliente1988%' OR user_id LIKE 'cliente2024%'"
    ).fetchone() == (50,)


def test_req_s02_18_seed_is_repeatable(user, sample_db, monkeypatch):
    terminal(user)
    deposit(user, 97, transaction=sale(user))
    open_connection = Mock(wraps=queries.connection)
    monkeypatch.setattr(queries, "connection", open_connection)
    accounts.seed()
    open_connection.assert_called_once_with()
    copy = "cliente1988-e4"
    sample_db.execute("UPDATE receivables SET amount=1 WHERE receivable_id=%s", ("deposit-sale-0-" + copy,))
    assert sum(r.amount for r in accounts.receivables_schedule(copy)) == Decimal("728.50")
    accounts.seed()
    assert sum(r.amount for r in accounts.receivables_schedule(copy)) == Decimal("1212.50")
    assert len(accounts.terminal_status(user)) == 1
    assert accounts.receivables_schedule(user)[0].gross_amount == 100
    assert sample_db.execute("""
        WITH samples AS (SELECT user_id FROM merchants WHERE user_id LIKE 'cliente1988%' OR user_id LIKE 'cliente2024%')
        SELECT (SELECT count(*) FROM terminals JOIN samples USING (user_id)),
               (SELECT count(*) FROM transactions JOIN samples USING (user_id)),
               (SELECT count(*) FROM receivables JOIN samples USING (user_id))
    """).fetchone() == (50, 125, 100)
