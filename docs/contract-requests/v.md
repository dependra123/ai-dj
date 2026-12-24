# V · Better voices: what is left to ask for

The readers, the server thread and the two settings are in (the lead allowed job V to make them).
No wire, database or dependency change.

* **Job M:** put the folder `generation(id).name` in the recipe version, so an upgrade drops old recipes.
* **New code that reads stems, levels, chroma or words:** hold `voices.pin(ids)` around one mix, and give
  every thread or pool task its own `contextvars.copy_context()`, as `engine/mixdown.py` does.
* **Lead, packaging:** keep the model and everything it made out of the installer. The worker does nothing
  in a frozen build.
