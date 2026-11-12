"""The wiki: one file per chat in a git repo, with the chats' raw topic labels mapped onto topics
(`_meta/topics.toml` by hand, `_meta/mapping.toml` by spine). From spine.enrich this package
imports submodules only, never `from spine.enrich import ...`: spine.enrich imports spine.sink,
and the wiki sink there imports this package.

Load order: that loop runs through the modules here. Loading spine.enrich completely before any
of them starts (it loads spine.sink, and the wiki sink loads these modules in the order it needs
them) lets every entry point work, `import spine.wiki.chatfile` on its own included."""
import spine.enrich  # noqa: F401  (load order, see above)
