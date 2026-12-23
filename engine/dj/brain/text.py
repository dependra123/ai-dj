"""Text clean-up shared by the matcher, library search and the set builder."""

from __future__ import annotations

import re
import unicodedata

_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}")
_FEAT = re.compile(
    r"(?<!\w)(?:feat\.?|ft\.?|featuring)\s+([^()\[\]]+?)(?=\s+[-–—]\s+|[()\[\]]|$)",
    re.IGNORECASE,
)
_REMASTER_SUFFIX = re.compile(r"\s[-–]\s[^-–]*remaster[^-–]*$", re.IGNORECASE)
_NOISE = re.compile(r"(?<!\w)(?:explicit|remaster(?:ed)?)(?!\w)", re.IGNORECASE)
_ARTIST_SPLIT = re.compile(r"[,;&/]|\s+(?:x|and|feat\.?|ft\.?|featuring)\s+", re.IGNORECASE)
_VERSIONS = (
    "remix", "live", "acoustic", "instrumental", "sped up", "slowed", "reprise", "demo", "a cappella",
    "acapella", "chopped and screwed", "nightcore", "freestyle", "radio edit", "cover", "extended", "clean",
    "club mix", "vip mix", "edit", "karaoke", "screwed", "mashup", "bootleg", "8d audio",
)


def fold(text: str) -> str:
    """Lowercase, drop accents on Latin letters, keep only letters, digits and `$`."""
    out: list[str] = []
    latin = False
    for char in unicodedata.normalize("NFKD", text):
        if unicodedata.combining(char):
            if latin:
                continue
        else:
            latin = "LATIN" in unicodedata.name(char, "")
        out.append(char)
    text = unicodedata.normalize("NFC", "".join(out)).casefold()
    text = re.sub(r"\$(?=[^\W\d_])", "s", text)  # A$AP, $ome
    text = text.replace("'", "").replace("’", "").replace("&", " and ")
    text = "".join(c if c == "$" or unicodedata.category(c)[0] in "LNM" else " " for c in text)
    return " ".join(text.split())


def normalize_title(title: str) -> str:
    """Strip featured artists, brackets, "explicit" and "remaster" before comparing."""
    text = _REMASTER_SUFFIX.sub("", title)
    while True:
        stripped = _BRACKETS.sub(" ", text)
        if stripped == text:
            break
        text = stripped
    text = _NOISE.sub(" ", _FEAT.sub(" ", text))
    # A title that is nothing but brackets ("(Intro)") keeps its words.
    return fold(text) or fold(title)


def artist_names(artists: list[str], title: str = "") -> list[str]:
    """Every artist named in the artist fields and in a "feat." inside the title."""
    names: list[str] = []
    for entry in [*artists, *_FEAT.findall(title)]:
        for part in _ARTIST_SPLIT.split(entry):
            name = fold(_NOISE.sub(" ", part)).removeprefix("the ")
            if name and name not in names:
                names.append(name)
    return names


def version_tags(title: str) -> frozenset[str]:
    """Words that make a different recording of the same song."""
    text = _FEAT.sub(" ", title)
    folded = f" {fold(text)} "
    versions = {word for word in _VERSIONS if f" {word} " in folded}
    if "remix" in versions:
        # The remixer's name is part of the recording even when the title drops brackets.
        for group in _BRACKETS.findall(text):
            label = fold(group)
            if "remix" in label.split():
                versions.add(label)
    return frozenset(versions)


def song_key(artist: str, title: str) -> str:
    """Same song in another file (different rip or format) gets the same key."""
    names = artist_names([artist])
    tags = " ".join(sorted(version_tags(title)))
    return f"{names[0] if names else ''}|{normalize_title(title)}|{tags}"
