"""The tests that check what Windows has not, or has in another form, each with the reason: they are
skipped there (tests/conftest.py). A name without [parameters] stands for all of them."""

_BY_REASON = {
    "a ~name always has a home folder on Windows": [
        "test_app_instance.py::test_a_config_whose_tilde_cannot_be_expanded_is_refused",
        "test_app_settings_processing.py::test_model_change_strips_the_ways_of_the_own_list",
        "test_app_settings_web.py::test_a_path_whose_tilde_cannot_be_expanded_counts_as_missing",
        "test_app_settings_web.py::test_another_folder_whose_tilde_cannot_be_expanded_is_refused",
        "test_cli.py::test_a_tilde_that_cannot_be_expanded_is_a_config_error",
        "test_config.py::test_a_tilde_that_cannot_be_expanded_is_a_config_error",
        "test_config_messages.py::test_config_messages_unchanged[no_home]",
    ],
    "POSIX file modes": [
        "test_app_settings_sources.py::test_openwebui_add_with_url_and_key",
        "test_app_update_data.py::test_a_file_that_cannot_be_read_stops_the_backup_and_is_named",
        "test_app_update_data.py::test_a_folder_copied_in_part_is_taken_back",
        "test_app_update_data.py::test_a_folder_that_may_not_be_written_comes_back",
        "test_app_update_data.py::test_the_backup_is_the_users_alone",
        "test_app_update_prepare.py::test_the_updates_are_the_users_alone",
        "test_archive.py::test_keep_latest_failure_leaves_source_and_no_temp",
        "test_archive.py::test_unreadable_source_file_is_reported_and_others_go_on",
        "test_archive.py::test_unreadable_subfolder_is_reported_and_others_go_on",
        "test_backup.py::test_restore_keeps_the_mode_of_the_database",
        "test_backup_run.py::test_cli_backup_writes_all_three_parts",
        "test_export.py::test_a_first_dump_gets_the_mode_of_the_umask",
        "test_export.py::test_export_keeps_the_mode_of_an_earlier_dump",
        "test_fsio.py::test_umask_reads_without_changing_it",
        "test_wiki_repo.py::test_write_file_keeps_the_mode_of_the_file",
    ],
    "compares absolute POSIX paths": [
        "test_backup.py::test_backup_without_database_config_and_wiki_has_nothing_to_back_up",
        "test_cli.py::test_check_flags_select_the_parts",
        "test_app_settings_sources.py::test_archive_card_edits_the_ignore_line",
        "test_app_settings_sources.py::test_claude_config_dir_moves_the_suggestion",
        "test_app_settings_web.py::test_sources_renders_in_english",
        "test_cli.py::test_export_into_a_folder_is_an_error[/]",
        "test_config.py::test_a_source_path_is_anchored_like_every_path_of_the_config",
        "test_config.py::test_absolute_and_tilde_db_not_reanchored",
        "test_config.py::test_archive_level_is_read",
        "test_config.py::test_enrich_block_reads_every_key",
        "test_config.py::test_enrich_thinking_off_is_anchored_like_prompt",
        "test_config.py::test_load_full_config",
        "test_config.py::test_wiki_forge_keys_parse",
        "test_config.py::test_wiki_sink_parses_repo_and_rules",
    ],
    "Windows words this error of the system in another way": [
        "test_cli.py::test_check_of_the_tag_lists_names_the_codes",
        "test_cli_enrich.py::test_enrich_with_broken_topics_toml_is_rc2_before_any_call",
        "test_cli_wiki.py::test_wiki_init_names_the_repo_when_its_folder_cannot_be_made",
        "test_app_backup.py::test_backup_refusals_render_in_english",
        "test_cli.py::test_a_db_below_a_file_is_one_line",
        "test_cli.py::test_an_export_zip_that_cannot_be_removed_is_named_but_rc_stays_0",
        "test_cli.py::test_export_to_a_symlink_loop_is_one_line",
        "test_ingest_claude_chat.py::test_unremovable_export_zip_is_reported_not_rejected",
        "test_wiki_chatfile.py::test_scan_never_returns_a_label_that_is_no_topic_path",
        "test_wiki_forge.py::test_read_token_from_env_and_file",
        "test_wiki_topics.py::test_unreadable_topics_or_mapping_file_is_a_topics_file_error",
    ],
    "no such file name on Windows": [
        "test_backup_config.py::test_config_files_names_a_file_a_backup_cannot_hold_without_taking_it",
        "test_backup_wiki.py::test_wiki_files_refuses_a_name_a_restore_would_refuse",
        "test_backup_zip.py::test_open_backup_refuses_a_name_outside_its_part",
        "test_wiki_sources.py::"
        "test_a_topic_page_whose_name_another_system_cannot_hold_is_no_page_of_its_topic",
        "test_wiki_versions.py::test_a_path_is_no_glob",
    ],
    "no named pipe in a folder on Windows": [
        "test_app_update_data.py::test_a_pipe_in_a_folder_does_not_stop_the_backup",
    ],
    "no time.tzset on Windows": [
        "test_app_i18n.py::test_local_time_de",
        "test_app_i18n.py::test_local_time_en",
        "test_app_i18n.py::test_local_time_is_in_local_time",
    ],
    "Windows does not replace a file another connection has open": [
        "test_backup.py::test_restore_while_a_reader_blocks_the_checkpoint",
        "test_backup.py::test_restore_with_uncheckpointed_wal",
    ],
    "folders cannot be fsynced on Windows": [
        "test_archive.py::test_keep_fsyncs_the_folder_after_the_rename",
    ],
    "Python's launcher of a virtual environment has a pid of its own": [
        "test_app_instance.py::test_lock_of_a_crashed_holder_is_free",
        "test_app_launcher.py::test_simultaneous_starts_make_one_server",
    ],
    "patches os.lstat for a path that Windows is asked about in its long form": [
        "test_archive.py::test_source_gone_after_its_folder_was_listed_is_skipped",
    ],
    "the fake Thalamus is a .cmd file there, whose child outlives it when it is killed": [
        "test_app_companions.py::test_start_gives_up_after_the_timeout",
        "test_app_web.py::test_thalamus_route_goes_to_the_card[no_answer]",
        "test_app_web.py::test_two_apps_that_do_not_answer_cost_one_timeout",
    ],
}
POSIX_ONLY = {name: reason for reason, names in _BY_REASON.items() for name in names}
