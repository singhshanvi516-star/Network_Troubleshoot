# Network monitor: practical troubleshooter goals

## Why this project is being built

I want to use this as a practical ISP/network troubleshooter, not as a
download-speed benchmark and not as a dashboard that merely prints numbers.
When somebody says “the internet is slow” or names a website that will not
open, I need the program to help me answer, in plain language:

1. Is the probe PC itself in a condition to trust this run?
2. Is the issue limited to one service, or do unrelated services and
   independent references show the same problem?
3. Which stage looks abnormal: name lookup, reaching the destination, secure
   connection setup, server response, packet loss, or a route boundary?
4. What evidence supports the likely explanation, what was skipped, and how
   confident should I be?

I am asking about command order, individual timings and location-based ranges
because I want to learn to read a result like a troubleshooter. I need to know
what each measurement represents, what it can and cannot establish, and how
to distinguish a likely ISP path issue from resolver, destination, server,
probe-PC, or measurement effects. A verdict should therefore explain the
observations and limits; a raw “Healthy/Bad” label alone is not enough for me
to learn from or act on.

## Previous method and current approved behavior

The original brief described a heavier routine: several samples per target,
larger ping/loss probes, retests and route analysis. Its numbers and broad
workflow did not make clear why every target needed every expensive test, why
many pings were needed to screen a target, how long a normal run should take,
or how I should interpret the separate timing stages. That made the program
feel slow and hard to follow for a manual daily check.

Part 5 replaced that routine with a quick screen and conditional deeper
diagnosis. Current approved intent is:

- Before target checks, verify local tools and run the probe self-check (CPU
  average over 10 seconds; gateway ping only when enabled).
- In the quick routine pass, take up to 3 samples, 1 second apart. Per
  hostname sample, query A and AAAA through the configured resolver set, make
  one HTTPS request without following redirects, then ping the actual IP used
  for that web request 10 times. Stop early after two matching initial web
  failures. IP-only ping references skip DNS and HTTPS.
- Healthy and Warning targets are reported without a retest. Batch Bad
  targets wait once (30 seconds by the current example settings), then get a
  3-sample retest. Only a still-Bad result is escalated.
- Keep longer packet-loss/address-family/route work conditional and capped.
  Do not send 30 or 50 pings to every IP for every normal check. Explain when
  evidence is only a short screen and record each run or skip.
- A manual run stands alone. No scheduler, history database, stored baselines,
  email alert, HTML report, AI, or external runtime API is in scope. Each run
  prints an understandable summary and saves one JSON evidence file.

The quick check is for screening and triage. `diagnose HOST` is the deliberate
deep investigation for a reported problem. A slow or failed check to one
website alone does not prove an ISP fault; compare independent references and
the destinations' regions, and call route RTT a likely boundary/proxy rather
than proof.

## How to explain the timing values

The HTTPS request records cumulative curl timestamps. In the report, derived
durations are differences between timestamps; do not add cumulative timestamp
columns together:

- DNS lookup: time to obtain an address for the requested hostname (the
  program separately queries configured resolvers; curl's lookup is the
  lookup used by that HTTPS connection).
- TCP connect: time from request start through name lookup and TCP connection.
  For a stage duration, subtract name-lookup time from connect time.
- TLS setup: time from TCP connection to secure-session completion; derive
  it by subtracting connect timestamp from TLS/app-connect timestamp.
- Server wait: time from secure-session setup until first response byte.
- Download/transfer tail: time from first byte until the small response
  completes.
- Total request time: whole curl operation. It is not throughput in Mbps and
  does not model loading/rendering a complete page with all its resources.
- Ping RTT, loss and jitter describe ICMP replies to the selected address.
  They are useful path clues, not the same measure as web timings; routers
  may deprioritize ICMP.

These stages help localize a symptom, not automatically identify ownership.
For example, high server-wait time with ordinary ping/connect/TLS may be a
remote application/server delay. High connect time across several independent
destinations is more consistent with a shared path symptom. High ping to one
destination may be its route or ICMP treatment. DNS can vary with resolver
proximity, cache state and upstream lookups. A run should present cross-target
patterns and avoid claiming more than its evidence supports.

There is no universal “fast internet” cutoff for these values. Interpret
round-trip delay in the context of the *actual* reached endpoint and its
network route, not only the website's nominal country/region. A nearby
destination often has lower RTT than a distant one, but CDN/anycast routing,
peering, congestion and server load can dominate. Region labels and thresholds
must be operator-configurable in settings/profile/target files; do not bake
in one operator, country, provider or website. Use cautious defaults only
where already approved, and say which thresholds need validation from real
probe measurements. Do not invent new cutoffs as universal facts.

## Reference targets

The approved reference decision is:

- `8.8.8.8` and `1.1.1.1` remain IP-literal, ping-only references
  (`https: false`, no URL). They must not depend on the operator resolver or
  on a hostname returning multiple addresses.
- AWS Mumbai remains a normal hostname reference with HTTPS.
- Do not add `ping_address` now. If introduced later, it is allowed only on
  hostname targets and overrides the ping address for that hostname.
- A reference is data in the target file, not special-coded operator data.

## Desired operator-facing result

For each target, show a concise rating, the likely scope/cause, and the few
most useful evidence values in human units. Explain in plain words what they
mean and why they matter. Clearly separate:

- measured values and comparison limits;
- the actual connected/pinged address and configured region;
- checks performed versus skipped (including the reason);
- confirmed facts versus likely interpretations;
- short-screen evidence versus extended diagnosis;
- probe self-check validity from target health.

At run level, summarize whether the pattern is one service, several services,
or broad; include independent reference outcomes and caveats. Preserve the
full detail in JSON for technical review, but the on-screen result should let
a non-network-specialist follow the troubleshooting logic without interpreting
raw curl field names. Keep verbose output available to watch each stage.

## Questions for Claude / proposed next design step

Please review the current implementation and propose (before changing code)
how to make the operator explanation and interpretation more practical. In
particular:

1. Show a sample plain-language result for a healthy hostname, one slow
   hostname with healthy independent references, and a broad problem.
2. Explain whether regional RTT limits should remain operator-supplied profile
   values, how they should be calibrated from probe data, and how to avoid
   presenting nominal geography as a precise prediction.
3. Explain which timing stages are actually actionable in this small-request
   design, and label measures that are only diagnostic clues.
4. Identify any gaps between the approved quick/deep workflow and the current
   implementation or JSON evidence, especially when DNS/HTTPS are disabled
   for ping-only targets.
5. Keep the existing fixed-rule diagnosis, no-runtime-AI rule, and all
   out-of-scope features unchanged unless I explicitly approve a proposal.

Do not implement proposed threshold values or alter the approved scope from
this note alone. Ask me to approve concrete changes first.

## Claude's five-point review (guidance, not additional approval)

Claude's review agrees with the troubleshooting goal and supplied three
illustrative screen layouts: a healthy hostname, a single confirmed slow
hostname while references stay healthy, and a broad problem. The examples
show actual address, distance class, measurement values, reference comparison,
checks and skips, confidence caveat, and a plain-language interpretation.
Their numeric values are examples only and must not be copied into settings or
treated as universal thresholds.

The review recommends keeping region limits in the operator profile as guide
limits, showing the measured value, configured limit, and actual reached IP
together, and calibrating against several known-healthy runs from the real
probe. It also suggests (pending approval) a report-only nearer-region note
and side-by-side same-run reference pings. `probe_floor_ms` remains unchanged;
a calibration command remains out of scope unless separately approved.

For stage interpretation, the review classifies DNS as actionable under V2;
connect time as a symptom to compare across destinations or with route traces;
TLS as a diagnostic clue; server wait as evidence of remote service delay when
connect and ping are ordinary; download tail as a weak clue for this small
request; total as a screen, not throughput; ping as a path clue; and a route
stop as actionable only when two traces agree. These distinctions should be
explained without implying certainty or ownership.

The review asks to verify the following implementation gaps. DNS and HTTPS
disabled on IP references must be explicitly marked skipped, with no fake
zero/null interpreted as healthy. Web-dependent rules must not treat absent
web evidence as healthy. It suggests (pending approval) requiring at least one
web-enabled reference for V3, or clearly labeling V3 as based on ICMP-only
evidence. It also asks for explicit skipped-check reasons, per-step timing in
terminal and JSON, fixed-rule confidence labels, run-level pattern labels,
plain stage names, and clear rating scope when region is unknown.

Claude marked these six items as needing my decision before implementation:

- A. The three example formats as the on-screen layout.
- B. The manual calibration method.
- C. The nearer-class note and same-run reference comparison.
- D. The proposed V3 web-evidence requirement or ICMP-only label.
- E. Fixed-rule confidence labels.
- F. A new run-level pattern rule based on a configurable share of Bad
  non-reference services.

Until I approve them, do not add confidence labels, infer region classes,
change V3 evidence requirements, add a new run-level rule, or change
thresholds. The currently approved fixed verdict rules and all Part 5 runtime
decisions remain authoritative.

## Live terminal monitoring correction

The latest pasted run showed that target start and finish lines alone are not
enough for me to follow the troubleshooting. During a run, show each DNS
resolver's returned addresses and query time, the HTTPS result with plain
stage names and actual IP, the ping destination and summary, and the sample
number/phase. Verbose mode should stream individual ping replies as they arrive.
Retests, waits, diagnosis address checks and route hops should remain visible.
The terminal should identify the slowest steps and elapsed time clearly.

If collection stops at the run-time budget or by interruption, report the
collected ratings as provisional and withhold broad/final verdicts. Never
display a wide-problem diagnosis as final for an incomplete run. Keep the
partial JSON and clearly say which phase/targets did not finish.

The pasted 12-target run took 900.6 seconds and ended with
`interrupted_reason: time_budget` during deep diagnosis. Its summary displayed
10 Bad and a V3 “Wide problem” label despite the incomplete run. Treat those
as provisional only; do not cite them as a completed diagnosis. The operator
also needs a practical explanation that three samples with 10 sequential
Windows pings each can take several minutes, before any 30-second retest wait,
loss probes or deep checks. Any change to approved ping counts, timeouts,
retest policy or runtime defaults needs a separate explicit decision.
