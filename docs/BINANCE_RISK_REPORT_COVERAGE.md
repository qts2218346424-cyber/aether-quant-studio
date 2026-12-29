# Binance risk report: fixes and offline regression map

These IDs are from the report, not pytest collection counters.

| Finding | Handling | Scenario |
|---|---|---|
| H-01 | Removed blanket cancellation after reduction; directional cleanup only after confirmed flat | 17 |
| H-02 | Admission by symbol and entry lane; stable ID/checkpoint per exchange write plus durable HTTP replay keys for chart, ranking and close. Clients supply and reuse Idempotency-Key; omitted keys denote new requests | 16, 21, 22 |
| H-03 | Chart, manual, recommendation, strategy, pyramid/pullback, and grid initial/re-entry hard gates | 14, 19 |
| H-04 | Simulated account settings blocked; mode switch synchronizes the client | 13 |
| H-05 | Validate risk settings before save and update the existing owning object | 27 |
| H-06 | Validate finite order values, timestamps, inventory, and sizing inputs | 11 |
| H-07 | Maker cancellation resolves cumulative fill; unknown final state latches and never falls back to market | 16, 18 |
| H-08 | Atomic short/grid checkpoint and startup matching of live legs and known grid terminal orders; unknown ownership is latched, not silently adopted | 24 |
| M-01 | Timeout, bounded read-only retry, and client-wide rate-limit cooldown | 1-6 |
| M-02 | WS heartbeat/backoff and closed-candle ordering; forming candles do not rewrite closed data | 7 |
| M-03 | Reconcile by symbol and hedge leg, including managed grid legs | 23 |
| M-04 | Only the transient position-query breaker recovers after two clean reconciliation passes | 2, 23 |
| M-05 | Correct diagnostics; malformed close/plan use 422 and chart upstream failure uses 502 | 25, 26 |
| M-06 | Strict WebSocket JSON and visible stale/error state | 29 |
| M-07 | Loopback bind/authority/peer by default; explicit password for remote access and cross-origin denial | 28 |
| M-08 | Atomic journal and config writes; retain and quarantine malformed journal, fail closed for daily loss state | 24, 27 |
| L-01 | Abort precision reduction before sending zero size | 15, 19 |
| L-02 | Reject invalid OHLCV indicators; zero volume remains valid | 9, 10, 12 |
| L-03 | Estimated commission until synced, USDT funding debits, configurable stop impact on adverse gaps | 8, 20 |

## Test cross-reference

G: tests/test_offline_risk_guards.py; E: tests/test_execution_recovery.py;
M: tests/test_report_risk_scenarios.py.

| ID | Regression |
|---|---|
| 1 | M test_transport_read_retry_only, timeout case |
| 2 | M test_transport_read_retry_only, reset case, plus S23 breaker recovery |
| 3 | G test_html_gateway_status_preserved_and_only_reads_retried, HTML 502 and 503 |
| 4 | G test_rate_limit_cooldown_rejects_followup_before_network, 429 case |
| 5 | Same test, 418 case |
| 6 | M test_s06_timestamp_retries_once_with_new_signature |
| 7 | M test_s07_ws_heartbeat_and_bounded_reconnect and G test_duplicate_and_old_kline_do_not_trigger_or_replace_closed_history |
| 8 | M test_s08_s20_gap_through_hard_stop_uses_open_and_adverse_impact, long/short |
| 9 | M test_s09_zero_volume_and_gap_produces_finite_signal |
| 10 | G test_strategy_rejects_nonpositive_or_nonfinite_prices |
| 11 | G test_hard_gate_rejects_bad_inputs_even_when_forced and M test_s11_non_finite_exchange_positions_and_optional_sizing_inputs_are_blocked |
| 12 | M test_s12_insufficient_history_rejects_trade |
| 13 | G test_mode_switch_synchronizes_client_only_after_persistence, test_account_settings_never_mutate_exchange_in_simulation; tests/test_paper_trading_guard.py |
| 14 | M test_s14_recommendation_grid_and_chart_respect_emergency_gate, plus existing strategy gate coverage |
| 15 | M test_s15_precision_rejection_does_not_retry_zero_quantity and test_s15_insufficient_margin_sets_symbol_scoped_cooldown |
| 16 | G test_maker_unknown_cancel_recovers_racing_fill and E test_ambiguous_market_write_reconciles_by_id_without_post_replay |
| 17 | G test_partial_close_preserves_protective_orders |
| 18 | tests/test_execution_diagnostics.py, test_partial_result_does_not_count_as_completed |
| 19 | M test_s19_quantity_floor_and_minimum_notional and tests/test_risk_manager.py |
| 20 | M test_s08_s20_gap_through_hard_stop_uses_open_and_adverse_impact and test_s20_funding_debits_feed_daily_loss_without_crediting_funding_windfalls; tests/test_execution_diagnostics.py close accounting |
| 21 | E test_cross_entry_and_close_reject_overlapping_symbol_intent, test_ambiguous_market_write_reconciles_by_id_without_post_replay and test_s21_api_intent_replays_cached_result_and_rejects_conflicts |
| 22 | M test_s22_second_close_cannot_run_while_first_is_unconfirmed |
| 23 | M test_s23_hedge_legs_are_independent_and_network_breaker_recovers_only_when_clean |
| 24 | E test_restart_restores_matching_short_term_and_grid_state, test_s24_restart_recovers_grid_fill_from_own_terminal_order and test_corrupt_position_snapshot_fails_closed_without_overwriting; M test_s24_journal_corruption_preserved_and_failed_atomic_replace_keeps_old_value |
| 25 | M test_s25_malformed_orders_and_plan_return_structured_422 and test_s25_chart_exchange_failure_is_structured_502 |
| 26 | M test_s26_execution_diagnostics_use_real_risk_state |
| 27 | G test_risk_config_reload_preserves_runtime_guards; M test_s27_invalid_hot_reload_is_atomic |
| 28 | M test_s28_mutating_route_denies_wrong_password_and_cross_site_origin |
| 29 | G test_ws_nested_metrics_are_strict_json; tests/order_frontend_offline.mjs exercises stale snapshot and retry handling using synthetic DOM and fetch |

## Operator and verification notes

Run python scripts/run_offline_tests.py -q --tb=short in a tracked-only checkout
without local config or .env. The harness blocks Python DNS and IP socket
connects/UDP writes except Windows asyncio's internal socketpair. This is a
test harness, not an OS firewall. CI needs no production secrets.

The workbench defaults to 127.0.0.1. For explicit non-loopback access set
AETHER_BIND_HOST and AETHER_WORKBENCH_PASSWORD in the service environment
and use HTTPS on the exposed origin. Browser Basic username: aether. API
clients may also use the configured secret as Bearer auth. Avoid unauthenticated
reverse proxies on the workbench host.

Unknown order/position ownership requires operator reconciliation before a
breaker reset; existing recovery state is retained. No deployment, production
account, or live exchange was used for verification.

## Main v3.1 ownership integration

Manual live orders stay manual, whether protection is explicitly requested or
omitted; restart does not adopt existing live holdings. Simulated matching
positions and grid state remain eligible for offline recovery. Live restart
restores unresolved write keys only. Emergency automation touches only
positions proven to be AI-owned in the current process.
