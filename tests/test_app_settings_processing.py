"""spine_app.web.settings.processing: the page Verarbeitung. The tag list, the language model
([enrich]) and its check, the home wiki it sets up, and "Alles neu zusammenfassen". Helpers:
tests/app_settings_helpers.py."""
import json
import sys
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine.log import EventLog                                  # noqa: E402
from spine.wiki.settings import read_settings                   # noqa: E402
from spine_app.app_table import read_app_settings               # noqa: E402
from tests.app_helpers import (BASE, OWN, TIMEOUT, app, client, in_english,  # noqa: E402,F401
                               runner, secret, wait_until)
from tests.app_html import (Node, disabled, english_page, fields, form, is_open,  # noqa: E402
                            notes, parse)
from tests.app_settings_helpers import (HOME_WIKI, KEY, LLM, NO_USER, SOURCE,  # noqa: E402,F401
                                        TAGS, _batch_only, _blank_secret, _card, _enrich,
                                        _enrich_toml, _help, _infos, inst, _no_companion, _ok, _page,
                                        _parsed, _raw, _summary_language, _tags, _text, _warns)
from tests.helpers import AUTHOR_LINE, make_event               # noqa: E402
from tests.wiki_helpers import write_wiki_settings              # noqa: E402


# --- Sprachmodell, Tags, [app] ----------------------------------------------------------

# The name of the text field of the tags for a screen reader (its visible label in the name).
TAGS_LABEL = "Tags: ein Tag je Zeile, in tags.txt der Instanz"


def _tags_field(page: Node) -> Node:
    return form(_card(page, "tags"), "/settings/tags").one("textarea[name=tags]")


def _enrich_form(page: Node) -> Node:
    return form(_card(page, "enrich"), "/settings/enrich")


def _no_key_anywhere(inst, *texts):
    for text in texts:
        assert KEY not in text
    for path in (inst.home / "logs").rglob("*"):
        if path.is_file():
            assert KEY.encode() not in path.read_bytes(), path
    assert KEY not in inst.config_path.read_text(encoding="utf-8")


def test_tags_round_trip_and_invalid_tag_is_refused(client, inst):
    page = _page(client)
    # Help with the format and the example of tags.txt.example, the example also as the empty
    # field's placeholder; no list filled in.
    example = (Path(__file__).parent.parent / "tags.txt.example").read_text(encoding="utf-8")
    tags = [line for line in example.splitlines() if line and not line.startswith("#")]
    assert len(tags) >= 3 and _help(_card(page, "tags")).one("pre").raw_text == "\n".join(tags)
    field = _tags_field(page)
    assert field.raw_text == "" and field["aria-label"] == TAGS_LABEL    # an accessible name
    assert field["placeholder"] == "\n".join(tags)    # the empty field shows the example
    response = _tags(client, "homelab: Server\r\nai\r\n")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=tags#tags"
    tags = inst.home / "tags.txt"
    assert tags.read_bytes() == b"homelab: Server\nai\n"
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert _tags_field(_page(client)).raw_text == "homelab: Server\nai\n"    # edited from here
    for text, message in (("Homelab: Server\n", "Zeile 1: tag 'Homelab' is not"),
                          ("ai\nai\n", "Zeile 2: duplicate tag 'ai'"),
                          ("# only a comment\n", "no tags"), ("", "no tags")):
        response = _tags(client, text)
        assert response.status_code == 422, text
        raw = response.get_data(as_text=True)
        page = parse(raw)
        assert message in " ".join(_warns(_card(page, "tags")))
        assert _tags_field(page).raw_text == text                         # kept
        assert ".tags" not in raw                                     # no temporary path
    assert tags.read_bytes() == b"homelab: Server\nai\n"
    assert sorted(p.name for p in inst.home.iterdir() if p.name.startswith(".")) == []


def test_tags_named_elsewhere_by_hand_are_said(client, inst):
    (inst.home / "mine.txt").write_text("only-mine\n", encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "mine.txt"\n',
        encoding="utf-8")
    raw = _raw(client)
    [note] = _infos(_card(parse(raw), "tags"))
    assert "mine.txt" in note and "only-mine" not in raw
    assert "sobald es mit „Tags aus tags.txt nehmen“ gespeichert ist" in note


def test_enrich_saves_with_key_file_and_never_echoes_the_key(client, inst, caplog):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.base_url == "http://llm:4000/v1" and enrich.model == "m"
    assert enrich.language == "de"                                  # the default
    assert enrich.tags == str(inst.home / "tags.txt")
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert 'api_key_file = "secrets/llm-api-key"' in inst.config_path.read_text(encoding="utf-8")
    secret_file = inst.secrets_dir / "llm-api-key"
    assert secret_file.read_text(encoding="utf-8") == KEY + "\n"
    if sys.platform != "win32":
        assert secret_file.stat().st_mode & 0o777 == 0o600
    raw = _raw(client)
    page = parse(raw)
    assert "Schlüssel gesetzt" in _card(page, "enrich").chips
    assert fields(_enrich_form(page))["model"] == "m"
    assert _blank_secret(_enrich_form(page).one("input[name=api_key]"))
    _no_key_anywhere(inst, response.get_data(as_text=True), raw, caplog.text)


def test_enrich_rejected_writes_no_secret_and_shows_no_url(client, inst, caplog):
    # The core refuses a base_url with a user or password; neither it nor the key comes back,
    # and the key is not written (B3-R3: spine.toml first).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    before = inst.config_path.read_bytes()
    response = _enrich(client, base_url="http://user:pw@llm:4000", model="mine", api_key=KEY)
    assert response.status_code == 422
    raw = response.get_data(as_text=True)
    page = parse(raw)
    assert "base_url must not hold a user or password" in " ".join(_warns(_card(page, "enrich")))
    assert "pw@" not in raw and fields(_enrich_form(page))["model"] == "mine"  # inputs kept
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    _no_key_anywhere(inst, raw, caplog.text)


def test_enrich_without_tags_is_refused_unchanged(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = _enrich(client, model="mine", api_key=KEY)
    assert response.status_code == 422
    page = _parsed(response)
    [refusal] = _warns(_card(page, "enrich"))
    assert "„Tags“" in refusal and fields(_enrich_form(page))["model"] == "mine"
    assert "Der eingegebene Schlüssel ist nicht gespeichert" in refusal
    assert inst.config_path.read_bytes() == before
    assert not (inst.secrets_dir / "llm-api-key").exists()
    (inst.home / "tags.txt").write_text("Not A Slug\n", encoding="utf-8")    # invalid by hand
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 422
    assert "„Tags“" in " ".join(_warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


def test_enrich_blank_key_keeps_the_old_one(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    assert _enrich(client, model="other").status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert enrich.model == "other"
    assert enrich.api_key_file == str(inst.home / "secrets" / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    # A new key replaces the old one.
    assert _enrich(client, api_key="sk-test-456").status_code == 303
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == "sk-test-456\n"


def test_enrich_takes_a_key_file_placed_by_hand(client, inst):
    # Without a key in spine.toml, a blank field and secrets/llm-api-key placed by hand: the
    # form names that file, so the key never has to be typed into a browser.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '[enrich]\nbase_url = "http://llm:4000"\nmodel = "m"\ntags = "tags.txt"\n',
        encoding="utf-8")
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file is None      # none there: none named
    (inst.secrets_dir / "llm-api-key").write_text(KEY + "\n", encoding="utf-8")
    assert "Schlüssel gesetzt" in _card(_page(client), "enrich").chips
    assert _enrich(client).status_code == 303
    assert load_config(inst.config_path).enrich.api_key_file == str(
        inst.secrets_dir / "llm-api-key")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"


def test_enrich_keeps_hand_made_keys_and_a_new_key_replaces_the_env(client, inst):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(
        SOURCE + '\n# my model\n[enrich]\nbase_url = "http://old:1"\nmodel = "m"  # fast\n'
                 'tags = "tags.txt"\napi_key_env = "MY_LLM_KEY"\ntimeout = 60\n'
                 'extra_body = { think = false }\n', encoding="utf-8")
    assert "Schlüssel gesetzt (Umgebungsvariable MY_LLM_KEY)" in _card(_page(client),
                                                                      "enrich").chips
    assert _enrich(client, model="n").status_code == 303           # blank: the env stays
    text = inst.config_path.read_text(encoding="utf-8")
    assert "# my model" in text and 'model = "n"  # fast' in text
    enrich = load_config(inst.config_path).enrich
    assert enrich.api_key_env == "MY_LLM_KEY" and enrich.api_key_file is None
    assert enrich.timeout == 60 and enrich.extra_body == {"think": False}
    assert _enrich(client, api_key=KEY).status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert enrich.api_key_env is None
    assert enrich.api_key_file == str(inst.secrets_dir / "llm-api-key")
    assert enrich.timeout == 60 and enrich.extra_body == {"think": False}


def test_enrich_remove_keeps_the_key_file(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client, api_key=KEY).status_code == 303
    response = client.post(f"{BASE}/settings/enrich/remove", headers=OWN)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?removed=enrich#enrich"
    assert load_config(inst.config_path).enrich is None
    assert "[enrich]" not in inst.config_path.read_text(encoding="utf-8")
    assert (inst.secrets_dir / "llm-api-key").read_text(encoding="utf-8") == KEY + "\n"
    assert (inst.home / "tags.txt").exists()
    assert "Nicht eingerichtet: Die Chats werden eingelesen und weitergegeben, aber nicht " \
        "zusammengefasst." in _card(_page(client), "enrich").text


def test_enrich_batch_saved(client, inst):
    # "Chats je Aktualisierung" is a field of the language model's form; without a model
    # (address, model and key empty) the form saves it alone, [enrich] stays away.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    response = _batch_only(client, " 7 ")
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    assert read_app_settings(inst.config_path).enrich_batch == 7
    assert load_config(inst.config_path).enrich is None
    assert fields(form(_page(client), "/settings/enrich"))["enrich_batch"] == "7"
    before = inst.config_path.read_bytes()
    for value in ("0", "-1", "x", "", "2.5", "10001", "99999999999999999999"):
        response = _batch_only(client, value)
        assert response.status_code == 422, value
        card = _card(_parsed(response), "enrich")
        assert "ganze Zahl von 1 bis 10000" in " ".join(_warns(card))
        assert fields(form(card, "/settings/enrich"))["enrich_batch"] == value
        assert card.one("input[name=enrich_batch]")["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before
    response = _batch_only(client, "10000")
    assert response.status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 10000


def test_the_language_model_and_the_batch_size_save_together(client, inst):
    # One form, one change of spine.toml; the default adds no [app].
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _enrich(client).status_code == 303
    assert "[app]" not in inst.config_path.read_text(encoding="utf-8")
    assert _enrich(client, enrich_batch="9").status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 9
    assert load_config(inst.config_path).enrich.model == "m"
    # A refused batch size saves nothing else either.
    before = inst.config_path.read_bytes()
    assert _enrich(client, model="other", enrich_batch="0").status_code == 422
    assert inst.config_path.read_bytes() == before


def _shown(client) -> dict:
    """What the language model's form sends as the page shows it."""
    return fields(form(_card(_page(client, part="processing"), "enrich"), "/settings/enrich"))


@pytest.mark.parametrize("enrich", [
    '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "tags.txt"\n'
    'language = "en"\ntimeout = 99\n',
    '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "other.txt"\n',
    '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\ntags = "tags.txt"\n'
    'temperature = 1\ntop_k = 20\n',
])
def test_the_batch_size_alone_leaves_the_language_model_as_written(client, inst, enrich):
    # The model's fields as the page shows them (a tag file written by hand stays): a save of
    # another batch size changes [app] only.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + enrich, encoding="utf-8")
    before = load_config(inst.config_path).enrich
    sent = _shown(client) | {"enrich_batch": "7"}
    response = client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert read_app_settings(inst.config_path).enrich_batch == 7
    assert load_config(inst.config_path).enrich == before
    assert inst.config_path.read_text(encoding="utf-8").count("language") \
        == enrich.count("language")


# --- "Erweitert": the sampling parameters ------------------------------------------------

TOKENS = ("max_output_tokens", "max_input_tokens")
SAMPLING = ("temperature", "top_p", "top_k", "min_p", "presence_penalty", "repetition_penalty")
STRICT = tuple(f"strict_{key}" for key in SAMPLING)       # the row "Streng": [enrich.strict]


def _advanced(page: Node) -> Node:
    return _enrich_form(page).one("details.advanced")


def test_advanced_is_closed_and_empty_while_nothing_is_set(client, inst):
    _enrich_toml(inst, "m")
    page = _page(client, part="processing")
    advanced = _advanced(page)
    assert advanced.one("summary").text == "Erweitert" and not is_open(advanced)
    sent = fields(advanced)
    assert list(sent) == [*TOKENS, *SAMPLING, *STRICT] and set(sent.values()) == {""}
    assert {node["placeholder"] for node in advanced.all("input")
            if node["name"] in SAMPLING} == {"Server"}
    # The sampling is a table of the two modes: a row each, a column per parameter; the strict
    # row shows its own default where it has one (STRICT_SAMPLING), else the server's.
    table = advanced.one("table.sampling")
    assert [th.text for th in table.all("thead th")] == ["", *SAMPLING]
    rows = table.all("tbody tr")
    assert [row.one("th").text for row in rows] == ["Standard", "Streng"]
    assert [i["name"] for i in rows[1].all("input")] == list(STRICT)
    assert [i["placeholder"] for i in rows[1].all("input")] == [
        "Standard 0.2", *["Server"] * 5]
    assert all(i["aria-label"] for i in table.all("input"))
    assert "Fakten-Abgleich" in advanced.text and "Zusammenfassungen" in advanced.text
    # The token limits show their defaults; the help gives the budget rule.
    assert [advanced.one(f"input[name={key}]")["placeholder"] for key in TOKENS] == [
        "Standard 8192", "Standard 100000"]
    assert "2 × max_output_tokens" in advanced.text and "4096" in advanced.text
    assert "generation_config.json" in advanced.text and "Qwen" in advanced.text


def test_advanced_writes_the_token_limits_and_an_empty_field_takes_one_out(client, inst):
    _enrich_toml(inst, "m", "max_input_tokens = 50000\n")
    sent = _shown(client) | {"max_output_tokens": "32768", "max_input_tokens": ""}
    response = client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert (enrich.max_output_tokens, enrich.max_input_tokens) == (32768, 100_000)
    text = inst.config_path.read_text(encoding="utf-8")
    assert "max_output_tokens = 32768" in text and "max_input_tokens" not in text
    advanced = _advanced(_page(client, part="processing"))
    assert is_open(advanced)
    assert {key: fields(advanced)[key] for key in TOKENS} == {"max_output_tokens": "32768",
                                                               "max_input_tokens": ""}


def test_a_token_field_the_request_lacks_stays_as_written(client, inst):
    _enrich_toml(inst, "m", "max_output_tokens = 16384\n")
    sent = {key: value for key, value in _shown(client).items() if key not in TOKENS}
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"model": "n"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.max_output_tokens == 16384


@pytest.mark.parametrize("value", ["8k", "16384.5", "-1", "1e4"])
def test_a_token_field_that_is_no_whole_number_is_refused(client, inst, value):
    _enrich_toml(inst, "m")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich",
                           data=_shown(client) | {"max_output_tokens": value}, headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert "Bitte bei „max_output_tokens“ eine ganze Zahl angeben" in " ".join(
        _warns(_card(page, "enrich")))
    advanced = _advanced(page)
    assert is_open(advanced) and fields(advanced)["max_output_tokens"] == value
    assert inst.config_path.read_bytes() == before


def test_a_token_limit_of_zero_is_the_core_s_refusal(client, inst):
    _enrich_toml(inst, "m")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich",
                           data=_shown(client) | {"max_output_tokens": "0"}, headers=OWN)
    assert response.status_code == 422
    assert "max_output_tokens" in " ".join(_warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


def test_advanced_writes_the_sampling_parameters_and_an_empty_field_takes_one_out(client, inst):
    _enrich_toml(inst, "m", "top_k = 40\nmin_p = 0.1\n")
    sent = _shown(client) | {"temperature": "0,7", "top_p": "0.8", "top_k": "20",
                             "presence_penalty": "1.5", "repetition_penalty": "1", "min_p": ""}
    response = client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    # Same address and model: saved, no check of its own.
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.sampling == {"temperature": 0.7, "top_p": 0.8, "top_k": 20,
                               "presence_penalty": 1.5, "repetition_penalty": 1.0}
    assert "min_p" not in inst.config_path.read_text(encoding="utf-8")
    advanced = _advanced(_page(client, part="processing"))
    assert is_open(advanced)
    assert fields(advanced) == {"max_output_tokens": "", "max_input_tokens": "",
                                "temperature": "0.7", "top_p": "0.8", "top_k": "20",
                                "min_p": "", "presence_penalty": "1.5",
                                "repetition_penalty": "1", **{key: "" for key in STRICT}}


def test_the_strict_row_writes_enrich_strict_and_empty_takes_it_out(client, inst):
    """The row "Streng" is [enrich.strict]: its fields written there, an empty one taken out,
    the table gone once nothing is left in it (STRICT_SAMPLING holds then)."""
    _enrich_toml(inst, "m", "temperature = 0.7\n")
    sent = _shown(client) | {"strict_temperature": "0", "strict_top_p": "0,9"}
    response = client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    enrich = load_config(inst.config_path).enrich
    assert enrich.strict == {"temperature": 0.0, "top_p": 0.9}
    assert enrich.sampling == {"temperature": 0.7}
    assert "[enrich.strict]" in inst.config_path.read_text(encoding="utf-8")
    advanced = _advanced(_page(client, part="processing"))
    assert is_open(advanced)
    assert (fields(advanced)["strict_temperature"], fields(advanced)["strict_top_p"]) == (
        "0", "0.9")
    sent = _shown(client) | {"strict_temperature": "", "strict_top_p": ""}
    assert client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.strict == {}
    assert "strict" not in inst.config_path.read_text(encoding="utf-8")


def test_a_strict_field_that_is_no_number_or_out_of_range_is_refused(client, inst):
    _enrich_toml(inst, "m")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich",
                           data=_shown(client) | {"strict_top_k": "2.5"}, headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert "Bitte bei „top_k“ (Streng) eine ganze Zahl angeben" in " ".join(
        _warns(_card(page, "enrich")))
    advanced = _advanced(page)
    assert is_open(advanced) and fields(advanced)["strict_top_k"] == "2.5"
    assert advanced.one("input[name=strict_top_k]")["aria-invalid"] == "true"
    response = client.post(f"{BASE}/settings/enrich",
                           data=_shown(client) | {"strict_temperature": "3"}, headers=OWN)
    assert response.status_code == 422
    assert "temperature muss eine Zahl von 0 bis 2 sein" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


def test_a_sampling_field_the_request_lacks_stays_as_written(client, inst):
    # A page from before "Erweitert" sends no sampling field: what is written stays.
    _enrich_toml(inst, "m", "temperature = 0.7\n")
    sent = {key: value for key, value in _shown(client).items() if key not in SAMPLING}
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"model": "n"},
                       headers=OWN).status_code == 303
    enrich = load_config(inst.config_path).enrich
    assert (enrich.model, enrich.temperature) == ("n", 0.7)


@pytest.mark.parametrize("key, value, message", [
    ("temperature", "warm", "Bitte bei „temperature“ eine Zahl angeben"),
    ("top_p", "1e-3", "Bitte bei „top_p“ eine Zahl angeben"),
    ("top_k", "2.5", "Bitte bei „top_k“ eine ganze Zahl angeben"),
])
def test_a_sampling_field_that_is_no_number_is_refused(client, inst, key, value, message):
    _enrich_toml(inst, "m")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | {key: value},
                           headers=OWN)
    assert response.status_code == 422
    page = _parsed(response)
    assert message in " ".join(_warns(_card(page, "enrich")))
    advanced = _advanced(page)
    assert is_open(advanced) and fields(advanced)[key] == value          # kept
    assert advanced.one(f"input[name={key}]")["aria-invalid"] == "true"
    assert inst.config_path.read_bytes() == before


def test_a_sampling_value_out_of_its_range_is_the_core_s_refusal(client, inst):
    _enrich_toml(inst, "m")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | {"temperature": "3"},
                           headers=OWN)
    assert response.status_code == 422
    assert "temperature muss eine Zahl von 0 bis 2 sein" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


def test_the_box_takes_the_own_tag_file(client, inst):
    # A tag file written by hand stays when the model changes; the box switches to tags.txt.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "other.txt"\n', encoding="utf-8")
    card = _card(_page(client, part="processing"), "enrich")
    box = card.one("input[name=own_tags]")
    assert box.closest("label").text == "Tags aus tags.txt nehmen" and not box.has("checked")
    sent = _shown(client)
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"model": "n"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.tags.endswith("other.txt")
    assert client.post(f"{BASE}/settings/enrich", data=sent | {"own_tags": "on"},
                       headers=OWN).status_code == 303
    assert load_config(inst.config_path).enrich.tags.endswith("tags.txt")
    assert _page(client, part="processing").all("input[name=own_tags]") == []


def test_the_batch_size_alone_needs_no_tag_file(client, inst):
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "other.txt"\n', encoding="utf-8")
    (inst.home / "other.txt").write_text(TAGS, encoding="utf-8")
    sent = _shown(client) | {"enrich_batch": "8"}
    assert client.post(f"{BASE}/settings/enrich", data=sent, headers=OWN).status_code == 303
    assert read_app_settings(inst.config_path).enrich_batch == 8


def test_an_unchanged_save_takes_a_key_file_placed_by_hand(client, inst):
    # "Leer gelassen …: wer den Wert nicht in den Browser tippen will, legt die Datei selbst an
    # und speichert mit leerem Feld" holds for an unchanged form as well.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE + '[enrich]\nbase_url = "http://llm/v1"\nmodel = "m"\n'
                                'tags = "tags.txt"\n', encoding="utf-8")
    inst.secrets_dir.mkdir(exist_ok=True)
    (inst.secrets_dir / "llm-api-key").write_text("made-up\n", encoding="utf-8")
    assert client.post(f"{BASE}/settings/enrich", data=_shown(client),
                       headers=OWN).status_code == 303
    assert 'api_key_file = "secrets/llm-api-key"' in inst.config_path.read_text(encoding="utf-8")


def test_the_language_model_s_form_has_no_language(client, inst):
    # The language of the summaries is chosen at the home wiki: the form of the language model
    # neither shows it nor writes it, and its card no longer names it.
    _enrich_toml(inst, "m", 'language = "en"\n')
    page = _page(client, part="processing")
    card = _card(page, "enrich")
    assert _enrich_form(page).first("select[name=language]") is None
    # Only its pointer to the home wiki names the language.
    assert "Sprache" not in card.text.replace(LANGUAGE_AT_HOME, "")
    assert "language" not in _shown(client)


LANGUAGE_AT_HOME = "Die Sprache der Zusammenfassungen wählst du am Home-Wiki (Ziele)."


def test_the_language_model_points_at_the_home_wiki_for_the_language(client, inst):
    assert LANGUAGE_AT_HOME in _help(_card(_page(client, part="processing"), "enrich")).text


@pytest.mark.parametrize("sent", [{}, {"model": "other"}, {"enrich_batch": "7"}])
def test_a_language_by_hand_outside_the_packs_refuses_the_language_model(client, inst, sent):
    # The form leaves the language as written; the core refuses it all the same, and nothing is
    # written (it is repaired at the home wiki).
    _enrich_toml(inst, "m", 'language = "German"\n')
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | sent, headers=OWN)
    assert response.status_code == 422
    assert "Sprache 'German' ist kein Sprachpaket" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before


@pytest.mark.parametrize("sent", [{}, {"model": "other"}, {"language": "de"}])
def test_saving_the_language_model_leaves_the_language_as_written(client, inst, sent):
    # Also a page from before the move that still sends a language: it is not written.
    _enrich_toml(inst, "m", 'language = "en"\n')
    response = client.post(f"{BASE}/settings/enrich", data=_shown(client) | sent, headers=OWN)
    assert response.status_code == 303, _warns(_parsed(response))
    assert load_config(inst.config_path).enrich.language == "en"
    assert inst.config_path.read_text(encoding="utf-8").count("language") == 1


def test_a_new_language_model_writes_no_language(client, inst):
    # A first [enrich]: no language key, the default (de) applies.
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _enrich(client, language="en").status_code == 303
    assert load_config(inst.config_path).enrich.language == "de"
    assert "language" not in inst.config_path.read_text(encoding="utf-8")


# --- the language model's check by itself, and a change of the model --------------------------

CHECKING = "Gespeichert. Das Sprachmodell wird jetzt geprüft."
UNCHECKED = ("Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf oder eine "
             "andere Aktion läuft; drück später auf Prüfen.")
OFF = ('thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",'
       '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}')


def test_a_new_model_starts_the_check(client, inst, runner):
    # The first save of [enrich] starts "Prüfen" of the language model, the job of the button:
    # it writes the way the check found.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    (inst.home / "fake.json").write_text(json.dumps([{"lines": [OFF]}]), encoding="utf-8")
    response = _enrich(client, api_key=KEY)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    job = runner.current()
    assert job is not None and job.title == "Prüfen: Sprachmodell" and job.wait(TIMEOUT)
    argv = ["check", "--enrich", "--config", str(inst.config_path.resolve())]
    assert "argv " + json.dumps(argv) in job.tail(100)
    assert job.tail(1) == ["spine-app: wrote [enrich] extra_body to spine.toml"]
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False}}
    assert _ok(_card(_page(client, "?checking=enrich"), "enrich")) == [CHECKING]


def test_a_language_change_starts_no_check(client, inst, runner):
    # Only a new [enrich], base_url or model starts it: not the same model again, nor a new key,
    # nor the language of the summaries (chosen at the home wiki).
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    assert _enrich(client).headers["Location"] == "/settings/processing?checking=enrich#enrich"
    job = runner.current()
    assert job.wait(TIMEOUT)
    for sent in ({}, {"api_key": KEY}):
        response = _enrich(client, **sent)
        assert response.status_code == 303
        assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich", sent
        assert runner.current() is job
    assert _summary_language(client, "en").status_code == 303
    assert runner.current() is job
    assert load_config(inst.config_path).enrich.language == "en"


def test_a_busy_runner_says_unchecked(client, inst, runner):
    # A job runs already: the form saves, starts no check and says to press "Prüfen" later.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert client.post(f"{BASE}/settings/check/sources", headers=OWN).status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    response = _enrich(client)
    assert response.status_code == 303
    # The home wiki is not set up beside the job either (HOME_LATER).
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    assert runner.current() is job
    page = _page(client, "?unchecked=enrich&error=homelater")
    assert notes(_card(page, "enrich")) == [("ok", UNCHECKED), ("warn", HOME_LATER)]
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)


def test_a_held_runner_says_unchecked(client, inst, runner):
    # Another tab's short action (a backup, say) holds the runner: as with a running job.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    with runner.hold("backup"):
        response = _enrich(client)
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    assert runner.current() is None


def test_a_check_whose_log_cannot_be_created_says_so_after_saving(client, inst, runner,
                                                                    monkeypatch):
    # The form saved; the check did not start: both are said, no bare 500.
    def no_log(title, plan, **kwargs):
        raise OSError("no space left")

    monkeypatch.setattr(runner, "start", no_log)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?saved=enrich&error=log#enrich"
    assert load_config(inst.config_path).enrich.model == "m"
    page = _page(client, "?saved=enrich&error=log")
    assert _ok(_card(page, "enrich")) == ["Gespeichert."]
    assert "Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen." \
        in _warns(page)


def test_model_change_strips_only_ways(client, inst, runner):
    # A way set for the old model can trouble the new one: a change of model or base_url takes
    # every leaf a way of the list sets, with exactly the way's value, out of extra_body. Other
    # keys stay, so does a leaf with another value, and the comments; an extra_body left empty
    # goes.
    _enrich_toml(inst, extra='extra_body = { chat_template_kwargs = { enable_thinking = false, '
                             'a = 1 }, top_k = 5 }  # by hand\n')
    response = _enrich(client, model="new")
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"a": 1}, "top_k": 5}
    assert "# by hand" in inst.config_path.read_text(encoding="utf-8")
    assert runner.current().wait(TIMEOUT)
    _enrich_toml(inst, extra='extra_body = { chat_template_kwargs = { enable_thinking = true }, '
                             'reasoning_effort = "none" }\n')
    assert _enrich(client, model="old", base_url="http://other:1/v1").status_code == 303
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": True}}
    assert runner.current().wait(TIMEOUT)
    _enrich_toml(inst, extra='timeout = 60\n\n[enrich.extra_body]\n# mine\n'
                             'reasoning_effort = "minimal"\n')
    assert _enrich(client, model="new").status_code == 303
    text = inst.config_path.read_text(encoding="utf-8")
    assert "extra_body" not in text and "timeout = 60" in text
    assert load_config(inst.config_path).enrich.extra_body == {}
    assert runner.current().wait(TIMEOUT)


def test_model_change_strips_the_ways_of_the_own_list(client, inst, runner):
    # thinking_off names a list of one's own, relative to the folder of spine.toml as the core
    # anchors it: its ways come out, the shipped list's stay. A list that cannot be read refuses
    # the change, which would keep the old model's way, and starts no check.
    (inst.home / "ways.json").write_text('[{"name": "think", "extra_body": {"think": false}}]',
                                         encoding="utf-8")
    body = 'extra_body = { think = false, chat_template_kwargs = { enable_thinking = false } }\n'
    _enrich_toml(inst, extra=f'thinking_off = "ways.json"\n{body}')
    assert _enrich(client, model="new").status_code == 303
    assert load_config(inst.config_path).enrich.extra_body == {
        "chat_template_kwargs": {"enable_thinking": False}}
    job = runner.current()
    assert job.wait(TIMEOUT)
    _enrich_toml(inst, extra=f'thinking_off = "missing.json"\n{body}')
    before = inst.config_path.read_bytes()
    response = _enrich(client, model="new")
    assert response.status_code == 422
    assert f"[enrich] thinking_off: {inst.home / 'missing.json'}: cannot read" in " ".join(
        _warns(_card(_parsed(response), "enrich")))
    assert inst.config_path.read_bytes() == before and runner.current() is job
    # One whose ~ cannot be expanded: the core's coded reason, in the page's language.
    _enrich_toml(inst, extra=f'thinking_off = "{NO_USER}"\n{body}')
    response = _enrich(client, model="new")
    assert response.status_code == 422
    assert (f"Pfad '{NO_USER}': Das ~ lässt sich nicht auflösen (kein solcher Benutzer oder kein "
            f"Home-Ordner)") in " ".join(_warns(_card(_parsed(response), "enrich")))
    assert runner.current() is job


def test_same_model_keeps_the_way(client, inst, runner):
    _enrich_toml(inst, model="m",
                 extra="extra_body = { chat_template_kwargs = { enable_thinking = false } }\n")
    response = _enrich(client, api_key=KEY)
    assert response.headers["Location"] == "/settings/processing?saved=enrich#enrich"
    enrich = load_config(inst.config_path).enrich
    assert enrich.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert runner.current() is None


@pytest.mark.parametrize("url, data, hand_written, message", [
    ("/settings/enrich", {"model": "m", "base_url": "http://llm:1"}, "enrich = 3\n",
     "[enrich] muss eine Tabelle sein"),
    ("/settings/enrich", {"base_url": "", "model": "", "enrich_batch": "5"}, "app = 3\n",
     "[app] muss eine Tabelle sein"),
    ("/settings/thalamus", {}, "app = 3\n", "[app] muss eine Tabelle sein"),
    ("/settings/hindsight", {"name": "own", "url": "http://h:1", "bank": "b"}, "sinks = 3\n",
     "sinks muss je Name eine Tabelle enthalten ([sinks.NAME])"),
    ("/settings/wiki", {"name": "wiki", "web_url": "https://f.example/me/wiki"}, 'sinks = "x"\n',
     "sinks muss je Name eine Tabelle enthalten ([sinks.NAME])"),
    ("/settings/hindsight", {"name": "own", "url": "http://h:1", "bank": "b"}, "hindsight = 3\n",
     "hindsight muss je Name eine Tabelle enthalten ([hindsight.NAME])"),
    ("/settings/wiki", {"name": "wiki", "web_url": "https://f.example/me/wiki"},
     'wikis = ["x"]\n', "wikis muss je Name eine Tabelle enthalten ([wikis.NAME])")])
def test_a_table_of_another_type_is_refused(client, inst, url, data, hand_written, message):
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(hand_written + SOURCE, encoding="utf-8")
    before = inst.config_path.read_bytes()
    response = client.post(f"{BASE}{url}", data=data, headers=OWN)
    assert response.status_code == 422
    assert message in _text(response)
    assert inst.config_path.read_bytes() == before


# --- the final review's fixes -----------------------------------------------------------------

def test_the_tags_come_before_the_language_model(client):
    page = _page(client)
    assert _card(page, "sources").pos < _card(page, "tags").pos < _card(page, "enrich").pos


# --- the home wiki ----------------------------------------------------------------------------

HOME_FAILED = ("Das Home-Wiki lässt sich nicht anlegen; der Grund steht in logs/app.log. "
               "Die App versucht es beim nächsten Start wieder.")


def test_saving_the_language_model_sets_up_the_home_wiki(client, inst, runner):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing?checking=enrich#enrich"
    cfg = load_config(inst.config_path)
    home = cfg.sinks["home"]
    assert (home.provider, home.home, home.forge) == ("wiki", True, None)
    assert (inst.home / "wikis" / "home" / ".git").is_dir()      # the real core's wiki init
    # ... with --pages no: the home wiki has no topic pages.
    assert read_settings(inst.home / "wikis" / "home").pages is False
    assert runner.current().wait(TIMEOUT)
    # Saved again: nothing more to do.
    before = inst.config_path.read_bytes()
    assert _enrich(client).status_code == 303
    assert inst.config_path.read_bytes() == before


HOME_NEEDS_AUTHOR = ("Das Home-Wiki ist noch nicht angelegt: Ein Wiki braucht einen Autor. Die "
                     "App legt es an, sobald er unter „Ziele“, Abschnitt Autor, gesetzt ist.")


def test_without_an_author_the_language_model_says_the_home_wiki_waits_for_it(
        client, inst, runner):
    inst.config_path.write_text(SOURCE.replace(AUTHOR_LINE, ""), encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.headers["Location"] \
        == "/settings/processing?checking=enrich&error=homeauthor#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert load_config(inst.config_path).sinks == {}
    page = _page(client, "?checking=enrich&error=homeauthor")
    assert notes(_card(page, "enrich")) == [("ok", CHECKING), ("warn", HOME_NEEDS_AUTHOR)]
    assert runner.current().wait(TIMEOUT)


def test_a_home_wiki_that_cannot_be_set_up_is_said_at_the_language_model(
        client, inst, runner, monkeypatch, caplog):
    from spine_app.web.settings import processing

    message = "cannot set up the home wiki: a sink is already named 'home'"
    monkeypatch.setattr(processing, "ensure_home_wiki", lambda config_path: message)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] \
        == "/settings/processing?checking=enrich&error=home#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert message in caplog.text
    page = _page(client, "?checking=enrich&error=home")
    assert notes(_card(page, "enrich")) == [("ok", CHECKING), ("warn", HOME_FAILED)]
    assert page.text.count(HOME_FAILED) == 1             # not at the top of the page as well
    assert runner.current().wait(TIMEOUT)


HOME_LATER = ("Das Home-Wiki ist noch nicht angelegt, weil gerade ein Lauf oder eine andere "
              "Aktion läuft. Die App legt es beim nächsten Start an, oder später hier noch "
              "einmal speichern.")


def test_the_home_wiki_is_set_up_under_a_hold(client, inst, runner, monkeypatch):
    """Its set-up (`spine wiki init`) holds the runner: a job started meanwhile (from another
    tab) is refused, and it does not run beside another short action, which leaves it to a
    later save or the next start."""
    from spine_app.web.settings import processing
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    with runner.hold("backup"):
        response = _enrich(client)
    assert response.headers["Location"] \
        == "/settings/processing?unchecked=enrich&error=homelater#enrich"
    assert load_config(inst.config_path).enrich.model == "m"            # saved all the same
    assert "home" not in load_config(inst.config_path).sinks
    assert not (inst.home / "wikis").exists()
    page = _page(client, "?unchecked=enrich&error=homelater")
    assert notes(_card(page, "enrich")) == [("ok", UNCHECKED), ("warn", HOME_LATER)]
    assert page.text.count(HOME_LATER) == 1
    # Saved again: set up now, and "Jetzt aktualisieren" pressed meanwhile is refused.
    real, pressed = processing.ensure_home_wiki, []

    def ensure(config_path):
        pressed.append(client.post(f"{BASE}/update", headers=OWN))
        return real(config_path)

    monkeypatch.setattr(processing, "ensure_home_wiki", ensure)
    assert _enrich(client).headers["Location"] == "/settings/processing?saved=enrich#enrich"
    [response] = pressed
    assert response.headers["Location"] == "/?error=held"
    assert runner.current() is None
    assert load_config(inst.config_path).sinks["home"].home is True
    assert (inst.home / "wikis" / "home" / ".git").is_dir()


def test_a_home_wiki_set_up_that_raises_is_said_at_the_language_model(
        client, inst, runner, monkeypatch, caplog):
    # An error the set-up did not foresee: logged with its traceback, the card says so, no 500.
    from spine_app.web.settings import processing

    def ensure(config_path):
        raise RuntimeError("boom")

    monkeypatch.setattr(processing, "ensure_home_wiki", ensure)
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _tags(client, TAGS).status_code == 303
    response = _enrich(client)
    assert response.status_code == 303
    assert response.headers["Location"] \
        == "/settings/processing?checking=enrich&error=home#enrich"
    assert load_config(inst.config_path).enrich.model == "m"           # saved all the same
    assert [r.exc_info[1].args for r in caplog.records if r.exc_info] == [("boom",)]
    assert runner.current().wait(TIMEOUT)


# --- "Alles neu zusammenfassen": a folded card under Processing, a confirmation page, one job ---

REDO_COUNT = ("2 Chats werden neu zusammengefasst: je Chat ein Aufruf des Sprachmodells, ein "
              "sehr langer Chat einer je Teil und einer zum Zusammenführen.")
REDO_CANCEL = ("Abbrechen verliert nichts: Chat-Dateien, die schon neu geschrieben sind, bleiben "
               "neu, die übrigen wie vorher; jede alte Fassung bleibt unter „Frühere Fassungen“ "
               "zurückholbar. Ein erneuter Klick beginnt von vorn.")


def _redo_instance(inst, chats: int = 3, deleted: int = 1, config: str = "") -> None:
    """The instance with [enrich], the home wiki and a Hindsight bank (or `config`), and
    `chats` chats in its SSOT, the first `deleted` of them on the delete list."""
    (inst.home / "tags.txt").write_text(TAGS, encoding="utf-8")
    inst.config_path.write_text(config or SOURCE + LLM + HOME_WIKI + HINDSIGHT_BANK,
                                encoding="utf-8")
    log = EventLog(inst.home / "spine.db")
    try:
        for i in range(chats):
            log.append([make_event(f"perplexity:chat-{i}", f"Chat {i}")])
        for i in range(deleted):
            log.mark_deleted(f"perplexity:chat-{i}", [f"perplexity:chat-{i}"],
                             "2026-11-24T00:00:00+00:00")
    finally:
        log.close()


HINDSIGHT_BANK = ('[hindsight.bank]\nurl = "http://h:1"\n[sinks.bank]\n'
                  'provider = "hindsight"\nhindsight = "bank"\nbank = "b"\n')


def _redo(client, **form):
    return client.post(f"{BASE}/settings/redo", data=form, headers=OWN)


def test_redo_card_is_folded_and_links_the_page(client, inst):
    # Without a language model there is nothing to summarize anew: no card.
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    assert _page(client, part="processing").all("[data-card=redo]") == []
    _redo_instance(inst)
    card = _card(_page(client, part="processing"), "redo")
    assert card["id"] == "redo"
    assert not is_open(card.one("details"))
    assert card.one("summary").text == "Alles neu zusammenfassen"
    assert ("Fasst jeden Chat neu zusammen und schreibt seine Chat-Datei neu, etwa wenn ein "
            "deutlich besseres Sprachmodell da ist. Vorher siehst du, was es kostet.") in card.text
    assert card.one("a", text="Weiter zur Bestätigung")["href"] == "/settings/redo"
    # A link to the card (the page's way back) never opens it: it is no card of PARTS.
    assert not is_open(_card(_page(client, "?open=redo", part="processing"), "redo")
                       .one("details"))


def test_redo_page_counts(client, inst):
    _redo_instance(inst)
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert page.one("h2").text == "Alles neu zusammenfassen"
    assert page.one(".eyebrow a")["href"] == "/settings/processing#redo"
    text = page.text
    assert REDO_COUNT in text                                   # the deleted chat not counted
    assert ("Danach werden die Chat-Dateien im Home-Wiki aus den neuen Zusammenfassungen neu "
            "geschrieben.") in text
    assert "Angehakte Fakten" not in text
    assert "Zum Schluss ein Abgleich" not in text       # the bank takes transcripts
    assert ("Jede bisherige Fassung bleibt auf der Seite des Chats unter Frühere Fassungen "
            "zurückholbar.") in text
    assert "Themenseiten" not in text                   # no wiki maintains pages
    assert REDO_CANCEL in text
    start = form(page, "/settings/redo")
    assert fields(start) == {"basis": "previous"}               # preselected
    radios = {radio["value"]: radio.closest("label").text for radio in start.all("input")}
    assert radios == {"previous": "Mit der bisherigen Zusammenfassung als Grundlage",
                      "fresh": "Frisch aus dem Chat"}
    assert ("Das Modell nimmt deine Korrekturen und Formulierungen als Grundlage und übernimmt sie "
            "meist, aber ohne Garantie – gut nach einer Änderung an Prompt oder Vorlage.") in start.text
    assert "deine Korrekturen stehen dann nur noch unter „Frühere Fassungen“." in start.text
    assert start.one("button").text == "Jetzt alles neu zusammenfassen"
    english = english_page(in_english(client).get(f"{BASE}/settings/redo"))
    assert ("2 chats are summarized anew: one call of the language model per chat; a very long "
            "chat takes one per part and one to merge them.") in english.text
    assert "under Earlier versions" in english.text


def test_redo_page_names_only_what_the_instance_has(client, inst):
    # One chat; no home wiki, a bank alone; a wiki whose pages this instance builds (its
    # _meta/wiki.toml) names its topic pages.
    _redo_instance(inst, chats=1, deleted=0, config=SOURCE + LLM + HINDSIGHT_BANK)
    text = _text(client.get(f"{BASE}/settings/redo"))
    assert ("1 Chat wird neu zusammengefasst: ein Aufruf des Sprachmodells, bei einem sehr "
            "langen Chat einer je Teil und einer zum Zusammenführen.") in text
    assert "Chat-Dateien im Home-Wiki" not in text and "Jede bisherige Fassung" not in text
    assert "Zum Schluss ein Abgleich" not in text
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI, encoding="utf-8")
    write_wiki_settings(inst.home / "wikis" / "home")
    text = _text(client.get(f"{BASE}/settings/redo"))
    assert "Themenseiten, deren Chats sich ändern, schreibt das Sprachmodell neu." in text


REDO_SYNC = ("Zum Schluss ein Abgleich: andere Wikis und Ziele mit Zusammenfassungen übernehmen "
             "die neuen Texte.")


@pytest.mark.parametrize("follower", [
    HINDSIGHT_BANK + 'content = "summary"\n',                          # a bank of summaries
    '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n',   # another wiki
], ids=["summary-bank", "wiki"])
def test_redo_page_names_the_sync_only_with_a_sink_that_takes_summaries(client, inst, follower):
    # The home wiki alone, or with a bank of transcripts: nothing takes the new texts over.
    for config in (SOURCE + LLM + HOME_WIKI, SOURCE + LLM + HOME_WIKI + HINDSIGHT_BANK):
        _redo_instance(inst, chats=1, deleted=0, config=config)
        assert "Zum Schluss ein Abgleich" not in _text(client.get(f"{BASE}/settings/redo"))
    inst.config_path.write_text(SOURCE + LLM + HOME_WIKI + follower, encoding="utf-8")
    assert REDO_SYNC in _text(client.get(f"{BASE}/settings/redo"))


def test_redo_page_without_chats_or_language_model_has_no_button(client, inst):
    _redo_instance(inst, chats=1, deleted=1)
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert "Noch keine Chats: Es gibt nichts neu zusammenzufassen." in _infos(page)
    assert page.all('form[action="/settings/redo"]') == []
    assert _redo(client, basis="previous").status_code == 422
    inst.config_path.write_text(SOURCE + HOME_WIKI, encoding="utf-8")
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert ("Ohne Sprachmodell gibt es nichts neu zusammenzufassen: Richte es zuerst unter "
            "„Sprachmodell“ ein.") in _infos(page)
    assert page.all('form[action="/settings/redo"]') == []
    response = _redo(client, basis="previous")
    assert response.status_code == 422
    assert _parsed(response).all('form[action="/settings/redo"]') == []
    inst.config_path.write_text("db = [broken\n", encoding="utf-8")
    page = _parsed(client.get(f"{BASE}/settings/redo"))
    assert page.all('form[action="/settings/redo"]') == []
    assert _warns(page)
    assert _redo(client, basis="previous").status_code == 422


@pytest.mark.parametrize("basis, first", [("previous", ("enrich", "--all")),
                                          ("fresh", ("enrich", "--all", "--fresh"))])
def test_start_redo_starts_one_job(client, inst, runner, basis, first):
    from datetime import UTC, datetime
    _redo_instance(inst)
    before = datetime.now(UTC)
    response = _redo(client, basis=basis)
    after = datetime.now(UTC)
    assert response.status_code == 303
    assert response.headers["Location"] == "/settings/processing#run"
    job = runner.current()
    assert job.title == "Alles neu zusammenfassen" and job.wait(TIMEOUT)
    (enrich, rewrite, sync) = [step.argv for step in job.steps]
    assert enrich == first and sync == ("sync",)
    assert rewrite[:3] == ("wiki", "rewrite", "--since")
    since = datetime.fromisoformat(rewrite[3])                  # the click's time, with its zone
    assert since.tzinfo is not None and before <= since <= after


def test_start_redo_refuses_an_unknown_basis(client, inst, runner):
    _redo_instance(inst)
    for form_data in ({"basis": "both"}, {}):
        response = _redo(client, **form_data)
        assert response.status_code == 422
        page = _parsed(response)
        assert "Bitte wähle, worauf die neuen Zusammenfassungen aufbauen." in _warns(page)
        assert fields(form(page, "/settings/redo")) == {"basis": "previous"}
    assert runner.current() is None


def test_start_while_a_job_runs_is_refused(client, inst, runner):
    # A double click, or a job of another tab: the second start is refused, no second job.
    _redo_instance(inst)
    (inst.home / "fake.json").write_text('[{"wait_for": "go"}]', encoding="utf-8")
    assert _redo(client, basis="previous").status_code == 303
    job = runner.current()
    wait_until(lambda: "waiting" in job.tail(100))
    response = _redo(client, basis="previous")
    assert response.status_code == 422
    assert "Es läuft schon ein Lauf." in _warns(_parsed(response))
    assert disabled(form(_parsed(response), "/settings/redo").one("button"))     # locked
    assert runner.current() is job
    (inst.home / "go").touch()
    assert job.wait(TIMEOUT)
    assert len(job.steps) == 3
