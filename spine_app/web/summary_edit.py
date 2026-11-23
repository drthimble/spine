"""Saving a corrected summary, behind the field of a chat's page (web.chats.edit): `spine wiki
edit <id> --fingerprint <fp> --file -` with the text on stdin, which writes the home wiki's chat
file and commits it (every sink of summaries takes it from there). It runs at once, waited for in
the request (actions.run_spine), not as a job: it takes a moment, and the page shows the saved
text or the core's message right after it. It holds the runner (Runner.hold) from its check to
its end: refused while a job runs (it may write that file) or another short action holds the
runner, and no job starts meanwhile. A refusal (that, or the core's: the chat changed since, an
empty text, a commit that failed after the file was written, …) is shown above the field, which
keeps the text and the fingerprint it was written against."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from spine_app.actions import Busy, run_spine
from spine_app.web.language import run_refusal
from spine_app.web.run_panel import busy_code, job_error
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
    SummaryEdit.refused's inputs, while the runner cannot be held (a job runs, another action
    holds it) or when the core refuses; `check()`'s answer when it has one, which says why the
    page may not send the chat (None: it may). The runner is held throughout."""
    try:
        with app_state().runner.hold("summary save"):
            return _save(edit, check, refuse, saved)
    except Busy as exc:
        return refuse(edit.refused(job_error(busy_code(exc))))


def _save(edit: SummaryEdit, check: Callable[[], object | None],
          refuse: Callable[[dict], object], saved: Callable[[], object]):
    state = app_state()
    refusal = check()
    if refusal is not None:
        return refusal
    rc, output, messages = run_spine(state.config_path, ("wiki", "edit", edit.document_id,
                                                         "--fingerprint", edit.fingerprint,
                                                         "--file", "-"), stdin=edit.body)
    if rc != 0:
        return refuse(edit.refused(run_refusal(output, messages)
                                   or f"spine wiki edit ended with rc {rc}"))
    return saved()
