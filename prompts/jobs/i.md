# Job I: Visualizer events

You are job I (Viz events) on branch job/i-vizfx. Read prompts/jobs/every-job.md, then only docs/VISUALIZER.md "Transitions" and "Wild move visuals", the fx and transition events in docs/CONTRACTS.md section 4.
You own app/src/viz/events/. Hook into vizBus from job G; don't edit G's files (contract request if you need a new hook).
Implement every effect in "Wild move visuals", timed from event at_ms and duration_ms against the synced clock.
Done when: a mock fx script fires each event and each effect starts within 1 frame of its audible time and ends cleanly.
