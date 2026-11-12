"""The wiki: one file per chat in a git repo, with the chats' raw topic labels mapped onto topics
(`_meta/topics.toml` by hand, `_meta/mapping.toml` by spine). From spine.enrich this package
imports submodules only, never `from spine.enrich import ...`: spine.enrich imports spine.sink,
and the wiki sink there imports this package."""
