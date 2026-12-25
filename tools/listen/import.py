"""Print Markdown feedback rows without changing the mix log."""
import argparse
import json
from pathlib import Path


def cell(value):
    return " ".join(str(value).splitlines()).replace("|", "&#124;")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=Path("feedback.json"))
    for row in json.loads(parser.parse_args().file.read_text(encoding="utf-8-sig")):
        minutes, seconds = divmod(round(float(row["time"]), 2), 60)
        cells = [row["sample"], f"{int(minutes)}:{seconds:05.2f}", row["move"],
                 row["rating"], row["note"]]
        print("| " + " | ".join(map(cell, cells)) + " |")
