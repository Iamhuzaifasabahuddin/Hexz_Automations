"""The login cookie can't be forged, altered or used after it expires."""
import time

import pytest

import BudgetHexz as bh


def auth(**changes):
    a = bh.CookieAuth.__new__(bh.CookieAuth)
    a.username, a.cookie_key, a.expiry_days = "hexz", "key", 30
    a.password_hash = bh.hash_password("pw")
    a.__dict__.update(changes)
    return a


def test_own_token_is_accepted():
    assert auth().verify_token(auth().generate_token())


@pytest.mark.parametrize("token", ["", "a" * 64, "0" * 64, ".", "9999999999.", "9999999999." + "a" * 64,
                                   "²." + "a" * 64, "9999999999.é", None])
def test_forged_tokens_are_rejected(token):
    assert not auth().verify_token(token)


def test_altered_and_expired_tokens_are_rejected():
    expires, signature = auth().generate_token().split(".")
    assert not auth().verify_token(f"{int(expires) + 1}.{signature}")
    past = int(time.time()) - 1
    assert not auth().verify_token(f"{past}.{auth()._sign(past)}")


@pytest.mark.parametrize("changes", [{"password_hash": bh.hash_password("new")}, {"cookie_key": "other"},
                                     {"username": "tooba"}, {"password_hash": ""}])
def test_token_stops_working_when_credentials_change(changes):
    assert not auth(**changes).verify_token(auth().generate_token())


def test_password():
    assert auth().verify_password("pw") and not auth().verify_password("nope")
    assert not auth(password_hash="").verify_password("")
