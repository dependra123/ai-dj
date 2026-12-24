# Job N: Favourites (wave 2, after M is merged)

You are job N (Favourites) on branch job/n-favourites. Read prompts/jobs/every-job.md, then only docs/PLAN.md "Pre-planned mixes and favourites", docs/handoff/m.md.
You own engine/dj/brain/ratings.py, engine/dj/server/ratings.py, app/src/ui/Favourites.tsx and their tests. Ask the lead for contract changes and for the hooks into files other jobs wrote.
1. Thumbs up, down and undo for the last transition, by button and shortcut, from its start until the next one begins. Desktop only, not on the phone page.
2. Thumbs up saves the exact recipe; thumbs down blocks it. Both adjust the score of similar moves, a little per rating, so one tap never bans a whole move.
3. Favourites panel: play, rename, delete, and a flag when a song or beat grid changed underneath one.
4. The set builder leans towards pairs with a favourite, without breaking its no-repeat rules.
Done when: a favourite replays the same audio after an app restart, and a thumbs down is never played again.
