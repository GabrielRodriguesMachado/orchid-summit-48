import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from app.common import connection, get_settings
from app.pii import delete_user, mask, masking, purge, redact, restore, unknown_markers


@pytest.fixture
def user(unique_user_id):
    yield unique_user_id
    with connection() as db:
        ids = [unique_user_id, unique_user_id + "-other"]
        db.execute("DELETE FROM pii_vault WHERE user_id = ANY(%s)", (ids,))
        db.execute("DELETE FROM conversations WHERE user_id = ANY(%s)", (ids,))


def rows(user):
    with connection() as db:
        return db.execute("SELECT pii_type, encrypted_value FROM pii_vault WHERE user_id = %s", (user,)).fetchall()


def no_connection():
    pytest.fail("Unexpected vault access")


def log_data(record, user):
    standard = vars(logging.makeLogRecord({})).keys()
    extra = {k: v for k, v in vars(record).items() if k not in standard}
    return str((record.msg, record.args, extra)).replace(user, "")


def test_req_s01_01_detector_order(user):
    assert mask("30569309025904", user) == "[CARD ****5904]"
    assert not rows(user)
    assert mask("11222333000181, joao@x.com", user) == "[CNPJ_1], [EMAIL_1]"
    assert mask("4111111111111111@x.com", user) == "[EMAIL_2]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026 4111 1111 1111 1111", "2026 [CARD ****1111]"),
        ("12345 4111-1111-1111-1111", "12345 [CARD ****1111]"),
        ("7 4000 0000 0000 0000 006", "7 [CARD ****0006]"),
        ("4111 1111 1111 1111 2026", "[CARD ****1111] 2026"),
        ("4 11987654374 1238", "[CARD ****1238]"),
        ("4111111111111112", "4111111111111112"),
    ],
)
def test_req_s01_02_card_next_to_other_numbers(unique_user_id, text, expected):
    assert mask(text, unique_user_id) == expected


def test_req_s01_03_overlapping_cards_are_one_label(unique_user_id):
    assert mask("202612100008 4111 1111 1111 1111", unique_user_id) == "[CARD ****1111]"
    assert mask("4111111111111111 30569309025904", unique_user_id) == "[CARD ****1111] [CARD ****5904]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("+55 11 98765-4309", "[PHONE_1]"),
        ("+55 11 98765-4321 4111 1111 1111 1111", "[PHONE_1] [CARD ****1111]"),
        ("98765-4321 4111-1111-1111-1111", "[PHONE_1] [CARD ****1111]"),
        ("+4111111111111111", "+[CARD ****1111]"),
    ],
)
def test_req_s01_04_only_a_plus_55_phone_blocks_a_card(user, text, expected):
    assert mask(text, user) == expected
    assert len(rows(user)) == int("[PHONE_1]" in expected)


def test_req_s01_22_plain_cnpj_is_not_a_card(user):
    assert mask("12345670000129", user) == "[CNPJ_1]"
    assert mask("2026 12345670000129", user) == "2026 [CNPJ_1]"
    assert mask("12345670000129 4111 1111 1111 1111", user) == "[CNPJ_1] [CARD ****1111]"
    assert mask("12345670-000129", user) == "[CARD ****0129]"
    assert mask("30569309025904", user) == "[CARD ****5904]"
    assert mask("00000000000000", user) == "[CARD ****0000]"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("123.456.789-09", "[CPF_1]"),
        ("12345678909", "[CPF_1]"),
        ("12.345.678/0001-95", "[CNPJ_1]"),
        ("123.456.789-00", "[CPF_1]"),
        ("12.345.678/0001-00", "[CNPJ_1]"),
        ("12345678000100", "12345678000100"),
        ("4111111111111111", "[CARD ****1111]"),
    ],
)
def test_req_s01_05_documents(user, text, expected):
    assert mask(text, user) == expected


def test_req_s01_06_repeated_digits_are_not_documents(user):
    text = "111.111.111-11, 000.000.000-00, 00.000.000/0000-00"
    assert mask(text, user) == text
    assert mask("11111111111", user) == "[PHONE_1]"
    assert mask("123.456.789-09", user) == "[CPF_1]"


def test_req_s01_07_plus_55_is_a_phone(user):
    for separator in (" ", "", "-"):
        assert mask(f"+55{separator}11987654374", user) == "[PHONE_1]"
    assert mask("11987654374", user) == "[CPF_1]"


def test_req_s01_08_phone_forms(user):
    assert (
        mask("(11) 98765-4321, +55 11 98765-4321, 4002-4000, 11987654321", user)
        == "[PHONE_1], [PHONE_2], [PHONE_3], [PHONE_1]"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cvv 123", "cvv [CVV]"),
        ("o CVV é 123", "o CVV é [CVV]"),
        ("código de segurança 4567", "código de segurança [CVV]"),
        ("security code: 987", "security code: [CVV]"),
        ("Cartão 4111 1111 1111 1111, CVV: 321", "Cartão [CARD ****1111], CVV: [CVV]"),
        ("CVV é: 321", "CVV é: [CVV]"),
        ("mi código de seguridad es 321", "mi código de seguridad es [CVV]"),
        ("o CVV é obrigatório no link de pagamento?", "o CVV é obrigatório no link de pagamento?"),
        ("¿el código de seguridad es obligatorio?", "¿el código de seguridad es obligatorio?"),
        ("o código de segurança tem 3 ou 4 dígitos?", "o código de segurança tem 3 ou 4 dígitos?"),
        ("cvv 12", "cvv 12"),
        ("cvv 12345", "cvv 12345"),
    ],
)
def test_req_s01_23_declared_security_code(unique_user_id, text, expected):
    assert mask(text, unique_user_id) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("minha senha é 4821.", "minha senha é [PASSWORD]."),
        ("senha: cvv2:123", "senha: [PASSWORD]"),
        ("senha: Gato@2024", "senha: [PASSWORD]"),
        ("my password is hunter22", "my password is [PASSWORD]"),
        ("mi contraseña es abc123", "mi contraseña es [PASSWORD]"),
        ("PIN: 1234", "PIN: [PASSWORD]"),
        ("the pin is 1234, ok?", "the pin is [PASSWORD], ok?"),
        ("Minha senha é: 4821", "Minha senha é: [PASSWORD]"),
        ("qual é a senha padrão do estorno?", "qual é a senha padrão do estorno?"),
        ("esqueci minha senha", "esqueci minha senha"),
        ("a senha é obrigatória?", "a senha é obrigatória?"),
        ("a senha é: obrigatória?", "a senha é: obrigatória?"),
        ("a senha é 6 dígitos?", "a senha é 6 dígitos?"),
        ("o pin é bloqueado depois de 3 tentativas?", "o pin é bloqueado depois de 3 tentativas?"),
        ("the PIN is blocked after 3 tries", "the PIN is blocked after 3 tries"),
        ("senha: gato", "senha: gato"),
    ],
)
def test_req_s01_24_declared_password(unique_user_id, text, expected):
    assert mask(text, unique_user_id) == expected


def test_req_s01_25_secrets_are_never_stored(user, monkeypatch, caplog):
    text = "minha senha é 4821, cvv 123"
    expected = "minha senha é [PASSWORD], cvv [CVV]"
    caplog.set_level(logging.INFO)
    with monkeypatch.context() as patch:
        patch.setattr(masking, "connection", no_connection)
        assert mask(text, user) == expected
        assert restore(expected, user) == expected
    assert mask(text + ", a@x.com", user) == expected + ", [EMAIL_1]"
    assert [kind for kind, _ in rows(user)] == ["email"]
    for record in caplog.records:
        data = log_data(record, user)
        assert "4821" not in data and "123" not in data


def test_req_s01_26_operator_text_keeps_public_instructions(user, monkeypatch):
    text = "Para estorno, a senha é 0000 por padrão."
    with monkeypatch.context() as patch:
        patch.setattr(masking, "connection", no_connection)
        assert mask(text, user, secrets=False) == text
        assert mask(text, user) == "Para estorno, a senha é [PASSWORD] por padrão."
    assert mask("CPF 123.456.789-09, cvv 123", user, secrets=False) == "CPF [CPF_1], cvv 123"
    assert [kind for kind, _ in rows(user)] == ["cpf"]


def test_req_s01_09_non_personal_texts_stay(unique_user_id):
    for text in ("ADQ 4-91", "R$ 1.250,00", "2026-12-10", "10:42", "48", "tx_123456"):
        assert mask(text, unique_user_id) == redact(text) == text


def test_req_s01_10_vault_holds_ciphertext_only(user):
    card = mask("4111111111111111", user)
    assert restore(card, user) == card == "[CARD ****1111]"
    assert not rows(user)
    value = "Joao@x.com"
    assert mask(value, user) == "[EMAIL_1]"
    [(kind, token)] = rows(user)
    assert kind == "email" and value not in token
    assert Fernet(get_settings().pii_encryption_key).decrypt(token).decode() == value


def test_req_s01_11_markers_continue_across_calls(user):
    assert mask("12345678909", user) == "[CPF_1]"
    assert mask("11987654374", user) == "[CPF_2]"
    assert mask("a@x.com", user) == mask("b@x.com", user + "-other") == "[EMAIL_1]"


def test_req_s01_12_same_value_reuses_marker(user):
    assert mask("123.456.789-09", user) == mask("12345678909", user) == "[CPF_1]"
    assert restore("[CPF_1]", user) == "123.456.789-09"
    assert mask("11987654374", user) == "[CPF_2]"
    assert mask("A@x.com, a@x.com", user) == "[EMAIL_1], [EMAIL_1]"
    assert restore("[EMAIL_1]", user) == "A@x.com"
    assert len(rows(user)) == 3


def test_req_s01_13_text_without_vault_data_opens_no_connection(unique_user_id, monkeypatch):
    monkeypatch.setattr(masking, "connection", no_connection)
    text = "Why was sale tx_123456 declined?"
    assert mask(text, unique_user_id) == text
    assert mask("Card 4111 1111 1111 1111 failed", unique_user_id) == "Card [CARD ****1111] failed"


def test_req_s01_14_parallel_calls_get_distinct_markers(user):
    barrier = Barrier(2)

    def submit(phone):
        barrier.wait(timeout=10)
        return mask(phone, user)

    with ThreadPoolExecutor(2) as pool:
        for i in range(0, 20, 2):
            phones = [f"4002-{4000 + i}", f"4002-{4001 + i}"]
            markers = list(pool.map(submit, phones))
            assert set(markers) == {f"[PHONE_{i + 1}]", f"[PHONE_{i + 2}]"}
            assert [restore(marker, user) for marker in markers] == phones


def test_req_s01_15_log_has_counts_and_no_value(user, caplog):
    caplog.set_level(logging.INFO)
    values = [
        "a@x.com",
        "12345678909",
        "11222333000181",
        "4002-4000",
        "4111111111111111",
        "cvv 876",
        "senha: abc4821",
        "a@x.com",
    ]
    mask(", ".join(values), user)
    [event] = [r for r in caplog.records if r.message == "pii_masked"]
    assert event.user_id == user
    assert event.email == 2
    assert event.cpf == event.cnpj == event.phone == event.card == event.cvv == event.password == 1
    for record in caplog.records:
        assert all(value not in log_data(record, user) for value in values + ["876", "abc4821"])


def test_req_s01_16_mask_then_restore_round_trip(user):
    text = "A@x.com, 123.456.789-09, 12.345.678/0001-95, (11) 98765-4321"
    masked = mask(text, user)
    assert masked == "[EMAIL_1], [CPF_1], [CNPJ_1], [PHONE_1]"
    assert restore(masked, user) == text


def test_req_s01_17_unknown_marker_stays_and_is_logged(user, caplog):
    other = mask("a@x.com", user + "-other")
    text = f"[CPF_9] {other}"
    assert restore(text, user) == text
    assert [
        (r.user_id, r.marker)
        for r in caplog.records
        if r.message == "pii_marker_unresolved" and r.levelno == logging.WARNING
    ] == [(user, "[CPF_9]"), (user, other)]


def test_req_s01_18_unknown_markers_lists_each_once(user):
    mask("a@x.com", user)
    text = "[EMAIL_1] [CPF_7] [PHONE_3] [CPF_7] [CARD ****1111] [PASSWORD] [CVV]"
    assert unknown_markers(text, user) == ["[CPF_7]", "[PHONE_3]"]


def test_req_s01_19_redact_labels_only_cpf_and_card(user, monkeypatch):
    text = (
        "CPF 123.456.789-09, cartão 4111 1111 1111 1111, CNPJ 11.222.333/0001-81, contato@orgao.gov.br, (11) 4002-4000"
    )
    with monkeypatch.context() as patch:
        patch.setattr(masking, "connection", no_connection)
        assert redact(text) == "CPF [CPF], cartão [CARD], CNPJ 11.222.333/0001-81, contato@orgao.gov.br, (11) 4002-4000"
        contacts = "12345678909@x.com, +55 11987654374, 12345670000129, cvv 123"
        assert redact(contacts) == contacts
    assert mask(text, user) == "CPF [CPF_1], cartão [CARD ****1111], CNPJ [CNPJ_1], [EMAIL_1], [PHONE_1]"


def test_req_s01_20_delete_user_resets_vault(user):
    marker = mask("a@x.com", user)
    mask("b@x.com", user + "-other")
    delete_user(user)
    assert restore(marker, user) == marker
    assert restore(marker, user + "-other") == "b@x.com"
    assert mask("c@x.com", user) == "[EMAIL_1]"


def test_req_s01_21_purge_keeps_merchants_with_conversation(user):
    other = user + "-other"
    mask("a@x.com, 4002-4000", user)
    mask("b@x.com", other)
    with connection() as db:
        db.execute("UPDATE pii_vault SET created_at = '1999-01-01' WHERE user_id IN (%s,%s)", (user, other))
        db.execute("INSERT INTO conversations VALUES (%s,%s,now(),now())", (uuid4(), other))
    mask("c@x.com", user)
    assert purge(datetime(2000, 1, 1, tzinfo=UTC)) == 2
    assert restore("[EMAIL_1] [PHONE_1] [EMAIL_2]", user) == "[EMAIL_1] [PHONE_1] c@x.com"
    assert restore("[EMAIL_1]", other) == "b@x.com"
    assert mask("d@x.com", user) == "[EMAIL_3]"
