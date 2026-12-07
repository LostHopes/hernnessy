# Hernnessy v1 — QA verification report

- **Status:** PASS (automated verification, confirmation re-run 2026-12-07). First verification failed with 9 red tests mapping to defects QA-01…QA-09 (+QA-10 observation); Build fixed all of them and the confirmation re-run is fully green (129 passed). Defect history and resolutions are preserved in §5/§5a. Remaining open items are the honestly-not-covered/manual items in §7–§8 (AC-43 semantics, E4/E12/E20/E22 surfaces, OQ3 terminal delivery, HC/NO_COLOR legibility) — none blocks the automated verdict, all are listed explicitly rather than fake-passed. No source was edited by QA at any point, and no test was changed in the confirmation run.
- **Specs verified against:** `docs/requirements/agent-harness.md` (APPROVED v1.0, FR-1…FR-35, AC-1…AC-69), `docs/tui/agent-harness.md` (APPROVED, §§3–9, §10 OQ1–OQ19, §11.2 P-* inventory, §9 E1–E22).
- **Date:** 2026-12-07. **Files written by QA:** `tests/test_pilot.py` (52 tests), `tests/test_gaps.py` (37 tests), this report. Pre-existing suites (`test_permissions`, `test_tools`, `test_config`, `test_sessions`, `test_loop`, 40 tests) were read first and not modified or duplicated.

## 1. Verdict summary

| Requirement group | Verdict |
|---|---|
| Agent loop (FR-1…4) | PASS — incl. AC-7 batch-interrupt after QA-04 fix (`uncancel` + `_save_quiet` + synthesis) |
| Provider (FR-5…7) | PASS (401/timeout/retry/redaction covered; exhausted-retry wording E12/E13 unasserted) |
| Tools (FR-8…14) | PASS at domain level (schemas, bounds, truncation, symlink escape, cwd) |
| Permissions (FR-15…18) | PASS — incl. palette trap under modal (QA-03 fix); kind-based read default verified not to weaken AC-30/32 (§5a) |
| Subagents (FR-19…21) | PASS except AC-43 concurrency (not covered — BA ambiguity A1) |
| Sessions (FR-22…25) | PASS (atomic, schema guard/migration, export redaction, picker flows) |
| TUI (FR-26…32) | PASS (automated) — QA-01/02/03/05/06/07/08/09 all fixed and green; real-terminal items remain manual (§7) |
| Config (FR-33…35) | PASS — settings UI incl. P-SET-06 theme after QA-09 hex fix |

**Totals (confirmation):** 129 collected → **129 passed** (exit 0). First verification was 120 passed / 9 failed (exit 1), the 9 failures being exactly the defect tests; no test was skipped, xfailed, or weakened in either run, and no test was edited for the confirmation. Baseline before QA changes was 40 passed (exit 0).

## 2. Commands run (documented verify sequence, single unchained calls)

Baseline (before adding tests):

| Command | Exit | Key output |
|---|---|---|
| `.venv/bin/uv run --all-groups ruff check .` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups ruff format --check .` | 0 | 24 files already formatted |
| `.venv/bin/uv run --all-groups ty check` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups pytest -q` | 0 | 40 passed |

Final (after QA tests; `ruff format .` was run once to format the two new test files — 2 files reformatted, 24 unchanged — then re-checked):

| Command | Exit | Key output |
|---|---|---|
| `.venv/bin/uv run --all-groups ruff check .` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups ruff format --check .` | 0 | 26 files already formatted |
| `.venv/bin/uv run --all-groups ty check` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups pytest -q` | **1** | **9 failed, 120 passed** in 82.17s (not exit 5; tests were collected) |

Confirmation re-run (after Build's QA-01…QA-10 fixes), same documented sequence, single unchained calls:

| Command | Exit | Key output |
|---|---|---|
| `.venv/bin/uv run --all-groups ruff check .` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups ruff format --check .` | 0 | 27 files already formatted |
| `.venv/bin/uv run --all-groups ty check` | 0 | All checks passed |
| `.venv/bin/uv run --all-groups pytest -q` | **0** | **129 passed in 79.41s** |

Targeted re-run of the 9 previously-red tests plus `tests/test_permissions.py` (9 tests) and the symlink/intersection gap tests: **21 passed** — each QA-01…QA-09 named test passes individually, with no skips. QA-10 has no dedicated test; its evidence is that the P-PAL-06/P-CHAT-06 tests now exit their `run_test` contexts cleanly (previously teardown raised `WorkerFailed: NoMatches`).

Note: there is no pytest-asyncio in the environment, so Pilot tests are sync wrappers around `asyncio.run(...)` (same pattern as the existing loop tests); no dependency was added. Pilot tests run at `size=(80, 24)` with a fake async transport injected via `Runner(..., transport=...)` before `run_test`, asserting `.content` substrings and focused-widget identity — never spinner frames.

## 3. Traceability — acceptance criteria AC-1…AC-69

Legend: PASS = covered by passing test(s); PARTIAL = covered with a stated gap; FAIL = covering test is red (defect); NOT COVERED = no test.
Test file key: `loop`/`tools`/`config`/`sessions`/`perms` = pre-existing suites; `gaps` = `tests/test_gaps.py`; `pilot` = `tests/test_pilot.py`.

| AC | Verdict | Covering test(s) / gap note |
|---|---|---|
| AC-1 | PASS | `loop::test_text_only_turn`; `pilot` P-CHAT-02 |
| AC-2 | PASS | `loop::test_tool_approved_once_executes`, `test_tool_denied_by_user_is_fed_back` (2nd request carries result) |
| AC-3 | PASS | `gaps::test_tool_rounds_execute_in_order` |
| AC-4 | PASS | `pilot` P-CHAT-05 (types mid-stream, Enter blocked) |
| AC-5 | PASS | `gaps::test_midstream_error_keeps_partial_marked_error` |
| AC-6 | PASS | `pilot` P-CHAT-08 (`(aborted)` + idle). Exact <1 s latency not measured — polling asserts within pause |
| AC-7 | PASS | `pilot` P-CHAT-09 (single tool → `interrupted`); `gaps::test_interrupted_batch_keeps_wire_valid` passes after QA-04 fix (both calls `interrupted`, wire-valid) |
| AC-8 | PASS | `pilot` P-CHAT-08 second prompt succeeds |
| AC-9 | PARTIAL | `loop::test_max_iterations_stops` (notice emitted, 2 requests). Exact E15 copy not asserted |
| AC-10 | PASS | `loop::test_retryable_error_then_success`; `gaps::test_timeout_then_success_retries_with_status`; `pilot` P-CHAT-14 (attempts in debug buffer). Backoff timing not asserted |
| AC-11 | PASS | `gaps::test_provider_401_not_retried_and_secret_redacted` |
| AC-12 | PASS | `loop::test_context_limit_blocks_without_request`; `pilot` P-CHAT-13 |
| AC-13 | PASS | Fake-transport captures in `loop`/`gaps` (configured URL/model payload, parsed text+tools). No live-provider contract test (by design, MockTransport) |
| AC-14 | PASS | `pilot` E3 banner test (names var, no request). Runner-level missing-key error block itself not separately domain-tested |
| AC-15 | PASS | `pilot` P-PAL-03, P-SET-03 |
| AC-16 | PASS | `gaps::test_provider_401_not_retried_and_secret_redacted` (401 in text, canary absent) |
| AC-17 | PARTIAL | `gaps::test_timeout_then_success_retries_with_status`. Exhausted-timeout E13 wording not asserted |
| AC-18 | PASS | `gaps::test_tool_schemas_sent_match_registry`, `test_disabled_tool_excluded_from_schemas_and_registry` |
| AC-19 | PASS | `gaps::test_unknown_tool_error_fed_back_no_crash`, `test_missing_required_argument_error_fed_back`, `test_malformed_json_arguments_error_fed_back` |
| AC-20 | PASS | `tools::test_read_file_inside`; `gaps::test_read_truncation_marker_states_omitted_lines` |
| AC-21 | PASS | `tools::test_read_outside_*`; `gaps::test_symlink_escape_refused` |
| AC-22 | PASS | `tools::test_write_atomic_no_tmp_left`; `gaps::test_write_reports_bytes_and_lines` |
| AC-23 | PASS | `tools::test_edit_exactly_once`, `test_edit_preserves_non_utf8_bytes` |
| AC-24 | PASS | `tools::test_shell_echo`, `test_shell_timeout_kills_process_tree`; `gaps::test_shell_runs_in_workspace_and_truncates` |
| AC-25 | PARTIAL | `tools::test_shell_timeout_kills_process_tree` (timeout path). User-cancel path: `pilot` P-CHAT-09 terminates the tool but does not assert child-pid death |
| AC-26 | PARTIAL | `tools::test_shell_nonzero_exit_is_error` (direct). Loop-level nonzero→error-result assertion is implicit via ToolError handling, not separately captured |
| AC-27 | PASS | `tools::test_write_glob_and_grep`; `gaps::test_glob_bound_truncation_notice` |
| AC-28 | PASS | `tools::test_write_glob_and_grep`; `gaps::test_grep_bound_truncation_notice` |
| AC-29 | PASS | `tools::test_truncate_marker`; `gaps` read/shell truncation markers with omitted counts |
| AC-30 | PARTIAL | Read outside + symlink + `loop::test_rule_pattern_cannot_escape_workspace`. Write/edit share `resolve_inside` but are not individually escape-tested |
| AC-31 | PASS | `perms::test_last_match_wins`, `test_describe_names_deciding_rule`; `pilot` P-APR-01 (meta names rule) |
| AC-32 | PASS | `perms::test_default_*` (4 tests) |
| AC-33 | PARTIAL | `pilot` P-APR-01 (exact command+cwd in detail), P-APR-07 (still open after 1.2 s, deny focused). "Indefinitely" beyond that rests on `push_screen_wait` code path, not a clock-advance test |
| AC-34 | PASS | `loop::test_tool_denied_by_user_is_fed_back`; `pilot` P-APR-02 |
| AC-35 | PASS | `pilot` P-APR-04 (persists project-only, 2nd call auto-runs); revoke via `pilot` P-SET-07 |
| AC-36 | PASS | `loop` deny tests; `gaps::test_shell_compound_command_not_auto_allowed_by_prefix_rule`, `test_parent_deny_rule_intersects_child_allow` |
| AC-37 | PASS | `pilot` P-SET-07; `config::test_remembered_rules_roundtrip` |
| AC-38 | PASS | `gaps::test_child_deny_rule_intersects_parent_allow`, `test_parent_deny_rule_intersects_child_allow` |
| AC-39 | PASS | `gaps::test_child_fresh_context_and_model_pin`, `test_child_cannot_delegate_depth_one`; `loop::test_subagent_tools_restriction_enforced` |
| AC-40 | PASS | `gaps::test_child_provider_error_returns_error_to_parent`, `test_delegate_unknown_agent_error_no_child_call` |
| AC-41 | PARTIAL | `gaps::test_load_definitions_invalid_and_duplicate_skipped`, `test_parse_definition_rejects_unknown_tool`. Chat notice (E19) and Settings→Subagents rows not UI-tested |
| AC-42 | PASS | `loop::test_subagent_tools_restriction_enforced`; `gaps` permission-intersection tests |
| AC-43 | NOT COVERED | Concurrency limit unverified. A semaphore exists (`loop.py:230`, used `:759`) but the parent executes batch calls sequentially, so >1 concurrency and queue-vs-refuse semantics are unobservable in current tests. §11 Q5 leaves the semantics/defaults BA-owned — flagged in §7 |
| AC-44 | PASS | `gaps::test_cancel_during_child_tells_parent_interrupted` |
| AC-45 | PASS | `gaps::test_child_fresh_context_and_model_pin` (parent holds only delegate result) + intersection tests (single parent tool msg) |
| AC-46 | PASS | `gaps::test_session_file_fields_after_tool_turn`; `sessions::test_save_load_roundtrip_and_atomic` |
| AC-47 | PASS | `gaps::test_crash_mid_write_leftover_tmp_ignored`; `sessions` atomic test |
| AC-48 | PASS | `sessions::test_list_entries_order_and_delete`; `pilot` P-PICK-01/02, P-PAL-05 |
| AC-49 | PASS | `pilot` P-PICK-04 (rename), P-PICK-05 (delete confirm) |
| AC-50 | PASS | `sessions::test_newer_schema_refused_and_listed`, `test_older_schema_migrates_with_backup`; `pilot` P-PICK-08 |
| AC-51 | PARTIAL | `sessions::test_export_markdown_and_jsonl_overwrite`; `gaps::test_export_redaction_setting_on_and_off`. Palette export actions/E21 notice not Pilot-run |
| AC-52 | PARTIAL | `pilot` P-CHAT-01 visibility at 80×24. Horizontal wrapping of a >80-cell line not explicitly asserted |
| AC-53 | PASS | `pilot::test_pilot_larger_terminal_grows_transcript_only` |
| AC-54 | PARTIAL | `pilot` P-CHAT-12 (malformed Markdown survives). Headings/lists/code element rendering not asserted beyond text presence |
| AC-55 | PASS | `pilot` P-CHAT-10 (cursor toggle expand/collapse); titles asserted in P-CHAT-09/APR tests |
| AC-56 | PASS | `pilot` P-CHAT-07 passes after QA-08 fix (auto heights + layout refresh; jump button appears/works) |
| AC-57 | PASS | `pilot` P-CHAT-03 passes after QA-02 fix (newline inserts, typing continues, sends). Real-terminal ctrl+enter delivery additionally manual (OQ3, §7) |
| AC-58 | PASS | `pilot` P-CHAT-04 |
| AC-59 | PASS | Status-word asserts across `pilot` suite (idle/streaming/running tool/waiting approval) + model segment; `retrying` word via `gaps` StatusChanged + P-CHAT-14 debug buffer |
| AC-60 | PASS | `pilot` P-CHAT-06 passes after QA-06 fix — full scenario incl. completion halves (no block/no `{` mid-args, collapsed `done` block after) |
| AC-61 | PASS | Deny-default + tab trap (`pilot` P-APR-01/03) and palette-under-modal (`pilot` P-PAL-06) all pass after QA-03 fix |
| AC-62 | PASS | `pilot` P-APR-05 (pagedown moves detail scroll), P-APR-06 (diff lines) |
| AC-63 | PARTIAL | `pilot` P-PAL-01/02/03/04/05 pass. Palette debug/export/reload/quit hits exist in `palette_items()` but were not all Pilot-executed |
| AC-64 | PASS | `gaps::test_debug_log_redacts_secrets_before_drawer` and `pilot` drawer test (ctrl+d from input focus + redaction asserts) both pass after QA-07 fix |
| AC-65 | PASS | `config::test_precedence_project_over_global_over_default`; `gaps::test_effective_config_lines_tag_sources`; `pilot` P-SET-08 |
| AC-66 | PASS | `config::test_invalid_type_refuses_to_start`; `gaps::test_main_refuses_invalid_config_with_exit_2` (E2, exit 2, stderr); `pilot` P-SET-02 |
| AC-67 | PASS | `pilot` P-SET-04 (set + MISSING + tree scan for key value); `gaps::test_save_project_settings_never_writes_key_value` |
| AC-68 | PARTIAL | `gaps::test_disabled_tool_excluded_from_schemas_and_registry`, `test_effective_rules_order_and_last_match_wins`; `pilot` P-SET-07 (sources). Workspace-root "next session" timing and output-limit field not Pilot-tested |
| AC-69 | PASS | `gaps::test_reload_definitions_picks_up_new_file`, `test_opencode_agent_files_not_imported` |

Counts (confirmation): PASS 56, PARTIAL 12 (AC-9, 17, 25, 26, 30, 33, 41, 51, 52, 54, 63, 68), FAIL 0, NOT COVERED 1 (AC-43) — total 69. (First verification was PASS 50 / PARTIAL 13 / FAIL 5 / NOT COVERED 1.)

## 4. Traceability — Pilot scenarios (§11.2) and E-catalogue

| ID | Verdict | Test / note |
|---|---|---|
| P-CHAT-01 | PASS | Seeded launch (`test_pilot_launch_idle_empty_session`) and fresh-no-sessions launch (`test_pilot_fresh_launch_without_sessions_creates_empty_chat`, QA-01 fixed) both pass |
| P-CHAT-02 | PASS | `test_pilot_send_text_reply_and_back_to_idle` |
| P-CHAT-03 | PASS | QA-02 fixed (`ctrl+enter` inserts newline, typing/sending continue) |
| P-CHAT-04 | PASS | `test_pilot_history_up_down_recalls_prompts` |
| P-CHAT-05 | PASS | `test_pilot_streaming_input_editable_but_send_blocked` |
| P-CHAT-06 | PASS | QA-06 fixed — full scenario incl. completion halves (collapsed `done` block appears after args complete) |
| P-CHAT-07 | PASS | QA-08 fixed (virtual height grows; jump-to-latest appears and returns focus to `#input`) |
| P-CHAT-08 | PASS | `test_pilot_abort_streaming_then_next_prompt_works` |
| P-CHAT-09 | PASS | `test_pilot_chat_tool_interrupt_confirm_marks_interrupted` |
| P-CHAT-10 | PASS | `test_pilot_chat_transcript_cursor_toggles_tool_block` |
| P-CHAT-11 | NOT COVERED (UI) | Truncation marker covered at domain level (`gaps` AC-29 tests); expanded-output UI marker not asserted |
| P-CHAT-12 | PASS | `test_pilot_chat_malformed_markdown_does_not_crash` |
| P-CHAT-13 | PASS | `test_pilot_chat_context_limit_blocks_request` |
| P-CHAT-14 | PASS | `test_pilot_chat_retry_then_success` (final text + 3 requests + retrying in debug buffer; transient status word not caught) |
| P-CHAT-15 | PASS | `test_pilot_too_small_at_79_and_23` |
| P-APR-01 | PASS | `test_pilot_approval_deny_focus_rule_and_esc` |
| P-APR-02 | PASS | same test (Esc deny, no execution, refusal to model) |
| P-APR-03 | PASS | `test_pilot_approval_tab_cycle_stays_in_modal` |
| P-APR-04 | PASS | `test_pilot_approval_always_allow_persists_project_only` |
| P-APR-05 | PASS | `test_pilot_approval_long_command_pagedown_scrolls_detail` |
| P-APR-06 | PASS | `test_pilot_approval_edit_detail_shows_diff_lines` |
| P-APR-07 | PASS | `test_pilot_approval_has_no_timeout` (open after 1.2 s; focus returns to `#input` also in P-APR-02 test) |
| P-PAL-01 | PASS | `test_pilot_palette_new_session` |
| P-PAL-02 | PASS | `test_pilot_palette_cancel_turn_only_when_active` (discover source + palette opens/closes) |
| P-PAL-03 | PASS | `test_pilot_palette_switch_model_updates_footer` |
| P-PAL-04 | PASS | `test_pilot_palette_escape_runs_nothing_and_refocuses` |
| P-PAL-05 | PASS | `test_pilot_palette_switch_to_session_by_title` |
| P-PAL-06 | PASS | QA-03 fixed (`action_command_palette` override suppresses palette under `ApprovalModal`) |
| P-PICK-01…08 | PASS (all) | `test_pilot_picker_*` (recency/marker, switch, filter+draft, rename, delete, empty, no-match, newer-schema) |
| P-SET-01 | PASS | `test_pilot_settings_tab_switching` |
| P-SET-02 | PASS | `test_pilot_settings_invalid_timeout_blocks_save` |
| P-SET-03 | PASS | `test_pilot_settings_save_model_updates_footer` |
| P-SET-04 | PASS | `test_pilot_settings_env_status_set_and_no_key_field`, `test_pilot_settings_env_missing_status` |
| P-SET-05 | PASS | `test_pilot_settings_dirty_escape_confirm_flow` |
| P-SET-06 | PASS | QA-09 fixed (hex theme colours; app exits cleanly, `app.theme`/reduce-motion applied) |
| P-SET-07 | PASS | `test_pilot_settings_delete_remembered_rule_only` |
| P-SET-08 | PASS | `test_pilot_settings_effective_config_tags_project_source` (`[project]` tag; provider-source variant — see BA note §7) |
| P-SET-09 | PASS | Asserted inside P-SET-03 test (ctrl+s saves, screen stays Settings) |
| P-HLP-01 | PASS | QA-05 fixed (`question_mark` key name accepted; Esc returns focus to transcript) |
| P-HLP-02 | PASS | `test_pilot_help_types_question_mark_in_input` |
| P-CNF-01 | PARTIAL | Stay half PASS (`test_pilot_quit_while_streaming_confirm_stay_keeps_turn`); "Quit anyway → exits" half not run (idle-exit path proven by P-CNF-02) |
| P-CNF-02 | PASS | `test_pilot_quit_idle_from_transcript_exits_without_confirm` |
| P-CNF-03 | PASS | `test_pilot_q_types_in_input` |

E-catalogue (§9): E1 PASS (P-CHAT-15), E2 PASS (`gaps` main exit-2), E3 PASS, E4 (no-profile banner) NOT COVERED, E5 PASS (seeded and fresh launches), E6 PASS (P-PICK-06), E7 PASS (P-PICK-07), E8 PASS (P-PICK-08), E9 PARTIAL (migration domain-tested; chat notice copy not Pilot-asserted), E10 PASS, E11 PASS, E12 NOT COVERED (exhausted-retry copy), E13 PARTIAL (timeout retry path; exhausted copy unasserted), E14 PASS, E15 PARTIAL (notice emitted; exact copy unasserted), E16 PASS, E17 PASS, E18 PASS, E19 PARTIAL (domain skip reporting; UI surfaces untested), E20 NOT COVERED (loading indicator), E21 PARTIAL (export files tested; notice untested), E22 NOT COVERED (save-failure injection).

## 5. Defects (for Build; reproduction = the named red test)

### QA-01 — BLOCKER: fresh launch with no saved sessions has no active session; first prompt is lost
- **Where:** `src/hernnessy/app.py:908` (`self.session = self.store.most_recent()` may be `None`); `ChatScreen.on_mount` renders nothing for `None`; `_turn_worker` returns immediately when `app.session is None` (`app.py:624-625`).
- **Spec:** OQ1 ("resume most-recent; empty chat if none"), E5, P-CHAT-01, FR-1.
- **Repro:** `tests/test_pilot.py::test_pilot_fresh_launch_without_sessions_creates_empty_chat` — launch with empty data dir → `app.session is None`. Consequence verified by reading the send path: typing a prompt appends the user block, clears the input, and the worker exits without any model request. A first-time user cannot use the app without first creating a session via picker/palette.
- **Expected:** startup creates/opens an empty session (in-memory at minimum) and shows the E5 empty-session notice.

### QA-02 — MAJOR: `ctrl+enter` raises TypeError (app fatal in Pilot)
- **Where:** `src/hernnessy/app.py:168` — `await self.insert("\n")`; in Textual 8.2.8 `TextArea.insert` returns an `EditResult` synchronously, so awaiting raises `'EditResult' object can't be awaited`. The newline is inserted, then the exception propagates out of the key handler and kills the app's message pump (surfaced by `run_test` on exit).
- **Spec:** AC-57, P-CHAT-03, OQ3.
- **Repro:** `tests/test_pilot.py::test_pilot_ctrl_enter_inserts_newline_then_send` — input ends as `"line1\n"` and typing stops; traceback captured in test output.
- **Expected:** newline inserted, focus retained, subsequent typing/sending works. (Real-terminal ctrl+enter delivery remains a manual OQ3 check — §6.)

### QA-03 — MAJOR: command palette opens over the approval modal (focus trap broken)
- **Where:** `src/hernnessy/screens.py:110` — `ApprovalModal` declares a priority `ctrl+p` noop binding, but the built-in palette still opens (`type(app.screen)` is `CommandPalette` after `ctrl+p`).
- **Spec:** AC-61, P-PAL-06, §5.4 ("everywhere except approval modal").
- **Repro:** `tests/test_pilot.py::test_pilot_palette_blocked_under_approval_modal`.
- **Expected:** palette does not open; `#btn-deny` stays focused. Impact beyond the spec line: palette hits (Settings/Quit/switch) become reachable while a blocking approval is pending.

### QA-04 — MAJOR: interrupted multi-call batch leaves wire-invalid conversation (review fix incomplete)
- **Where:** `src/hernnessy/loop.py:504-531` — after a tool is interrupted, `await save()` at `:506` re-raises `CancelledError` (task already cancelling), so the remaining-calls synthesis at `:507-531` never runs.
- **Spec:** AC-7 ("recorded as interrupted", every call must have a result for the next wire request), NFR-2.
- **Repro:** `tests/test_gaps.py::test_interrupted_batch_keeps_wire_valid` — cancel during first of two calls in one response → session holds only the first `interrupted` result; `to_wire()` then has an assistant `tool_calls` entry with no matching tool result. The persisted session will send a malformed conversation on the next turn.
- **Expected:** both calls recorded `interrupted`; wire validity invariant holds. Note the single-call UI path (P-CHAT-09) passes, which is why this hid.

### QA-05 — MODERATE: `?` help shortcut unreachable from transcript focus
- **Where:** `src/hernnessy/app.py:782` — `event.key == "?"`; Textual delivers the key name `question_mark` (character `?`), so the branch never fires. (Typing `?` in the input still works, which is why P-HLP-02 passes.)
- **Spec:** P-HLP-01, §1.5 (`?` binding, input-not-focused scope).
- **Repro:** `tests/test_pilot.py::test_pilot_help_from_transcript_and_escape_refocuses` — screen stays `ChatScreen`.
- **Expected:** help opens from transcript focus; palette "Help / keybindings" remains the fallback meanwhile.

### QA-06 — MINOR: `calling <tool>…` placeholder rendered as `calling · <tool>`
- **Where:** `src/hernnessy/loop.py:424-426` emits `StatusChanged("calling", name)`, rendered by the generic `activity · detail` grammar in `app.py` `_render_status`.
- **Spec:** AC-60/D17 and TUI §3.5 (activity word *is* `calling <tool>…`). Observed status: `calling · read_file`.
- **Repro:** `tests/test_pilot.py::test_pilot_chat_calling_placeholder_no_partial_block` (fails on the wording assert; the no-block/no-`{` asserts after it were not reached, so those halves are unverified — flagged for BA, §7).
- **Expected:** satisfy §3.5 grammar or amend the spec (see §7 ambiguity A2).

### QA-07 — MODERATE: `ctrl+d` debug toggle swallowed by TextArea when input focused
- **Where:** `src/hernnessy/app.py` ChatScreen `BINDINGS` (`ctrl+d`, not priority) vs Textual `TextArea`'s own `ctrl+d` = delete-char binding (`.venv/.../textual/widgets/_text_area.py:363`). With `#input` focused (the default state after any turn), the drawer never toggles.
- **Spec:** FR-32, TUI §1.5/§3.6 (`ctrl+d` chat-scope toggle; drawer must not steal focus, implying it works with input focused).
- **Repro:** `tests/test_pilot.py::test_pilot_debug_drawer_toggle_and_redaction` — drawer display stays `none`. Redaction itself is proven at domain level (`gaps::test_debug_log_redacts_secrets_before_drawer`).
- **Expected:** `ctrl+d` toggles from input focus too (palette toggle is the current workaround).

### QA-08 — MODERATE: streamed long output never makes transcript scrollable; jump-to-latest never appears
- **Where:** chat transcript / Markdown streaming path (`app.py` `_ensure_assistant`/`_md_write`, `_sync_jump_button` at `:346-349`).
- **Evidence:** probe during P-CHAT-07 (20+ streamed paragraphs, turn still running): `transcript.virtual_size == Size(80, 14)`, `max_scroll_y == 0`, `is_vertical_scroll_end == True` even at `scroll_y == 0` after two `pageup` presses. So PageUp is a no-op and the jump button condition can never become true mid-stream.
- **Spec:** AC-56, P-CHAT-07.
- **Repro:** `tests/test_pilot.py::test_pilot_scroll_up_midstream_shows_jump_to_latest` (times out waiting for `jump_visible()`).
- **Expected:** streamed content grows virtual height; scrolling up mid-stream sticks and shows `↓ jump to latest`. If this is a headless-only MarkdownStream layout lag, Build should demonstrate the contrary in Pilot — the same layout engine runs in both.

### QA-09 — MAJOR: selecting the high-contrast theme fatals the app on exit
- **Where:** theme registration `src/hernnessy/app.py:882-898` (`hernnessy-high-contrast`) and/or the settings save-apply path (`apply_settings_side_effects`).
- **Evidence:** `test_pilot_settings_theme_and_reduce_motion_apply` passes its in-app asserts (`app.theme == "hernnessy-high-contrast"`, `app.reduce_motion is True`), then `run_test` exit raises through Textual's `_fatal_error`, itself masked by a Rich `ReprError` (`'ColorSystem' object has no attribute 'primary'`) while rendering the original exception's traceback. The underlying exception is therefore not yet identified — Build must reproduce and unmask it.
- **Spec:** P-SET-06, NFR-11, OQ12.
- **Repro:** the named test (Settings → General → theme `hernnessy-high-contrast` + reduce-motion → `ctrl+s` → exit).

### QA-10 — MINOR (observation): turn worker queries DOM unguarded on shutdown paths
- When a Pilot test failed mid-turn (QA-03/QA-06 runs), teardown raised `WorkerFailed: NoMatches('#status-bar'/'#transcript' on ChatScreen)` from `_turn_worker`'s `finally`/`except` blocks (`app.py:629-637`) querying widgets during screen teardown. Not counted as a primary failure (it only appeared during test teardown after a primary assert), but the same unguarded queries run on the quit-while-running path; Build should confirm that path cannot raise.

## 5a. Resolution confirmation (2026-12-07 re-run)

All of QA-01…QA-10 are **RESOLVED** as fixed by Build and confirmed green by the named test (targeted re-run 21 passed; full suite 129 passed). No QA test was edited for this confirmation — the original red tests pass unchanged against the fixed source.

| Defect | Fix (as applied by Build) | Confirming test |
|---|---|---|
| QA-01 | `on_mount` creates in-memory empty session when none saved | `test_pilot_fresh_launch_without_sessions_creates_empty_chat` |
| QA-02 | `ChatInput` ctrl+enter no longer awaits sync `insert` | `test_pilot_ctrl_enter_inserts_newline_then_send` |
| QA-03 | `HernnessyApp.action_command_palette` override suppresses palette when top screen is `ApprovalModal` | `test_pilot_palette_blocked_under_approval_modal` |
| QA-04 | `Task.uncancel()` at all CancelledError handlers; loop-level catch synthesizes current-call interrupted result; `_save_quiet` (uncancel + retry-once) | `test_interrupted_batch_keeps_wire_valid` (+ P-CHAT-09 still passes) |
| QA-05 | `?` accepts `question_mark` key name (`app.py:813`) | `test_pilot_help_from_transcript_and_escape_refocuses` |
| QA-06 | Loop emits ``StatusChanged(f"calling {name}…")``; app phase mapping handles prefix | `test_pilot_chat_calling_placeholder_no_partial_block` (full scenario) |
| QA-07 | `ChatInput` intercepts `ctrl+d` → `ToggleDebugRequested` message | `test_pilot_debug_drawer_toggle_and_redaction` |
| QA-08 | Assistant box + Markdown heights `auto` (live and restored) + `refresh(layout=True)` after streamed writes | `test_pilot_scroll_up_midstream_shows_jump_to_latest` |
| QA-09 | High-contrast theme colours changed from `ansi:` strings to hex | `test_pilot_settings_theme_and_reduce_motion_apply` (clean exit) |
| QA-10 | `_render_status`/`_sync_jump_button`/`_append_error` guard `NoMatches` in teardown | Indirect: P-PAL-06/P-CHAT-06 now exit `run_test` contexts cleanly |

**Semantic change reviewed — kind-based read default (AC-30/32):** permission defaults now also auto-allow when the registry tool's `kind == "read"` (in addition to the name-based `READ_TOOLS` set), which is what lets QA-04's synthetic `slow_tool` (kind=read) execute and be interrupted. QA confirms this does **not** weaken AC-30/32: (1) explicit rules still take precedence — the last-match block runs before the kind branch (`permissions.py:105-113`); (2) outside-workspace denial sits in the same branch (`:119-120`), covered by `test_permissions` (9 tests, incl. outside-read deny), `gaps::test_symlink_escape_refused`, and the intersection tests — all green in the targeted 21-test re-run; (3) `tool_kind` is sourced from the registry `Tool.kind` (`loop.py:659`), never from model-supplied arguments, so a model cannot self-declare read access; (4) mutate/shell kinds still fall through to `ask`. For the fixed v1 tool set, behaviour is unchanged (the five read tools were already auto-allowed by name).

## 6. Regression check of the prior code-review fixes

All confirmed still passing: process-group kill (`tools::test_shell_timeout_kills_process_tree`, plus P-CHAT-09 interrupt), normalized permission matching (`loop::test_rule_pattern_cannot_escape_workspace`, `gaps::test_absolute_path_matches_relative_rule`, `gaps::test_shell_compound_command_not_auto_allowed_by_prefix_rule`), subagent tool restriction (`loop::test_subagent_tools_restriction_enforced`), atomic writes (`tools`/`sessions` atomic tests + `gaps` crash-tmp test), always-allow persistence+sync (`loop::test_always_allow_persists_and_syncs` + P-APR-04), shell nonzero = error (`tools::test_shell_nonzero_exit_is_error`), schema-version guard (`sessions` newer/older tests + P-PICK-08), merge-based config save (`config::test_provider_merge_field_level`, `test_save_project_settings_roundtrip`), per-iteration assistant blocks (session-level order in `gaps::test_tool_rounds_execute_in_order`; UI block-per-iteration not directly asserted). Interrupted-batch synthesis (QA-04) initially did **not** survive real task cancellation; after the `uncancel`/`_save_quiet` fix it passes `test_interrupted_batch_keeps_wire_valid` under genuine `task.cancel()`. Export redaction remains partially covered: store-level on/off passes; the `redact_exports` setting wiring through the palette action is not Pilot-run. Thread-offloaded I/O is not directly observable by these tests (code uses `asyncio.to_thread` for saves/tool calls); no responsiveness stall was observed in Pilot runs.

## 7. Not automatable headless / manual checks (not fake-passed)

- **OQ3 `ctrl+enter` real-terminal delivery** (kitty protocol vs plain Enter): the handler defect (QA-02) is fixed and Pilot synthetic delivery works end-to-end (insert + continue typing + send); whether a given real terminal delivers a distinguishable `ctrl+enter` still needs `textual keys` on target terminals per TUI §11.1. Do not improvise a different key.
- **`ctrl+s` under XON/XOFF terminals** (OQ2): palette fallback verified headless (P-PAL-05); flow-control terminals remain manual.
- **Collapsible glyph rendering** (▸/▾ duplication in real terminals): headless tests assert title text and `collapsed` state only.
- **High-contrast legibility + NO_COLOR run** (OQ12/OQ16, NFR-11): legibility is a human-terminal judgement on real backgrounds; the QA-09 exit fatal is fixed (hex colours) and confirmed headless, but perceived contrast still needs a terminal. NO_COLOR honouring by Textual 8.2.8 remains a build check per §11.1.
- **AC-6 <1 s abort bound**: asserted as "aborted within polling pauses", not a measured 1 s bound.
- **Screen-reader support**: explicitly an open question in requirements (NFR-11), not a v1 promise; nothing to pass/fail.

## 8. Ambiguities flagged back to the Business Analyst

- **A1 (AC-43):** subagent concurrency semantics are unspecified — queue or refuse when the limit is hit, and what are the intended defaults? Current tests cannot distinguish; a ruling is needed before AC-43 can be marked covered.
- **A2 (AC-60):** RESOLVED by Build matching TUI §3.5's exact grammar (`calling <tool>…`); P-CHAT-06 now passes in full including its completion halves. No BA ruling needed unless the grammar is later revisited.
- **A3 (P-SET-08):** the scenario's "project overrides global `model`" tagging was verified via the `[project]` provider-source line plus domain-level precedence tests (`gaps::test_effective_config_lines_tag_sources` asserts `theme … [project]` / `max_iterations … [global]` exactly). No spec change needed; noted for precision.
- **A4 (E4/E12/E20/E22):** no-profile banner, exhausted-retry copy, loading indicator, and settings-save-failure surfaces have no failing evidence — they are simply untested; prioritise if v1.1 scope allows.

## 9. Bottom line (confirmation)

**PASS.** Build fixed QA-01…QA-10 without any QA test changes; the documented sequence (ruff → format --check → ty → pytest) now exits 0 at every step with **129 passed**. Remaining open items are non-blocking and explicitly tracked, not hidden: AC-43 concurrency semantics await a BA ruling (A1); E4/E12/E20/E22 surfaces and the P-CNF-01 quit-anyway half are untested rather than failing (A4); OQ3 terminal ctrl+enter delivery, XON/XOFF, glyph rendering, and HC/NO_COLOR legibility are real-terminal manual checks (§7). None of these is a known defect in the automated surface.
