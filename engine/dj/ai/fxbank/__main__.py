"""`python -m dj.ai.fxbank build|audition [--small]`, with the options `dj fxbank` does not have."""

from __future__ import annotations

import argparse
from pathlib import Path

from dj.ai.fxbank import FxBank, default_plan, small_plan
from dj.config import load_config


def main() -> int:
    parser = argparse.ArgumentParser(prog="dj.ai.fxbank")
    parser.add_argument("action", choices=["build", "audition", "plan"])
    parser.add_argument("--small", action="store_true", help="2 seeds of each kind instead of the full plan")
    parser.add_argument("--sa3-python", type=Path, help="python.exe of the Stable Audio 3 environment")
    args = parser.parse_args()
    config = load_config()
    plan = small_plan() if args.small else default_plan()
    bank = FxBank(config.fxbank_dir, sa3_python=args.sa3_python)
    if args.action == "plan":
        for item in plan.items:
            print(f"{item.kind:15} {item.model:16} {item.seconds:6.2f} s x {len(item.seeds)}")
        print(f"{sum(len(i.seeds) for i in plan.items)} clips, "
              f"{sum(i.seconds * len(i.seeds) for i in plan.items):.0f} s of audio")
    elif args.action == "build":
        bank.build(plan)
    else:
        bank.audition(config.out_dir / "fxbank.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
