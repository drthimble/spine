# tests/test_log_title.py
from spine.log import document_title
from tests.helpers import REMINDERS


def test_document_title_skips_leading_system_reminder_blocks():
    assert document_title({}, REMINDERS + "Mach einen Plan für die offenen Befunde 25–27.") \
        == "Mach einen Plan für die offenen Befunde 25–27."


def test_document_title_keeps_a_reminder_after_the_text():
    text = "Fix this <system-reminder>x</system-reminder> bug"
    assert document_title({}, text) == text


def test_document_title_falls_back_to_the_content_when_only_reminders():
    assert document_title({}, "<system-reminder>only</system-reminder>") \
        == "<system-reminder>only</system-reminder>"


def test_document_title_prefers_meta_title_over_content():
    assert document_title({"title": "Export"}, REMINDERS + "x") == "Export"
