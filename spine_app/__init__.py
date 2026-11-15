# spine_app/__init__.py
"""spine_app: the local web app on top of the spine core, in the same repository and the same
distribution (the `app` extra brings Flask, waitress and tomlkit; the entry point is
`spine-app`).

The core (`spine/`) stays standard-library only and knows nothing of the app. The app is layered:

- `queries` (reading), `actions` (acting, by running `spine …` as a child process) and `settings`
  (the app's configuration) return plain data and know nothing of Flask or HTML; on Windows
  `actions` puts its children into a Job Object (`winjob`, ctypes), so that they end with the app;
- `instance` finds or creates the instance folder: spine.toml, spine.db, secrets/, logs/,
  app.json;
- `web` is only routes and templates on top of those layers. A later MCP server or JSON endpoint
  is a second layer on the same ones;
- `launcher` starts the app: the port, a running instance, the browser, quitting.

Only `web` imports Flask at module level; `launcher` imports Flask and waitress within its
functions. Every other module, and `launcher` itself, imports without the extra.
"""
