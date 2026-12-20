# Changelog

What changed in each release of Spine. A release counts major.feature.bugfix on its own, apart
from Thalamus's (see [Versions](https://github.com/drthimble/drthimble/blob/main/docs/versions.md)
in Dr.Thimble's docs); each entry says which Thalamus it works with.

## Unreleased (planned 2.1.0)

Works with Thalamus 2.1.x: it writes wikis in the wiki format `base = 2`, which Thalamus 2.0
does not read.

- The wiki format is `base = 2` (`[frontmatter]` and `[kinds.*]` in `wiki-schema.toml`, the
  `author` line of each page); the next wiki run writes it into every wiki Spine keeps.

## 2.0.0 (unreleased)

The first public release. Works with Thalamus 2.0.x: it writes wikis in the wiki format
`base = 1`, and both read the same connection blocks `[wikis.*]` and `[hindsight.*]`.

The package is called `drthimble-spine` (PyPI has another project called `spine`); the
commands `spine` and `spine-app` and the import name `spine` are the same as before.

- Chats from ChatGPT, claude.ai, Claude Code, Perplexity, Hermes and OpenWebUI collected into one
  append-only SQLite log, the SSOT.
- Sinks: Hindsight banks and git wikis (local, Forgejo, GitLab, GitHub); a replay rebuilds a
  sink from the log.
- The optional LLM enrichment: title, tags, topics and a summary per chat; tags route chats to
  sinks, wikis are built from the summaries.
- The local app `spine-app`, in English and German: setup through forms, updates, approvals,
  chats; it can start Thalamus.

V1, the tag `v1`, was the version before.
