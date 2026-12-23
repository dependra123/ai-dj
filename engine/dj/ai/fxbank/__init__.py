"""Stable Audio 3 effects bank, built offline. Job L.

Importing this stays cheap: numpy, pedalboard and torch load only inside the calls.
"""

from __future__ import annotations

from pathlib import Path

from dj.ai.fxbank.plan import default_plan, small_plan
from dj.contracts import FxBankPlan, FxRender

__all__ = ["FxBank", "default_plan", "small_plan"]


class FxBank:
    def __init__(self, cache_dir: Path, *, sa3_python: Path | None = None) -> None:
        """cache_dir is the bank folder. sa3_python overrides the SA3_PYTHON setting."""
        self.cache_dir = cache_dir
        self.sa3_python = sa3_python

    def build(self, plan: FxBankPlan | None = None) -> None:
        """None builds the default plan. Run again to carry on where it stopped."""
        from dj.ai.fxbank.build import build

        report = build(self.cache_dir, plan or default_plan(), python=self.sa3_python)
        if report.generator_failed:
            raise RuntimeError(f"The generator failed; see {self.cache_dir / 'raw' / 'generator.log'}. "
                               "Finished clips were kept, so run the build again.")

    def pick(self, kind: str, bars: int, bpm: float, camelot: str | None, seed: int) -> FxRender:
        """A ready-to-play file: already stretched, shifted and turned down.

        Put hit_at_s on the target downbeat. stretch_ratio and semitones only say what was done.
        Raises LookupError when nothing in the bank fits. Old renders are cleared away once they fill
        500 MB, so to use a file more than 30 minutes later, copy it or call pick again with the same values.
        """
        from dj.ai.fxbank.pick import render

        return render(self.cache_dir, kind, bars, bpm, camelot, seed)

    def audition(self, out_html: Path) -> None:
        from dj.ai.fxbank.audition import write_page

        print(f"{write_page(self.cache_dir, out_html)} clips -> {out_html}")
