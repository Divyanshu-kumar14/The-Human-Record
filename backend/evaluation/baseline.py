"""Fixed local span selector for measuring the T05 validation path."""

import json
import re

VERSION = "sentence-cues-1"
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]")
_CUE = re.compile(r"\b(?:killed|injured|missing|displaced|deaths|injuries|displacements)\b", re.I)


def select(text: str) -> bytes:
    spans = []
    for match in _SENTENCE.finditer(text):
        quote = match.group().lstrip()
        if _CUE.search(quote):
            spans.append({"start": match.end() - len(quote), "end": match.end(), "quote": quote})
    return json.dumps({"spans": spans}, ensure_ascii=False).encode()
