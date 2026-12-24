# Job P, steps 1 and 2 (branch job/p-brain)

## Works (fake LLM only; never run against a real API)
- `tag-lyrics [--limit N]`: Gemini by default. The two Flash Lite models share the songs, 3 requests in
  flight each, one song per request, only numbered lines of words and times. Writes `<cache>/<id>/tags.json`
  (version 3, `tagged_by`; older versions are tagged again), saved per song, a re-run skips tagged songs. Bad answer: one retry, then failed.
  A quote is at most 2 lines and 8 s; fewer than 5 quotable lines asks once more, then keeps what there is.
  With both Lite models up, the last songs are kept for a model that has had none.
- `pair-lyrics`: gemini-3.6-flash, batches within 60% of TPM, at most 5 requests, saves
  `<data folder>/pairings.json` after each; finished batches are not resent, and a batch with no pairings is
  asked again next run (listed pairings that are all made up count as a bad answer). A full `tag-lyrics` run starts
  it by itself. Nothing reads the pairings yet.
- Limits per model: 80% of RPM and TPM; 90% of RPD, counted in `<data folder>/llm_usage.json` (an older count in this checkout's `logs/` is
  carried over), reset at midnight
  Pacific (by rule: zoneinfo fails here without tzdata). 429: waits what the error says, 3 retries; a daily
  quota error is remembered for the day. HTTP 500/502/503/504: retried after 10, 30, 60 s, each
  attempt counted. A model that stops hands its songs to the other.
- `TAG_BACKEND=kimi` keeps the old client (`KIMI_LLM_KEY`, `KIMI_LLM_BASE_URL`, `TAG_LLM`; Tier 0 pacing).
  `LIVE_LLM` is untouched.

## Run it (lead; 3 songs first and show the user)
The keys are in `C:\dev\ai-dj\.env`; names in `.env.example`.

    cd C:\dev\ai-dj\.worktrees\p\engine
    $env:DJ_ENV_FILE="C:\dev\ai-dj\engine\.env"
    C:\dev\ai-dj\engine\.venv\Scripts\python.exe -m dj tag-lyrics --limit 3

Then without `--limit` for the rest and the pairings. Logs: `logs/tag_lyrics.log`, `logs/pair_lyrics.log`
(under the checkout that runs it, as is the daily count).

## Choices where the spec was open
- The settings give no daily token limit, so today's budget counts requests; the token estimate is held
  against the per-minute limit.
- The title is not sent: title lines are matched here against the lines, so a mis-transcribed title is missed.
- The model answers with line numbers, so times and quoted text come from our timings. Pairing lines must
  match a real tagged line of that song.
- `TAG_LLM` only picks the Kimi model. Pass 2 is Gemini only; after a Kimi full run, run `pair-lyrics`.

## Known issues
- With more than one batch (over about 150,000 tokens of tags), songs in different batches are not paired.
- tags.json is not redone if words are re-transcribed (delete the file).
- Quotes are word-timed, not safe cut points: step 3 must still run the vocal line checks.
- Step 1 to 2 only; steps 3 and 4 are not built.
