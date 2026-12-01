# Issue-to-test map

Every acceptance criterion in [SelectIQ_User_Stories.md](../../SelectIQ_User_Stories.md) (A-01 to A-10), the automated test that covers it, and what is not covered. Beta issues follow in the same form.

This file is checked by `unit/test_issue_test_map.py::test_every_cited_test_exists`: the suite fails if a criterion has no row, or a cited test is renamed or deleted.

## How to read it

Test references are `path::test name`. Paths are shortened:

| Prefix | Folder | Level | What it exercises |
|---|---|---|---|
| `unit/` | `backend/tests/unit/` | Unit | One module with fake adapters |
| `contract/` | `backend/tests/contract/` | Contract | FastAPI routes: status codes, schemas, errors |
| `integration/` | `backend/tests/integration/` | Integration | Services, SQLite, files and migrations together |
| `web/` | `frontend/src/` | Frontend | React components and the API client (Vitest, jsdom) |
| `e2e/` | `tests/e2e/` | E2E | A real browser, the real API and a fresh database (Playwright) |

Unless a row says otherwise, tests need **no credentials, network or private files**. They use a deterministic image encoder and a scripted reasoner, and the app labels that output "Test signals, not AI".

## Running the tests

```bash
scripts/test.sh                                  # everything below, in order
PYTHONPATH=backend/src backend/.venv/bin/python -m pytest backend/tests -m "not real_model and not real_llm"
npm --prefix frontend test                       # Vitest
npx playwright test                              # offline end-to-end suite
```

One test: `backend/.venv/bin/python -m pytest backend/tests/unit/test_curator.py -k exactly_five`, or `npx playwright test -g "reproducible"`.

### Skipped and opt-in tests

| Test | Runs only when | Needs |
|---|---|---|
| `integration/test_openclip_smoke.py::test_openclip_image_and_text_share_a_finite_normalized_space` | `SELECTIQ_RUN_REAL_MODEL_TESTS=1` and `-m real_model` | OpenCLIP weights (about 600 MB, downloaded once) |
| `integration/test_groq_smoke.py::test_groq_returns_a_valid_grounded_interpretation` | `SELECTIQ_RUN_REAL_LLM_TESTS=1` and `-m real_llm` | `GROQ_API_KEY`, internet. Sends two synthetic images |
| `integration/test_permissioned_galleries.py::test_permissioned_gallery_imports_without_scenario_specific_failures` (2 cases) | `SELECTIQ_FIXTURE_ROOT` is set and the manifests in `tests/fixtures/` list photos | Private permissioned photos. The tracked manifests list none, so both cases skip on every machine today |
| `e2e/alpha_workflow.spec.ts::produces an AI-informed proposal from real models` | `SELECTIQ_E2E_REAL_AI=1` (replaces the offline scenarios) | `GROQ_API_KEY`, OpenCLIP weights, internet |
| `e2e/sample_galleries.spec.ts::two taps open an editable, saved sample brief and wait for Start cull` | `SELECTIQ_E2E_SAMPLES=1` (replaces the desktop scenarios) | Playwright Chromium and WebKit. Photos are synthetic |

## A-01 — Gallery upload

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Accept 10–30 JPG/JPEG files for the Alpha workflow. | Integration, Contract, E2E, Unit | `integration/test_project_ingestion.py::test_accounts_for_30_photos_across_submissions` · `contract/test_projects_api.py::test_project_upload_contract` · `integration/test_red_team_edge_cases.py::test_brief_requires_the_minimum_gallery` · `unit/test_image_store.py::test_mpo_camera_jpeg_is_accepted` · `e2e/alpha_workflow.spec.ts::an oversized folder is trimmed to 30 before upload` | None | None |
| Reject invalid formats and corrupt files with clear errors. | Unit, Integration, Frontend, E2E | `unit/test_image_store.py::test_corrupt_jpeg_is_rejected_and_temporary_file_removed` · `unit/test_image_store.py::test_unsupported_extensions_have_a_defined_error` · `integration/test_project_ingestion.py::test_imports_valid_and_rejects_corrupt_without_stopping` · `web/app/App.test.tsx::selects files and displays partial upload results` · `e2e/alpha_workflow.spec.ts::failure paths explain what went wrong and how to recover` | None | None |
| Assign unique internal IDs while preserving original filenames. | Integration, Unit | `integration/test_project_ingestion.py::test_duplicate_filenames_get_distinct_ids_and_paths` · `unit/test_selection_export.py::test_filenames_with_commas_quotes_and_unicode_round_trip_exactly` | None | None |
| Duplicate filenames do not overwrite one another. | Integration, Unit | `integration/test_project_ingestion.py::test_duplicate_filenames_get_distinct_ids_and_paths` · `unit/test_image_store.py::test_client_paths_cannot_escape_photo_directory` | None | None |
| Display the accepted count and never modify source files. | Frontend, Integration, E2E, Unit | `web/app/App.test.tsx::restores an existing project's accepted count` · `integration/test_project_ingestion.py::test_source_hash_remains_unchanged` · `unit/test_image_store.py::test_valid_jpeg_is_staged_and_preserves_bytes` · `e2e/alpha_workflow.spec.ts::folder upload imports the JPEGs inside, including subfolders` | None | None |

## A-02 — Prompt and target

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Store a nonempty free-text creative brief. | Unit, Contract, Frontend | `unit/test_prompt_target_validation.py::test_valid_prompt_and_target_are_stored` · `unit/test_prompt_target_validation.py::test_nonblank_unicode_prompt_is_preserved_exactly` · `contract/test_projects_api.py::test_prompt_and_target_contract_persists_and_reloads` · `web/app/App.test.tsx::saves a nonblank creative brief and valid target` | None | None |
| Store an integer target from 1 through the accepted-photo count. | Unit, Contract, Integration | `unit/test_prompt_target_validation.py::test_demo_target_five_is_valid_for_demo_gallery_sizes` · `unit/test_prompt_target_validation.py::test_target_must_be_an_integer_without_type_coercion` · `contract/test_projects_api.py::test_target_contract_rejects_nonintegers_without_coercion` · `integration/test_red_team_edge_cases.py::test_target_equal_to_gallery_is_rejected` | None | Deliberately narrowed by B-04: the target must now be *smaller* than the accepted count, because keeping every photo is not a cull |
| Reject blank prompts and invalid targets with clear errors. | Unit, Contract, Frontend, E2E | `unit/test_prompt_target_validation.py::test_blank_or_whitespace_only_prompt_is_rejected` · `unit/test_prompt_target_validation.py::test_nonpositive_target_is_rejected` · `contract/test_projects_api.py::test_out_of_range_target_returns_a_clear_client_error` · `web/app/App.test.tsx::does not submit a blank prompt` · `e2e/alpha_workflow.spec.ts::small galleries and keep-everything targets are explained, and previews close with Escape` | None | None |
| Reload prompt and target from the local project session. | Integration, Frontend | `integration/test_prompt_target_persistence.py::test_prompt_and_target_survive_a_fresh_local_session` · `integration/test_prompt_target_persistence.py::test_prompt_and_target_are_isolated_by_project` · `web/app/App.test.tsx::restores the saved creative brief and target from the project session` | None | None |

## A-03 — AI feature extraction

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Every accepted photo receives a cached embedding from a real pretrained vision-language model. | Unit, Integration | `unit/test_feature_extractor.py::test_embeddings_align_to_photo_ids_and_reanalysis_reuses_cache` · `unit/test_embedding_cache.py::test_embedding_validation_rejects_nonfinite_and_zero_vectors` · `integration/test_openclip_smoke.py::test_openclip_image_and_text_share_a_finite_normalized_space` (opt-in) | Real OpenCLIP at 30–300 photos, in [the B-01 benchmark](../decisions/2026-11-28-b01-batched-gallery-review.md) | The real-model test is opt-in, so the default suite proves the pipeline around the model, not the model |
| The prompt receives a compatible representation used for prompt-image relevance. | Unit, Integration | `unit/test_feature_extractor.py::test_prompt_uses_compatible_space_and_persists_relevance` · `integration/test_red_team_edge_cases.py::test_real_clip_tokenizer_pieces_fit_the_window` · `integration/test_openclip_smoke.py::test_openclip_image_and_text_share_a_finite_normalized_space` (opt-in) | None | None |
| Reanalysis reuses cached embeddings. | Unit, Contract | `unit/test_feature_extractor.py::test_embeddings_align_to_photo_ids_and_reanalysis_reuses_cache` · `unit/test_feature_extractor.py::test_model_fingerprint_change_invalidates_cached_embedding` · `contract/test_analysis_api.py::test_analysis_endpoint_reports_completion_and_cache_reuse` | `scripts/benchmark_gallery.py` compares cold and cached runs | None |
| Analysis failures are surfaced and never presented as successful inference. | Unit, Integration, Frontend | `unit/test_feature_extractor.py::test_inference_failure_is_persisted_and_not_completed` · `integration/test_recommendation_flow.py::test_photos_that_failed_analysis_are_excluded_and_counted` · `web/app/App.test.tsx::surfaces analysis failures and starts a retry` · `web/features/gallery-review/ProposalPanel.test.tsx::warns that photos which failed analysis were left out` | None | None |

## A-04 — LLM-guided brief interpretation

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Invoke a genuine generative text or multimodal model. | Unit, Integration, E2E | `unit/test_groq_reasoner.py::test_sends_brief_evidence_images_and_strict_schema` · `integration/test_groq_smoke.py::test_groq_returns_a_valid_grounded_interpretation` (opt-in) · `e2e/alpha_workflow.spec.ts::produces an AI-informed proposal from real models` (opt-in) | Real Groq at 30 and 100 photos, in [the B-12 decision](../decisions/2026-11-30-b12-groq-rate-limit-pacing.md) | Live tests need a key, so they never run by default. Never run above 100 photos with real Groq |
| Ground the request in the brief and image-derived evidence. | Unit, Integration | `unit/test_groq_reasoner.py::test_sends_brief_evidence_images_and_strict_schema` · `unit/test_contact_sheet.py::test_thirty_photos_fit_in_three_labeled_jpeg_sheets` · `integration/test_brief_interpretation_flow.py::test_completed_interpretation_is_grounded_persisted_and_changes_ranking` | None | None |
| Validate structured output and allowed photo IDs. | Unit | `unit/test_brief_interpretation_parsing.py::test_valid_structured_response_maps_labels_to_photo_ids` · `unit/test_brief_interpretation_parsing.py::test_malformed_output_is_rejected` · `unit/test_brief_interpretation_parsing.py::test_invented_photo_id_rejects_the_whole_response` · `unit/test_brief_interpretation_parsing.py::test_schema_violations_are_rejected` | None | The documented attack corpus is B-10 (#37) |
| A failed call cannot masquerade as success. | Unit, Contract, Integration, Frontend | `unit/test_groq_reasoner.py::test_timeout_becomes_a_typed_failure` · `unit/test_groq_reasoner.py::test_missing_api_key_fails_without_a_network_call` · `contract/test_interpretation_api.py::test_failed_interpretation_is_labeled_and_retry_succeeds` · `integration/test_brief_interpretation_flow.py::test_failures_are_recorded_and_ranking_falls_back` · `unit/test_signal_provenance.py::test_real_clip_without_completed_guidance_is_partial` · `web/app/App.test.tsx::labels the degraded fallback and retries the model call` | None | None |
| Valid guidance affects selection or an auditable downstream criterion. | Unit, Integration, Contract | `unit/test_brief_interpretation_parsing.py::test_model_guidance_changes_ranking_relative_to_brief_relevance` · `integration/test_brief_interpretation_flow.py::test_photo_notes_use_real_ids_and_adjust_scores` · `contract/test_interpretation_api.py::test_analysis_runs_interpretation_and_exposes_auditable_guidance` | None | Tests show guidance changes the ranking. Whether it *improves* it is B-17 (#46) |

## A-05 — Pairwise feedback

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Present two distinct photos from the current project. | Unit, Integration, Contract, Frontend | `unit/test_pair_selector.py::test_selector_returns_two_distinct_photos` · `integration/test_comparison_flow.py::test_next_pair_contains_two_distinct_current_project_photos` · `contract/test_comparisons_api.py::test_next_pair_contract_returns_two_renderable_project_photos` · `web/features/comparisons/ComparisonPage.test.tsx::renders exactly two current comparison photos and progress` | None | None |
| Record the winner and keep the losing photo eligible. | Integration, Contract, Unit | `integration/test_comparison_flow.py::test_choice_records_winner_loser_project_and_sequence` · `integration/test_comparison_flow.py::test_losing_photo_remains_eligible_and_unchanged` · `contract/test_comparisons_api.py::test_submit_choice_contract_records_winner_and_loser` · `unit/test_curator.py::test_photo_that_lost_every_comparison_remains_eligible` | None | None |
| Prevent exact repeated pairs within a session. | Unit, Integration, Contract, Frontend | `unit/test_pair_selector.py::test_selector_never_returns_a_previous_pair_in_reverse_order` · `integration/test_comparison_flow.py::test_reversed_duplicate_pair_is_rejected` · `contract/test_comparisons_api.py::test_reversed_duplicate_pair_returns_conflict` · `web/features/comparisons/ComparisonPage.test.tsx::prevents duplicate submissions while a choice is being saved` | None | None |
| Complete a limited 5–10-choice Alpha flow; the demo uses 5. | Integration, Contract, Frontend, E2E | `integration/test_comparison_flow.py::test_sequence_increments_and_flow_stops_at_demo_budget` · `contract/test_comparisons_api.py::test_next_pair_reports_completion_after_five_choices` · `web/features/comparisons/ComparisonPage.test.tsx::shows a completed state after the fifth saved choice` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | None |

## A-06 — Preference update

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| A saved choice changes preference scores predictably on controlled features. | Unit, Integration | `unit/test_preference_model.py::test_single_choice_raises_winner_relative_to_loser` · `unit/test_preference_model.py::test_known_preference_generalizes_to_unseen_photos` · `unit/test_preference_model.py::test_conflicting_choices_cancel_rather_than_compound` · `integration/test_preference_flow.py::test_saved_choice_raises_winner_above_loser` | `scripts/simulate_comparisons.py` | None |
| Results are reproducible with a fixed seed. | Unit, Integration, E2E | `unit/test_preference_model.py::test_results_are_reproducible_with_a_fixed_seed` · `integration/test_preference_flow.py::test_scores_are_reproducible_across_service_instances` · `e2e/alpha_workflow.spec.ts::the seeded demo is reproducible across fresh projects` | None | None |
| Preferences never leak across projects. | Integration | `integration/test_preference_flow.py::test_preferences_never_leak_across_projects` · `integration/test_comparison_flow.py::test_choices_never_leak_between_projects` | None | None |
| Do not claim sophisticated active learning if the implementation is a heuristic or simple ranker. | Unit, Contract | `unit/test_preference_model.py::test_output_is_honestly_labeled_as_a_simple_pairwise_ranker` · `contract/test_preferences_api.py::test_preferences_contract_reports_scores_and_honest_method` | Wording on posters and slides is checked by hand | None |

## A-07 — Proposal generation

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Return exactly K distinct, valid photo IDs. | Unit, Integration, Contract | `unit/test_curator.py::test_typical_demo_selects_exactly_five_distinct_allowed_photos_from_eighteen` · `unit/test_curator.py::test_targets_of_one_and_all_photos_are_supported` · `integration/test_recommendation_flow.py::test_generates_and_persists_five_distinct_analyzed_photos_from_eighteen` · `contract/test_recommendations_api.py::test_generate_returns_the_proposal_contract` | None | None |
| Use prompt, genuine AI guidance, and saved-choice signals. | Unit, Integration, Frontend | `unit/test_curator.py::test_each_signal_independently_changes_the_ranking` · `integration/test_recommendation_flow.py::test_every_real_signal_reaches_the_ranking` · `integration/test_recommendation_flow.py::test_genuine_adapters_with_completed_guidance_are_ai_informed` · `web/features/gallery-review/ProposalPanel.test.tsx::labels genuine CLIP, Groq, and saved choices as AI-informed` | None | None |
| Produce deterministic results for fixed inputs. | Unit, Integration, E2E | `unit/test_curator.py::test_results_are_deterministic_and_independent_of_input_order` · `unit/test_curator.py::test_exact_ties_are_broken_by_photo_id` · `integration/test_recommendation_flow.py::test_fixed_inputs_reproduce_the_same_proposal_in_a_fresh_project` · `e2e/alpha_workflow.spec.ts::the seeded demo is reproducible across fresh projects` | None | Deterministic for the same *stored* model evidence. A fresh Groq call can word its notes differently. Exactly tied photos in two separate uploads fall back to random photo IDs |
| A photo is not automatically eliminated solely because it lost a comparison. | Unit, Integration | `unit/test_curator.py::test_photo_that_lost_every_comparison_remains_eligible` · `integration/test_comparison_flow.py::test_losing_photo_remains_eligible_and_unchanged` | None | None |

## A-08 — Review and export

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Display the proposal in a grid. | Frontend, Contract, E2E | `web/features/gallery-review/ReviewGrid.test.tsx::shows every proposed photo as a thumbnail card` · `contract/test_review_api.py::test_thumbnail_serves_a_jpeg_for_project_photos` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | None |
| Removal reduces the count without adding a replacement. | Integration, Frontend, E2E | `integration/test_review_and_export.py::test_removing_one_reduces_the_count_without_replacement` · `integration/test_review_and_export.py::test_removal_is_idempotent_and_can_be_undone` · `web/features/gallery-review/ReviewGrid.test.tsx::removes a suggestion without adding a replacement` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | None |
| Export CSV contains only remaining original filenames. | Unit, Integration, Contract, E2E | `unit/test_selection_export.py::test_csv_excludes_removed_photos` · `integration/test_review_and_export.py::test_export_contains_exactly_the_remaining_original_filenames` · `integration/test_review_and_export.py::test_export_never_contains_unseen_gallery_photos` · `contract/test_review_api.py::test_export_downloads_a_csv_of_remaining_photos` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | None |
| Duplicate filenames remain distinguishable and source files remain unchanged. | Unit, Integration | `unit/test_selection_export.py::test_duplicate_filenames_stay_distinguishable_by_photo_id` · `integration/test_review_and_export.py::test_duplicate_filenames_keep_separate_identity` · `integration/test_review_and_export.py::test_review_and_export_never_modify_working_copies` | None | None |

## A-09 — End-to-end demo

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Upload → brief/target → 5 A/B choices → genuine AI-informed proposal → remove → export works locally on the target Mac. | E2E, Frontend | `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` · `e2e/alpha_workflow.spec.ts::produces an AI-informed proposal from real models` (opt-in) · `web/app/App.test.tsx::shows the six-step demo guide` | [The demo guide](../demo/ALPHA_DEMO_GUIDE.md), section 4, with `.env` in real-AI mode | The offline run proves the workflow with test signals. Only the opt-in run proves *genuine* AI. No CI runs either yet (B-19, #48) |
| Errors are informative and no mocked AI is represented as real. | E2E, Integration, Unit, Frontend | `e2e/alpha_workflow.spec.ts::failure paths explain what went wrong and how to recover` · `integration/test_recommendation_flow.py::test_test_adapters_are_labeled_as_not_ai` · `unit/test_signal_provenance.py::test_test_encoder_is_never_presented_as_ai` · `web/features/gallery-review/ProposalPanel.test.tsx::labels test adapters as not AI` · `integration/test_demo_readiness.py::test_generation_waits_for_running_analysis_or_interpretation` | None | None |
| The seeded demo is reproducible. | E2E, Integration | `e2e/alpha_workflow.spec.ts::the seeded demo is reproducible across fresh projects` · `integration/test_comparison_reproducibility.py::test_fresh_projects_with_the_same_files_see_the_same_pairs` · `integration/test_comparison_reproducibility.py::test_upload_order_does_not_change_the_pairs` | None | None |

## A-10 — Satisfaction collection

| Acceptance criterion | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| Store a 1–5 rating and optional comment for the correct completed project. | Integration, Contract, Frontend, E2E | `integration/test_feedback_flow.py::test_stores_a_valid_rating_and_comment_for_the_completed_project` · `integration/test_feedback_flow.py::test_comment_is_optional` · `integration/test_feedback_flow.py::test_feedback_never_leaks_between_projects` · `contract/test_feedback_api.py::test_feedback_route_accepts_a_rating_and_optional_comment` · `web/features/evaluation/FeedbackForm.test.tsx::submits a 1–5 rating and optional comment for the current project` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | None |
| Reject invalid ratings. | Integration, Contract, Frontend | `integration/test_feedback_flow.py::test_rejects_out_of_range_ratings_without_storing_feedback` · `contract/test_feedback_api.py::test_feedback_route_requires_a_strict_integer_rating` · `contract/test_feedback_api.py::test_feedback_route_rejects_ratings_outside_one_through_five` · `web/features/evaluation/FeedbackForm.test.tsx::requires a rating before submission` | None | None |
| Do not invent participants, ratings, or validation evidence. | Integration, Contract | `integration/test_feedback_flow.py::test_rejects_feedback_until_the_project_has_a_proposal` · `contract/test_feedback_api.py::test_feedback_route_requires_a_completed_proposal` | Reviewed by hand: ratings exist only when someone submits the form | No participant results are recorded in `docs/evaluation/` yet. The usability check is B-23g (#62) |

## Beta issues

| Issue | Level | Automated tests | Manual or live check | Known gap |
|---|---|---|---|---|
| B-01 Galleries over 36 photos | Unit, Integration, Frontend | `unit/test_review_batches.py::test_thirty_seven_photos_are_split_into_balanced_batches` · `unit/test_review_batches.py::test_every_photo_is_planned_exactly_once_within_capacity` · `unit/test_groq_batch_requests.py::test_review_request_carries_the_shared_rubric_and_asks_only_for_notes` · `unit/test_gallery_limits.py::test_sizes_beyond_the_benchmarked_ceiling_are_rejected` · `integration/test_batched_review_flow.py::test_thirty_seven_photos_no_longer_fail_with_contact_sheet_failed` · `integration/test_batched_review_flow.py::test_one_failed_batch_is_identified_and_notes_are_withheld_gallery_wide` · `integration/test_batched_review_flow.py::test_retry_reruns_only_failed_batches_then_completes` · `integration/test_batched_review_migration.py::test_batched_review_migration_backfills_calls_and_downgrades` · `web/features/creative-brief/InterpretationPanel.test.tsx::labels a partial review, names the failed batch, and retries only that work` · `web/app/LargeGallery.test.tsx::uses the server's limit instead of the 30-photo kiosk default` | `scripts/benchmark_batched_review.py`; real Groq at 100 photos | No browser test over 36 photos yet (B-11, #38). 300 photos only with mocked Groq |
| B-02 Excess uploads | Integration, Frontend, E2E | `integration/test_red_team_edge_cases.py::test_oversized_batch_stops_reading_at_capacity` · `integration/test_red_team_edge_cases.py::test_full_project_reads_nothing` · `web/shared/validation.test.ts::trims the batch to the remaining capacity before upload` · `e2e/alpha_workflow.spec.ts::an oversized folder is trimmed to 30 before upload` | None | None |
| B-03 Brief limits | Integration, Frontend | `integration/test_red_team_edge_cases.py::test_low_information_briefs_are_rejected` · `integration/test_red_team_edge_cases.py::test_short_multilingual_and_boundary_briefs_are_accepted` · `integration/test_red_team_edge_cases.py::test_screener_runs_after_local_rules_and_caches_verdicts` · `web/app/RedTeamFixes.test.tsx::blocks a gibberish brief before it reaches the API` | None | No browser test of a rejected brief yet (B-11, #38) |
| B-04 No cull to make | Integration, Frontend, E2E | `integration/test_red_team_edge_cases.py::test_target_equal_to_gallery_is_rejected` · `web/app/RedTeamFixes.test.tsx::rejects a target that keeps every photo` · `e2e/alpha_workflow.spec.ts::small galleries and keep-everything targets are explained, and previews close with Escape` | None | Shipped as a rule (target must be smaller than the gallery) rather than a bypass, so there is no "ranking unnecessary" provenance |
| B-05 Folder import and preview | Frontend, E2E | `e2e/alpha_workflow.spec.ts::folder upload imports the JPEGs inside, including subfolders` · `e2e/alpha_workflow.spec.ts::Choose files picks files and Choose folder picks folders, even after navigating` · `web/features/gallery-review/ReviewGrid.test.tsx::closes the photo preview with Escape and returns focus` | None | None |
| B-06 Project history | Integration, Frontend | `integration/test_red_team_edge_cases.py::test_projects_are_listed_newest_first_with_their_summary` · `integration/test_red_team_edge_cases.py::test_delete_removes_every_record_and_file_but_nothing_else` · `web/app/RedTeamFixes.test.tsx::keeps earlier culls reachable after starting a new one` · `web/app/RedTeamFixes.test.tsx::deletes an earlier cull only after confirmation` | None | No browser test yet (B-11, #38) |
| B-07 CSV export | Unit, Frontend, E2E | `unit/test_selection_export.py::test_filenames_with_commas_quotes_and_unicode_round_trip_exactly` · `web/features/gallery-review/ReviewGrid.test.tsx::downloads the remaining-filename CSV through a same-origin blob` · `web/features/gallery-review/ReviewGrid.test.tsx::explains a failed export instead of navigating to an error page` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | None | No browser test of a failed export yet (B-11, #38) |
| B-12 Rate-limit pacing | Unit, Integration, Frontend | `unit/test_groq_rate_limit_pacing.py::test_waits_as_long_as_groq_asks_beyond_the_old_ten_second_cap` · `integration/test_rate_limit_pacing_flow.py::test_a_rate_limited_second_batch_completes_without_user_action` · `integration/test_photos_per_request.py::test_no_request_carries_more_photos_than_configured` · `web/features/creative-brief/InterpretationPanel.rateLimit.test.tsx::explains the wait during a batched review and keeps the batch progress` | Real Groq, free tier, 100 photos | None |
| B-13 Private culls per visitor | Integration, Frontend | `integration/test_visitor_isolation.py::test_another_browser_cannot_read_or_change_a_project_through_any_route` · `integration/test_visitor_isolation.py::test_every_project_route_is_covered_by_the_isolation_matrix` · `integration/test_visitor_isolation_migration.py::test_existing_projects_stay_unowned_and_the_owner_column_is_indexed` · `web/shared/api/client.credentials.test.tsx::is opted into by every fetch call in the app source` | None | None |
| B-14 Phones | E2E, Frontend | `e2e/sample_galleries.spec.ts::two taps open an editable, saved sample brief and wait for Start cull` (opt-in) · `web/shared/api/client.public.test.ts::sends 20 phone photos in batches so no request exceeds the tunnel's size limit` | Real iPhone in Safari, 2026-11-30 (#43) | No full cull at a phone viewport (B-11, #38). Android Chrome out of scope (#43) |
| B-15 Public showcase | Integration, Frontend | `integration/test_public_deployment.py::test_ai_requests_are_limited_per_visitor` · `integration/test_public_deployment.py::test_files_outside_the_build_are_never_served` · `integration/test_public_deployment.py::test_the_cleanup_deletes_every_visitor_cull_and_keeps_operator_galleries` · `integration/test_showcase_load.py::test_five_phones_finish_a_twenty_photo_cull_at_the_same_time` · `web/app/PrivacyNotice.test.tsx::explains server storage and what is sent to Groq before any upload` | `scripts/showcase_load_test.py`: 5 of 5 phones finished (#44) | None |
| B-16 Sample galleries | Integration, Frontend, E2E | `integration/test_sample_galleries.py::test_sample_import_copies_files_and_keeps_sources` · `integration/test_sample_galleries.py::test_sample_projects_are_private_to_each_browser` · `web/app/SampleGallery.test.tsx::keeps a pending file and permits a retry when importing a sample fails` · `e2e/sample_galleries.spec.ts::two taps open an editable, saved sample brief and wait for Start cull` (opt-in) | Rehearsal steps in the README | None |
| B-23e Visual A/B comparisons | Frontend, E2E | `web/features/comparisons/ComparisonPage.test.tsx::renders exactly two current comparison photos and progress` · `web/features/comparisons/ComparisonPage.test.tsx::supports keyboard selection for visual culling` · `web/features/comparisons/ComparisonPage.test.tsx::chooses a photo with a horizontal swipe and ignores a short drag` · `web/features/comparisons/ComparisonPage.test.tsx::announces the selected side without exposing a camera filename` · `e2e/alpha_workflow.spec.ts::upload → brief/target → analysis → 5 A/B choices → proposal → remove → export` | Real iPhone through the public tunnel | None |
| B-23h Human-readable photo identity | Frontend | `web/features/comparisons/ComparisonPage.test.tsx::announces the selected side without exposing a camera filename` · `web/app/App.test.tsx::opens the first comparison from the completed analysis workflow` | None | Comparison filenames are removed. Stable gallery-wide Photo N labels and removal of filenames from analysis and review remain open in #66 |
| B-25 Screen-sized comparison images | Contract | `contract/test_display_images.py::test_a_phone_photo_is_served_at_screen_size` · `contract/test_display_images.py::test_the_original_upload_is_unchanged` · `contract/test_display_images.py::test_display_images_cannot_cross_project_boundaries` | iPhone through the tunnel | None |

## Gaps that apply to the whole suite

- **No CI yet.** The suite runs on a developer's machine before each PR (B-19, #48).
- **Selection quality is not tested.** Tests prove the cull is exactly K, reproducible and explained. Whether it is a *better* cull is B-17 (#46).
- **Real models are opt-in.** See "Skipped and opt-in tests".
- **Private galleries are never in the repository,** so the two permissioned-gallery cases skip.

## Keeping this map current

Finishing an issue includes updating this file. The [pull request template](../../.github/pull_request_template.md) asks for it. For each acceptance criterion, add or update a row with all five columns: the exact test names, any manual check, and the remaining gap (or "None").
