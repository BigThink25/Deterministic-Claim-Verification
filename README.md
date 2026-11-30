# Deterministic Claim Verification CLI

An offline, rule-based Python CLI (`plearun_cli.py`) that extracts records from local files (`.csv`, `.json`, `.vtt`, `.log`) and verifies claims from a report deterministically without external APIs or ML training.

## How It Works
- **Extraction & Encodings:** Reads files with UTF-8 BOM, UTF-8, and `cp1252` fallback, skips header/marker/comment lines where needed, and normalizes rows/cues/entries into structured records with exact `file`, `row`, and `raw` text.
- **Claim Parsing & Matching:** Splits report text into claims, extracts non-stopword tokens, numbers, and `HH:MM` timestamps, and checks topical overlap plus number/time alignment.
- **Strict Grounding:** Emits `match` only when a `quote` exists as an exact substring inside the cited `raw` record; otherwise falls back to `not_settled` or `not_checkable`.
- **Offline Tests:** `make test` runs `python3 -m unittest discover -s tests -v`.

## Three Hardest Decisions
1. **Avoiding False Matches & Conflicts:** Simple keyword or number overlap can easily misread unrelated rows, so claims require stronger alignment and default to `not_settled` when evidence is partial or ambiguous.
2. **Conservative Clock Offset Handling:** Different logs can have clock drift, but guessing offsets from weak pairs creates false positives—offsets are only applied when multiple close timestamp pairs (`<= 15s`) confirm sync.
3. **Exact Substring Quotes (`quote in raw`):** Trimming or paraphrasing quotes breaks verification, so quote slicing stays on word boundaries and falls back to `not_settled` if any quote isn't an exact substring of `raw`.

## What It Gets Wrong
- **Nuance & Negation:** Rule-based token/number checks can miss subtle phrasing, sarcasm, negations, or context across multiple rows.
- **Paraphrased or Indirect Evidence:** If a record describes an event with totally different words or implied meaning rather than shared terms/numbers, it may return `not_settled` instead of `match`.
- **No Explicit `conflict` Branch Yet:** Contradictory numbers/times currently avoid false matches rather than explicitly labeling `conflict`.

## What Would Break First on Real Records
- **Messy Timestamps & Timezones:** Non-standard date formats, missing timezones, or midnight rollovers will fail clean timestamp/offset alignment first.
- **Noisy or Nested Schemas:** Deeply nested JSON, multi-line CSV cells, unformatted `.log` lines, or OCR/typos in transcripts can trip up field extraction or token matching.
- **Scale & Ambiguity:** Large multi-file record sets with repetitive events or vague claims will increase `not_settled` rates or match the wrong row if two rows share similar terms.
