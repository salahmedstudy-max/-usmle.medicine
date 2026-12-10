# Media.Events — News Discovery Radar

A zero-cost RSS discovery service for the Media.Events editorial workflow.

## What it does
- Polls a small set of established news publishers and official public-information feeds every 15 minutes using GitHub Actions.
- Records new headline leads, publication timestamps, source labels and article URLs.
- Deduplicates identical URLs and retains a rolling recent queue.
- Labels every record `unverified_lead`. This project does not fact-check claims, infer the event date, write scripts, render videos or publish to YouTube.

## Editorial rule
A feed alert is a lead, never evidence. Before any story is used, Media.Events must:
1. Confirm the actual event date separately from article publication/update times.
2. Verify load-bearing facts against primary documents or direct statements wherever possible.
3. Compare at least two reputable independent reports.
4. Resolve contradictions or clearly explain uncertainty.
5. Pass copyright, visual, audio, caption, factual and platform quality checks.

## Data
- `data/news_candidates.json`: recent, unverified leads.
- `data/seen_items.json`: deduplication state.

The collector stores headlines, a short feed excerpt (up to 220 characters), timestamps, source metadata and links. It does not download full articles or copy video/audio.

## Sources
The initial feeds combine independent news publishers (BBC, NPR, The Guardian, Al Jazeera) with official releases (Federal Reserve, SEC). Google News site-specific feeds for Reuters and AP are discovery aggregators only, not independent evidence or primary sources.

## Schedule and cost
The workflow runs at minutes 7, 22, 37 and 52 of each hour. GitHub Actions standard runner usage is free for public repositories, subject to GitHub's platform limits and scheduling delays. This project uses no paid API, no stored credential and no automatic spending.

## Operational limits
- GitHub's scheduler is not an event-streaming guarantee; runs can be delayed or dropped during peak load.
- The collector cannot assess truth, importance or event date. Human/AI editorial verification is a separate step.
- It does not connect to the TinyFish monitor webhook or YouTube publishing API.
- The public repository contains code and public-news metadata only. Never commit credentials, private analytics or account tokens.
