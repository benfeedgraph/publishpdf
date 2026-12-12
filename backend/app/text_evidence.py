"""What a "words aren't on the web page" (or "shown 3 times") item is about, shown side by side.

The completeness check (app.v2.build.page_text_check) counts words: a PDF page's words that its
web page doesn't have, or a line the web page shows more often than the PDF prints it. A count
means little to a reviewer, so Step 1 shows the spot instead: where the word is printed on the
PDF page (to outline it), the sentence it is in, and what the web page says at that place.
"""

from __future__ import annotations

import re
import unicodedata

CONTEXT_WORDS = 8          # words shown either side of the spot


def tokens(text: str) -> list[str]:
    """The words as the check counts them (app.v2.build._words)."""
    return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", text).casefold().replace("_", " ")).split()


def quoted(message: str) -> list[str]:
    """The words an item names: the examples of "(e.g. “manufacturing packaging”)", or the line
    of "“Portfolios Developed for the Future” is on its web page 3 times"."""
    m = re.search(r"“([^”]+)”", message or "")
    return m.group(1).split() if m else []


def is_missing(message: str) -> bool:
    return "aren't on the web page" in (message or "")


def pdf_spots(pdf_bytes: bytes, page: int, phrase: list[str], limit: int = 12) -> list[dict]:
    """Each place `phrase` is printed on the PDF page, in reading order: {bbox (PDF points,
    top-left origin), before, match, after} with the printed words around it. A word split over
    two lines with a hyphen ("manu-" / "facturing") is found too."""
    import pymupdf
    want = tokens(" ".join(phrase))
    if not want:
        return []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        if not 1 <= page <= doc.page_count:
            return []
        words = doc[page - 1].get_text("words")          # (in the order the page is written: reading order)
    # each printed word's tokens, flattened, remembering which printed word each came from
    flat: list[tuple[str, int]] = [(t, k) for k, w in enumerate(words) for t in tokens(w[4])]
    seq = [t for t, _ in flat]
    out: list[dict] = []
    for i in range(len(seq)):
        hit = None
        if seq[i:i + len(want)] == want:
            hit = (flat[i][1], flat[i + len(want) - 1][1])
        elif len(want) == 1 and i + 1 < len(seq) and seq[i] + seq[i + 1] == want[0] \
                and words[flat[i][1]][4].endswith(("-", "‐", "\u00ad")):
            hit = (flat[i][1], flat[i + 1][1])
        if hit is None or (out and hit[0] <= out[-1]["_z"]):
            continue
        a, z = hit
        box = [min(words[k][0] for k in range(a, z + 1)), min(words[k][1] for k in range(a, z + 1)),
               max(words[k][2] for k in range(a, z + 1)), max(words[k][3] for k in range(a, z + 1))]
        out.append({"bbox": [round(x, 2) for x in box], "_z": z,
                    "before": " ".join(w[4] for w in words[max(0, a - CONTEXT_WORDS):a]),
                    "match": " ".join(w[4] for w in words[a:z + 1]),
                    "after": " ".join(w[4] for w in words[z + 1:z + 1 + CONTEXT_WORDS])})
        if len(out) >= limit:
            break
    for o in out:
        o.pop("_z")
    return out


def web_spot(web_text: str, spot: dict) -> dict | None:
    """What the web page says where the PDF prints the spot: found by the words printed just
    before it (else just after it). {before, at, after}: `at` is what stands where the spot's words
    are (empty when the web page skips straight to what follows)."""
    raw = web_text.split()
    flat: list[tuple[str, int]] = [(t, k) for k, w in enumerate(raw) for t in tokens(w)]
    seq = [t for t, _ in flat]

    def find(needle: list[str]) -> int | None:
        if not needle:
            return None
        for i in range(len(seq) - len(needle) + 1):
            if seq[i:i + len(needle)] == needle:
                return i
        return None
    lead = tokens(spot["before"])[-3:]
    tail = tokens(spot["after"])[:3]
    n_match = max(1, len(tokens(spot["match"])))
    i = find(lead)
    if i is not None:
        start = flat[i + len(lead) - 1][1] + 1               # the raw word after the lead-in
        end = start + n_match
        for n in (3, 2, 1):                                  # where what follows the spot starts again
            at = [k for k in range(i + len(lead), min(len(seq), i + len(lead) + n_match + 4))
                  if tail[:n] and seq[k:k + n] == tail[:n]]
            if at:
                end = flat[at[0]][1]
                break
        return {"before": " ".join(raw[max(0, start - CONTEXT_WORDS):start]), "at": " ".join(raw[start:end]),
                "after": " ".join(raw[end:end + CONTEXT_WORDS])}
    j = find(tail)
    if j is not None:
        end = flat[j][1]
        return {"before": " ".join(raw[max(0, end - CONTEXT_WORDS):end]), "at": "",
                "after": " ".join(raw[end:end + CONTEXT_WORDS])}
    return None


def _inside(box: list[float], near: list[float] | None) -> bool:
    if not near or len(near) != 4:
        return False
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return near[0] - 2 <= cx <= near[2] + 2 and near[1] - 2 <= cy <= near[3] + 2


def evidence(pdf_bytes: bytes, page: int, message: str, web_text: str | None,
             near: list[float] | None = None) -> dict:
    """The item's spot, for Step 1: {words, missing, pdf: {bbox, before, match, after} | None,
    web: {before, at, after} | None}. For a missing word printed more than once on the page, the
    place the web page doesn't have it (the check counts a chapter's words, so the copy it lacks
    can be any of them), first looked for inside `near` (the element the check outlined)."""
    words = quoted(message)
    missing = is_missing(message)
    phrase = words[:1] if missing else words
    spots = pdf_spots(pdf_bytes, page, phrase)
    # (the place the check outlined first: the element it found the word missing from)
    spots.sort(key=lambda sp: not _inside(sp["bbox"], near))
    pick, web = (spots[0] if spots else None), None
    if spots and web_text:
        found = [(sp, web_spot(web_text, sp)) for sp in spots]
        if missing:
            want = tokens(" ".join(phrase))
            gone = [(sp, w) for sp, w in found if w is not None and tokens(w["at"]) != want]
            pick, web = gone[0] if gone else found[0]
        else:
            pick, web = found[0]
    return {"words": words, "missing": missing, "pdf": pick, "web": web}
