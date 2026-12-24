# Job J: AI layer (ACE-Step bridges, lyrics)

You are job J (AI layer) on branch job/j-ai. Read prompts/jobs/every-job.md, then only docs/PLAN.md "Risks", dj.ai.bridges and FxRender in docs/CONTRACTS.md section 3.
You own engine/dj/ai/ except fxbank/, engine/tests/ai/ except fxbank/, and tools/acestep/. Job L's FX bank is already merged; it is your fallback.
1. acestep.cpp is already installed and smoke-tested by prompts/AI-SETUP.md. Read docs/ai-setup.md and tools/acestep/README.md for the binary, model paths and which backend to use (Vulkan, CPU, or bank only). Don't reinstall. If something is missing, list the download and ask me. Build the client that runs it as a subprocess or local server.
2. Bridges: ACE-Step takes BPM, key/scale, time signature and duration directly. Prompt for instrumental hip hop drum fill / riser / beat bridge at the target BPM and Camelot key, energy-matched. Minimum output is 10 s: generate 10-20 s and trim to 4 or 8 bars on the grid. Loudness-match. Cache by (bpm, key, kind, seed).
3. dj.ai.bridges.request(...) runs during the current song with a deadline. Miss or failure: return None, and the scheduler falls back to FxBank.pick("drum_bridge", ...), then tempo_jump hard cut. Log which path played.
4. Measure on my RX 6800 XT: Vulkan time per bridge, then CPU time. If Vulkan won't run, say so plainly in the handoff with the error; don't try other GPU stacks without asking me.
5. faster-whisper (CPU, medium.en, already run by job H) on vocal stems for last/first lines; wordplay score for the chaos dial.
Done when: an ACE-Step bridge plays at the right BPM and key with no gap in a live session (or the handoff shows the GPU path failed and the bank fallback plays cleanly), and generation time per bridge is logged.
