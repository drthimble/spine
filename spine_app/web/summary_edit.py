"""Saving a corrected summary, behind the field of the approvals page's chat and of the chats
page's chat: `spine wiki edit <id> --fingerprint <fp> --file -` with the text on stdin, which
writes the home wiki's chat file (every sink of summaries takes it from there). It runs at once,
waited for in the request (actions.run_spine), not as a job: it takes a moment, and the page shows
the saved text or the core's message right after it. Refused while a job runs (it may write that
file); a refusal (the core's: the chat changed since, an empty text, …) is shown above the field,
which keeps the text and the fingerprint it was written against."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from spine_app.actions import run_spine
from spine_app.web.run_panel import JOB_ERRORS
from spine_app.web.state import app_state


@dataclass(frozen=True)
class SummaryEdit:
    """The corrected summary a form sent: the chat, the fingerprint of the chat file it was
    written against, and the text."""
    document_id: str
    fingerprint: str
    body: str

    @classmethod
    def of(cls, form) -> SummaryEdit:
        return cls(form.get("id", ""), form.get("fingerprint", ""), form.get("body", ""))

    def refused(self, message: str) -> dict:
        """What the page of a refused save shows: `message` above the field, which keeps the
        text and the fingerprint."""
        return dict(saved=False, edit_error=message, typed=self.body,
                    typed_fingerprint=self.fingerprint)


def save_summary(edit: SummaryEdit, *, check: Callable[[], object | None],
                 refuse: Callable[[dict], object], saved: Callable[[], object]):
    """Save `edit` and answer the request: `saved()` once saved; `refuse(inputs)`, the page with
    SummaryEdit.refused's inputs, while a job runs or when the core refuses; `check()`'s answer
    when it has one, which says why the page may not send the chat (None: it may)."""
    state = app_state()
    if state.runner.busy:
        return refuse(edit.refused(JOB_ERRORS["busy"]))
    refusal = check()
    if refusal is not None:
        return refusal
    rc, output = run_spine(state.config_path, ("wiki", "edit", edit.document_id, "--fingerprint",
                                               edit.fingerprint, "--file", "-"), stdin=edit.body)
    if rc != 0:
        return refuse(edit.refused(output.strip() or f"spine wiki edit ended with rc {rc}"))
    return saved()
