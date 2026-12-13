# Claude review: ratings and display

## Review conclusion

Claude confirmed that the current YouTube **Bad** rating follows the code's
configured rule: the median 10-ping RTT was 105 ms, above the `india_near`
Warning guide of 90 ms. Operationally, Claude says this alone does not show a
customer-facing fault: HTTP was 200, packet loss was 0% in the short screen,
and HTTPS total was below its 3000 ms Healthy guide. The 90 ms limit is an
uncalibrated starter value, and `india_near` is an operator expectation, not a
verified physical location for the IPv6 address.

Claude also notes that TCP connect and TLS timings are broadly consistent
with a longer network round trip, so the ping result is not necessarily just
an ICMP artifact. This indicates a path/latency observation, but does not
establish why the path is that long, the endpoint's physical location, or who
owns the route.

The actual YouTube example from the saved, user-interrupted run:

- Address: `2001:4860:4828:400::` (IPv6); configured distance class:
  `india_near`.
- Three web samples: HTTP 200; total request 1444–2150 ms (median about
  1628 ms).
- Three 10-ping samples: average RTT 103–112 ms (median 105 ms), 0% loss.
- Jitter: 20.7–30.1 ms (median about 28.6 ms).
- URL lookup: 13–22 ms; TCP connect duration: 118–155 ms; TLS setup about
  118 ms; wait to first byte 179–244 ms; transfer tail 926–1658 ms.
- The run ended by user interruption, so its ratings are provisional and
  cannot be used as a completed run-level diagnosis.

The resolver queries and curl URL lookup measure different things. The
resolver-specific DNS measurements feed DNS rating/V2. Curl's URL lookup is
the lookup used for one HTTPS request. The terminal now labels them
separately.

The ping-only references `8.8.8.8` and `1.1.1.1` had a code defect that could
rate intentionally skipped DNS as a DNS failure. This has been fixed and
covered by offline tests.

## Adopted rating decisions

The operator approved P1–P8 in Part 6 of `DECISIONS.md`. The implementation
uses a 10% borderline band; alternate-family comparison runs once after the
normal rating/retest when RTT is Warning/Bad, with one pinned HTTPS sample and
10 pings, for evidence only. Starter-profile latency-only Bad results become
Warning only when HTTPS works and ping loss is zero. Jitter is informational
until the profile is marked calibrated. See `DECISIONS.md` for the full rules.

| ID | Claude's proposal | What it would change |
|---|---|---|
| P1 | Use re-test wording that avoids implying permanence. | Implemented. |
| P2 | Starter profile softens latency-only Bad results when HTTPS works and loss is zero. | Implemented. |
| P3 | Jitter is informational on starter profiles; calibrated profiles rate it. | Implemented. |
| P4 | Use a 10% borderline band and show skipped ratio gates. | Implemented. |
| P5 | Compare the other IP family once after Warning/Bad RTT using pinned HTTPS and 10 pings. | Implemented as evidence only. |
| P6 | Separate DNS meanings and record TLS version when available. | Implemented; curl JSON often lacks a TLS version key. TLS ratio threshold remains unchanged. |
| P7 | Rate time to first byte and keep total request time informational. | Implemented. |
| P8 | Add `calibration: starter|calibrated`. | Implemented. |

## Current constraints

Thresholds and rules remain as currently configured until explicitly changed.
The project remains manual, fixed-rule, and offline at runtime. No AI, external
API, scheduler, historical database/baseline feature, email alert, or HTML
report is added by these proposals. Any selected proposal should be recorded
as a new decision before implementation.
