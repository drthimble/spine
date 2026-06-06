# tests/test_sink_cursor.py
from spine.sink.cursor import CursorStore


def test_default_offset_is_zero(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    assert c.get("hindsight") == 0
    c.close()


def test_set_and_get(tmp_path):
    c = CursorStore(tmp_path / "t.db")
    c.set("hindsight", 42)
    assert c.get("hindsight") == 42
    c.set("hindsight", 99)              # upsert
    assert c.get("hindsight") == 99
    assert c.get("other") == 0          # independent per sink
    c.close()
