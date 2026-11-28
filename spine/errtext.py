# spine/errtext.py
"""The text of an exception in a message, in the three forms the core prints."""
from __future__ import annotations


def exc_text(exc: BaseException) -> str:
    """The exception's message, or its type's name when it has none."""
    return str(exc) or type(exc).__name__


def os_reason(exc: BaseException) -> str:
    """Why a file could not be read or written: the OS's message without the path (an OSError's
    strerror), else exc_text."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return exc_text(exc)


def typed_text(exc: BaseException) -> str:
    """`<type>: <message>`, or just `<type>` when the exception has no message."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
