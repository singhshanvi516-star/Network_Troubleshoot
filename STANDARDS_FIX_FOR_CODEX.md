# Standards Recalibration — Contradictions & Fix Spec for Codex Agent

**Prepared for:** Codex (coding agent) · **Owner instruction:** update all check measures
(Healthy / Warning / Bad judging of the 3 rounds) to internet-standard values.
**Status: DO NOT IMPLEMENT until owner answers Decisions D1–D6 (Section 6).**
No code was changed when this document was prepared.

---

## 1. What the owner asked (understood goal)

> "Update my program according to the measures of all the checks with respect to
> internet standards, and the overall result judging (Healthy / Warning / Bad)."

Interpretation used here: recalibrate every rated measure in
`profiles/default.yaml` to values backed by published standards (TRAI India,
ITU Y.1541, Google web.dev, measured India↔world RTT data), and make the
judging logic in `routine.py` actually apply those values. A download-speed
(Mbps) test is **out of scope** — the program measures responsiveness (ms),
not throughput, and adding a speed test is a separate feature.

## 2. Current state (verified in code)

- Thresholds live in `profiles/default.yaml` (`calibration: starter`),
  `rtt_ms` per region, plus `loss_pct`, `jitter_ms`, `dns_ms`, `ttfb_ms`,
  `total_ms` (informational), `connect_ratio`, `tls_ratio`.
- Judging: `_rate_target()` in `src/network_health_monitor/routine.py:356`,
  helper `_metric_rating()` at `routine.py:141` (duplicated in
  `diagnosis.py:16`). Overall target rating = worst metric (`routine.py:520`).
- Sampling (`settings.yaml`): 3 samples/target, `ping_count: 10`,
  `loss_probe_count: 30`, retest 3 samples after 30s.

## 3. Contradictions found (why you cannot just "change the numbers")

### C1 — `calibration: starter` silently overrides the numbers
`routine.py:494-501`: on a starter profile, any Bad caused *only* by
`ping_rtt`, `ttfb_ms`, `connect_ratio`, `tls_ratio` is downgraded to **Warning**
when HTTPS works and loss is 0%. Also `routine.py:389`: **jitter is not rated
at all** on starter. So changing YAML values while leaving
`calibration: starter` will *not* make final ratings match the standards
table for latency measures. **Fix:** owner decision D1 — flip profile to
`calibrated` (softening off, jitter rated) or keep starter knowingly.

### C2 — The hidden 10% band moves every "Bad" threshold
`_metric_rating()` (`routine.py:141-151`, duplicated `diagnosis.py:16-25`):
value ≤ 1.1 × warning-limit returns **Warning**, not Bad. Effective Bad
threshold is therefore 110% of whatever `warning` you set. If Codex sets
`warning` = standard limit, Bad actually starts 10% above the standard,
which will surprise users. **Fix:** either remove the 1.1× band in both
copies (recommended for standards-true judging) or document effective
thresholds everywhere. Owner decision D2.

### C3 — Packet-loss standard cannot be measured with 10 pings
ITU Y.1541 good-class loss objective is **≤0.1%**. With `ping_count: 10`,
one lost packet = 10% — the finest non-zero value measurable is 100× coarser
than the standard (even the 30-ping loss probe gives 3.3% steps; verifying
0.1% needs ~1000 packets). Current logic (`healthy: 0, warning: 10`) is a
*screening* rule, not the ITU value. **Fix (recommended):** rate loss from
the *aggregate* of the 3 samples (30 sent total) with Healthy = 0%,
Warning = >0–10%, Bad = >10%, and state in README/SCHEMA that ITU 0.1% is
not verifiable at this sample size. Do **not** just write `warning: 0.1` —
with 10-ping samples that makes a single lost packet "Bad" via median rules
in ways nobody has tested. Owner decision D3.

### C4 — TTFB double-counts distance (ping is already rated)
Google web.dev: TTFB Good ≤800ms, Poor >1800ms — measured for web pages
usually served near the user/CDN, at the 75th percentile. This program's
TTFB is `time_starttransfer` end-to-end from India: it *includes* DNS + TCP +
TLS round-trips, so for a US-East origin ~600–900ms is network physics before
the server does anything — and ping RTT for that same target is already
rated separately (region limits). Applying a flat 800/1800 to TTFB penalises
distance twice. **Fix (recommended Option A):** rate `server_wait_ms`
(starttransfer − appconnect, already computed at `routine.py:417`) at
800/1800 — that isolates the destination's own slowness, which is what
web.dev/Lighthouse actually judge — and demote full TTFB to informational
(like `total_ms` today). Option B: keep rating TTFB but with per-region
limits `healthy = max(800, 3×rtt_healthy)`, `warning = max(1800, 3×rtt_warning)`
— needs profile-schema + `configuration.py` validation changes. Owner
decision D4. Note downstream: `verdicts.py:_timings_healthy` uses the TTFB
healthy limit for verdict **V4** — whichever option is chosen must be
mirrored there (see C6).

### C5 — Two regions are wrongly lumped; one region is far too lenient
- `us_west_coast_australia: 300/400` combines US West (measured India↔West US
  ~194–266ms) with Australia (~121–167ms). Split into two regions.
- `middle_east: 120/170` vs measured India↔UAE ~32–48ms — currently a poor
  120ms to Dubai reads "Healthy".
- `south_east_asia: 80/130` vs measured ~37–73ms — lenient.
**Fix:** adopt Section 4 ping table; Codex must grep-migrate the old label
`us_west_coast_australia` (only in `profiles/default.yaml` today; no target
currently uses it) and add validation tests for the new labels.

### C6 — Thresholds are consumed in more places than the rating
Changing `profiles/default.yaml` also changes, automatically:
- `verdicts.py:_timings_healthy` (V4 "Destination error" requires DNS/TTFB/
  ping/ratios all ≤ *healthy* limits) — tightening TTFB to 800 may make V4
  nearly unreachable for far targets.
- `diagnosis.py:293` — traceroute first-delay-hop threshold =
  region `rtt_ms.warning`; tightening ping lowers the trace threshold.
- `diagnosis.py:254-258` — packet-size check trigger uses `connect_ratio`
  healthy and `total_ms.healthy` as a download proxy.
- Terminal output text in `__main__.py` (guides printed from profile — fine).
Codex must re-verify V4/V7/packet-size behaviour after recalibration, not
just the ratings.

### C7 — Jitter definition ≠ TRAI/ITU definition
Program jitter = mean absolute change between consecutive RTTs
(`platform_tools.py:69-73`). TRAI/ITU delay-variation definitions differ
(variation around mean / quantile-based). Values are comparable in spirit
but not identical quantities. **Fix:** adopt TRAI wired <40ms as the
Warning ceiling (Section 4) with a documented caveat; do not claim exact
TRAI equivalence. Owner decision D5 (this probe is wired or wireless?).

### C8 — Connect/TLS ratios and self-check have NO internet standard
`connect_ratio`/`tls_ratio` thresholds (2/3, 2/4, min gates 100/150ms) and
self-check values (CPU 80%, gateway <10ms, 0% loss) are program-invented
house rules. There is nothing on the internet to recalibrate them *to*.
**Fix:** keep values, but label them "program-defined diagnostic — no
external standard" in README/SCHEMA/output, or demote ratios to
informational (decision D6). Do not invent a fake citation for them.

### C9 — Standards are network averages; program judges per-target medians
TRAI benchmarks are provider obligations measured over many samples/months;
ITU objectives are over measurement intervals. This program applies limits
to the median of 3 samples for one target on one day — stricter in spirit,
different in semantics. **Fix:** document this in README ("screening
thresholds adapted from…", not "TRAI compliance"). No code change.

## 4. Proposed recalibrated profile (for owner approval — NOT yet applied)

```yaml
rtt_ms:
  inside_our_network: {healthy: 5,   warning: 15}    # unchanged; LAN house rule, no std
  india_near:         {healthy: 50,  warning: 80}    # TRAI wireline latency ≤50ms
  india_far:          {healthy: 70,  warning: 110}
  south_east_asia:    {healthy: 60,  warning: 100}   # measured India↔SEA ~37–73ms
  middle_east:        {healthy: 60,  warning: 100}   # measured India↔UAE ~32–48ms
  europe:             {healthy: 160, warning: 220}   # measured ~115–162ms backbone
  us_east_coast:      {healthy: 250, warning: 320}   # measured ~198–226ms backbone
  us_west_coast:      {healthy: 240, warning: 320}   # NEW (split) measured ~194–266ms
  australia:          {healthy: 170, warning: 240}   # NEW (split) measured ~121–167ms
loss_pct:  {healthy: 0,  warning: 10}                # see C3 — screening rule, aggregate 30 pings
jitter_ms: {healthy: 20, warning: 40}                # TRAI wired <40ms; NOT rated unless calibrated (D1/D5)
dns_ms:    {healthy: 50, warning: 100}               # typical public DNS ~15–50ms; >100ms poor
ttfb_ms:   {healthy: 800, warning: 1800}             # ONLY if Option B (C4); else informational, rate server_wait 800/1800
total_ms:  {healthy: 3000, warning: 6000}            # unchanged, informational only (never rated)
connect_ratio: {healthy: 2, warning: 3, min_connect_ms: 100}  # program-defined (C8)
tls_ratio:     {healthy: 2, warning: 4, min_tls_ms: 150}      # program-defined (C8)
calibration: calibrated                              # ONLY per D1
```

Effective Bad threshold = warning value (if D2 removes the 1.1× band) or
1.1 × warning (if kept) — state which in the change.

## 5. Implementation steps for Codex (after D1–D6 answered)

1. `profiles/default.yaml`: apply Section 4 (incl. region split; migrate any
   `us_west_coast_australia` references in targets/settings).
2. `routine.py`: remove/keep 1.1× band per D2 in `_metric_rating`; aggregate
   packet loss per D3; implement C4 Option A or B (rate `server_wait_ms` or
   per-region TTFB); keep worst-metric overall + `rating_reason` behaviour.
3. `diagnosis.py`: mirror `_metric_rating` change (line 16 duplicate);
   re-check per-IP rating and packet-size trigger (C6).
4. `verdicts.py`: mirror TTFB/server-wait change in `_timings_healthy` (V4).
5. `configuration.py`: validate any new profile shape (per-region TTFB only
   if Option B; region labels are already data-driven).
6. Docs: README + SCHEMA.md — replace "starter guides" wording, add the
   standards table + C3/C7/C8/C9 caveats, remove/adjust "softened" notes.
7. Tests: update hardcoded fixtures (`tests/test_practical_runtime.py:45-47`
   uses 3000/6000 + 6600 band; `test_verdicts.py` profile fixture;
   `test_routine.py` calibrated-profile cases) and add boundary tests:
   for every metric, values just below/at/above healthy and warning limits
   in an `india_near` and a `us_east_coast` target; aggregate-loss case
   (1 lost of 30); server-wait vs TTFB case per D4.
8. Verify: `py -m unittest discover -s tests -v` (57 tests currently pass),
   then a live `check --host www.youtube.com` and one `diagnose` run;
   compare ratings before/after and eyeball V4/V7 behaviour.

## 6. Owner decisions required before coding

- **D1 Calibration:** flip `starter → calibrated` (jitter rated, latency
  softening OFF) or keep starter softening knowingly? *(Recommended: flip,
  after step 8 comparison.)*
- **D2 Band:** remove the 1.1× Warning band so `warning` = exact Bad
  threshold, or keep and document effective thresholds? *(Recommended: remove.)*
- **D3 Loss:** aggregate-loss screening (recommended, Section 4/C3) or
  increase ping counts toward ITU 0.1% (impractical runtime — ~1000 pings)?
- **D4 TTFB:** Option A rate `server_wait_ms` 800/1800, TTFB informational
  *(recommended)*, or Option B per-region TTFB formula?
- **D5 Jitter:** is this probe wired (TRAI <40ms) — and rated only when
  calibrated per D1?
- **D6 Ratios:** keep connect/TLS ratios rated (program-defined, no
  standard) or demote to informational like jitter-on-starter?

## 7. Sources

- TRAI QoS Regulations 2024 — wireline latency ≤50ms, wired jitter <40ms:
  https://www.medianama.com/2024/08/223-trai-tightens-quality-norms-for-broadband-networks/
  (regulator PDF linked therein: trai.gov.in Regulation_02082024)
- Microsoft Azure inter-region RTT (India rows): https://learn.microsoft.com/en-us/azure/networking/azure-network-latency
- ITU Y.1541 QoS classes (loss ≤10⁻³, delay variation ≤50ms) via RFC 5976: https://www.rfc-editor.org/info/rfc5976/
- Google web.dev TTFB (good ≤0.8s, poor >1.8s): https://web.dev/articles/ttfb
- Public DNS latency tests (~15–50ms typical): https://www.thousandeyes.com/blog/ranking-performance-public-dns-providers-2018
