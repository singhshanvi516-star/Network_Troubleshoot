# Run JSON schema draft (version 1)

Each manual run writes one self-contained JSON file. The other network should
run the same program and produce the same schema. `compare` reads files and
does not perform network work.

## Top-level fields

- `schema_version`: string, currently `"1"`.
- `program_version`, `operator_name`, `probe_name`.
- `kind`: `check`, `check_all`, or `diagnose` (`check --host` is stored as
  `check`).
- `started_at`, `finished_at`: UTC timestamps.
- `complete`: boolean; `interrupted_reason`: null, `user_interrupt`,
  `time_budget`, or `internal_error` when incomplete.
- `valid`: boolean; `invalid_reason`: null or explanation.
- `config.files`: config file names and SHA-256 hashes.
- `capabilities`: entries with `name`, `status` (`verified`, `unverified`, or
  `unavailable`), and `detail`.
- `self_check`: gateway and CPU measurements and pass/fail state.
- `summary`: counts by rating and target count.
- `run_verdict`: run-level V1 Invalid run when the probe self-check fails.
- `wide_problem`: result or unavailable reason.
- `observations`: run-level warnings, skipped checks, and notes.
- `step_log`: timed measurement steps with step, target, command kind, UTC
  start, elapsed milliseconds, timeout flag, and exit code.
- `timings`: total elapsed time, elapsed time by phase and target, and the
  five slowest steps.
- `targets`: target result records.

## Target result fields

- `host`, `category`, `region`, `region_source` (`configured`, `assumed`,
  `override`, or `unknown`), and `reference`.
- Targets may set `https: false` to skip both DNS and HTTPS checks. IP-literal
  ping-only references are recorded as targets like any other; their `host` is
  the ping destination, with no URL and no hostname resolution. `ping_address`
  is allowed only for hostname targets and overrides their ping destination.
- `checks_run`: each check performed or skipped and its reason.
- `initial_pass`: first-pass rating, metrics, reasons, and raw samples when a
  Bad target was retested. `raw_samples` then contains the values used for the
  stored final rating.
- `rating`: `Healthy`, `Warning`, or `Bad`; null for a target interrupted
  before its sample set finished. `rating_reason` lists the metrics that
  caused the rating.
- `metrics`: median and worst values, plus counts for relevant samples.
  Packet loss ratings use `loss_pct_aggregate`, `loss_packets_sent`, and
  `loss_packets_received` across all supported routine pings; per-sample median
  and worst loss remain available as diagnostic context. `jitter_method`
  identifies the estimator: mean absolute consecutive RTT delta. For the
  default wired Ethernet profile, jitter is rated; this estimator is comparable
  in spirit, but not identical, to TRAI/ITU definitions. `server_wait_ms_median`
  is rated using `server_wait_ms` guides. Full `ttfb_ms_median` and
  `total_ms_median` are informational. Guides are screening thresholds, not
  provider compliance results; 30 routine pings cannot verify a 0.1% loss
  objective. Connect/TLS ratio limits are program-defined and have no external
  standard. `borderline` notes values within 10% of nonzero limits for context;
  this annotation does not change a rating.
  `other_family_check` stores the optional pinned HTTPS and 10-ping comparison;
  it is evidence only and cannot change the rating. TLS version is unavailable
  when curl JSON does not expose it.
  Ratio metrics include a status (`measured`, `skipped`, or `unavailable`);
  a below-minimum duration is recorded as `skipped` in the corresponding raw
  sample's `derived_metrics`.
- `raw_samples`: routine DNS, ping, and web samples.
- `loss_probe`: the single-address extended ping result when a screen result
  triggered it.
- `dns`: resolver-specific answers, TTLs, timings, and errors.
- `per_ip_results`: diagnosis measurements for each address, when diagnosis
  has run, including IPv4/IPv6 family, rating, expanded ping, HTTPS result,
  both route traces, route agreement, and any packet-size checks.
- `ping_supported`, `ping` details, `restricted`, and `unstable`.
- `http`: status and timing results, including actual `remote_ip`.
- `diagnosis`: null until diagnosis runs; then both traces (trace number, raw
  output, parsed hops, and parse status), `traces_agree`,
  `tolerance_applied`, expanded loss probe, `first_delay_hop`, and `hop_class`.
- `first_delay_hop`: null or an object with hop number, IP, RTT, W, reply
  count, and `single_reply`.
- `hop_class`: `inside`, `beyond`, or `ownership_not_configured`.
- `verdict`: null until the verdict phase; then ID `V1`–`V9` or `UNCLEAR`,
  text, evidence, and an `unclear_reason` list.
- Outside-comparison evidence is added when `diagnose --outside FILE` is used.
- `comparison` records the outside file's rating outcome, timestamps/compatibility
  notices, and the IP lists from both probes when `--outside` is used.

## Current implementation notes

The current implementation fills routine measurements, address-level
diagnosis, fixed-rule verdicts, outside-comparison evidence, and interruption
state. An interrupted target may have `rating: null` when its routine sample
set did not finish.

The brief has no separate download-time threshold. The conditional packet-size
check currently uses the profile's total-time Healthy limit as a download-time
screening proxy and records that reason in the diagnosis evidence.
