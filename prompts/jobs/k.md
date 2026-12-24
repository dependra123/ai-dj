# Job K: Packaging

You are job K (Packaging) on branch job/k-pack. Read prompts/jobs/every-job.md first.
You own build/, app/electron-builder.yml, engine/dj.spec.
PyInstaller one-folder build of the engine as dj-engine.exe (include ffmpeg from my install path), shipped as an electron-builder extraResource; main process launches it instead of uv in production (contract request to the lead for the main.ts change). NSIS installer, Start menu entry, app icon placeholder, no auto-update, no code signing.
Done when: the installer works on a fresh Windows user account and the installed app plays a set.
