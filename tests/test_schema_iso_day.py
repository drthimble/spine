from datetime import date

import pytest

from spine.schema import iso_day


@pytest.mark.parametrize("text", ["2026-05-15", "2026-05-15T09:30:00Z", "20260515",
                                  "20260515T09:30:00Z", "2026-W20-5", "2026-W20-5T09:30",
                                  "2026-05-15 09:30:00"])
def test_iso_day_reads_the_date_part(text):
    # The compact timestamp is the one Python 3.14.11 no longer reads by its first ten characters.
    assert iso_day(text) == date(2026, 5, 15)


@pytest.mark.parametrize("text", ["", "15.05.2026", "2026-13-01", "T09:30"])
def test_iso_day_refuses_what_is_no_iso_date(text):
    with pytest.raises(ValueError):
        iso_day(text)
