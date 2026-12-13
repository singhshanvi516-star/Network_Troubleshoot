# Reference scenario: sustained route delay

This is a synthetic, offline fixture for the later verdict phase. It is not
captured from a probe and makes no network requests. Documentation-only IP
ranges are used in the trace transcripts.

The scenario models a valid probe with healthy reference services and one Bad
target. Two traces agree on the first sustained delay at hop 7. Because no
operator ownership ranges or border router were provided, the expected hop
class is `ownership_not_configured`. With no outside comparison, the expected
verdict is V7, “Delay found on the route,” described as a likely boundary.

The starter target file is `../../targets/starter.yaml`. Its global-service
region labels are initial assumptions for an India-near probe; confirm them
against probe measurements or operator knowledge before relying on thresholds.
