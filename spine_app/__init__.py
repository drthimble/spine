"""spine_app: the local web app on top of the spine core, in the same repository and the same
distribution (the `app` extra brings Flask, waitress and tomlkit; the entry point is
`spine-app`).

The core (`spine/`) stays standard-library only and knows nothing of the app. The app is layered:

- `queries` (reading the SSOT and spine.toml), `actions` (acting, by running `spine …` as a child
  process), `app_table` (the app's own [app] table) and `config_edit` (writing spine.toml and the
  secrets, with tomlkit) return plain data and know nothing of Flask or HTML; `home_wiki` and
  `thinking` build on `actions` and `config_edit`;
- `instance` finds or creates the instance folder: spine.toml, spine.db, secrets/, logs/,
  app.json;
- `web` is only routes and templates on top of those layers. A later MCP server or JSON endpoint
  is a second layer on the same ones;
- `launcher` starts the app: the port, a running instance, the browser, quitting.
- `companions` finds the companion apps, Thalamus and Colliculus, next to the app and starts, asks
  and stops them, by the calls of their CLI (`thalamus app …`, `colli app …`).

Only `web` imports Flask at module level, and only `config_edit` and its `toml_file` import
tomlkit (and with them what imports `config_edit`: `home_wiki`, `thinking`, `web`); `launcher` imports Flask, waitress
and those modules within its functions. Every other module, and `launcher` itself, imports
without the extra.
"""
