# tests/test_cli_tag_prune.py
from spine.cli import main
from spine.tagger.store import TagStore


def test_cli_tag_prune_removes_orphan_tags(tmp_path, capsys):
    db = tmp_path / "db"
    # A document with tags but no events in the log -> an orphan.
    store = TagStore(db)
    store.set_tags("perplexity:ghost", [("IT", 0.9)], "cfp", "tfp",
                   "2026-06-18T00:00:00+00:00")
    store.close()

    rc = main(["tag", "--prune", "--db", str(db)])
    assert rc == 0
    assert "pruned=1" in capsys.readouterr().out

    store = TagStore(db)
    assert store.get_state("perplexity:ghost") is None
    store.close()
