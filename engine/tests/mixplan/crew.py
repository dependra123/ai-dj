"""A stand-in for plan._work that dies on chosen pairs. A new process imports it, so it has its own file."""

import json
import os
from pathlib import Path


def fragile(pipe, config, tracks, ratings, hashes):
    """CREW_DIES: {first song: workers it kills}. CREW_RAISES: first songs that fail. CREW_LOG: every try."""
    dies, log = json.loads(os.environ["CREW_DIES"]), Path(os.environ["CREW_LOG"])
    while (pair := pipe.recv()) is not None:
        with log.open("a") as file:
            file.write(f"{pair[0]}\n")
        if log.read_text().split().count(pair[0]) <= dies.get(pair[0], 0):
            os._exit(3)
        if pair[0] in os.environ["CREW_RAISES"].split():
            pipe.send((pair, None, 0, 0, f"ValueError: {pair[0]} broke"))
        else:
            pipe.send((pair, 1.0, 1, 1, ""))
