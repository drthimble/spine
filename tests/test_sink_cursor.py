# tests/test_sink_cursor.py
from spine.sink.cursor import CursorStore


def test_default_offset_is_zero(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    assert c.get("hindsight", "") == 0
    c.close()


def test_set_and_get(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    c.set("hindsight", "", 42)
    assert c.get("hindsight", "") == 42
    c.set("hindsight", "", 99)              # upsert
    assert c.get("hindsight", "") == 99
    assert c.get("other", "") == 0          # independent per provider
    c.close()


def test_cursor_partitions_by_provider_and_namespace(tmp_path):
    c = CursorStore(tmp_path / "c.db")
    c.set("hindsight", "bank_a", 10)
    c.set("hindsight", "bank_b", 99)
    assert c.get("hindsight", "bank_a") == 10
    assert c.get("hindsight", "bank_b") == 99      # same provider, different namespace = independent
    assert c.get("hindsight", "nope") == 0         # unknown namespace = 0
    assert c.get("honcho", "bank_a") == 0          # different provider = independent
    c.close()
