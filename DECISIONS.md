# Network Health Monitor decisions

This file consolidates the user's approved decisions from Parts 1–4. Where they differ from the project brief, these decisions govern. Section 7 (“Later”) remains out of scope.

## Part 1: Configuration, platform, output, and rules

- Use YAML settings, target, and profile files. Region labels are free text defined by the profile, and all labels used in settings or targets must exist there.
- Settings identify operator and probe, probe/default regions, probe floor, gateway, resolvers, self-check values, network ownership, sampling values, target files, profile, and output directory. Do not invent operator prefixes, addresses, or email settings.
- Targets use `host`, `category`, `region`, optional `url`, `ping` (default true), `https` (default true), `reference` (default false), optional `overrides`, and `notes`. A target file is a mapping with `targets:`; an empty list is valid. Duplicate hosts across files are configuration errors. `check_all` with no targets exits 4; `diagnose` can run without target files.
- Profiles define RTT thresholds by region and thresholds for loss, jitter, DNS, connect ratio, TLS ratio, and total time. Approved connect/TLS ratio minimums are in Part 3.
- Windows 10/11 is primary; Linux must also work. Minimums: Python 3.11, curl 7.70, ping, Windows `tracert` or Linux `traceroute`, English system output. Keep platform differences in one module. Exact probe versions will be supplied later. Startup checks must not use the internet.
- One self-contained JSON file per run, schema version `1`, holding run metadata, config filenames and hashes, capabilities, self-check, summary, wide-problem evidence, observations, targets, measurements, raw samples, diagnosis, and verdicts. The other network uses the same program/schema. `SCHEMA.md` is the field reference.
- Trace parser uses median RTT per hop; silent hops are skipped. A delay hop is the first responding hop above `W = region warning RTT + probe_floor_ms` where every later responding hop including destination is also above W. Too-few replies are skipped; Part 3 clarifies one reply is enough and flagged. A first delay hop is a likely boundary, never proof.
- Two traces agree when they name the same IP, regardless of hop number, or when they name N and N+1 and hop N is silent in the trace that named N+1. In the latter case report N with its IP from the trace that named it and set `tolerance_applied: true`. If N responded from another IP, they disagree. Failed, unparsable, or non-destination-reaching traces are Unclear. If both find no hop, result is not localised; if only one finds a hop, they disagree.
- `compare OURS.json THEIRS.json` performs no network work. Match by hostname and compare rating buckets only. Bad/Healthy → our path; Bad/Bad → destination problem; Healthy/Bad → check the other probe. Warning pairings are inconclusive; unmatched hosts are not compared. Show differing IPs without using them for the decision. Files more than 30 minutes apart are inconclusive; compare `started_at` values, and missing/unparseable timestamps make comparison inconclusive. Comparison checks/limitations are in Part 3.
- `diagnose --outside FILE` uses the same comparison logic for V5. Outside Bad applies V5 only if comparison checks pass. Outside Healthy changes V8 text to “fault is on our side but not localised; escalate with the traces”. Warning, missing host, or incompatible file does not apply V5 but is shown in evidence.
- Missing or contradictory evidence prevents a rule from applying; continue to the next rule. A Bad target with no matching rule is Unclear and lists missing/conflicting inputs.
- Target rating is the worst metric rating; blocked ping is not rated. DNS rating uses the operator resolver only. HTTP 2xx/3xx is Healthy; 4xx is flagged restricted without its own rating; 5xx/no answer/curl errors follow Part 3 rules. Per-address failures do not change the target rating.
- Verdicts use brief order and IDs: V1 Invalid run, V2 DNS problem on our side, V3 Wide problem, V4 Destination error, V5 Destination problem, V6 Partial problem, V7 Delay found on route, V8 Not localised, V9 Warning only, else UNCLEAR. First match wins. V4 requires sole Bad reason 5xx and every timing metric Healthy. V5 precedes V6–V8.

## Part 2: Diagnosis and run behavior

- Region for listed targets comes from the target file. For an unlisted host use `--region` or `default_region`, marked assumed/override. `--region` may also override a listed target for that run. If region is unknown, rate region-independent metrics and make hop analysis Unclear (`region unknown`).
- Do not follow redirects. Record the requested hostname, all A/AAAA answers, and actual `remote_ip`. Test each address using the original hostname with curl `--resolve`.
- The only invalidating probe checks are gateway ping (when enabled: loss at or below configured maximum and average below configured maximum) and CPU average over 10 seconds below its configured maximum. If a check cannot be measured, mark Invalid. Gateway comes from settings or OS detection; if not found, exit 4. The resolver is not a probe check. If gateway ping is disabled, say it was not verified; CPU is the only invalidating check.
- Approved sampling defaults: 5 samples per target, 3-second gap, 10 routine pings, 50 loss-probe packets, 2-second ping timeout, curl total/connect timeouts 15/10 seconds, retest delay 90 seconds, max 10 level-2 targets, max 30 trace hops, trace timeout 240 seconds.
- When connect is Healthy but TLS or download is slow, test DF ping sizes 1472, 1400, and 1300 bytes.
- Reference targets have `reference: true`. V3 needs at least two Bad references and at least one with region equal to `probe_region`. If no reference is configured in `probe_region`, waive the near condition and warn. If a local reference exists but all Bad references are elsewhere, V3 does not fire and add observation “long-distance references degraded, local references healthy”. Fewer than two references makes V3 unavailable with warning.
- One-off website diagnosis uses configured default/override region and marks region source.
- Output directory is configured. Filename format is `<probe_name>_<kind>_<UTC timestamp>_<host or all>.json`; never overwrite, add a counter. Write temp then rename. After collection begins, interruption saves incomplete JSON; before measurements, interruption writes no file. Ctrl+C/termination exits 5; a second interrupt during writing exits immediately.
- Exit codes: 0 all Healthy; 1 Warnings only; 2 at least one Bad; 3 invalid run; 4 configuration/tool problem; 5 internal error or interruption.

## Part 3: Corrections and detailed rules

- Example region settings are `probe_region: india_near` and `default_region: us_east_coast`; the profile is the source of valid labels. Profile defaults include `min_connect_ms: 100`, `min_tls_ms: 150`.
- Self-check settings: `gateway_avg_ms: 10`, `gateway_max_loss_pct: 0`, `cpu_pct: 80`, `use_gateway_ping: true`; all configurable.
- JSON target fields include `region_source` (`configured`, `assumed`, `override`, `unknown`), `ping_supported`, `restricted`, `unstable`; each trace includes trace number, parsed hops, and parse status; diagnosis includes `traces_agree`, `tolerance_applied`, and a first-delay-hop object (hop number, IP, RTT, W, reply count, `single_reply`). Verdict includes V1–V9 or UNCLEAR and an unclear-reason list. Add comparison evidence when `--outside` is used. Add run-level `capabilities` entries with `name`, `status` (`verified`, `unverified`, `unavailable`), and `detail`.
- A hop with at least one reply counts; a one-reply delay hop has `single_reply: true`.
- Connect time is `time_connect - time_namelookup`; TLS time is `time_appconnect - time_connect`. Connect ratio uses connect time divided by median ping average to curl's actual address; if ping unavailable or fully lost, use region healthy RTT limit. Denominators under 1 ms become 1 ms. TLS ratio is TLS time divided by connect time, with the same floor. Skip and record a ratio when its measured connect/TLS duration is below its configured minimum.
- DNS Bad for V2: operator resolver has no usable address or median query time exceeds `dns_ms.warning`. A public resolver answers normally if it has a usable address and median query time is at or below that warning threshold. V2 applies if operator resolver is Bad and at least one public resolver answers normally. Record every resolver. If none answer normally, skip V2.
- Wide-problem fallback is allowed only when no reference at all is configured in the probe region. If a local reference exists and all Bad references are elsewhere, do not apply V3; add the specified observation.
- HTTP 4xx adds no rating by itself and does not hide other metrics. The target rating remains the worst of other metrics.
- DNS rating considers operator resolver only: Bad if both A and AAAA fail, time out, or are empty. Failure of one record type is not enough. Public resolver failures do not affect rating.
- By-name curl nonzero exits: more than half failed samples → Bad; some but at most half → Warning (“intermittent failures”). Per-address failures do not affect target rating; during diagnosis, some Bad addresses plus at least one Healthy gives V6.
- Startup capability checks are local only. Verified means tool exists, meets minimum version, and startup check works; unverified means exists but could not be checked or check skipped; unavailable means missing/failed. Missing Python, curl, ping, or trace tool exits 4. Dependent checks are skipped and named in observations. Check IPv6 at runtime; “network unreachable” marks it unavailable and skips IPv6 tests. If gateway ping is disabled, capability output says gateway was not verified. Capability that could not be verified must be marked in output.

## Part 4: Approval and workflow

- Approved the settings, profile, target-file, and schema drafts with the corrections above.
- Approved phase order: (1) parsers and mock runner using saved sample output; (2) configuration loading and validation; (3) probe checks and routine measurements with JSON writer; (4) diagnosis and verdicts; (5) compare command.
- The verdict phase is done only when the user's reference scenario passes. The user said the reference scenario and starter target file were in an earlier message; they were not available in the messages received for this work and must be resent before that acceptance check.
- Start the first phase and show its code and test results before moving to the next phase.

### Follow-up materials

The user authorized creating the missing materials using web research. A synthetic route-delay scenario now lives in `tests/reference_scenario/`; the starter target file lives in `targets/starter.yaml`. The scenario parser checks pass, but the expected verdict remains to be verified when verdict logic is implemented.

## Implementation progress

- Phase 1 parsers and replay mock runner are implemented and covered by saved Windows/Linux trace fixtures.
- Phase 2 YAML loading and validation are implemented. The example settings intentionally retains `probe_name: REQUIRED` until configured.
- Phase 3 routine measurements, capability checks, summary/JSON output, and mocked measurement pipeline are implemented.
- Phase 4 address-level diagnosis, fixed verdicts, outside-file comparison logic, and the reference scenario check are implemented.
- Phase 5 standalone compare command and interruption/child-process handling are implemented.
- Exact probe PC software versions have not yet been supplied. No probe-network run has been performed during development.

## Scope exclusions

No database, history, baselines, HTML report, email, scheduler, cloud probe, or automatic threshold suggestions. No AI or external API at runtime. Do not perform network operations during this discussion/first parser phase.


## Part 5: Practical runtime (quick check vs deep diagnosis)

DECISIONS, PART 5 (practical runtime: quick check vs deep diagnosis)
These override earlier decisions where they conflict (retest, escalation,
diagnose, loss probe, tracing, timeouts). Nothing here changes the ratings,
the verdict rules or the file format, except the new fields named below.

1. THREE COMMANDS (answers question 1)
   - check: quick routine pass on the quick set (targets with quick: true).
     Add `check --host HOST` for a one-off host (routine pass only, no
     escalation). 
   - check_all: the same routine pass on every target.
   - diagnose HOST: deep diagnosis of one host (customer complaint).
   Add `quick: true|false` (default false) to the target fields. Recommended
   quick set, about 12: 8.8.8.8, 1.1.1.1, dynamodb.ap-south-1.amazonaws.com,
   www.youtube.com, www.netflix.com, open.spotify.com, store.steampowered.com,
   outlook.office365.com, zoom.us, www.hdfcbank.com, web.whatsapp.com,
   www.flipkart.com. For reference targets, use IP-literal hosts such as
   8.8.8.8 (with url https://8.8.8.8/) rather than names like dns.google that
   return several addresses.

2. WHAT check AND check_all DO (the suggested behaviour, approved)
   1) Probe self-check.
   2) Routine pass on each selected target: 3 web samples (1 s apart; stop
      early if the first 2 samples fail the same way), our-resolver DNS plus
      one query per public resolver, and 10 pings to the address the web test
      used.
   3) A Healthy target is finished. Do not probe it further. A Warning
      target is reported but not retested or escalated.
   4) Bad targets: wait retest_delay_s ONCE for the whole batch, then retest
      each Bad target with 3 samples and 10 pings. The retest values become
      the stored result. First-pass values stay in the evidence.
   5) Confirmed Bad (still Bad after the retest) is escalated, at most
      max_escalated_targets (default 3), worst first. If V3 (wide problem)
      applies, escalate only 2 targets: the worst reference and the worst
      other target. The rest are UNCLEAR, "not diagnosed (limit reached)".
   6) Save the evidence, and record which checks ran and why (see 7).

3. PING COUNTS AND ADDRESSES (questions 2 and 3)
   - Routine: 10 pings to the address the web test actually used. A clean
     result is reported as "no loss seen in 10 packets (screen only)", never
     as proof that loss does not happen.
   - The loss probe (loss_probe_count, default 30, was 50) runs only
     (a) on the single worst address of a confirmed Bad target, or
     (b) when the 10-ping screen showed any loss, rated the target Bad, or
         showed Warning/Bad jitter. It does not run for Healthy targets.
     In `diagnose` the default is 50 and it can be set with
     --loss-probe-count N. The loss probe never runs on every address.
   - Other addresses are tested only during escalation or in `diagnose`. Per
     address: 1 web sample (--resolve) plus 10 pings, never 30 or 50. Up to
     max_addresses_per_target (default 6), the used address first.
   - Other IP family: one representative address of the other family (the
     first one returned), 1 web sample plus 10 pings. Off in `check` and
     `check_all` (check_other_family: false). On in escalation and `diagnose`.
   - Ping timeout is 1 second (ping_timeout_s: 1). The hard process limit is
     count x (timeout_s + 1) + 5 seconds. On expiry kill the command and
     keep what it printed. Read command output as a stream and parse
     reply lines as they arrive, so a killed ping still gives its replies,
     with timed_out: true. A partial result lowers confidence: say so in the
     evidence.

4. ROUTE TRACES (question 4)
   - Only for confirmed Bad targets, after the per-address step, on the worst
     address only. Never for Warning or unconfirmed results.
   - Trace once. Run the second trace only when the first names a first delay
     hop (to confirm it). If the first trace names none, the result is "not
     localised" (V8), with second_trace_skipped: true and a reason. If it
     fails, it is UNCLEAR, "trace failed". All other agreement rules stay.
   - Limits: trace_max_hops 30, trace_wait_ms 1000 (per probe), trace_timeout_s
     120 per trace, and stop early after trace_stop_after_silent_hops 12
     silent hops in a row. On a timeout, parse the hops printed so far. If the
     destination was not reached, the trace failed.
   - Print one progress line per hop while a trace runs.

5. GATEWAY AND DESTINATION (question 5): agreed. They are separate
   measurements. The gateway ping (10 pings, 1 s timeout) is only a probe
   self-check, stored under self_check, and never used as destination
   evidence. The destination address always comes from DNS and the address
   the web test used. Do not describe the gateway as selecting a destination.

6. ELAPSED TIME (question 6)
   - Record for every step: step name, target, command kind, started_at (UTC),
     elapsed_ms, timed_out, exit code. Steps: each DNS query, each web sample,
     each ping command, the retest wait, each trace, the self-check parts.
   - JSON: add `step_log` (all steps), and `timings` with total elapsed,
     elapsed per phase, per-target elapsed, and the five slowest steps.
   - Terminal: one progress line per target, for example
     `[7/12] www.example.com Healthy (3.1 s)`, and a time summary at the end
     (total, per phase, five slowest steps). --verbose prints every step.
   - Time budget: run_time_budget_s (default 900 for check and check_all).
     When it runs out, start no new work, save the partial result with
     complete: false and interrupted_reason: time_budget, and exit 5.

7. WHICH CHECKS RAN AND WHY: each target gets `checks_run`, a list of
   entries {check, reason}, for example {"escalated_to_per_address", "still
   Bad after retest: connect_ms"} or {"loss_probe", "10-ping screen showed
   loss"}. Skipped checks are listed with the reason, for example
   "references skipped: local references healthy".

8. diagnose HOST AND THE REFERENCES
   `diagnose` is not a check-only-this-host shortcut (use `check --host` for
   that). It runs: self-check, a routine pass on HOST, then the deep steps in
   2 to 4 for HOST. References are checked only if HOST is not Healthy
   (routine pass only, no deep steps), and in a smart order:
   - First the references in probe_region. If none of them is Bad, stop. V3
     cannot apply, and the rest are skipped with the reason.
   - If at least one is Bad, check the remaining references.
   - If no reference is configured in probe_region, check them all.
   Options: --with-references forces all, --no-references skips them (V3 is
   then unavailable, with a warning).

9. NEW DEFAULTS
   sampling:
     samples_per_target: 3, sample_gap_s: 1, early_stop_failures: 2
     ping_count: 10, ping_timeout_s: 1, loss_probe_count: 30
     retest_samples: 3, retest_delay_s: 30
     per_address_samples: 1, per_address_pings: 10, max_addresses_per_target: 6
     check_other_family: false
     max_escalated_targets: 3
     trace_max_hops: 30, trace_wait_ms: 1000, trace_timeout_s: 120,
     trace_stop_after_silent_hops: 12
     run_time_budget_s: 900
   (max_level2_targets and the old trace_timeout_s 240 are replaced.)

10. EXPECTED TIMES (to test against). With 12 healthy quick targets, `check`
    should take about 3 to 4 minutes. `check_all` on about 50 healthy targets
    about 12 to 15 minutes. Anything much longer without Bad targets is a bug:
    look at step_log. In the worst case the budgets above bound the run.

11. TESTS: use the mock runner to cover a ping that is killed after its limit
    (partial replies parsed, timed_out true), a trace stopped by the silent-hop
    limit, the early stop of web samples, the budget stop with a partial file,
    the escalation limits, and the smart reference order. The reference
    scenario must still give V7.

PART 6 — APPROVAL TO APPLY CLAUDE REVIEW PROPOSALS
==================================================

The user said “apply it” in response to Claude's P1–P8 review. Implement all
eight proposals with these concrete choices where Claude left room for
interpretation:

1. P1 wording: first-pass Bad is “Bad — needs re-test”; after the 30-second
   batch retest, say “still Bad after re-test.” Avoid “confirmed” as implying
   permanence.
2. P2: in profiles marked `calibration: starter`, when the web request works,
   no packet loss is seen and the only Bad triggers are latency metrics, show
   Warning and do not escalate. DNS failures, HTTP/server errors and packet
   loss are not downgraded. A calibrated profile uses configured limits
   directly.
3. P3: jitter is an informational clue, not a rating trigger while the profile
   is starter. It can be rated after the operator marks the profile calibrated.
4. P4: choose a 10% borderline band. Values within 10% of a nonzero profile
   boundary are labelled borderline. A value just above a Warning limit, up
   to 10% above it, remains Warning rather than Bad. Clearly display skipped
   ratios and the exact minimum-duration gate.
5. P5: when a target's ping RTT is Warning/Bad after its normal rating/retest
   policy, test one address from the other IP family with one pinned HTTPS
   sample and 10 pings. This is comparison evidence only and does not change
   the target rating. If no alternate-family address is present in the
   operator resolver answers, record that it was skipped. Do not trace it.
6. P6: keep resolver DNS and curl URL lookup separate in all displays and JSON.
   Store negotiated TLS version when the installed curl exposes it; otherwise
   record it as unavailable. Do not change TLS ratio limits in this part.
7. P7: rate `time_starttransfer` (time to first byte) using a new `ttfb_ms`
   profile limit. Carry the current 3000/6000 ms total-time guide values over
   as starter TTFB guides; keep `time_total` informational. Keep total-time
   evidence available for diagnosis and the existing packet-size screening.
8. P8: add `calibration: starter` to the example and runtime profile. The
   operator can change it to `calibrated` after manual calibration; no
   calibration command or history feature is added.

The fixed verdict IDs/order, Part 5 workflow, no-runtime-AI rule and all
“Later” exclusions otherwise remain as approved. Record any new threshold
values in profile data, not in operator-specific code.
