"""Coded messages: a message of the core with a short, stable code (`wiki.edit.changed`) and its
parameters, besides its English text. The core prints or raises it as that text, as before, so
the terminal sees no change. A caller that sets SPINE_MESSAGES=json (the app, for each child
process) gets one more line before the text: MESSAGE_LINE and the code with its parameters as
one line of JSON, which the app reads (parse_line), hides from the shown output and translates.
A reason nested in a message (os_reason, a TOML error) is a parameter and stays English.

A coded message may reach its line inside a longer one (`sink 'x': <the reason>`, a failed chat's
`[i/n] … -> FAILED: <the reason>`): the text that carries it is then a CodedText, which holds
the message besides its words on its way there, and the line that prints it (say) has the JSON
line before it all the same."""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Self

# The prefix of the extra line; the app reads it (spine_app): keep it.
MESSAGE_LINE = "spine-message: "
# The variable that turns the extra lines on, with the value "json"; any other value or none
# leaves the output as it is in the terminal.
MESSAGES_ENV = "SPINE_MESSAGES"

# Code -> English text, with named placeholders only ({name}, never {} or {0}); `{name!r}`
# shows the value as the core's f-strings do (`sink 'x'`), so the terminal sees no change.
CODES: dict[str, str] = {
    # A wiki's working copy is missing (spine.wiki.repo.check_repo, spine check of a wiki with a
    # forge): `spine wiki init` clones or makes it.
    "wiki.no_working_copy": "wiki repo {path} does not exist (run spine wiki init)",
    # A wiki folder or file in another letter case than spine's (spine.wiki.repo.check_case):
    # on a case-insensitive file system git would commit nothing of what lies in it.
    "wiki.case": "'{found}' differs from '{expected}' only in case; rename it",
    # An LLM answer cut off at the output limit (spine.enrich.llm.ask_json); `limit` is " (<n>)"
    # when the client names the max_tokens it sent, else "".
    "enrich.answer_cut": ("output cut off at max_output_tokens{limit}: run spine check --enrich "
                          "(it finds what turns the model's thinking off, or says what is "
                          "left), or raise [enrich] max_output_tokens"),
    # What `spine check --enrich`'s test question found (spine.check._thinking_result): the
    # model answers at once, or it thinks first and neither a way nor a limit helps.
    "check.thinking.direct": "answers directly",
    "check.thinking.forced": "thinks first and no known way turns it off",
    # The last line of `spine delete` and `spine restore` without --yes, after the preview
    # (spine.delete.DELETE_ASK, spine.backup.RESTORE_ASK): the app knows the preview by it.
    "delete.ask": "re-run with --yes to delete",
    "restore.ask": "re-run with --yes to restore",
    # Why a command cannot take a chat (spine.approval_view.chat_error; `spine delete`'s
    # spine.delete.branch_ids_to_delete), after `<command>: `.
    "chat.unknown": "unknown document: {document_id}",
    "chat.deleted": "{document_id} is deleted",
    # Why the home wiki's chat file of a chat as it is now cannot be had
    # (spine.wiki.chatfile.home_chat_file), after `<chat id>: `. `why` is the reason as it is.
    "chat_file.unreadable": "the home wiki's chat file cannot be read ({why})",
    "chat_file.missing": "no chat file in the home wiki yet",
    "chat_file.stale": "the home wiki's chat file is of an older state of the chat",
    # The file is a person's (adopted, or without `author`): never passed on, named once.
    "chat_file.not_spines": ("the home wiki's chat file {path} is not Spine's (a person adopted "
                             "it, or it has no author line): Spine passes it on to no other "
                             "wiki or summary bank"),
    # Why a chat has no summary to write yet (spine.wiki.chatfile.ChatNotRendered, the preview's
    # lines), after `<chat id>: `.
    "chat.no_enrichment": "no enrichment to write",
    "chat.enrichment_stale": "the stored enrichment is not current",
    # What `spine approvals --show` and the app's chat page give for a chat whose item cannot
    # be shown yet (spine.approval_view.preview), a line of its own: what the chat waits for and
    # why; `reason` is coded itself when it can be (chat.no_enrichment, .enrichment_stale,
    # chat_file.*), the app shows it in its language.
    "preview.not_summarized": "(not summarized yet: {document_id}: {reason})",
    "preview.not_in_home": "(not in the home wiki yet: {document_id}: {reason})",
    # What `spine wiki edit` refuses (spine.cli._cmd_wiki_edit), after `wiki: ` (no_home),
    # `wiki edit: <chat id>: ` (changed, empty_body) or `wiki edit: `; not_committed: the file
    # was saved, its commit failed (`why` is git's error as it is).
    # A wiki's settings (spine.wiki.settings): a wiki without _meta/wiki.toml does not run
    # (spine.wiring._prepare_wiki, `spine wiki settings`, `spine check`), after `sink '<name>': `;
    # a wiki that does not accept chats writes none (`spine sync`, once per run); only the
    # maintainer changes the settings (`spine wiki settings`), after `wiki settings: `.
    "wiki.settings_missing": "{path}: no _meta/wiki.toml; run `spine wiki init`",
    # `spine wiki init` writes no settings into a working copy with a file of the format before
    # the page model (spine.wiki.init.old_format_file), after `sink '<name>': `.
    "wiki.old_format": ("{path} holds files of the old format ({file}: a `type` line and no "
                        "`author`); delete the working copy (and the content of the forge's "
                        "repository too, if the wiki should start fresh) and run `spine wiki "
                        "init` again"),
    "wiki.chats_not_accepted": ("this wiki does not accept chats (accepts in _meta/wiki.toml): "
                                "{chats} chat file(s) not written; they are written later only "
                                "by `spine sync --replay` once accepts has chats again"),
    "wiki.not_maintainer": ("only the maintainer {maintainer!r} changes the settings of this "
                            "wiki (you are {author!r})"),
    "wiki.edit.no_home": "no home wiki in spine.toml",
    "wiki.edit.changed": "the chat changed since; its summary was written anew, reload it",
    "wiki.edit.empty_body": "empty body",
    "wiki.edit.unreadable": "cannot read {file}: {why}",
    "wiki.edit.not_written": "cannot write {file}: {why}",
    "wiki.edit.not_committed": ("{file} saved, but not committed (the next run commits it): "
                                "{why}"),
    # What `spine delete` refuses (spine.cli._cmd_delete, spine.delete.refuse_v1_database),
    # after `delete: `.
    "delete.ssot_only_with_sinks": "--ssot-only is only for an instance without sinks",
    "delete.no_sinks": ("no sink is defined; add every sink the chat was synced to in "
                        "spine.toml (or pass --config) so it is deleted there too; an instance "
                        "without sinks deletes with --ssot-only"),
    "delete.v1_database": ("this SSOT still has the V1 append-only trigger; import it into a "
                           "fresh V2 database first"),
    # A backup `spine restore` refuses (spine.backup.RestoreRefused), after `restore failed: `;
    # `restore.unreadable` also for a damaged entry of a backup zip (spine.backup_zip).
    "restore.no_backup": "no backup at {path}",
    "restore.is_database": "{path} is the database {db}",
    "restore.not_sqlite": "{path} is not a SQLite database",
    "restore.unreadable": "cannot read {path}: {why}",
    "restore.integrity": "{path} failed the integrity check: {result}",
    "restore.no_events": "{path} has no events table",
    "restore.v1_database": ("{path}: this SSOT still has the V1 append-only trigger; import it "
                            "into a fresh V2 database first"),
    "restore.in_use": "the database {db} is in use or cannot be opened: {why}; try again",
    # The part wiki chosen without the part db over a database `db` there whose delete list
    # cannot be read (`why`: no SQLite database, malformed) (spine.backup.deleted_ids).
    "restore.no_delete_list": ("the delete list of {db} cannot be read ({why}); restore the part "
                               "db too, or repair the database"),
    # A backup zip open_backup refuses (spine.backup_zip.BackupError): `path` is the zip,
    # `name` an entry of it, `part` one of its parts, `format` the stamp's format and `known`
    # the one Spine reads.
    "restore.not_a_backup": "{path} is no Spine backup (a zip made by spine backup)",
    "restore.unknown_format": ("{path} is a backup of format {format}; this Spine reads "
                               "format {known}"),
    "restore.bad_stamp": "{path} has a broken backup.json, or one that does not match the backup",
    "restore.unsafe_entry": "{path} holds an entry a backup may not hold: {name!r}",
    "restore.no_entry": "{path} has no {name!r} in the part {part}",
    # A part `spine restore --only` names that the backup lacks (spine.backup_run).
    "restore.part_not_in_backup": "the backup has no part {part}",
    # The part config of a backup a restore refuses (spine.backup_config): its spine.toml that
    # the core rejects where it would stand (`why`, the config error as it is).
    "restore.config_invalid": "the backup's spine.toml is no valid config here: {why}",
    # A restore of the part config that failed (`why`, the error as it is) after it had written
    # the files `written` (spine.backup_config.restore_config): they stay, a replaced one with its
    # .before-restore copy; spine.toml, written last, is not among them.
    "restore.config_partial": ("restoring the config failed ({why}); written already: {written}, "
                               "each replaced file's old version kept beside it with "
                               ".before-restore; spine.toml is unchanged"),
    # The part wiki of a backup a restore refuses (spine.backup_wiki): no home wiki to restore
    # into (`why`: a backup.* text below, or why its working copy is no repo top), another git
    # command holding the index of its working copy `repo`, a file `name` it would write or
    # remove that is a link, lies behind one or is no plain file.
    "restore.wiki_target": "the part wiki cannot be restored: {why}",
    "restore.wiki_locked": ("the home wiki {repo} is locked by another git command "
                            "(.git/index.lock); try again when it is done"),
    "restore.wiki_entry": ("restoring the home wiki would write or remove {name!r}, which is a "
                           "link, lies behind one or is no plain file"),
    # A part `spine backup --only` (or `spine restore --only`) names that is none
    # (spine.backup_zip.parse_parts).
    "backup.unknown_part": "unknown part {part!r} (the parts: {parts})",
    # A file the part `part` of a backup would take (`name`, as in the part) that is a key, the
    # database or the archive (spine.backup_config.forbidden_paths).
    "backup.secret_in_part": ("the part {part} would take {name!r}, which is a key, the database "
                              "or the archive; it never goes into a backup"),
    # Why a backup has no part wiki (spine.backup_wiki.backup_home): no home wiki, one whose
    # forge (`name`: its sink) keeps its files, or one without a working copy at `repo`.
    "backup.no_home_wiki": "there is no home wiki (a wiki sink with home = true, or the only one)",
    "backup.home_wiki_forge": "the home wiki {name} has a forge, which keeps its files",
    "backup.home_wiki_missing": "the home wiki {name} has no working copy at {repo}",
    # A home wiki whose working copy holds no file git sees (spine.backup_run.make_backup).
    "backup.home_wiki_empty": "the home wiki {name} has no files yet",
    # A file `name` of the home wiki the part wiki cannot take: no plain file (a nested
    # repository), a name a restore would refuse, or one git could not give as UTF-8.
    "backup.wiki_entry": ("the home wiki's {name!r} cannot go into a backup: it is no plain file, "
                          "or a restore would refuse its name (a : or \\, a .git, not UTF-8)"),
    # A file `name` of the home wiki that is a link or lies behind one: a backup stops and names
    # it (spine.backup_run.make_backup; Entscheidung 5).
    "backup.wiki_link": ("the home wiki's {name!r} is a symbolic link or lies behind one: a "
                         "backup takes no links (replace it with the file, or remove it)"),
    # No config for the part config (spine.backup_run.make_backup): `--only config` stops on
    # it, without --only it is the reason the part is left out.
    "backup.no_config": "there is no spine.toml: none in the current folder, no --config",
    # A backup none of whose chosen parts is there (`why`: each part with its reason): no zip
    # is written (spine.backup_run.make_backup).
    "backup.nothing": "nothing to back up: {why}",
    # The output file `out` of a backup that is a file it reads: `name` (as in the part `part`;
    # for `db` a side file of the database). Writing the zip would replace it.
    "backup.out_is_source": "{out} is {name!r} of the part {part}: the backup would replace it",
    # The database a command that never creates it refuses (spine.cli._refuse_database: stats,
    # docs, export, backup), after `<command> failed: `; and what fails copying it to a backup
    # (`spine backup`), after `backup failed: `.
    "database.missing": "no database at {db}",
    "database.is_output": "{out} is the database {db}",
    "backup.copy_failed": "copying {db} to {out}: {why}",
    # A database a command cannot use (spine.cli._database_message: a folder, or SQLite's reason
    # `why`), and a backup or restore that fails on the OS's or SQLite's error (`why`): whole
    # lines.
    "database.folder": "cannot use the database {db}: is a folder",
    "database.unusable": "cannot use the database {db}: {why}",
    "backup.failed": "backup failed: {why}",
    "restore.failed": "restore failed: {why}",
    # What reading the effective tag list found (spine.enrich.tags.read_effective_tags): the
    # own list ([enrich] tags) that cannot be read or is invalid (the error), the home wiki's
    # _meta/tags.txt that cannot be read or is invalid (the error), a side wiki's (a warning:
    # its tags are left out), a wiki without its working copy (a warning). `why` is the reason
    # as it is (os_reason, the TagListError).
    "tags.own.unreadable": "the [enrich] tag list {file!r} cannot be read ({why})",
    "tags.own.invalid": "the [enrich] tag list is invalid: {why}",
    "tags.sink.unreadable": "sink {name!r}: its tag list {file} cannot be read ({why})",
    "tags.sink.invalid": "sink {name!r}: its tag list {file} is invalid: {why}",
    "tags.side.unreadable": ("sink {name!r}: its tag list {file} cannot be read ({why}); its "
                             "tags are left out"),
    "tags.side.invalid": ("sink {name!r}: its tag list {file} is invalid: {why}; its tags "
                          "are left out"),
    "tags.sink.no_copy": "sink {name!r}: no working copy (run spine wiki init); its tags are "
                         "left out",
    # A sink whose tags filter names tags in no tag list: a warning, the sink runs and filters
    # as written (spine.enrich.tags.stale_tags_warning; spine sync/run under the sink's header,
    # spine check). `name` is the sink, `tags` those tags of its filter, joined by ", ".
    "tags.sink.stale_tags": "sink {name!r}: tags filter names tag(s) in no tag list: {tags}",
    # The home wiki a sink copies from (another wiki, a summary sink) cannot be used
    # (spine.wiring.check_home), after `sink '<name>': `: its working copy is missing, or
    # check_repo's other reason (`why`, as it is).
    "sink.home.no_working_copy": ("the home wiki {home!r}: wiki repo {path} does not exist (run "
                                  "spine wiki init)"),
    "sink.home.unusable": "the home wiki {home!r}: {why}",
    # What is wrong with a spine.toml (spine.config.ConfigError, load_config): the CLI prints it
    # after `config error: `, the app at the settings. `where` is the table as spine.toml names
    # it, ending as the message goes on (`[sinks.x]:`, `[wikis.x]:`, `[enrich]`, `[enrich]:`,
    # `[[sources]] #2:`), `key` a key of it, `keys` and `valid` lists of keys, `number` a
    # table's position (from 1). A value that need not be a string (a forge, a branch, a
    # provider) comes as its repr. `why` and `problem` are the reasons as they are (os_reason,
    # TOML's, a forge's, spine.probe.url_problem's).
    "config.not_found": "config file not found: {path}",
    "config.not_utf8": "{path} is not UTF-8 text",
    "config.unreadable": "cannot read {path}: {why}",
    "config.invalid_toml": "invalid TOML in {path}: {why}",
    "config.unknown_top_keys": "unknown top-level key(s): {keys}; valid: {valid}",
    "config.unknown_keys": "{where} unknown key(s): {keys}; valid: {valid}",
    "config.keys_not_taken": "{where} not taken by provider {provider!r}: {keys}; valid: {valid}",
    "config.no_home": ("path {value!r}: the ~ cannot be expanded (no such user or no home "
                       "folder)"),
    "config.base_url": "{where} {key} {problem} (an address http(s)://host[:port][/path])",
    "config.not_a_string": "{where} {key} must be a non-empty string",
    "config.not_positive_integer": "{where} {key} must be a positive integer",
    "config.not_non_negative_integer": "{where} {key} must be a non-negative integer",
    "config.not_positive_number": "{where} {key} must be a positive number",
    "config.not_positive_seconds": "{where} {key} must be a positive number (seconds)",
    "config.not_a_boolean": "{where} {key} must be a boolean",
    "config.not_a_choice": '{where} {key} must be "{first}" or "{second}"',
    # async_sources: the source of a chat's events (the normalizer's), not a source name.
    "config.not_event_sources": "{where} {key} must be a list of event sources (e.g. claude-code)",
    "config.not_tag_names": "{where} {key} must be a list of tag names",
    "config.two_secret_sources": "{where} {env} or {file}, not both",
    "config.merge_overlap": "{where} merge_overlap must be a number above 0 and at most 1",
    "config.forge_missing": "{where} forge is missing; valid: {valid}",
    "config.unknown_forge": "{where} unknown forge {forge}; valid: {valid}",
    "config.web_url": "{where} {why}",
    "config.not_a_branch": "{where} branch {branch} is not a branch name",
    "config.pr_only": ('{where} mode = "pr_only" needs a wiki connection with a token (token_env '
                       'or token_file in its [wikis.<name>])'),
    # A facts sink (spine.config._parse_facts, config_from_text).
    "config.facts_needs_token": ("{where} provider 'facts' needs a wiki connection with a token "
                                 "(token_env or token_file in its [wikis.<name>]): Spine pushes "
                                 "the facts you confirm directly"),
    "config.facts_manual": ('{where} provider \'facts\' takes no approval = "manual" (you confirm '
                            "or reject each of its proposals)"),
    "config.facts_needs_enrich": ("[sinks.{name}]: provider 'facts' needs [enrich] (its facts "
                                  "come from the chats' enrichment)"),
    "config.forge_keys_unused": "{where} {keys} not used without a wiki connection (wiki)",
    # A name of a sink or a connection outside spine.config.NAME: `kind` is "sink", "wiki" or
    # "hindsight".
    "config.bad_name": ("{kind} name {name!r}: a lowercase letter, then up to 39 lowercase "
                        "letters, digits or '_'"),
    # `key` is sinks, wikis or hindsight.
    "config.sinks_not_tables": "{key} must hold one table per name ([{key}.<name>])",
    "config.connection_keys": ("{where} unknown key(s): {keys}; valid: {valid} (what a sink does "
                               "with it belongs in its [sinks.<name>])"),
    # The `wiki` or `hindsight` (`kind`) of the sink `sink` names no connection `connection`.
    "config.unknown_connection": ("[sinks.{sink}]: {kind} {connection!r} is no connection in "
                                  "spine.toml"),
    "config.sink_without_provider": "[sinks.{name}] needs a provider; valid: {valid}",
    "config.unknown_provider": "{where} unknown provider {provider}; valid: {valid}",
    "config.wiki_without_repo": "{where} provider 'wiki' needs repo",
    "config.sink_without_keys": "{where} provider {provider!r} needs {keys}",
    "config.unknown_source": "{where} async_sources unknown source {source!r}; valid: {valid}",
    "config.format_not_source": ("{where} async_sources unknown source {source!r} (a format; its "
                                 "chats have the source {chat_source!r}); valid: {valid}"),
    "config.untagged_without_tags": "{where} include_untagged needs a tags filter (tags)",
    "config.enrich_not_table": "[enrich] must be a table",
    "config.extra_body_not_table": "[enrich] extra_body must be a table",
    "config.enrich_strict_not_table": "[enrich] strict must be a table",
    # A sampling parameter out of its range (spine.config.SAMPLING_RANGES): from `low` (allowed)
    # or above `low` (not allowed) up to `high`.
    "config.number_from_to": "{where} {key} must be a number from {low} to {high}",
    # An integer out of its range ([app] port, enrich_batch, summary_versions:
    # spine_app.app_table); the same code and words as in Thalamus.
    "config.integer_from_to": "{where} {key} must be an integer from {low} to {high}",
    "config.number_above_to": "{where} {key} must be a number above {low} and at most {high}",
    "config.split_budget": ("[enrich] max_input_tokens * chars_per_token must be at least 1 "
                            "character and finite"),
    "config.archive_not_table": "[archive] must be a table",
    "config.archive_level": "[archive] level must be an integer from 0 to 9",
    "config.archive_ignore": ("[archive] ignore must be a list of file or folder names (globs "
                              "such as \"*.tmp\")"),
    "config.archive_ignore_entry": ("[archive] ignore: {entry!r} is no file or folder name "
                                    "(empty, or with / or \\)"),
    "config.same_repo": ("[sinks.{name}]: same repo as {other!r}; every wiki needs a repo of "
                         "its own"),
    "config.same_branch": ("[sinks.{name}]: same forge branch as {other!r} ({web_url} "
                           "{branch}); every wiki needs a branch of its own"),
    "config.no_home_wiki": ("wiki sinks {names}: set home = true on exactly one (the home wiki, "
                            "the home of the summaries)"),
    "config.two_homes": ("[sinks.{name}]: home = true on more than one wiki sink (already "
                         "{other!r})"),
    "config.only_wiki_not_home": ("[sinks.{name}]: the only wiki sink is the home wiki; drop "
                                  "home = false"),
    "config.summary_without_wiki": ('[sinks.{name}]: content = "summary" needs a wiki sink '
                                    '(its summaries are the chat files of the home wiki)'),
    "config.wiki_without_tags": ("[sinks.{name}]: the home wiki {home!r} takes only the tags "
                                 "{tags}; give this wiki a tags filter within them"),
    "config.sink_without_tags": ("[sinks.{name}]: the home wiki {home!r} takes only the tags "
                                 "{tags}; give this sink a tags filter within them"),
    "config.tags_not_home": ("[sinks.{name}]: tags {outside} not in the home wiki {home!r} "
                             "(tags {tags})"),
    "config.untagged_not_home": ("[sinks.{name}]: include_untagged needs include_untagged on "
                                 "the home wiki {home!r} too"),
    "config.db_not_string": "`db` must be a non-empty string",
    "config.author_not_string": "`author` must be a non-empty string",
    "config.author_ident": ("`author` must hold no control characters (line breaks) or angle "
                            "brackets: git would drop them from a commit's author; an email "
                            "goes into author_email"),
    "config.author_email_invalid": ("`author_email` must be a non-empty string without control "
                                    "characters (line breaks) or angle brackets"),
    "config.sources_not_array": "sources must be an array of tables ([[sources]])",
    "config.sources_incomplete": "[[sources]] #{number} needs both `path` and `format`",
    "config.sources_path": "[[sources]] #{number}: `path` must be a non-empty string",
    "config.sources_format": "[[sources]] #{number}: `format` must be a string",
    "config.unknown_format": "[[sources]] #{number} unknown format {format!r}; valid: {valid}",
    "config.source_name": ("[[sources]] #{number}: name {name!r}: a lowercase letter, then up "
                           "to 39 lowercase letters, digits, _ or -"),
    # The fetch keys of a [[sources]] entry (spine.config._parse_fetch); `formats` are those
    # whose normalizer can fetch.
    "config.source_no_fetch": ("[[sources]] #{number}: format {format!r} fetches nothing; `url`, "
                               "api_key_env, api_key_file and timeout are for {formats}"),
    "config.source_fetch_needs_url": "[[sources]] #{number}: {key} needs `url`",
    "config.source_url_needs_key": ("[[sources]] #{number}: `url` needs api_key_env or "
                                    "api_key_file"),
    "config.source_name_taken": ("[[sources]] #{number}: name {name!r} is taken by [[sources]] "
                                 "#{other}; give each source of one format its own `name`"),
    "config.summary_bank_shared": ('[sinks.{name}]: same bank as {other!r}; a sink with '
                                   'content = "summary" needs a bank of its own'),
    "config.manual_bank_shared": ('[sinks.{name}]: same bank as {other!r}; a sink with '
                                  'approval = "manual" needs a bank of its own'),
    "config.author_needed": ('[sinks.{name}]: with_author = true needs a top-level author = '
                             '"..." in spine.toml'),
    # A wiki's chat files carry `author: "spine:<author>"`, a facts sink commits as the author
    # (spine.config.config_from_text); `why` is spine.wiki.authors.name_problem's.
    "config.author_missing": ('[sinks.{name}]: provider {provider!r} needs a top-level author = '
                              '"..." in spine.toml: chat files and commits carry the name'),
    "config.author_invalid": ('`author` {author!r} cannot name the chat files '
                              '(author: "spine:{author}"): {why}'),
    "config.with_author_wiki": ('{where} with_author is not taken by a wiki: its chat files '
                                "always carry spine.toml's author"),
    # Whether this instance writes a wiki's topic pages is the wiki's _meta/wiki.toml now
    # (spine.config._parse_sink).
    "config.maintain_pages": ("{where} maintain_pages is not taken any more: remove the line "
                              "from spine.toml (a `maintain_pages = false` the app wrote for "
                              "the home wiki needs nothing else); the wiki's _meta/wiki.toml "
                              "says whether topic pages are built and by whom (spine wiki "
                              "settings --sink {name} --pages yes|no)"),
    "config.app_not_table": "[app] must be a table",
    "config.unknown_language": ("{where} language {language!r} is no language pack; "
                                "available: {valid}"),
    "config.invalid_language": "{where} language pack {language!r} cannot be used: {why}",
}


@dataclass(frozen=True)
class Message:
    """A coded message: its code (a key of CODES) and its parameters. A value that is no str is
    turned into one, so the text and the JSON line carry the same thing."""
    code: str
    params: dict[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "params", {key: str(value) for key, value in self.params.items()})

    @property
    def text(self) -> str:
        """The English text: the code's text with the parameters filled in. A value's braces
        stay as they are (format_map does not format what it fills in)."""
        return CODES[self.code].format_map(self.params)

    def json_line(self) -> str:
        """MESSAGE_LINE and `{"code": …, "params": {…}}` as compact JSON, non-ASCII kept."""
        return MESSAGE_LINE + json.dumps({"code": self.code, "params": self.params},
                                         ensure_ascii=False, separators=(",", ":"))


class CodedError(Exception):
    """An error whose text is a coded message: str() is the English text, `message` the code
    and its parameters. `code` is positional-only, so a parameter may be named `code` too."""

    def __init__(self, code: str, /, **params) -> None:
        self.message = Message(code, params)
        super().__init__(self.message.text)


class CodedText(str):
    """A text that holds coded messages besides its words (`messages`): a longer text built
    around a coded one (`sink 'x': <the reason>`), on its way to the line that prints it (say).
    Only the object itself holds them: str(), an f-string or a method of str gives a plain str,
    so a place that builds a longer text from it builds a CodedText again (coded). A forgotten
    `coded` loses the code silently (the text is the same), so every path from a code to the
    line that prints it has one end-to-end CLI test with SPINE_MESSAGES=json that asserts its
    JSON line before that line."""
    messages: tuple[Message, ...]

    def __new__(cls, text: str = "", messages: tuple[Message, ...] = ()) -> Self:
        self = super().__new__(cls, text)
        self.messages = tuple(messages)
        return self


def messages_of(*sources: object) -> tuple[Message, ...]:
    """The coded messages `sources` hold, in their order, each once: a Message itself, a
    CodedText's, and a CodedError's with those of the exceptions it was raised from (`raise …
    from`: __cause__ only; an exception merely raised while handling another holds nothing of
    it). Anything else holds none."""
    found: list[Message] = []
    for source in sources:
        for message in _held(source):
            if message not in found:
                found.append(message)
    return tuple(found)


def _held(source: object) -> Iterator[Message]:
    """The messages of one source of messages_of, its chain of exceptions followed once."""
    if isinstance(source, Message):
        yield source
    elif isinstance(source, CodedText):
        yield from source.messages
    elif isinstance(source, BaseException):
        seen: set[int] = set()
        exc: BaseException | None = source
        while exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            if isinstance(exc, CodedError):
                yield exc.message
            exc = exc.__cause__


def coded_text(message: Message) -> CodedText:
    """The English text of `message`, holding it: a line or a longer text made of it (coded)
    gets its JSON line where it is printed (say)."""
    return CodedText(message.text, (message,))


def coded(text: str, *sources: object) -> str:
    """`text` holding the coded messages of `sources` (messages_of): a CodedText, or `text`
    itself when they hold none."""
    held = messages_of(*sources)
    return CodedText(text, held) if held else text


def say(line: str) -> None:
    """Print `line`: with SPINE_MESSAGES=json the JSON line of each coded message it holds (a
    CodedText's) first, then always the line itself, each flushed. Without them, or without the
    variable, that is `print(line)`."""
    if os.environ.get(MESSAGES_ENV) == "json":
        for message in messages_of(line):
            print(message.json_line(), flush=True)
    print(line, flush=True)


def record_messages(details: dict) -> dict:
    """A flat copy of a run's `details` for its run record, with the key "messages": each text
    in its values (in dicts, lists and tuples, at any depth) that holds coded messages (a
    CodedText) -> those messages as `[{"code": …, "params": {…}}, …]`. JSON keeps the text of a
    CodedText but not its messages, so the record keeps them here (recorded_text gives them
    back). Without such a text the key is left out."""
    found: dict[str, list[dict]] = {}
    _record(details, found)
    return {**details, "messages": found} if found else dict(details)


def _record(value: object, found: dict[str, list[dict]]) -> None:
    """Put the messages of each CodedText in `value` (record_messages) into `found`."""
    if isinstance(value, CodedText):
        if value.messages:
            found[str(value)] = [{"code": m.code, "params": dict(m.params)}
                                 for m in value.messages]
    elif isinstance(value, dict):
        for item in value.values():
            _record(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _record(item, found)


def recorded_text(text: str, records: object) -> str:
    """`text` of a run record with the coded messages it held (its "messages", record_messages)
    back: a CodedText when `records` is a dict that gives `text` a non-empty list of
    `{"code": str, "params": {str: str}}`; `text` itself for anything else (an older record
    without them, one broken by hand). Never raises."""
    if not isinstance(records, dict):
        return text
    entries = records.get(text)
    if not isinstance(entries, list) or not entries:
        return text
    held: list[Message] = []
    for entry in entries:
        if not isinstance(entry, dict):
            return text
        code, params = entry.get("code"), entry.get("params")
        if not isinstance(code, str) or not isinstance(params, dict):
            return text
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in params.items()):
            return text
        held.append(Message(code, params))
    return CodedText(text, tuple(held))


def emit(message: Message) -> None:
    """Print a coded message to stdout: with SPINE_MESSAGES=json its JSON line first, then always
    its text, each flushed (say)."""
    say(coded_text(message))


def parse_line(line: str) -> Message | None:
    """The message of a line that json_line wrote, or None for any other line: no MESSAGE_LINE
    at its start, broken JSON, no str code, or params that are no object of str values."""
    if not line.startswith(MESSAGE_LINE):
        return None
    try:
        data = json.loads(line[len(MESSAGE_LINE):])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    code, params = data.get("code"), data.get("params")
    if not isinstance(code, str) or not isinstance(params, dict):
        return None
    if not all(isinstance(value, str) for value in params.values()):
        return None
    return Message(code, params)
