from datetime import date

from metal_alert import forecast as F
from metal_alert import silver_ai
from metal_alert.market_days import is_trading_day, next_trading_days, us_market_holidays


def test_holidays_match_the_nyse_calendar():
    assert sorted(d.isoformat() for d in us_market_holidays(2026)) == [
        "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25",
        "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25"]
    assert date(2027, 12, 24) in us_market_holidays(2027)      # Christmas on Saturday -> Friday
    assert date(2027, 12, 31) not in us_market_holidays(2027)  # New Year 2028 on Saturday is not moved back
    assert date(2027, 3, 26) in us_market_holidays(2027)       # Good Friday


def test_next_trading_days_skip_christmas():
    assert next_trading_days(date(2026, 12, 18), 5)[-1] == date(2026, 12, 28)
    assert not is_trading_day(date(2026, 12, 25))
    ts = int(__import__("datetime").datetime(2026, 12, 18, 21).timestamp())
    assert "2026-12-25" not in F.next_weekdays(ts, 10)


def test_lag_counts_only_trading_days():
    assert silver_ai._weekdays_between("2026-12-24", "2026-12-28") == 1
