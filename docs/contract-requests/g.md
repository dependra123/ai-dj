# Job G requests

1. `TelemetryEvent.beat.is_phrase: boolean`, true on beat 1 of an 8-bar phrase. **Accepted, not in the contract yet:** the lead adds it
   after job B merges. Until then `isPhraseStart` in `app/src/viz/stage.ts` guesses every 32 beats, which is only right when beat 0
   starts a phrase.
2. `transition.starts_at_ms` is the time of that phase on the engine clock. **Accepted:** docs/CONTRACTS.md now says so.
