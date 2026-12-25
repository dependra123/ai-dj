"""How far ear_score agrees with the listener. Run it for the report: python
tests/engine/rules/golden/agree.py

He said how much he liked 14 of the approved moves. The ten of samples 16 and 17 he only approved, so
those are compared with the rejected ones and never with each other or the rest.
"""

import json
from pathlib import Path

import numpy as np

from dj.engine.transitions.wild import limits
from dj.engine.transitions.wild.rules import Facts
from dj.mixplan.ear import Taste, ear_score

ROWS = json.loads((Path(__file__).parent / "golden.json").read_text(encoding="utf-8"))
# docs/MIX-LOG.md: 4 "loved", 3 "great" or "works really well", 2 "like" or "works well", 1 "no complaints"
DEGREE = {"P16": 4, "P19": 4, "P20a": 4, "P20b": 4, "P20c": 4, "P11": 3, "P12": 3, "P18": 3, "P13": 2,
          "P14": 2,
          "P17": 2, "P15a": 1, "P15b": 1, "P15c": 1}  # fmt: skip


def facts(row: dict) -> Facts:
    return Facts(move=row["move"], **row["facts"])


def degree(row: dict) -> int | None:
    return DEGREE.get(row["id"]) if row["good"] else 0


def learn(rows: list[dict]) -> Taste:
    """ear.Taste, worked out from these transitions."""
    good = [facts(r) for r in rows if r["good"]]
    told = [r["facts"]["energy_db"] for r in rows if r["id"] in DEGREE]

    def most(name: str) -> float:
        return max(getattr(f, name) for f in good)

    apart = min((f.leaves_apart for f in good if f.leaves_apart is not None), default=0.0)
    echoes = [f.carry_db for f in (facts(r) for r in rows if not r["good"])
              if f.carry_db is not None and f.carry_db > limits.CARRY_DB]  # fmt: skip
    return Taste(
        stretch=most("stretch"), bare_s=most("bare_s"), apart=apart,
        echo_db=max(echoes, default=limits.CARRY_DB),
        voices_s=most("voices_s"), basslines_s=most("basslines_s"), off_key_s=most("off_key_s"),
        loudest_lufs=most("loudest_lufs"), weak_db=min(told), strong_db=max(told),
    )  # fmt: skip


def score(row: dict, taste: Taste) -> float:
    return ear_score(known=facts(row), taste=taste)[0]


def better(a: dict, b: dict) -> bool | None:
    """Did he like a more than b? None: he didn't say."""
    if a["good"] != b["good"]:
        return bool(a["good"])
    one, two = degree(a), degree(b)
    return None if one is None or two is None or one == two else one > two


def pairs(rows: list[dict], points: dict[str, float]) -> tuple[int, int, list[tuple[str, str]]]:
    """(right, wrong or tied, the wrong ones as (he liked this more, than this))."""
    wrong, right = [], 0
    for a in rows:
        for b in rows:
            if better(a, b):
                if points[a["id"]] > points[b["id"]]:
                    right += 1
                else:
                    wrong.append((a["id"], b["id"]))
    return right, len(wrong), wrong


def spearman(rows: list[dict], points: dict[str, float]) -> float:
    from scipy.stats import spearmanr

    told = [r for r in rows if degree(r) is not None]
    return float(spearmanr([degree(r) for r in told], [points[r["id"]] for r in told])[0])


def leave_one_out() -> dict[str, tuple[float, int, int]]:
    """id -> (its score when it taught nothing, pairs right, pairs wrong) against all the others."""
    found = {}
    for row in ROWS:
        rest = [r for r in ROWS if r is not row]
        taste = learn(rest)
        points = {r["id"]: score(r, taste) for r in ROWS}
        right = wrong = 0
        for other in rest:
            verdict = better(row, other)
            if verdict is not None:
                ahead = points[row["id"]] - points[other["id"]]
                good = ahead > 0 if verdict else ahead < 0
                right, wrong = right + good, wrong + (not good)
        found[row["id"]] = (points[row["id"]], right, wrong)
    return found


def main() -> None:
    points = {r["id"]: score(r, learn(ROWS)) for r in ROWS}
    for row in sorted(ROWS, key=lambda r: -points[r["id"]]):
        words = {None: "approved", 0: "REJECTED", 1: "no complaints", 2: "liked", 3: "great", 4: "loved"}
        print(f"{row['id']:5} {points[row['id']]:.3f} {words[degree(row)]:14}",
              ear_score(known=facts(row))[1])
    right, bad, wrong = pairs(ROWS, points)
    good = [r for r in ROWS if r["good"]]
    inner = pairs(good, points)
    print(f"all pairs {right}/{right + bad}, tau {(right - bad) / (right + bad):.2f}, "
          f"rho {spearman(ROWS, points):.2f}; approved only {inner[0]}/{inner[0] + inner[1]}, "
          f"rho {spearman(good, points):.2f}")  # fmt: skip
    print("misranked (liked more < liked less):", ", ".join(f"{a}<{b}" for a, b in wrong))
    out = leave_one_out()
    r, w = sum(v[1] for v in out.values()), sum(v[2] for v in out.values())
    side = {k: (v[0] > 0.5) == next(x["good"] for x in ROWS if x["id"] == k) for k, v in out.items()}
    print(f"leave one out: pairs {r}/{r + w}; right side of 0.5 {sum(side.values())}/{len(side)}, "
          f"wrong {[(k, out[k][0]) for k, ok in side.items() if not ok]}")  # fmt: skip
    # How good would the best of all measures look if his degrees were shuffled?
    told = [r for r in ROWS if r["id"] in DEGREE]
    y = np.array([DEGREE[r["id"]] for r in told], float)
    from scipy.stats import rankdata

    def norm(v: np.ndarray) -> np.ndarray:
        v = rankdata(v) - (len(v) + 1) / 2
        return v / np.sqrt((v**2).sum())

    columns = [
        [r[part][k] for r in told] for part in ("facts", "also") for k, x in told[0][part].items()
        if not isinstance(x, str | list) and all(r[part][k] is not None for r in told)
    ]  # fmt: skip
    table = np.stack([norm(np.array(c, float)) for c in columns if len(set(c)) > 1])
    energy = abs(norm(np.array([r["facts"]["energy_db"] for r in told])) @ norm(y))
    rng = np.random.default_rng(0)
    luck = np.mean([np.abs(table @ norm(rng.permutation(y))).max() >= energy - 1e-9 for _ in range(5000)])
    print(f"energy against his degree: rho {energy:.2f}; the best of {len(table)} measures gets there by "
          f"luck {luck:.0%} of the time")  # fmt: skip


if __name__ == "__main__":
    main()
