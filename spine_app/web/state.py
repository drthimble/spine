"""What the routes of one app share: its instance, the Runner of its jobs, the secret and the
cookie of this start, how it quits and what day it is. create_app keeps one AppState in
`app.extensions`; a route reads it through app_state(), so the routes are plain functions of
their modules, not closures of a factory."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import flask

from spine_app.actions import Runner
from spine_app.instance import Instance
from spine_app.update_prepare import Update

EXTENSION = "spine_app"         # the key of the AppState in app.extensions


@dataclass(frozen=True)
class AppState:
    instance: Instance
    runner: Runner                  # runs the app's jobs, one at a time
    update: Update                  # prepares an update of Dr.Thimble, one at a time
    secret: str                     # the app's secret: the start URL's key
    token: str                      # the cookie's value for this start of the app
    cookie: str                     # the cookie's name (cookie_name)
    shutdown: Callable[[], None]    # runs once the page of POST /quit has gone out
    today: Callable[[], date]       # dates the overview

    @property
    def config_path(self) -> Path:
        return self.instance.config_path


def app_state() -> AppState:
    """The AppState of the app that handles the current request."""
    return flask.current_app.extensions[EXTENSION]
