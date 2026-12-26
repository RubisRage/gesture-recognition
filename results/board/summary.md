# Phase 3 board verification summary

Timestamp: 2026-12-26T00:10:04.627078+00:00  
Overall: PASS (12/12 variants)

| Variant | Result | Tests |
|---|---|---|
| gesture_cnn_raw_live | PASS | 9/9 |
| gesture_cnn_raw_replay | PASS | 8/8 |
| gesture_cnn_fir_live | PASS | 8/8 |
| gesture_cnn_fir_replay | PASS | 8/8 |
| gesture_cnn_iir_live | PASS | 8/8 |
| gesture_cnn_iir_replay | PASS | 9/9 |
| gesture_snn_raw_live | PASS | 9/9 |
| gesture_snn_raw_replay | PASS | 8/8 |
| gesture_snn_fir_live | PASS | 8/8 |
| gesture_snn_fir_replay | PASS | 8/8 |
| gesture_snn_iir_live | PASS | 8/8 |
| gesture_snn_iir_replay | PASS | 9/9 |

## gesture_cnn_raw_live

- PASS **boot_info**: ping ok, info=gesture_cnn_raw_live, variant_id=0x47530000, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **source_stall_drop_gap**: source+ring stall -> drops=84, accepted=111, seq gaps=[85], overflow sticky set/cleared
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **source_ring_overwrite**: 10.5 s unread acquisition: 1088 samples, wrap=1, old slots overwritten, all 1024 retained seqs contiguous
- PASS **known_vector_through_core**: known golden vector runs through core in live build

## gesture_cnn_raw_replay

- PASS **boot_info**: ping ok, info=gesture_cnn_raw_replay, variant_id=0x47530010, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.1s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **replay_ring_wrap**: 1200 samples -> 43 windows, ring0 wrap_count=1, no samples missing/dropped

## gesture_cnn_fir_live

- PASS **boot_info**: ping ok, info=gesture_cnn_fir_live, variant_id=0x47530004, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.1s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **filter_output_stall**: ring stall 1.5 s -> drops=94, overflow sticky set, filter_err=0, accepted seq gaps=[95], next valid sample and full accepted filtered stream bit-exact
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **live_filter_warm_cold_parity**: live fir warm/cold verified bit-exact over full short capture (258/258 samples)

## gesture_cnn_fir_replay

- PASS **boot_info**: ping ok, info=gesture_cnn_fir_replay, variant_id=0x47530014, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **filter_parity_warm_cold_reset**: 300 real samples: warm, cold and warm-after-reset bit-exact vs ml.filters.fir_fixed; preload invisible

## gesture_cnn_iir_live

- PASS **boot_info**: ping ok, info=gesture_cnn_iir_live, variant_id=0x47530008, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **filter_output_stall**: ring stall 1.5 s -> drops=94, overflow sticky set, filter_err=0, accepted seq gaps=[95], next valid sample and full accepted filtered stream bit-exact
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **live_filter_warm_cold_parity**: live iir warm/cold verified bit-exact over full short capture (258/258 samples)

## gesture_cnn_iir_replay

- PASS **boot_info**: ping ok, info=gesture_cnn_iir_replay, variant_id=0x47530018, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **filter_parity_warm_cold_reset**: 300 real samples: warm, cold and warm-after-reset bit-exact vs ml.filters.iir_fixed; preload invisible
- PASS **iir_framing_short_long**: short/long frames -> zero output + err_count=2 + sticky; next valid sample matches model; clear works

## gesture_snn_raw_live

- PASS **boot_info**: ping ok, info=gesture_snn_raw_live, variant_id=0x47530001, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.3s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **source_stall_drop_gap**: source+ring stall -> drops=84, accepted=111, seq gaps=[85], overflow sticky set/cleared
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **source_ring_overwrite**: 10.5 s unread acquisition: 1088 samples, wrap=1, old slots overwritten, all 1024 retained seqs contiguous
- PASS **known_vector_through_core**: known golden vector runs through core in live build

## gesture_snn_raw_replay

- PASS **boot_info**: ping ok, info=gesture_snn_raw_replay, variant_id=0x47530011, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **replay_ring_wrap**: 1200 samples -> 43 windows, ring0 wrap_count=1, no samples missing/dropped

## gesture_snn_fir_live

- PASS **boot_info**: ping ok, info=gesture_snn_fir_live, variant_id=0x47530005, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.1s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **filter_output_stall**: ring stall 1.5 s -> drops=94, overflow sticky set, filter_err=0, accepted seq gaps=[95], next valid sample and full accepted filtered stream bit-exact
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **live_filter_warm_cold_parity**: live fir warm/cold verified bit-exact over full short capture (258/258 samples)

## gesture_snn_fir_replay

- PASS **boot_info**: ping ok, info=gesture_snn_fir_replay, variant_id=0x47530015, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **filter_parity_warm_cold_reset**: 300 real samples: warm, cold and warm-after-reset bit-exact vs ml.filters.fir_fixed; preload invisible

## gesture_snn_iir_live

- PASS **boot_info**: ping ok, info=gesture_snn_iir_live, variant_id=0x47530009, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **filter_output_stall**: ring stall 1.5 s -> drops=94, overflow sticky set, filter_err=0, accepted seq gaps=[95], next valid sample and full accepted filtered stream bit-exact
- PASS **live_acquire_10s**: 11 s: 1138 samples (103.5 Hz), 40 windows, q verified on 35 retained windows, idle 40/40, counts reconciled, last-window software+direct match
- PASS **live_filter_warm_cold_parity**: live iir warm/cold verified bit-exact over full short capture (258/258 samples)

## gesture_snn_iir_replay

- PASS **boot_info**: ping ok, info=gesture_snn_iir_replay, variant_id=0x47530019, scratch ok
- PASS **direct_golden_50**: all 50 frozen vectors match logits/pred/activity/encoder, flags=0 (2.2s)
- PASS **direct_boundary_5**: 5 boundary vectors match: all_zero, all_max, all_min, alternating_rails, edge_pattern
- PASS **direct_repeat_and_guards**: 4x back-to-back direct calls identical; guard-before/after/window flags all 0
- PASS **command_gating**: variant-inappropriate commands rejected with ERR_CMD/ERR_STATE
- PASS **replay_mailbox_path**: 400 samples -> 11 windows, start seqs 0..250, q bit-exact vs host, all core results == direct, counters reconciled
- PASS **replay_repeatable**: two identical 260-sample replay sessions give bit-identical q and model results
- PASS **filter_parity_warm_cold_reset**: 300 real samples: warm, cold and warm-after-reset bit-exact vs ml.filters.iir_fixed; preload invisible
- PASS **iir_framing_short_long**: short/long frames -> zero output + err_count=2 + sticky; next valid sample matches model; clear works

