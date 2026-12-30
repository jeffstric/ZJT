import pytest

from api.user import validate_retry_price_tolerance_threshold
from config.constant import RETRY_PRICE_TOLERANCE_MIN_PERCENT


def test_retry_price_tolerance_minimum_is_ten():
    assert RETRY_PRICE_TOLERANCE_MIN_PERCENT == 10
    assert validate_retry_price_tolerance_threshold(10) == 10
    assert validate_retry_price_tolerance_threshold(130) == 130


@pytest.mark.parametrize("value", [9, 0, -1, True, 10.0, "10", None])
def test_retry_price_tolerance_rejects_values_below_minimum_or_non_integers(value):
    with pytest.raises(ValueError):
        validate_retry_price_tolerance_threshold(value)
