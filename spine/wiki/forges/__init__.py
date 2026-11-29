"""The known forges, one file each (forgejo.py, gitlab.py, github.py); what they share is in
spine/wiki/forge.py. Everything that differs between forges hangs on the forge's class: NAME (its
name on the pages), ANCHORS (the name of its anchor rule in wiki-schema.toml, as Thalamus reads it),
slug, PULL_TERM (what it calls a pull request), parse_web_url, the links and the API. Adding a
forge: one file here and one entry in FORGES (and the anchor rule in Thalamus' thalamus/forges/)."""
from __future__ import annotations

from spine.wiki.forge import RestForge
from spine.wiki.forges.forgejo import ForgejoForge
from spine.wiki.forges.github import GitHubForge
from spine.wiki.forges.gitlab import GitLabForge

# A wiki connection's `forge` names the entry. Each entry is a class with a static parse_web_url,
# which config uses to check web_url; the order is the one of the app's forms.
FORGES: dict[str, type[RestForge]] = {"forgejo": ForgejoForge, "gitlab": GitLabForge,
                                     "github": GitHubForge}
