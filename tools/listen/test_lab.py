"""Run with python tools/listen/test_lab.py."""
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from build import HERE, build


def test_lab():
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        folder = Path(tmp)
        for name in ("sample 6", "demo"):
            with wave.open(str(folder / (name + ".wav")), "wb") as audio:
                audio.setparams((1, 2, 8000, 0, "NONE", ""))
                audio.writeframes(b"\x00\x40" + bytes(8000 * 2 * 150 - 2))
        (folder / "demo.json").write_text(
            '{"transitions":[{"at_s":7,"move":"cut </script>"}]}'
        )
        page = folder / "index.html"
        build(folder, page)
        html = page.read_text(encoding="utf-8")
        demo, logged = json.loads(html.split("const samples = ")[1].split(";\n")[0])
        assert demo["marks"] == [[7, "cut </script>"]]
        assert demo["peaks"][0] == 64 and max(demo["peaks"][1:]) == 0
        assert logged["url"].endswith("sample%206.wav")
        assert [m[0] for m in logged["marks"]] == [29, 42, 53, 63, 95, 104, 110, 117, 143]
        feedback = folder / "feedback.json"
        feedback.write_text(json.dumps([dict(sample="demo", time=61.25, move="cut",
                                             rating="ok", note="a|b")]))
        result = subprocess.check_output([sys.executable, HERE / "import.py", feedback], text=True)
        assert result.strip() == "| demo | 1:01.25 | cut | ok | a&#124;b |"


if __name__ == "__main__":
    test_lab()
