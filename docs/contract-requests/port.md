# Third source for two hand-made transitions

Can the lead provide a recipe-safe third source for a transition, including the track ID, cue, stem selection and replay loader? TransitionContext and Clip currently expose decks a and b. Sample 17 §3 uses Still D.R.E. under Drop It Like It's Hot and Gold Digger. Sample 16 at 0:49 needs Not Like Us under Get Low before Yeah! enters. The two-deck versions omit these extra beds. No shared contracts changed.

The fixed sample 16 arrangement script is also missing from port_src/. Please supply that build and its local helpers for the remaining four source checks.

In dj/engine/fx/moves.py contexts(), pass `any_line=getattr(move, "finishes_voice", False)` to points.out_points, as
planner.py does. Without it render-moves finds no cue on 4 of the ported pairs (and hides spots for other wild moves).
With it, the cues that fit are all within TRY_OUT = 8.
