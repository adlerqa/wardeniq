"""``poller._ts`` must read GitHub's ``...Z`` timestamps as UTC.

``datetime.strptime`` returns a *naive* datetime, and ``.timestamp()`` treats a
naive datetime as local time. On a server whose timezone is not UTC that
shifted every ``last_synced`` cursor by the server's UTC offset, and by an
extra hour across a daylight-saving change, so the cursor stopped matching the
``updated_at`` values GitHub returns. No MongoDB and no network are needed.
"""

import calendar
import os
import time

import pytest

import background.poller as poller

ISO = "2026-10-23T00:00:00Z"
# Computed without any timezone involved, so it is the same on every machine.
EXPECTED = calendar.timegm((2026, 10, 23, 0, 0, 0))


@pytest.fixture
def set_tz():
    """Change the process timezone for one test and always restore it."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset() is not available on this platform")
    previous = os.environ.get("TZ")

    def _set(name):
        os.environ["TZ"] = name
        time.tzset()

    yield _set
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


@pytest.mark.parametrize(
    "tz",
    ["UTC", "Asia/Kolkata", "America/New_York", "Pacific/Kiritimati"],
)
def test_ts_does_not_depend_on_the_local_timezone(set_tz, tz):
    set_tz(tz)
    assert poller._ts(ISO) == EXPECTED


def test_ts_keeps_utc_spacing_across_a_dst_change(set_tz):
    """Two UTC instants 2 hours apart stay 2 hours apart when local time skips one."""
    set_tz("America/New_York")  # clocks jump 02:00 -> 03:00 on 2026-03-08
    before = poller._ts("2026-03-08T01:30:00Z")
    after = poller._ts("2026-03-08T03:30:00Z")
    assert after - before == 2 * 3600


@pytest.mark.parametrize("value", [None, "", "not a date", "2026-10-23"])
def test_ts_returns_zero_for_missing_or_unparseable_values(value):
    assert poller._ts(value) == 0
