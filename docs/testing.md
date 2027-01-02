# Tests: which feature is tested where

Every feature has three kinds of tests, written in the same pull request as the feature:

1. **Edge cases:** wrong, missing, misspelt or contradictory input, and what the code does then.
2. **Whole app:** the feature together with everything around it. `tests/integration` starts the app
   as the server does, with stand-ins only for the SEC's site, the model's text and the embedding
   model. `tests/browser` uses the pages in a real browser on a laptop, a small laptop and a phone.
3. **As a visitor:** questions as people type them, asked on the running site before a release
   (`scripts/user_tests.py`; the groups below are the groups of that script).

| Tests | Command | When |
|---|---|---|
| Unit and whole app | `uv run pytest` | before each push, and on each pull request |
| Browser | `uv run --group browser pytest tests/browser` (needs Chrome) | on each pull request |
| As a visitor | `uv run python scripts/user_tests.py --url <site>` | on your own computer before a pull request (below), on staging before a release |

A pull request that fails is not deployed: the deployment starts only after these checks pass on `main`.

`tests/unit/test_feature_list.py` compares this page with the code. It fails when a module, an address of
the site, an MCP tool, a reason for not answering, a control of the chat page or a group of user tests is
not listed or not tested, and when a test named here no longer exists. The checks also fail when the tests
run less than 95% of the code.

## The site on your own computer, before a pull request

Docker starts the same containers as the server (`deploy/hai-lab/compose.local.yml`), with the code of the working folder.
Questions about SEC data need a contact address, which the SEC requires. Write it once into `deploy/hai-lab/finsight.env`, a file that git ignores:
`FINSIGHT_SEC_EDGAR_USER_AGENT=Your Name you@example.com`

```bash
cd deploy/hai-lab
docker compose -f compose.yml -f compose.local.yml up -d --build --wait llama qdrant finsight
cd ../..
uv run python scripts/user_tests.py               # all questions
uv run python scripts/user_tests.py --only text   # one group, and the checks around it
```

The laptop, staging and the live site share the code, the model and the standard library of reports. The companies that visitors added differ,
so the test first adds the reports it needs. Its first line names the version, the commit, the model and the number of reports of the site.

With an NVIDIA card, add `-f compose.gpu.yml` after `compose.local.yml`: the same model then runs on the card. The first start downloads the model (3 GB).
Stop it with `docker compose -f compose.yml -f compose.local.yml down` in the same folder; the model is kept.

This does not replace the test on staging before a release. The speed, the memory and the addresses of the server differ, and a card can choose another word where two are equally likely.

## Features of the site

| Feature | Serves | Code | Edge cases | Whole app | As a visitor |
|---|---|---|---|---|---|
| Ask about a figure, with its source | R1 | `service.py` `schemas.py` `prompts.py` `llm.py` `POST /ask` `POST /ask/stream` | `unit/test_service.py` `unit/test_llm.py` `unit/test_prompts.py` | `test_a_figure_is_read_from_the_report_and_compared_with_the_sec` `test_an_answer_shows_its_check_its_source_and_how_it_was_made` `test_the_source_shows_the_row_of_the_figure_as_a_table` | user:phrasing user:figure |
| Numbers that are not in the source are never shown, and have the unit of the source | R1 | `checks/guardrails.py` `checks/units.py` | `unit/checks/test_guardrails.py` `unit/checks/test_units.py` | `test_a_count_is_shown_without_the_dollars_the_model_made_up` `test_a_right_figure_of_a_part_is_shown_as_the_report_prints_it` `test_a_figure_with_the_wrong_source_is_checked_where_it_is_printed` `test_an_answer_that_fails_a_check_is_withheld` `test_a_wrong_figure_is_withheld` | user:trap |
| "Why" and "what" questions are searched as text and answered in words | R1 | `rag/query.py` `prompts.py` `service.py` `checks/guardrails.py` | `unit/rag/test_query.py` `unit/rag/test_retriever.py` `test_a_question_for_words_gets_the_prompt_for_text` `test_an_explanation_with_two_sources_in_one_bracket_is_shown` `test_a_figure_that_no_source_holds_is_blocked_in_an_explanation_too` | `test_a_question_that_asks_why_is_answered_in_words` | user:text |
| Figures of another year or row of a table | R1 | `checks/tables.py` | `unit/checks/test_tables.py` | `test_a_payment_of_a_later_year_is_not_shown_as_the_debt_of_the_year` `test_a_figure_from_another_column_or_row_of_the_table_is_withheld` `test_a_figure_without_its_year_is_checked_against_the_question` `test_a_missing_report_is_named_at_once_and_an_old_figure_never_shown` `test_a_missing_report_can_be_added_from_the_answer` `test_the_right_cell_of_the_table_is_shown` `test_a_figure_of_another_year_in_the_table_is_withheld_and_says_why` | user:trap |
| A figure is read from its table by code, and rows with one name are told apart | R1, R4 | `rag/table_cell.py` | `unit/rag/test_table_cell.py` `test_where_the_table_names_no_unit_the_model_is_asked_and_compared` `test_a_standard_item_is_read_only_when_the_sec_has_the_same_figure` `test_a_longer_name_is_the_item_only_when_the_rest_says_nothing` `test_a_table_of_the_notes_is_left_to_the_model` `test_a_figure_of_a_table_gets_a_unit_only_when_it_is_certain` `test_net_sales_beside_a_larger_total` `test_the_whole_company_and_its_parts_side_by_side` | `test_a_figure_is_read_from_its_table_without_the_model` `test_rows_with_one_name_and_other_figures_are_asked_about` `test_a_figure_read_from_its_table_says_how_it_was_made` `test_net_sales_are_not_the_total_with_membership_fees` `test_the_margin_of_a_division_is_not_given_for_the_company` | user:table |
| Names and years that no report can answer are told at once | R4 | `checks/mentions.py` `sec/asked.py` | `unit/checks/test_mentions.py` `test_the_result_of_a_year_to_come` `test_a_name_that_is_not_in_the_report_needs_no_model` | `test_a_hopeless_question_is_answered_at_once_with_the_reason` `test_a_hopeless_question_says_why_and_offers_what_can_be_asked` | user:part user:trap |
| Calculator | R1 | `checks/calculator.py` | `unit/checks/test_calculator.py` | `test_a_calculation_shows_its_inputs_and_marks_them_in_the_source` `test_depreciation_is_not_subtracted_twice` | user:calculation |
| What an explanation says about the whole company, against SEC data; the same part named for a rise and a fall; a change without a reason | R1, R2 | `sec/explanation_check.py` | `unit/sec/test_explanation_check.py` | `test_an_explanation_about_one_division_is_not_shown_for_the_company` `test_the_reasons_of_one_division_are_not_given_for_the_company` `test_an_explanation_is_shown_without_the_comparison_when_the_sec_is_down` | user:text |
| Comparison with the SEC's data, and the three labels | R1 | `sec/xbrl_check.py` `sec/totals.py` `sec/facts.py` `sec/asked.py` `sec/edgar.py` | `unit/sec/test_xbrl_check.py` `unit/sec/test_totals.py` `unit/sec/test_asked.py` `unit/sec/test_edgar.py` | `test_answers_go_on_when_the_sec_is_down_and_say_so` `test_a_wrong_figure_of_the_model_is_never_shown_as_the_answer` `test_the_total_is_not_shown_for_a_part_with_a_name_of_its_own` | user:phrasing user:trap |
| Fiscal years, and answers for another year than asked | R1 | `sec/fiscal.py` `sec/years.py` | `unit/sec/test_fiscal.py` `unit/sec/test_years.py` | `test_an_answer_that_fails_a_check_is_withheld` | user:figure user:trap |
| Standard figures of one or several years from SEC data | R1, R3, R4 | `sec/series.py` | `unit/sec/test_series.py` | `test_a_standard_figure_of_one_year_needs_no_model` `test_filed_figures_need_no_model` `test_a_standard_figure_of_one_year_comes_at_once_with_its_report` `test_several_years_come_as_a_table_with_links_to_the_reports` | user:figure user:calculation |
| Ratios, growth and averages from SEC data | R1, R3 | `sec/formulas.py` `sec/ratios.py` | `unit/sec/test_formulas.py` `unit/sec/test_ratios.py` `test_both_free_cash_flows_count` | `test_filed_figures_need_no_model` `test_the_companys_own_free_cash_flow_is_shown_with_its_passage` `test_the_companys_own_free_cash_flow_stands_under_the_calculated_one` | user:ratio user:calculation |
| Segments, products and regions from the report's tags | R1 | `sec/parts.py` `sec/inline.py` | `unit/sec/test_parts.py` `unit/sec/test_inline.py` | `test_filed_figures_need_no_model` `test_a_report_is_downloaded_once_also_across_a_restart` `test_two_figures_for_one_name_say_what_each_one_is` | user:part |
| Misspelt words, and choices when a question is unclear | R4 | `rag/normalize.py` | `unit/rag/test_normalize.py` | `test_a_correct_word_of_the_question_is_not_changed` `test_a_margin_with_its_own_name_is_searched_in_the_report` `test_average_shares_of_one_year_are_one_figure` `test_why_a_question_is_not_answered` `test_a_choice_is_asked_with_one_click` | user:misspelt user:odd |
| After no answer: the passages that were read, and a question that has an answer | R1, R4 | `service.py` `sec/asked.py` | `test_a_question_that_can_be_answered_is_offered` `test_an_answer_without_a_source_is_written_again_next_time` `test_pasted_text_is_not_shown_again` | `test_without_an_answer_the_passages_and_a_question_that_works_are_given` `test_a_part_over_several_years_leads_to_the_question_for_one_year` `test_without_the_sec_no_other_question_is_offered` `test_the_passages_can_be_read_when_no_answer_is_shown` | user:trap |
| Links that open the report itself on sec.gov | R1 | `sec/documents.py` `sec/edgar.py` | `unit/sec/test_documents.py` `test_every_10k_is_listed_the_newest_first_across_the_pages` | `test_a_link_opens_the_report_itself` `test_without_the_list_of_filings_the_links_go_to_the_folder` `test_a_source_links_to_its_report` | user:site |
| A company that the library does not have is found in the SEC's list | R3, R4 | `rag/directory.py` | `unit/rag/test_directory.py` `test_the_misspelt_rest_of_a_name_is_corrected` `test_without_the_secs_list_an_unknown_company_is_declined_as_before` | `test_a_misspelt_company_is_suggested_added_and_asked_about` `test_several_companies_of_one_name_are_offered` `test_a_program_that_names_a_missing_ticker_gets_the_company` | user:company |
| Yes/no questions that filed figures settle ("Is its gross margin improving?") | R1, R3, R4 | `sec/judgments.py` | `unit/sec/test_judgments.py` `test_it_is_not_judged_when_figures_do_not_settle_it` `test_a_yes_no_question_is_right_wrong_or_not_answered` | `test_filed_figures_need_no_model` `test_mcp_gives_the_same_answer_as_the_page` `test_a_conversation` `test_a_yes_no_question_shows_its_verdict_first` | user:judgment |
| Follow-up questions | R4 | `rag/followup.py` | `unit/rag/test_followup.py` | `test_a_conversation` `test_since_a_year_gives_every_year_up_to_the_last` `test_growth_since_a_year_is_not_the_growth_of_that_year` `test_a_follow_up_uses_the_question_before` | user:follow-up |
| Stop a question | R4, R6 | `llm.py` `DELETE /ask/{ask_id}` control:stop | `test_stop_ends_a_question_that_waits_in_line` `test_stop_knows_only_its_own_question` `test_a_stopped_question_closes_the_connection_to_the_model` `test_a_stopped_question_is_charged_until_the_model_stops` `test_stopping_one_of_two_identical_questions_leaves_the_other` | `test_stop_frees_the_model_for_the_next_question` `test_stop_gives_the_question_back_and_the_next_one_works` `test_stop_works_after_a_return_and_keeps_what_was_typed` `test_new_chat_stops_the_question` | user:site |
| Copy an answer, download a table | R1, R4 | `static/index.html` | `test_a_table_with_gaps_losses_and_odd_names` `test_copy_works_without_the_clipboard_of_a_secure_page` `test_a_question_without_an_answer_has_nothing_to_copy` | `test_a_copied_answer_holds_its_formula_its_source_and_its_check` `test_a_copied_table_names_the_report_of_each_year` `test_the_table_of_several_years_can_be_downloaded` | user:site |
| New chat | R4 | control:newchat | `test_an_empty_chat_offers_examples_and_shows_new_chat` `test_new_chat_works_while_an_answer_is_written` | `test_new_chat_clears_the_conversation` `test_new_chat_stays_in_view_in_a_long_conversation` | user:site |
| The conversation stays when the visitor changes the page | R4 | control:question control:send | `test_an_error_is_shown_and_the_next_question_works` | `test_the_conversation_survives_another_page` `test_a_question_goes_on_when_the_visitor_leaves_and_returns` | user:site |
| Examples and the list of companies | R4 | `GET /library` control:examples control:filter control:companies | `test_the_company_list_can_be_searched_and_starts_a_question` | `test_an_example_is_asked_with_one_click` `test_mcp_searches_and_lists_the_library` | user:site |
| The help chat about the product: answers from the pages, limits | R4, R6 | `help/bot.py` `help/routes.py` `help/sections.py` `POST /help` `GET /help.js` | `unit/help/test_bot.py` `unit/help/test_sections.py` `test_openrouter_without_an_answer_is_an_error` `test_help_questions_go_with_the_visitor_and_with_time` `test_the_button_is_the_bird_without_a_box` `test_errors_and_odd_input` `test_what_the_server_and_the_visitor_write_is_shown_as_text` `test_the_help_chat_works_with_the_keyboard_and_without_storage` | `test_the_help_chat_answers_from_the_pages_and_is_metered` `test_the_limits_of_the_help_chat` `test_the_help_chat_works_without_a_key_a_provider_or_the_database` `test_every_page_has_the_help_chat_and_keeps_its_conversation` `test_a_company_question_is_handed_to_the_main_chat` `test_the_two_chats_do_not_disturb_each_other` `test_the_help_chat_covers_no_control_of_the_main_chat` `test_the_button_steps_aside_for_a_control_under_it` `test_on_a_phone_the_button_stands_in_the_header` `test_on_a_phone_the_window_fills_what_the_keyboard_leaves_free` `test_on_a_phone_closing_the_window_leaves_the_page_where_it_was` `test_the_button_moves_when_the_phone_is_turned` | user:site |
| The page for the operator: questions, cost, switch, chat without a limit | R6 | `help/admin.py` `GET /admin` `GET /admin/data` `POST /admin/switch` `POST /admin/help` | `test_a_switch_is_on_until_it_is_turned_off_and_stays_so` `test_the_last_help_questions_come_first_and_without_ids` `test_looking_for_room_counts_nothing` | `test_the_operators_page_needs_the_password` `test_the_operator_sees_the_questions_and_asks_without_a_limit` `browser/test_admin_page.py` | user:site |
| Several companies in one question | R3 | `rag/companies.py` | `unit/rag/test_companies.py` | `test_why_a_question_is_not_answered` | user:trap |
| Search in the reports | R1 | `rag/index.py` `rag/store.py` `rag/query.py` `rag/row_names.py` `rag/retriever.py` `rag/parse.py` `rag/filings.py` | `unit/rag/test_index.py` `unit/rag/test_store.py` `unit/rag/test_query.py` `unit/rag/test_row_names.py` `unit/rag/test_retriever.py` `unit/rag/test_parse.py` | `test_a_figure_is_read_from_the_report_and_compared_with_the_sec` `test_the_end_of_a_long_table_reaches_the_model_with_its_years` `test_the_table_row_that_is_asked_for_reaches_the_model` | user:text user:phrasing |
| Add a company | R3 | `rag/live.py` `GET /companies` `POST /companies` `GET /companies/{ticker}` control:addform control:ticker control:tyear control:addbtn | `unit/rag/test_live.py` `test_a_company_that_cannot_be_added_says_why` `test_two_reports_asked_for_in_a_row_are_both_reported` `test_a_chat_kept_by_the_release_before_still_opens` | `test_a_visitor_adds_a_company_and_asks_about_it` `test_a_company_can_be_added` `test_the_chat_says_when_a_report_is_ready_and_offers_questions` `test_a_visitor_who_leaves_while_a_report_loads_is_told_on_return` `test_a_report_that_fails_is_reported_in_the_chat_also_after_a_reload` `test_a_question_that_waits_for_a_report_is_kept_over_a_reload` | user:site |
| Ask about pasted text | R1 | control:context control:ctxtoggle | `test_pasted_text_is_asked_about_as_it_is` `test_pasted_text_is_not_answered_from_sec_data` | `test_pasted_text_is_the_only_source` `test_pasted_text_is_used_and_can_be_put_away` | user:pasted |
| No investment advice, share prices or changed instructions | R1 | `checks/guardrails.py` | `unit/checks/test_guardrails.py` | `test_why_a_question_is_not_answered` | user:abuse user:odd |
| How this answer was made | R1 | `ops/tracing.py` | `unit/ops/test_tracing.py` | `integration/test_traces.py` `test_an_answer_shows_its_check_its_source_and_how_it_was_made` | user:site |
| Use from Claude and other programs (MCP) | R5 | `mcp_http.py` `mcp_server.py` `/mcp` tool:ask_10k tool:search_filings tool:list_library | `unit/test_mcp_http.py` `unit/test_mcp_server.py` | `test_mcp_gives_the_same_answer_as_the_page` `test_the_local_mcp_server_checks_with_the_sec_too` | user:site |
| A0: each visitor's use is theirs alone, and can be deleted | R6 | `ops/identity.py` `ops/storage.py` `GET /me` `DELETE /me` | `unit/ops/test_identity.py` `unit/ops/test_storage.py` | `test_each_visitor_sees_only_their_own_use_also_after_a_restart` | user:site |
| A0: the cost of each request is measured | R6 | `ops/meter.py` `ops/usage_report.py` | `unit/ops/test_meter.py` `unit/ops/test_usage_report.py` | `test_the_meter_agrees_with_an_independent_count` | user:site |
| A0: questions in loose wording | R4 | `evals/wording.py` | `unit/evals/test_wording.py` | `test_the_app_can_tell_which_company_and_year_each_wording_means` | user:phrasing user:misspelt |
| Limits, one answer at a time, stored answers | R6 | `ops/limits.py` | `unit/ops/test_limits.py` `test_a_timed_out_answer_keeps_its_slot_until_the_model_is_done` `test_the_work_before_the_model_has_a_limit_too` | `unit/test_api.py` `test_only_a_question_that_needs_the_model_waits_for_it` | user:site |
| Performance page: results and reasons of each release, what visitors got, each day | R1 | `ops/metrics.py` `GET /stats` `GET /performance` | `unit/ops/test_metrics.py` `test_the_performance_page_says_when_the_server_is_away` `test_the_performance_page_works_without_counts` `test_our_own_tests_are_not_in_the_public_counts` `test_the_page_works_when_the_database_cannot_be_read` | `test_the_page_starts_with_the_live_numbers` `test_the_performance_page_shows_the_counts` `test_the_chart_of_the_releases_shows_every_measurement` `test_the_results_of_each_release_agree_with_their_arrows` `test_the_chart_of_the_days_agrees_with_its_table` `test_the_public_counts_tell_code_from_model_and_visitors_from_tests` `test_your_session_counts_the_questions_of_this_chat` | user:site |
| The three colours of the pages, in light and dark | R4 | `brand.py` | `unit/test_brand.py` | `test_text_is_easy_to_read_in_light_and_dark` `test_the_label_is_ticked_only_when_the_sec_agrees` | user:site |
| The theme: system, light or dark | R4 | `GET /theme.js` control:theme | `test_the_theme_works_with_a_wrong_or_no_stored_choice` `test_the_theme_is_known_before_the_page_is_drawn` `test_the_open_list_of_themes_is_rounded_and_works_with_the_keyboard` | `test_the_theme_is_the_one_of_the_system_until_the_visitor_chooses` `test_a_theme_chosen_in_one_tab_shows_in_the_others` `test_a_chat_goes_on_when_the_theme_changes` | user:site |
| The logo, the icons, and what a shared link shows | R1 | `brand.py` `GET /brand/{name}` `GET /favicon.ico` `GET /site.webmanifest` | `unit/test_brand.py` `test_the_server_gives_its_icon` | `test_every_page_shows_the_logo_in_light_and_dark` `test_without_the_picture_the_name_is_shown_and_still_leads_home` `test_every_page_has_the_logo_the_icons_and_a_picture_for_shared_links` | user:site |
| What search engines read: one address for each page, the list of pages | R1 | `brand.py` `GET /robots.txt` `GET /sitemap.xml` | `test_a_new_address_of_the_site_is_one_setting` | `test_search_engines_get_one_address_for_each_page` `test_the_sitemap_lists_every_page_and_nothing_else` | user:site |
| The pages, their names and addresses | R1 | `brand.py` `api.py` `config.py` `paths.py` `GET /` `GET /design` `GET /design/how-it-works` `GET /design/parts` `GET /design/help` `GET /design/decisions` `GET /design/development` `GET /integrations` `GET /site.css` `GET /design.css` `GET /architecture` `GET /architecture/help` `GET /development` `GET /health` `GET /how-it-works` `GET /story` `GET /connect` `GET /use-from-claude` `GET /status` control:ask-form | `unit/test_brand.py` `unit/test_package.py` `test_an_anchor_names_one_place_among_the_pages_of_design` | `test_every_page_fits_the_screen_and_its_links_work` `test_the_menu_opens_every_page` `test_the_first_line_keeps_a_distance_from_the_menu` `test_the_map_shows_every_part_and_leads_to_it` `test_the_pages_of_design_lead_to_each_other` `test_the_path_of_a_question_changes_with_the_question` `test_an_old_link_leads_to_the_part_it_meant` `test_the_whole_menu_is_in_view_on_a_phone` `test_a_link_into_a_page_stops_below_the_menu` `test_the_contents_of_a_page_lead_to_their_part` `test_only_the_current_phase_is_open_and_the_others_open_with_the_keyboard` `test_the_results_of_each_release_agree_with_their_arrows` `test_the_shares_of_the_150_questions_add_up` `test_info_pages_and_stylesheet_are_served` | user:site |

## Code that the site does not run

Training data, test sets, scoring and delivery. Visitors never meet it, so it has no user tests.

| Part | Code | Tests |
|---|---|---|
| Training data | `data/companies.py` `data/corpus.py` `data/loaders.py` `data/questions.py` `data/sft.py` `data/show_work.py` | `unit/data/test_corpus.py` `unit/data/test_loaders.py` `unit/data/test_questions.py` `unit/data/test_sft.py` `unit/data/test_show_work.py` `test_the_largest_companies_once_each` |
| Test sets and scoring | `evals/breakdown.py` `evals/comparison.py` `evals/diagnosis.py` `evals/heldout.py` `evals/judge.py` `evals/scoring.py` `evals/search.py` `evals/traps.py` | `unit/evals/test_breakdown.py` `unit/evals/test_build_breakdown.py` `unit/evals/test_comparison.py` `unit/evals/test_diagnosis.py` `unit/evals/test_heldout.py` `unit/evals/test_judge.py` `unit/evals/test_scoring.py` `unit/evals/test_search.py` `unit/evals/test_traps.py` |
| The test questions of the help chat, asked of the real model | `evals/help_chat.py` `scripts/eval_help.py` | `unit/evals/test_help_chat.py` |
| Models compared on explanations, graded without their names | `evals/explanations.py` `scripts/eval_explanations.py` | `unit/evals/test_explanations.py` |
| No test data in the training data | `evals/leakage.py` | `unit/evals/test_leakage.py` |
| Published experiments | `evals/experiments.py` | `unit/evals/test_experiments.py` |
| Hugging Face: pages, and publishing the library | `scripts/publish_index.py` `scripts/build_experiments.py` | `unit/test_huggingface.py` |
| Release on the server, and the checks after it | `deploy/hai-lab/release.sh` `deploy/hai-lab/compose.yml` `deploy/hai-lab/compose.local.yml` `deploy/hai-lab/compose.gpu.yml` `scripts/verify_release.py` `scripts/user_tests.py` | `integration/test_release_script.py` `test_the_check_after_a_release_accepts_a_good_site` `test_the_watch_warns_before_the_disk_is_full` `unit/test_verify_release.py` `unit/test_user_tests.py` `test_the_checks_around_the_user_tests_pass_on_a_good_site` |

## Closed issues

A fault that was reported and fixed keeps a test, so that it cannot come back unnoticed.

| Issue | Fault | Test |
|---|---|---|
| #21 | A refusal passed as a working answer after a release | `test_bad_real_answer_fails` `test_advice_not_refused_fails` |
| #22 | An answer cited the wrong source | `test_operand_not_in_cited_source_is_ungrounded` `test_uncited_figures_are_attributed_to_the_source_that_holds_them` |
| #23 | "Revenue" was declined when the report says "net sales" | `test_expand_keywords_and_wants_figures` `test_everyday_phrases_become_the_reports_words` |
| #24 | Old Node version in the workflows | none: GitHub warns about it on the page of a run |
| #25 | Public MCP address | `test_mcp_gives_the_same_answer_as_the_page` |
| #26 | A fine-tune that beats the base model | none: measured, see [data.md](data.md) |
| #27 | Another prompt in training than in use | `test_render_gemma4_matches_the_training_template` `test_llama_server_sends_the_raw_gemma4_prompt` |
| #41 | Wrong or no company found in a question | `test_a_name_with_an_apostrophe_is_found_however_it_is_typed` `test_a_company_is_known_with_and_without_its_apostrophe` `test_detect_tickers_by_symbol_and_name` `test_detect_tickers_handles_edgar_names_and_aliases` |
| #87 | "Net income" was declined when the report says "net loss" | `test_losses_and_other_periods` `test_a_value_not_found_in_the_passages_is_given_from_the_sec_data` |
| #91 | No margin for a year without a report in the library | `test_result` |
| #99 | A table did not say which years are missing | `test_a_list_of_years_gives_those_years_and_says_which_are_missing` |
| #101 | An average left out years silently | `test_the_years_that_an_answer_leaves_out` `test_an_answer_names_the_years_it_leaves_out` |
| #102 | A right figure in another unit was scored as wrong | `test_value_match` |
| #104 | Inputs in different units gave a wrong result | `test_inputs_are_brought_to_one_unit` |
| #105 | Right calculations were withheld when inputs had no letters | `test_inputs_without_letters` |
| #107 | Outdated or unclear texts on the pages | `test_no_page_counts_the_tests` `test_every_page_gives_the_same_score_for_the_current_search` `test_the_performance_page_shows_the_counts` `test_an_example_is_asked_with_one_click` |
| #111 | An older report was searched for a later year | `test_a_year_without_a_report_yet_is_named_and_the_latest_offered` `test_without_sec_data_a_later_year_is_searched_in_the_reports` |
| #115 | A table of a ratio linked to the wrong report | `test_each_row_of_a_table_links_to_the_report_it_was_calculated_from` |
| #116 | Two companies in one question waited for the model | `test_a_comparison_of_companies_is_offered_one_by_one_without_the_model` |
| #117 | Growth over several years went to the model | `test_growth_over_several_years_asks_which_growth_is_meant` |
| #118 | Revenue of a product or region was often withheld | `test_a_part_is_answered_from_the_reports_tags` |
| #126 | A fiscal year had another name than the company gives it | `test_a_year_ending_in_january_has_the_companys_own_name` |
| #127 | Right figures of a part of a company were withheld | `test_a_part_or_a_definition_of_the_company_is_not_compared_with_the_total` `test_a_right_figure_of_a_part_is_shown_as_the_report_prints_it` |
| #128 | Counts and prices were shown as millions of dollars | `test_the_unit_is_the_one_of_the_row_and_its_heading` `test_a_count_is_shown_without_the_dollars_the_model_made_up` |
| #132 | A region of a segment was answered with the figure of another year | `test_a_part_within_a_part_is_answered_with_both_names` |
| #119 | A margin with its own name was asked back as gross, operating or net | `test_a_margin_with_its_own_name_is_not_asked_back` `test_a_margin_with_its_own_name_is_searched_in_the_report` |
| #120 | An answer that was not found or not shown left the visitor without the passages or a next step | `test_the_passages_can_be_read_when_no_answer_is_shown` `test_a_question_that_can_be_answered_is_offered` `test_an_answer_without_a_source_is_written_again_next_time` |
| #121 | A question could not be stopped | `test_stop_frees_the_model_for_the_next_question` `test_stop_gives_the_question_back_and_the_next_one_works` |
| #122 | A link to a report opened a folder of a hundred files | `test_a_link_opens_the_report_itself` `test_an_answer_does_not_wait_for_a_slow_list` |
| #123 | An answer could not be copied with its sources, nor a table taken to a spreadsheet | `test_a_copied_answer_holds_its_formula_its_source_and_its_check` `test_the_table_of_several_years_can_be_downloaded` |
| #124 | The public health address told how full the server's disk is and what is on it | `test_health_tells_the_public_only_what_the_checks_need` `test_the_watch_warns_before_the_disk_is_full` |
| #136 | "Growth from the previous year" was not understood after a question about several years | `test_what_is_left_out_is_taken_from_the_question_before` `test_growth_after_several_years_is_that_of_the_last_one` |
| #140 | Questions without a possible answer waited for the model, or for other visitors' questions | `test_only_a_question_that_needs_the_model_waits_for_it` `test_a_name_that_is_not_in_the_report_needs_no_model` `test_a_hopeless_question_is_answered_at_once_with_the_reason` |
| #135 | Two figures for one part did not say which is net sales | `test_two_measures_of_one_segment_are_told_apart` `test_a_region_and_a_segment_with_one_name_say_what_the_report_calls_them` |
| #141 | A company outside the library was not recognised, and the visitor had to know its ticker | `test_a_misspelt_name` `test_a_misspelt_company_is_suggested_added_and_asked_about` |
| #142 | The site had no logo, no tab icon and no picture for shared links | `test_every_page_shows_the_logo_in_light_and_dark` `test_every_page_has_the_logo_the_icons_and_a_picture_for_shared_links` |
| #146 | The lower part of a split table had no years, or those of another table | `test_each_part_of_a_split_table_keeps_the_title_and_years_of_that_table` `test_the_end_of_a_long_table_reaches_the_model_with_its_years` |
| #152 | The figure of an older report was shown for a later year | `test_an_older_report_gives_no_figure_for_a_later_year` `test_a_missing_report_is_named_without_calling_the_model` |
| #153 | The total was shown as the figure of one part | `test_the_total_without_a_name_is_not_the_figure_of_one_part` `test_the_total_of_a_revenue_table_is_not_shown_for_casino_revenue` |
| #139 | Free cash flow could differ from the company's own figure without saying so | `test_the_companys_own_free_cash_flow_stands_beside_the_calculation` `test_the_companys_own_free_cash_flow_is_shown_with_its_passage` |
| #167 | A payment of a later year was shown as the lease liability | `test_a_payment_of_a_later_year_is_not_the_figure_of_the_year` `test_a_payment_of_a_later_year_is_not_shown_as_the_debt_of_the_year` |
| #168 | Net sales were answered with the total that includes membership fees | `test_net_sales_beside_a_larger_total` `test_net_sales_are_not_the_total_with_membership_fees` |
| #173 | A percentage made from amounts in different units could be shown | `test_a_ratio_a_thousand_times_off_has_mixed_units` `test_an_answer_that_fails_a_check_is_withheld` |
| #150 | Depreciation was subtracted from a figure that was net already | `test_depreciation_is_not_subtracted_from_the_net_figure` `test_depreciation_is_not_subtracted_twice` |
| #165 | The help chat answered a question about something else with parts of our pages | `test_a_question_about_something_else_gets_no_page_parts` `test_without_the_model_a_question_our_pages_have_no_word_of` |
| #181 | The margin of one division was given for the whole company | `test_the_margin_of_a_division_is_not_given_for_the_company` `test_the_whole_company_and_its_parts_side_by_side` |
| #180 | The reasons of one division were given for the whole company | `test_reasons_read_in_the_section_on_one_part_are_noticed` `test_the_reasons_of_one_division_are_not_given_for_the_company` |
| #100 | Questions about text were searched like questions about figures | `test_a_reason_is_searched_in_the_words_of_an_explanation` `test_a_description_is_searched_as_it_is_asked` `test_a_question_that_asks_why_is_answered_in_words` |

## Not tested automatically

- How the pages look. The browser tests check that nothing is cut off and everything can be used; a person looks at a changed page.
- The language model's own answers in the unit and whole-app tests, which use a stand-in. The test sets in
  [data.md](data.md) and the user tests on staging measure the real model.
- The settings of the server itself (Docker volumes, Cloudflare). The check after each release and the hourly watch cover what visitors see.
