"""Golden values for the identity formulas of the SSOT. Every stored event id, document id and
content fingerprint depends on them; a change to the formula (field order, JSON separators,
ensure_ascii, NFC, the NUL strip, the hash length) changes these values and breaks every
existing database. The values were computed by the code itself and are pinned here."""
from spine.log import content_fingerprint
from spine.schema import RawEvent, compute_document_id, content_hash_id, finalize

ROOT = "689e3cbe02897d92bd471162d7d9e4a8e647356344fae11953137e0899f55a21"
CHILD = "46eaff9fed913a688da5d2fc995561087bc62861c211bd6fc96d42336a202ffe"


def test_content_hash_id_of_a_root_event():
    assert content_hash_id("perplexity", "perplexity:abc", "user", "Hallo", None) == ROOT


def test_content_hash_id_of_an_event_with_prev_id_and_non_ascii_content():
    assert content_hash_id("perplexity", "perplexity:abc", "assistant", "Grüß dich",
                           ROOT) == CHILD


def test_content_hash_id_without_role():
    assert content_hash_id("hermes", "hermes:s1", None, "Lösung", None) == (
        "0f61258e6583df93eca2dbda214e1d947bee20f6a7d5060ff1048d970ce32fb1")


def test_finalize_hashes_the_nfc_content_without_nul():
    """A decomposed ö, a NUL and quotes: the id is hashed from the NFC content with the NUL
    dropped, which is also what is stored."""
    raw = RawEvent(source="perplexity", document_id="perplexity:abc", role="user",
                   content='Lo\u0308sung\x00 "zitat"', ts=None, ts_source="ingest")
    event = finalize(raw, ROOT, "2026-06-06T00:00:00+00:00")
    assert event.content == 'Lösung "zitat"'
    assert event.id == "2c7cbe87248f01e04c137d503d42b72102bf77cd821f7a577fe977bcaa8be045"


def test_compute_document_id():
    assert compute_document_id("perplexity", "Was ist X?") == (
        "perplexity:351a95fc0bd78c66cef505a6d0e64fbe")
    # The anchor is NFC-normalized before it is hashed.
    assert compute_document_id("claude-chat", "Lo\u0308sung") == (
        "claude-chat:ebdaa9e34ca0e47244bc0a5bcfd34b8e")


def test_content_fingerprint():
    assert content_fingerprint([ROOT, CHILD]) == (
        "d50a198bcdc19933d81bc72e30620de2fba956c76b75669fa004ce3b1b44658a")
    assert content_fingerprint([]) == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
