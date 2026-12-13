# Please review the monitor's ratings and operator display

I want this program to act as a practical network troubleshooter. It runs on
an ISP probe PC and should help me understand whether a slow or failing site
points to the probe, DNS, a shared network path, or one destination. I am not
trying to measure download speed in Mbps. I am a non-specialist, so explain
the rules and findings in plain language.

Please review the actual measurements and the questions below. **Do not change
code or settings.** Do not treat the sample numbers in your earlier examples
as approved thresholds. I will decide any changes after your review.

## Current configured guide limits

From `profiles/default.yaml`:

- `india_near` ping RTT: Healthy up to 60 ms; Warning up to 90 ms; above 90
  ms is rated Bad.
- Packet loss: Healthy 0%; Warning up to 10%; above 10% is Bad.
- Jitter: Healthy up to 10 ms; Warning up to 30 ms; above 30 ms is Bad.
- DNS query time: Healthy up to 50 ms; Warning up to 200 ms; above 200 ms is
  Bad.
- HTTPS total request: Healthy up to 3000 ms; Warning up to 6000 ms; above
  6000 ms is Bad.
- Connect ratio: Healthy up to 2; Warning up to 3; above 3 is Bad, evaluated
  only when the connect duration reaches `min_connect_ms: 100`.
- TLS ratio: Healthy up to 2; Warning up to 4; above 4 is Bad, evaluated
  only when the TLS duration reaches `min_tls_ms: 150`.

These values are operator-supplied guide limits, not universal standards.
Some target regions and thresholds are starter assumptions and have not yet
been calibrated with long-term known-healthy probe data.

## Actual YouTube sample from the latest saved run

Probe region was configured as `india_near`. The three routine samples were:

| Sample | HTTP | Connected address | Ping average | Loss | Jitter | Curl total |
|---|---:|---|---:|---:|---:|---:|
| 1 | 200 | `2001:4860:4828:400::` (IPv6) | 105 ms | 0% | 30.1 ms | 1628 ms |
| 2 | 200 | same IPv6 address | 103 ms | 0% | 20.7 ms | 1444 ms |
| 3 | 200 | same IPv6 address | 112 ms | 0% | 28.6 ms | 2150 ms |

The program reported the routine result as **Bad**, with `ping_rtt` as its
rating trigger. The median ping average is 105 ms, which exceeds the configured
90 ms Warning limit for `india_near`. Packet loss was 0% in all three samples.
The median curl total was about 1628 ms, below the configured 3000 ms Healthy
limit. HTTP 200 is Healthy under the fixed HTTP rule. The run was later stopped
by the user before the full check completed, so its target ratings are
provisional and its run-level verdict was withheld.

The curl stage values in that sample were roughly:

- URL name lookup: 13–22 ms.
- TCP connect duration (curl connect timestamp minus lookup timestamp):
  118–155 ms.
- TLS setup duration (app-connect timestamp minus connect timestamp):
  about 118 ms.
- Time to first byte after TLS: about 179–244 ms.
- Transfer tail after first byte: about 926–1658 ms.

The command also separately queried the operator resolver and two public
resolvers. Those DNS query timings are distinct from curl's URL lookup time.
Please comment on whether the display should make that distinction explicit.

## Questions

1. Is it correct to label this YouTube measurement **Bad** solely because
   median ICMP ping is 105 ms versus the configured 90 ms Warning limit, when
   HTTP succeeds, packet loss is 0%, and curl's total is under 3 seconds?
   Explain both the program-rule answer and the network-operations judgment.
2. Can `india_near` reasonably be applied to the actual IPv6 address reached
   here? What should the program say when a configured region label may not
   match CDN/anycast routing or the actual network path? Please avoid claiming
   that IP geolocation precisely establishes physical server location.
3. Are the ping and jitter thresholds plausible as starter values for a
   troubleshooting screen, or should they be explicitly tuned from the probe's
   own known-healthy measurements before “Bad” is shown? Suggest a cautious
   calibration approach without asserting universal “fast internet” limits.
4. Do the connect and TLS ratio formulas and their current minimum-duration
   gates create misleading Bad ratings for ordinary connections? In
   particular, discuss sensitivity near a threshold (for example a TLS ratio
   just over 4) and how the UI should display that.
5. Which outcomes should be called Bad immediately, which should be Warning
   pending confirmation, and which should be shown as an informational clue?
   Keep short 10-ping screens, ICMP rate-limiting/deprioritization, and the
   existing retest policy in mind. Do not change the approved fixed verdict
   rules unless you clearly mark the suggestion as a proposal.
6. Recommend a clean operator-facing result layout that places the measured
   value beside the configured limit, identifies the actual reached address,
   explains the reason for the rating, and distinguishes resolver DNS from
   curl's URL lookup. Include one concise YouTube example using only the real
   values above.

## Scope and approved behavior that must remain intact

- Settings, profile and target data remain operator-configurable. Do not bake
  in a particular ISP, country, or website.
- Runtime AI and external APIs are forbidden. Verdicts are fixed rules.
- `8.8.8.8` and `1.1.1.1` are ping-only IP references (`https: false`, no
  URL); DNS and HTTPS must be shown as skipped, not as failures.
- AWS Mumbai is a hostname reference with HTTPS.
- A run interrupted before completion must be clearly provisional and must
  not show a final wide-problem verdict.
- No new scheduler, history database, baselines, HTML report or email feature.
- Do not apply a threshold, V3 rule, confidence-label, or new run-level rule
  change in your answer as though it is already approved. Present those as
  recommendations for my decision.
