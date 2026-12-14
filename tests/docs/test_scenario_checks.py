from datetime import date

import pytest

from tests.integration.checks import check_decline, check_deposit


def test_req_s10_03_deposit_check_rejects_wrong_values():
    deposit = date(2026, 12, 14)
    for text in (
        "R$ 1,212.50 on December 14",
        "R$ 1.212,50 em 14/12",
        "1,212.50 on 14 Dec",
        "R$ 1,212.50 on December 14th",
        "R$ 1,212.50 on 14th December",
        "R$ 1,212.50 on the 14th of December",
    ):
        check_deposit(text, deposit)
    for text in (
        "R$ 1,250.00 on December 14",
        "R$ 1,212.50 on December 15",
        "R$ 1,212.50 on the 15th of December",
        "R$ 1,212.50 at 14:00",
        "11,212.50 on December 14",
    ):
        with pytest.raises(AssertionError):
            check_deposit(text, deposit)


def test_req_s10_03_decline_needs_the_code():
    check_decline("Error ADQ 4-91")
    with pytest.raises(AssertionError):
        check_decline("Error ADQ 4-910")
