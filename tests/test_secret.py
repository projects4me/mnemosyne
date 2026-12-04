import copy
import pickle

import pytest

from app.security.secret import Secret


def test_every_rendering_is_masked() -> None:
    secret = Secret("hunter2-very-secret")

    assert repr(secret) == "Secret(***)"
    assert str(secret) == "***"
    assert f"{secret}" == "***"
    assert f"{secret:>30}" == "***"
    assert "hunter2" not in repr([secret, {"k": secret}])


def test_reveal_returns_the_value() -> None:
    assert Secret("abc").reveal() == "abc"


def test_an_empty_secret_is_rejected() -> None:
    with pytest.raises(ValueError, match="empty"):
        Secret("")


def test_equality_and_hash_follow_the_value() -> None:
    assert Secret("a") == Secret("a")
    assert Secret("a") != Secret("b")
    assert Secret("a") != "a"
    assert len({Secret("a"), Secret("a")}) == 1


def test_a_secret_cannot_be_pickled_or_copied() -> None:
    with pytest.raises(TypeError, match="pickled"):
        pickle.dumps(Secret("abc"))
    with pytest.raises(TypeError):
        copy.copy(Secret("abc"))
