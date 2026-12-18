"""Random extra time and rests (domain/durations.py)."""

# pylint: disable=missing-function-docstring

import random

from veskquest.domain.durations import (
    BREAK_SECONDS,
    EXTRA_SECONDS,
    break_seconds,
    describe_extra,
    extra_seconds,
)


def test_random_amounts_stay_in_their_ranges():
    rng = random.Random(1234)
    extras = [extra_seconds(rng) for _ in range(500)]
    rests = [break_seconds(rng) for _ in range(500)]
    assert EXTRA_SECONDS[0] <= min(extras) and max(extras) <= EXTRA_SECONDS[1]
    assert BREAK_SECONDS[0] <= min(rests) and max(rests) <= BREAK_SECONDS[1]
    assert len(set(extras)) > 50  # actually varies, down to the second


def test_ranges_are_modest():
    assert EXTRA_SECONDS == (60, 300)  # 1 to 5 minutes
    assert BREAK_SECONDS == (180, 600)  # 3 to 10 minutes


def test_describe_extra():
    assert describe_extra(0) == ""
    assert describe_extra(125) == " + 2m 05s"
