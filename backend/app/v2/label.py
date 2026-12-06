"""Step 2 of v2: one lean model call per page labels that page's pieces.

Each call sees ONLY its own page: the page as a picture (JPEG about 1280 px wide) and the list of
its pieces (pieces.py) with ids, positions, sizes and styles. The model returns typed blocks that
reference piece ids (the labelled-page format of the v2 spec), plus chart data. Pages run in
parallel, at most the provider's `in_flight` calls at a time across the whole run (GMI Cloud's
paid key: 8; Google's free key: 4).

After each call our code checks coverage: every piece id of the page in exactly one block. Ids
left out or used twice go back to the model in one repair call that lists only those ids; whatever
is still wrong after it is settled by code (an id still missing goes into a block of type
"unassigned", an id still used twice stays only in its first block), so nothing is ever lost
silently and the record says what happened.

Every model response is kept on disk (cache_dir), keyed by the PDF's sha256, the page, the prompt
version, the model and a hash of the request's text, so a rerun costs nothing.
"""

from __future__ import annotations

import base64
import concurrent.futures as cf
import copy
import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import pymupdf

from app.v2 import tables
from app.v2.pieces import all_ids

PROMPT_VERSION = "label-9"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
IMAGE_WIDTH = 1280
JPEG_QUALITY = 70
TRIES = 8
MAX_OUTPUT_TOKENS = 32768

CHART_KINDS = ["bar_vertical", "bar_horizontal", "bar_stacked", "bar_grouped", "line", "area", "pie", "donut",
               "waterfall", "combo_bar_line", "scatter", "map", "pyramid", "funnel", "other_chart"]
DIAGRAM_KINDS = ["flowchart", "process_steps", "timeline", "cycle", "pyramid", "matrix_quadrant", "value_chain",
                 "hub_and_spoke", "framework_boxes", "org_chart", "other_diagram"]
IMAGE_KINDS = ["photo", "product_photo", "logo", "icon", "illustration", "screenshot", "map_image", "qr_code",
               "other_image"]
PAGE_ROLES = ["cover", "divider", "contents", "content", "disclaimer", "statement", "back_cover", "other"]

_IDS = {"type": "ARRAY", "items": {"type": "STRING"}}
_INT = {"type": "INTEGER"}
_STR = {"type": "STRING"}
_BOOL = {"type": "BOOLEAN"}


def _obj(props: dict) -> dict:
    """An object schema whose every property is required, in this order (a provider may leave out
    an optional property, and may write properties in any other order)."""
    return {"type": "OBJECT", "properties": props, "required": list(props), "propertyOrdering": list(props)}


def _arr(items: dict) -> dict:
    return {"type": "ARRAY", "items": items}


def _one_of(names: list[str]) -> dict:
    return {"type": "STRING", "enum": names}


_ROWS = _arr(_obj({"cells": _arr(_obj({"ids": _IDS}))}))
PLAIN_TYPES = ["paragraph", "note", "footnote", "caption", "quote", "disclaimer", "label", "header_footer", "decoration"]
# one schema per kind of block, each with the fields that kind needs (anyOf)
BLOCK_SCHEMA = {"anyOf": [
    _obj({"type": _one_of(["heading"]), "level": _INT, "ids": _IDS}),
    _obj({"type": _one_of(PLAIN_TYPES), "ids": _IDS}),
    _obj({"type": _one_of(["list"]), "ordered": _BOOL, "start": _INT, "items": _arr(_obj({"ids": _IDS, "level": _INT}))}),
    _obj({"type": _one_of(["kpi_tiles"]), "tiles": _arr(_obj({"value_ids": _IDS, "label_ids": _IDS}))}),
    _obj({"type": _one_of(["chart"]), "chart_kind": _one_of(CHART_KINDS), "description": _STR, "title_ids": _IDS,
          "ids": _IDS}),
    _obj({"type": _one_of(["table"]), "title_ids": _IDS, "header_rows": _ROWS, "rows": _ROWS, "note_ids": _IDS,
          "ids": _IDS}),
    _obj({"type": _one_of(["diagram"]), "diagram_kind": _one_of(DIAGRAM_KINDS), "description": _STR,
          "title_ids": _IDS, "nodes": _arr(_obj({"ids": _IDS})), "edges": _arr(_obj({"from": _INT, "to": _INT})),
          "note_ids": _IDS, "ids": _IDS}),
    _obj({"type": _one_of(["image"]), "image_kind": _one_of(IMAGE_KINDS), "description": _STR, "ids": _IDS,
          "caption_ids": _IDS}),
]}
PAGE_SCHEMA = _obj({"page_title": _STR, "title_ids": _IDS, "page_role": _one_of(PAGE_ROLES), "blocks": _arr(BLOCK_SCHEMA)})
REPAIR_TYPES = ["heading", *PLAIN_TYPES, "image"]
REPAIR_SCHEMA = _obj({"assign": _arr(_obj({"id": _STR, "block": _INT, "new_type": _one_of(REPAIR_TYPES)}))})
CHART_SCHEMA = _obj({"charts": _arr(_obj({
    "title_ids": _IDS, "title": _STR, "chart_kind": _one_of(CHART_KINDS), "description": _STR, "unit": _STR,
    "series": _arr(_STR), "values_printed": _BOOL,
    "points": _arr(_obj({"label": _STR, "series": _STR, "value": _STR, "value_id": {"type": "STRING", "nullable": True}})),
    "label_ids": _IDS, "note_ids": _IDS, "piece_ids": _IDS,
}))})

PROMPT = f"""You label the pieces of ONE page of a PDF. You get the page as a picture and the list of every piece our code read from that page: its text lines (ids ending -t#), its images (-i#) and its drawn shapes (-d#), each with its box. Boxes are x0,y0,x1,y1 on a 0-1000 scale of the page's width and height, from the top-left corner, so you can find each piece on the picture.

Return the page as typed blocks in reading order (the order a reader reads the page). Blocks hold piece ids; never retype a text line.

RULE 1, the most important: EVERY listed id goes in exactly ONE block. Never leave an id out, never put an id in two blocks or twice in one block, never invent an id. Images, shapes and text that carry no content of their own (backgrounds, frames, bands, rules, panels behind text, dividers, background pictures) go in a "decoration" block. Every image piece that shows something goes in an image block (or the chart, diagram or table it belongs to). A shape that is part of a chart, table or diagram (bars, slices, lines, gridlines, axes, cell fills, rules, boxes, arrows) goes in that block's ids.

RULE 2: every chart, table and diagram holds ALL the text that explains it: its title, its unit, the numbers and short texts printed on or beside it (values, callouts, growth figures, annotations), its notes and its source line. On a page with two figures, each keeps its own text: text explaining one figure never goes to another figure, and never floats off as a paragraph or footnote of the page. When unsure which figure a line explains, give it to the nearest figure on the page.

Block types:
- heading: level (1 = the page's own title, 2 = a section heading, 3 = a sub-heading), ids = its lines.
- paragraph, note, footnote, caption, quote, disclaimer, label (a short standalone label or tag), header_footer (ONLY page or slide numbers and the running header or footer repeated on every page): ids = the block's text lines in reading order. A source line ("Source: ...") or a note starting with *, #, ^, a number or a letter is a footnote, even when set at the page's foot, never header_footer.
- list: lines that start with a list mark (a bullet, a dash, an arrow, or 1. a) i)) are list items, never a paragraph. ordered (true for numbered or lettered lists), start (the first number, 1 if unnumbered), items: one per list item, each with its ids (the item's mark and its lines) and level (1 = top level, 2 = nested).
- kpi_tiles: big numbers set as tiles or callouts with a short label: tiles, each with value_ids (the number's lines) and label_ids (its label's lines).
- chart (chart_kind: {", ".join(CHART_KINDS)}): ONE block per chart (charts side by side or stacked are separate blocks, each with its own title). title_ids = the chart's own title lines (printed above or beside it); ids = all its other pieces: its picture or shapes, axis labels and ticks, legend, category labels, every value and callout printed on or next to it, its notes and source lines (RULE 2). Its data is read in a later step.
- table: title_ids, header_rows and rows, each row as cells in order, each cell with its ids (an empty cell has ids []); note_ids = its notes and source lines (RULE 2); ids = the table's other pieces (rules, fills). Every column of the table is its own column: a header set over sub-columns (a year over "Number" and "Amount") is a header row of its own, its cell followed by empty cells over the other sub-columns, and the sub-column names are the next header row. Every row has one cell per column; never put two figures of different columns in one cell.
- diagram (diagram_kind: {", ".join(DIAGRAM_KINDS)}): title_ids, nodes in reading order (each node's ids: its text lines, and its own icon or image), edges between nodes by node index (from, to) when arrows or lines connect them; note_ids = its notes and source lines (RULE 2); ids = the diagram's other pieces (arrows, connectors, boxes). Shapes set in a pattern (hexagons, a honeycomb, a circle or ring of boxes, cards joined by lines or arrows) are ONE diagram (framework_boxes, cycle, hub_and_spoke, or other_diagram with a description), kept as one unit with ALL their words: each shape's words are one node.
- image (image_kind: {", ".join(IMAGE_KINDS)}): ids = the image pieces of one picture, or of one strip or grid of pictures shown together (a row of 12 product packs is ONE image block holding all 12 ids), caption_ids = its caption (the line or lines set right under or beside it that describe it) or the text written on it. A logo is a block of its own (logo), not part of a photo strip beside it. Product packs and packshots are product_photo.
- decoration: ids of pieces without content (see rule 1). A picture that shows something (a photo, a product or pack, a logo, a person, a place) is never decoration, however many there are.
description: "" unless the kind is other_chart, other_diagram or other_image: then say what it is.

Also give page_title: the page's own title exactly as printed (its lines joined with a space), "" if the page has none. The page's title is the main heading of this page's content, not a running header repeated at the top of every page (the report's, chapter's or section's name there is header_footer); title_ids: those lines (they are also the level-1 heading block); page_role: {", ".join(PAGE_ROLES)} ("statement" for a financial statement page)."""

REPAIR_PROMPT = """You labelled the pieces of ONE page of a PDF into blocks (listed below by index, type and a sample of their text). Some piece ids were left out or put in more than one block. For EACH id listed under PROBLEM IDS, give the ONE block it belongs to: block = that block's index, or -1 for a new block of type new_type (new_type is used only with -1). Answer for every problem id, once each."""

CHART_PROMPT = f"""You read the chart in one area of a PDF page. You get a picture of the area, cut from the page at high resolution, the text lines our code read inside it, and the pictures and shapes that draw the chart, with ids and boxes (x0,y0,x1,y1 on a 0-1000 scale of the picture's width and height). The area may also show the edges of other content: use only what belongs to the chart.

The area may hold MORE THAN ONE chart (charts side by side or stacked, or a small chart beside a big one, each with its own categories, legend or title): then return each chart separately, in reading order. For each chart return:
- title_ids: the chart's own title lines (above or beside the chart); [] if none is among the listed lines.
- title: the chart's title as printed: its title lines' text, or read from the picture when it is printed only there; "" if it has none.
- chart_kind: {", ".join(CHART_KINDS)}; description: "" unless other_chart.
- unit: as printed ("%", "Rs cr", ...), "" if none. series: the legend's names in order ([] for a single series).
- values_printed: true if the chart prints its values as numbers (on or next to its bars, points, slices or segments).
- points: EVERY data point of the chart, in order (category by category, each category's series in legend order): label (the category as printed: a year, a quarter, a country, a segment), series (its legend name, "" for a single series), value exactly as printed (sign, decimals, %, as printed). If a listed text line prints that value, value_id is that line's id; if the value is printed only inside the picture, read it from the picture and set value_id to null. NEVER estimate a value from a bar's length or a line's height: a point with no printed value gets value "" and value_id null (still list it, with its label and series).
- label_ids: the chart's other text lines (category labels, axis ticks, legend entries, unit).
- note_ids: the chart's notes, source line, and the callouts or annotations printed on or beside it (a growth figure, "~3.2x", an arrow's text). Only this chart's own text: a line that explains another chart in the area is not this chart's.
- piece_ids: the listed pictures and shapes (ids ending -i# or -d#) that draw this chart.
Use each listed id at most once, and only ids from the lists."""


class LabelError(Exception):
    """A page the model could not label (the call failed after every retry)."""


# ---------------------------------------------------------------------------------------------
# request building

def _scale(box, w: float, h: float) -> str:
    return ",".join(str(int(round(v))) for v in (1000 * box[0] / w, 1000 * box[1] / h, 1000 * box[2] / w, 1000 * box[3] / h))


def describe(page: dict, n_pages: int) -> str:
    """The page's pieces as the model reads them: one line each."""
    w, h = page["width"], page["height"]
    lines = [f"PAGE {page['page']} of {n_pages} ({w:g} x {h:g} pt).", "",
             "TEXT LINES (id | box | type size | style | text):"]
    for t in page["text"]:
        style = " ".join(s for s in ("bold" if t["bold"] else "", "italic" if t["italic"] else "", t["colour"]) if s)
        lines.append(f"{t['id']} | {_scale(t['bbox'], w, h)} | {t['size']:g} | {style} | {t['text']}")
    if not page["text"]:
        lines.append("(none)")
    lines += ["", "IMAGES (id | box | pixels):"]
    for im in page["images"]:
        lines.append(f"{im['id']} | {_scale(im['bbox'], w, h)} | {im['pixels'][0]}x{im['pixels'][1]}")
    if not page["images"]:
        lines.append("(none)")
    lines += ["", "DRAWN SHAPES (id | box | fill | stroke | paths):"]
    for d in page["drawings"]:
        lines.append(f"{d['id']} | {_scale(d['bbox'], w, h)} | {d['fill'] or '-'} | {d['stroke'] or '-'} | {d['paths']}")
    if not page["drawings"]:
        lines.append("(none)")
    return "\n".join(lines)


def page_jpeg(doc: pymupdf.Document, number: int) -> bytes:
    """The page (0-based number) as a JPEG IMAGE_WIDTH pixels wide."""
    p = doc[number]
    zoom = IMAGE_WIDTH / p.rect.width
    return p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("jpeg", jpg_quality=JPEG_QUALITY)


def _block_sample(b: dict, text: dict) -> str:
    ids = block_ids(b)
    words = " / ".join(text[i] for i in ids if i in text)[:80]
    kind = b.get("chart_kind") or b.get("diagram_kind") or b.get("image_kind") or ""
    return f"{b['type']}{' ' + kind if kind else ''}: {words or ', '.join(ids[:4])}"


def describe_repair(page: dict, blocks: list[dict], missing: list[str], doubled: dict[str, list[int]]) -> str:
    w, h = page["width"], page["height"]
    text = {t["id"]: t["text"] for t in page["text"]}
    by_id = {p["id"]: p for kind in ("text", "images", "drawings") for p in page[kind]}
    lines = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "", "BLOCKS:"]
    for k, b in enumerate(blocks):
        lines.append(f"{k} | {_block_sample(b, text)}")
    lines += ["", "PROBLEM IDS (id | box | what | problem):"]
    for i in missing:
        p = by_id[i]
        lines.append(f"{i} | {_scale(p['bbox'], w, h)} | {_what(p)} | in no block")
    for i, ks in doubled.items():
        p = by_id[i]
        lines.append(f"{i} | {_scale(p['bbox'], w, h)} | {_what(p)} | in blocks {', '.join(map(str, ks))}: keep one")
    return "\n".join(lines)


def _what(p: dict) -> str:
    if "text" in p:
        return f"text: {p['text']}"
    if "pixels" in p:
        return f"image {p['pixels'][0]}x{p['pixels'][1]}"
    return f"shape fill {p['fill'] or '-'} stroke {p['stroke'] or '-'}"


# ---------------------------------------------------------------------------------------------
# the model call

@dataclass(frozen=True)
class Provider:
    """Where the model is called. `gmi`: GMI Cloud's OpenAI-compatible API (paid; GMI_API_KEY,
    GMI_BASE_URL, GMI_MODEL); `gemini`: Google's own Gemini API (the free key, GEMINI_API_KEY,
    GEMINI_MODEL, GEMINI_API), kept as the fallback. `in_flight`: the most calls at once."""
    name: str
    model: str
    key: str = field(repr=False, default="")
    base: str = ""
    in_flight: int = 4


IN_FLIGHT = {"gmi": 8, "gemini": 4}         # the paid key takes 8 at once; the free key never more than 4
USER_AGENT = "PublishPDF-backend/1.0"


def provider_from_env(name: str | None = None) -> Provider:
    """The provider V2_PROVIDER names (default: gmi when its key is set, else gemini)."""
    name = (name or os.environ.get("V2_PROVIDER") or ("gmi" if os.environ.get("GMI_API_KEY") else "gemini")).lower()
    if name == "gmi":
        return Provider("gmi", os.environ.get("GMI_MODEL") or "google/" + DEFAULT_MODEL, os.environ.get("GMI_API_KEY", ""),
                        (os.environ.get("GMI_BASE_URL") or "https://api.gmi-serving.com/v1").rstrip("/"), IN_FLIGHT["gmi"])
    if name == "gemini":
        return Provider("gemini", os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL, os.environ.get("GEMINI_API_KEY", ""),
                        "", IN_FLIGHT["gemini"])
    raise ValueError(f"unknown provider {name!r}: gmi or gemini")


_GATES: dict[str, threading.BoundedSemaphore] = {}
_GATES_LOCK = threading.Lock()


def _gate(provider: Provider) -> threading.BoundedSemaphore:
    with _GATES_LOCK:
        if provider.name not in _GATES:
            _GATES[provider.name] = threading.BoundedSemaphore(provider.in_flight)
        return _GATES[provider.name]


def _http(url: str, body: dict, headers: dict, timeout: float = 300) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def json_schema(schema: dict) -> dict:
    """A Gemini response schema (OBJECT, STRING, nullable, propertyOrdering) as standard JSON
    Schema, for an OpenAI-compatible API: types in lower case, a nullable type as [type, "null"],
    properties kept in their order, no other keys allowed in an object."""
    if isinstance(schema, list):
        return [json_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict = {}
    for k, v in schema.items():
        if k in ("propertyOrdering", "nullable"):
            continue
        if k == "type":
            t = v.lower()
            out["type"] = [t, "null"] if schema.get("nullable") else t
        elif k == "properties":
            order = schema.get("propertyOrdering") or list(v)
            out["properties"] = {p: json_schema(v[p]) for p in order + [p for p in v if p not in order]}
        else:
            out[k] = json_schema(v)
    if out.get("type") == "object":
        out["additionalProperties"] = False
    return out


def _gemini_body(parts: list, schema: dict, thinking: bool) -> dict:
    config = {"temperature": 0, "responseMimeType": "application/json", "responseSchema": schema,
              "maxOutputTokens": MAX_OUTPUT_TOKENS}
    if thinking:
        config["thinkingConfig"] = {"thinkingLevel": "minimal"}
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}


def _gmi_body(parts: list, schema: dict, model: str) -> dict:
    content = []
    for p in parts:
        if "text" in p:
            content.append({"type": "text", "text": p["text"]})
        else:
            d = p["inline_data"]
            content.append({"type": "image_url", "image_url": {"url": f"data:{d['mime_type']};base64,{d['data']}"}})
    name = "labelled_page" if "blocks" in schema.get("properties", {}) else "repair"
    return {"model": model, "temperature": 0, "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": name, "schema": json_schema(schema), "strict": True}}}


def _from_gmi(resp: dict) -> dict:
    """A chat-completions answer in the shape the rest of this module reads (Gemini's)."""
    choice = (resp.get("choices") or [{}])[0]
    u = resp.get("usage") or {}
    meta = ((u.get("billing_usage") or {}).get("gemini_usage_metadata") or {})
    thinking = int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0) or int(meta.get("thoughtsTokenCount") or 0)
    return {"candidates": [{"content": {"parts": [{"text": (choice.get("message") or {}).get("content") or ""}]},
                            "finishReason": choice.get("finish_reason")}],
            "usageMetadata": {"promptTokenCount": int(u.get("prompt_tokens") or 0),
                              "candidatesTokenCount": int(u.get("completion_tokens") or 0) - thinking
                              if u.get("completion_tokens") else 0,
                              "thoughtsTokenCount": thinking},
            "provider": "gmi", "model": resp.get("model")}


def _post(provider: Provider, parts: list, schema: dict, thinking: bool) -> dict:
    if provider.name == "gmi":
        resp = _http(f"{provider.base}/chat/completions", _gmi_body(parts, schema, provider.model),
                     {"Authorization": f"Bearer {provider.key}"})
        return _from_gmi(resp)
    from app.ai_check import gemini_url        # (the app's choice of Gemini API or Vertex, by key and GEMINI_API)
    # (the key goes in a header, never the URL)
    return _http(gemini_url(provider.key, provider.model, os.environ.get("GEMINI_API", "")),
                 _gemini_body(parts, schema, thinking), {"x-goog-api-key": provider.key})


def _retry_after(msg: str) -> float | None:
    """The delay a 429 answer asks for ("retryDelay": "17s"), if it gives one."""
    m = re.search(r'"retryDelay"\s*:\s*"([\d.]+)s"', msg)
    return float(m.group(1)) if m else None


def call_model(parts: list, schema: dict, *, provider: Provider, post=_post, sleep=time.sleep) -> dict:
    """One model call, temperature 0, thinking at its lowest, JSON out against `schema`. (Google's
    API: thinkingLevel "minimal", as this model refuses a zero thinking budget; GMI: the model's
    default, which spends no thinking tokens; both recorded per page.) Retries rate limits (429),
    overload (500, 502, 503, 504) and dropped connections with growing waits."""
    thinking = True
    last = ""
    for k in range(TRIES):
        wait = min(120.0, 5.0 * 2 ** k) + random.uniform(0, 2)
        try:
            with _gate(provider):
                return post(provider, parts, schema, thinking)
        except urllib.error.HTTPError as e:
            msg = e.read()[:2000].decode(errors="replace")
            if provider.key:
                msg = msg.replace(provider.key, "[key]")
            last = f"HTTP {e.code}: {msg[:300]}"
            if e.code == 400 and thinking and provider.name == "gemini":
                thinking = False                   # (a model that takes no thinking setting: its default)
                continue
            if e.code not in (429, 500, 502, 503, 504):
                raise LabelError(last) from None
            wait = max(wait, _retry_after(msg) or 0)
        except (TimeoutError, urllib.error.URLError, ConnectionError) as e:
            last = f"{type(e).__name__}: {e}"
        if k < TRIES - 1:
            sleep(wait)
    raise LabelError(f"gave up after {TRIES} tries: {last}")


def _cached_call(cache_dir: str | None, key_parts: tuple, parts: list, schema: dict, *, provider: Provider,
                 call=call_model) -> tuple[dict, bool]:
    """(response, from cache). The cache file is named by everything the answer depends on: the
    PDF (sha256), the page, the provider and model, the prompt version and the request's text."""
    path = None
    if cache_dir:
        sha, page, kind, text = key_parts
        h = hashlib.sha256("\n".join((provider.name, provider.model, PROMPT_VERSION, text)).encode()).hexdigest()[:16]
        path = os.path.join(cache_dir, sha[:16], re.sub(r"[^\w.-]", "_", f"{provider.name}-{provider.model}"),
                            PROMPT_VERSION, f"p{page:03d}-{kind}-{h}.json")
        if os.path.exists(path):
            with open(path) as f:
                return json.load(f), True
    resp = call(parts, schema, provider=provider)
    if path:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + f".tmp{os.getpid()}.{threading.get_ident()}"
        with open(tmp, "w") as f:
            json.dump(resp, f)
        os.replace(tmp, path)
    return resp, False


def _answer(resp: dict) -> dict:
    cand = (resp.get("candidates") or [{}])[0]
    raw = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []) if not p.get("thought"))
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LabelError(f"not JSON (finish {cand.get('finishReason')})") from e


def _usage(resp: dict) -> dict:
    u = resp.get("usageMetadata") or {}
    return {"in": int(u.get("promptTokenCount") or 0), "out": int(u.get("candidatesTokenCount") or 0),
            "thinking": int(u.get("thoughtsTokenCount") or 0)}


# ---------------------------------------------------------------------------------------------
# coverage

def block_ids(b: dict) -> list[str]:
    """Every piece id a block refers to, once each, in the order the block names them."""
    out: list[str] = []
    seen: set[str] = set()

    def add(ids) -> None:
        for i in ids or ():
            if isinstance(i, str) and i not in seen:
                seen.add(i)
                out.append(i)
    add(b.get("title_ids"))
    for it in b.get("items") or ():
        add(it.get("ids"))
    for t in b.get("tiles") or ():
        add(t.get("value_ids"))
        add(t.get("label_ids"))
    for key in ("header_rows", "rows"):
        for row in b.get(key) or ():
            for cell in row:
                add(cell)
    for node in b.get("nodes") or ():
        add(node)
    add(b.get("ids"))
    add([p.get("value_id") for p in b.get("points") or ()])
    add(b.get("note_ids"))
    add(b.get("caption_ids"))
    return out


def coverage(page_ids: list[str], blocks: list[dict]) -> dict:
    """Which of the page's ids are in exactly one block, in none, or in several."""
    where: dict[str, list[int]] = {}
    for k, b in enumerate(blocks):
        for i in block_ids(b):
            where.setdefault(i, []).append(k)
    known = set(page_ids)
    return {"total": len(page_ids),
            "once": sum(1 for i in page_ids if len(where.get(i, ())) == 1),
            "missing": [i for i in page_ids if i not in where],
            "doubled": {i: where[i] for i in page_ids if len(where.get(i, ())) > 1},
            "invented": sorted(i for i in where if i not in known)}


def _slots(b: dict):
    """Each list of ids a block holds (in the order block_ids reads them), as (container, key)."""
    if isinstance(b.get("title_ids"), list):
        yield b, "title_ids"
    for it in b.get("items") or ():
        yield it, "ids"
    for t in b.get("tiles") or ():
        yield t, "value_ids"
        yield t, "label_ids"
    for key in ("header_rows", "rows"):
        for row in b.get(key) or ():
            for k in range(len(row)):
                yield row, k
    nodes = b.get("nodes") or []
    for k in range(len(nodes)):
        yield nodes, k
    if isinstance(b.get("ids"), list):
        yield b, "ids"
    for key in ("note_ids", "caption_ids"):
        if isinstance(b.get(key), list):
            yield b, key


def _drop(b: dict, gone: set[str], first_kept: bool = False) -> None:
    """Remove the ids `gone` from every slot of a block (with `first_kept`, a block's repeat of an id
    it already holds: the first stays). A chart point whose value piece goes keeps its value, read
    from the picture (value_id null)."""
    seen: set[str] = set()
    for holder, key in _slots(b):
        ids = holder[key]
        keep = []
        for i in ids:
            if i in gone or (first_kept and i in seen):
                continue
            seen.add(i)
            keep.append(i)
        ids[:] = keep
    for p in b.get("points") or ():
        if p.get("value_id") in gone:
            p["value_id"] = None
            p["value_id_dropped"] = True


def normalise(answer: dict, page: dict) -> dict:
    """The model's answer in the spec's labelled-page shape: rows as lists of cells (lists of ids),
    nodes as lists of ids; ids not on the page dropped; an id a block names twice kept once (a value
    piece both a point's value_id and in the chart's ids is the point's); empty blocks dropped."""
    known = set(all_ids(page))
    blocks = []
    made_up: set[str] = set()
    for b in answer.get("blocks") or ():
        b = copy.deepcopy(b)
        for key in ("header_rows", "rows"):
            if key in b:
                b[key] = [[list(c.get("ids") or []) for c in (r.get("cells") or [])] for r in b[key] or ()]
        if "nodes" in b:
            b["nodes"] = [list(nd.get("ids") or []) for nd in b["nodes"] or ()]
        b.setdefault("ids", [])
        if not b.get("description"):
            b.pop("description", None)
        invented = {i for i in block_ids(b) if i not in known}
        if invented:
            made_up |= invented
            _drop(b, invented)
        values = {p.get("value_id") for p in b.get("points") or () if p.get("value_id")}
        if values:                                  # (a point's value piece is the point's, not in ids too)
            b["ids"] = [i for i in b["ids"] if i not in values]
        _drop(b, set(), first_kept=True)
        if not block_ids(b):
            continue
        blocks.append(b)
    title_ids = [i for i in answer.get("title_ids") or () if i in known]
    return {"page": page["page"], "page_title": answer.get("page_title") or "", "title_ids": title_ids,
            "page_role": answer.get("page_role") or "content", "blocks": blocks, "_invented": len(made_up)}


def _order_of(page: dict) -> dict[str, int]:
    return {i: k for k, i in enumerate(all_ids(page))}


def apply_repair(labelled: dict, page: dict, repair: dict, missing: list[str], doubled: dict[str, list[int]]) -> None:
    """Apply the model's repair answer: each problem id goes to the one block it names (an existing
    block's ids, or a new block of `new_type`, placed among the blocks by where its piece is read)."""
    blocks = labelled["blocks"]
    problems = set(missing) | set(doubled)
    new: dict[str, dict] = {}
    for a in repair.get("assign") or ():
        i, k = a.get("id"), a.get("block")
        if i not in problems or not isinstance(k, int):
            continue
        problems.discard(i)                         # (one answer per id: the first)
        if i in doubled:
            if k not in doubled[i]:
                continue                            # (a block that never held it: not settled)
            for j in doubled[i]:
                if j != k:
                    _drop(blocks[j], {i})
        elif 0 <= k < len(blocks):
            blocks[k].setdefault("ids", []).append(i)
        elif k == -1:
            t = a.get("new_type") or "decoration"
            new.setdefault(t, {"type": t, "ids": []})["ids"].append(i)
            if t == "image":
                new[t].setdefault("image_kind", "other_image")
    if new:
        _insert(labelled, page, list(new.values()))
    labelled["blocks"] = [b for b in labelled["blocks"] if block_ids(b)]


def _insert(labelled: dict, page: dict, extra: list[dict]) -> None:
    """Put new blocks among the page's blocks before the first block whose first piece is read later."""
    order = _order_of(page)

    def first(b: dict) -> int:
        return min((order.get(i, len(order)) for i in block_ids(b)), default=len(order))
    blocks = labelled["blocks"]
    for b in sorted(extra, key=first):
        at = next((k for k, o in enumerate(blocks) if first(o) > first(b)), len(blocks))
        blocks.insert(at, b)


def settle(labelled: dict, page: dict) -> dict:
    """The last word of code: an id still in no block goes into an "unassigned" block; an id still
    in several blocks stays in the first and leaves the others. Returns what was done."""
    cov = coverage(all_ids(page), labelled["blocks"])
    for i, ks in cov["doubled"].items():
        for j in ks[1:]:
            _drop(labelled["blocks"][j], {i})
    if cov["missing"]:
        _insert(labelled, page, [{"type": "unassigned", "ids": list(cov["missing"])}])
    labelled["blocks"] = [b for b in labelled["blocks"] if block_ids(b)]
    return {"unassigned": len(cov["missing"]), "doubles_kept_first": len(cov["doubled"])}


# ---------------------------------------------------------------------------------------------
# charts: a second, focused look at each chart

CHART_WIDTH = 1600          # pixels across a chart's crop
CHART_MAX_SIDE = 2400       # ...and never more than this down it
CHART_MARGIN = 0.05         # the crop reaches this share of the page's shorter side round the chart's pieces
# the blocks a chart may take a text line from (a title set as a heading, a value read as a label)
CLAIMABLE = set(PLAIN_TYPES) | {"heading", "unassigned"}


def _boxes(page: dict) -> dict[str, list[float]]:
    return {p["id"]: p["bbox"] for kind in ("text", "images", "drawings") for p in page[kind]}


def _union(boxes: list) -> pymupdf.Rect | None:
    if not boxes:
        return None
    return pymupdf.Rect(min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def chart_region(page: dict, block: dict) -> pymupdf.Rect | None:
    """The page area a chart's crop shows: its pieces' boxes, with a margin, on the page."""
    box = _boxes(page)
    r = _union([box[i] for i in block_ids(block) if i in box])
    if r is None:
        return None
    m = CHART_MARGIN * min(page["width"], page["height"])
    return pymupdf.Rect(r.x0 - m, r.y0 - m, r.x1 + m, r.y1 + m) & pymupdf.Rect(0, 0, page["width"], page["height"])


def plot_area(page: dict, block: dict, blocks: list[dict]) -> pymupdf.Rect | None:
    """Where a chart is drawn: its pictures' and shapes' boxes (else all its pieces'), leaving out a
    shape that frames text of other blocks (a panel round the page's text is no part of the plot)."""
    box = _boxes(page)
    ids = block_ids(block)
    frames = _framer(page, block, blocks)
    plot = [box[i] for i in ids if i in box and not _is_text(i) and not frames(box[i])]
    return _union(plot) or _union([box[i] for i in ids if i in box])


def _framer(page: dict, block: dict, blocks: list[dict]):
    """A test: does a box frame text of the page's other (non-chart) blocks?"""
    box = _boxes(page)
    mine = set(block_ids(block))
    held = {i for o in blocks if o is not block and o["type"] != "chart" for i in block_ids(o)}
    others = [box[t["id"]] for t in page["text"] if t["id"] not in mine and t["id"] in held]

    def frames(b) -> bool:
        return any(b[0] <= (t[0] + t[2]) / 2 <= b[2] and b[1] <= (t[1] + t[3]) / 2 <= b[3] for t in others)
    return frames


FIGURES = ("chart", "table", "diagram")


def figure_area(page: dict, block: dict, blocks: list[dict]) -> pymupdf.Rect | None:
    """Where a figure itself is: a chart's plot (plot_area); a table's cells, a diagram's nodes, with
    their own shapes (never one framing other blocks' text). Its explaining text (title, notes,
    callouts) is not part of it: that is what attach_check looks at."""
    if block["type"] == "chart":
        return plot_area(page, block, blocks)
    box = _boxes(page)
    frames = _framer(page, block, blocks)
    core = [i for row in (block.get("header_rows") or []) + (block.get("rows") or []) for c in row for i in c]
    core += [i for n in block.get("nodes") or () for i in n]
    core += [i for i in block.get("ids") or () if not _is_text(i)]
    got = [box[i] for i in core if i in box and (_is_text(i) or not frames(box[i]))]
    return _union(got) or _union([box[i] for i in block_ids(block) if i in box])


def _gap(a, b) -> float:
    """How far apart two boxes are (0 when they touch or overlap)."""
    return max(0.0, max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3]))


def _inside(b, r) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return r.x0 <= cx <= r.x1 and r.y0 <= cy <= r.y1


def figure_areas(page: dict, blocks: list[dict]) -> dict[int, pymupdf.Rect]:
    return {k: r for k, b in enumerate(blocks) if b["type"] in FIGURES for r in [figure_area(page, b, blocks)] if r}


def explaining_text(block: dict) -> list[str]:
    """A figure's text that explains it rather than makes it: every text line of a chart; a
    table's or diagram's title, notes and loose lines (not its cells or nodes)."""
    if block["type"] == "chart":
        return [i for i in block_ids(block) if _is_text(i)]
    return [i for key in ("title_ids", "note_ids", "ids") for i in block.get(key) or () if _is_text(i)]


def attach_check(page: dict, k: int, blocks: list[dict], areas: dict[int, pymupdf.Rect]) -> dict:
    """A figure's explaining text lies inside or next to its own area (within the chart crop's
    margin), and none of it inside another figure's area."""
    box = _boxes(page)
    own = areas.get(k)
    m = CHART_MARGIN * min(page["width"], page["height"])
    far, other = [], []
    for i in explaining_text(blocks[k]):
        b = box[i]
        if own is not None and _gap(b, own) > m:
            far.append(i)
        if not (own is not None and _inside(b, own)) and any(_inside(b, r) for j, r in areas.items() if j != k):
            other.append(i)
    out = {"ok": not far and not other}
    if far:
        out["far"] = far
    if other:
        out["in_other_figure"] = other
    return out


def chart_jpeg(doc: pymupdf.Document, number: int, region: pymupdf.Rect) -> bytes:
    p = doc[number]
    zoom = max(0.5, min(CHART_WIDTH / max(region.width, 1), CHART_MAX_SIDE / max(region.height, 1), 8.0))
    clip = region if not p.rotation else region * p.derotation_matrix
    return p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False).tobytes("jpeg", jpg_quality=80)


def _owner(blocks: list[dict]) -> dict[str, int]:
    return {i: k for k, b in enumerate(blocks) for i in block_ids(b)}


def chart_lines(page: dict, labelled: dict, k: int, region: pymupdf.Rect) -> list[dict]:
    """The text lines a chart's focused look may use: those set inside its crop that are the
    chart's own, or held by a plain text block (never the page's title, another chart or a table)."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    title = set(labelled.get("title_ids") or ())
    areas = figure_areas(page, blocks)
    out = []
    for t in page["text"]:
        x, y = (t["bbox"][0] + t["bbox"][2]) / 2, (t["bbox"][1] + t["bbox"][3]) / 2
        if not (region.x0 <= x <= region.x1 and region.y0 <= y <= region.y1):
            continue
        o = owner.get(t["id"])
        if o == k:
            out.append(t)
        elif t["id"] not in title and (o is None or blocks[o]["type"] in CLAIMABLE):
            # (a line explains the figure nearest to it: never one the next chart stands closer to)
            near = min((_gap(t["bbox"], r) for r in areas.values()), default=0.0)
            if k not in areas or _gap(t["bbox"], areas[k]) <= near:
                out.append(t)
    return out


def _is_text(i: str) -> bool:
    return re.fullmatch(r"p\d+-t\d+", i) is not None


def describe_chart(page: dict, block: dict, region: pymupdf.Rect, lines: list[dict]) -> str:
    w, h = region.width or 1, region.height or 1

    def box(b) -> str:
        return ",".join(str(int(round(v))) for v in (1000 * (b[0] - region.x0) / w, 1000 * (b[1] - region.y0) / h,
                                                     1000 * (b[2] - region.x0) / w, 1000 * (b[3] - region.y0) / h))
    out = [f"PAGE {page['page']}, a chart area ({block.get('chart_kind') or 'chart'} by a first look).",
           "TEXT LINES IN THIS AREA (id | box | type size | style | text):"]
    for t in lines:
        style = " ".join(x for x in ("bold" if t["bold"] else "", "italic" if t["italic"] else "", t["colour"]) if x)
        out.append(f"{t['id']} | {box(t['bbox'])} | {t['size']:g} | {style} | {t['text']}")
    if not lines:
        out.append("(none: every value is printed in the picture, if at all)")
    out.append("PICTURES AND SHAPES OF THE CHART (id | box | what):")
    shapes = {p["id"]: p for kind in ("images", "drawings") for p in page[kind]}
    own = [i for i in block_ids(block) if i in shapes]
    for i in own:
        p = shapes[i]
        what = f"picture {p['pixels'][0]}x{p['pixels'][1]}" if "pixels" in p else f"shapes fill {p['fill'] or '-'} stroke {p['stroke'] or '-'}"
        out.append(f"{i} | {box(p['bbox'])} | {what}")
    if not own:
        out.append("(none)")
    return "\n".join(out)


def merge_chart(labelled: dict, k: int, answer: dict, allowed: set[str]) -> None:
    """Put the focused reading of a chart block into the page: one chart block per chart it found
    (the first in the block's place, the others right after it). Text lines come from `allowed`
    only (a line taken from a plain text block leaves it); pictures and shapes only from the block
    itself; whatever of the block no chart names stays with the first chart, so nothing is lost or
    doubled. Merge a page's chart blocks from the last to the first (the ones after k move)."""
    blocks = labelled["blocks"]
    b = blocks[k]
    owner = _owner(blocks)
    used: set[str] = set()
    own = block_ids(b)
    own_set = set(own)

    def take(ids, shapes: bool = False) -> list[str]:
        out = []
        for i in ids or ():
            if not isinstance(i, str) or i in used or _is_text(i) == shapes:
                continue
            ok = i in own_set if shapes else (i in allowed and (owner.get(i) in (None, k) or blocks[owner[i]]["type"] in CLAIMABLE))
            if ok:
                used.add(i)
                out.append(i)
        return out
    made = []
    for c in answer.get("charts") or ():
        title = take(c.get("title_ids"))
        points = []
        for p in c.get("points") or ():
            vid = p.get("value_id")
            got = take([vid]) if vid else []
            pt = {"label": p.get("label") or "", "series": p.get("series") or "", "value": p.get("value") or "",
                  "value_id": got[0] if got else None}
            if vid and not got:
                pt["value_id_dropped"] = True       # (an id it may not use, or one used already)
            points.append(pt)
        shapes = take(c.get("piece_ids"), shapes=True)
        labels = take(c.get("label_ids"))
        notes = take(c.get("note_ids"))
        nb = {"type": "chart", "chart_kind": c.get("chart_kind") or b.get("chart_kind") or "other_chart",
              "title_ids": title, "title": c.get("title") or "", "unit": c.get("unit") or "",
              "series": list(c.get("series") or []), "values_printed": bool(c.get("values_printed")),
              "points": points, "note_ids": notes, "ids": shapes + labels}
        if c.get("description"):
            nb["description"] = c["description"]
        made.append(nb)
    if not made:
        made = [{"type": "chart", "chart_kind": b.get("chart_kind") or "other_chart", "title_ids": [], "title": "",
                 "unit": "", "series": [], "values_printed": False, "points": [], "note_ids": [], "ids": []}]
    for j, o in enumerate(blocks):
        if j != k:
            _drop(o, used)
    made[0]["ids"] = [i for i in own if i not in used] + made[0]["ids"]
    blocks[k:k + 1] = made


def _number(text: str) -> bool:
    return any(c.isdigit() for c in text)


def check_chart(page: dict, block: dict, blocks: list[dict]) -> dict:
    """A chart passes when every text line holding a number inside its plot area is the chart's (a
    value, a tick, a label), and it has points whenever numbers are printed on it."""
    area = plot_area(page, block, blocks)
    mine = set(block_ids(block))
    unused = []
    if area is not None:
        for t in page["text"]:
            x, y = (t["bbox"][0] + t["bbox"][2]) / 2, (t["bbox"][1] + t["bbox"][3]) / 2
            if area.x0 <= x <= area.x1 and area.y0 <= y <= area.y1 and _number(t["text"]) and t["id"] not in mine:
                unused.append(t["id"])
    text = {t["id"]: t["text"] for t in page["text"]}
    # (numbers in its own pieces and values: a year in its title or a note says nothing of its data)
    own = list(block.get("ids") or ()) + [p.get("value_id") for p in block.get("points") or () if p.get("value_id")]
    printed = block.get("values_printed") or any(_number(text.get(i, "")) for i in own)
    no_points = bool(printed) and not block.get("points")
    out = {"ok": not unused and not no_points}
    if unused:
        out["unused_numbers"] = unused
    if no_points:
        out["no_points"] = True
    return out


# ---------------------------------------------------------------------------------------------
# a page, a document

def label_page(page: dict, n_pages: int, jpeg: bytes, *, sha: str, provider: Provider,
               cache_dir: str | None = None, call=call_model) -> dict:
    """Label one page: call, check coverage, repair once, settle. The labelled page carries its
    record in `meta` (its charts are read next: chart_pass)."""
    t0 = time.time()
    text = describe(page, n_pages)
    img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}
    parts = [{"text": PROMPT}, {"text": text}, img]
    resp, cached = _cached_call(cache_dir, (sha, page["page"], "label", PROMPT + text), parts, PAGE_SCHEMA,
                                provider=provider, call=call)
    usage = _usage(resp)
    labelled = normalise(_answer(resp), page)
    ids = all_ids(page)
    first = coverage(ids, labelled["blocks"])
    first_rec = {"once": first["once"], "missing": len(first["missing"]), "doubled": len(first["doubled"]),
                 "invented": labelled.pop("_invented", 0)}
    repaired = None
    if first["missing"] or first["doubled"]:
        rtext = describe_repair(page, labelled["blocks"], first["missing"], first["doubled"])
        rparts = [{"text": REPAIR_PROMPT}, {"text": rtext}, img]
        try:
            rresp, rcached = _cached_call(cache_dir, (sha, page["page"], "repair", REPAIR_PROMPT + rtext), rparts,
                                          REPAIR_SCHEMA, provider=provider, call=call)
            ru = _usage(rresp)
            usage = {k: usage[k] + ru[k] for k in usage}
            apply_repair(labelled, page, _answer(rresp), first["missing"], first["doubled"])
            after = coverage(ids, labelled["blocks"])
            repaired = {"missing": len(after["missing"]), "doubled": len(after["doubled"]), "cached": rcached}
        except LabelError as e:
            repaired = {"error": str(e)[:200]}
    settled = settle(labelled, page)
    labelled["meta"] = {
        "provider": provider.name, "model": provider.model, "prompt_version": PROMPT_VERSION, "cached": cached,
        "seconds": round(time.time() - t0, 2),
        "tokens_in": usage["in"], "tokens_out": usage["out"], "tokens_thinking": usage["thinking"],
        "coverage": {"total": len(ids), "first_pass": first_rec, "repair": repaired, **settled},
    }
    return labelled


def chart_job(page: dict, labelled: dict, k: int, doc: pymupdf.Document) -> dict | None:
    """What a chart's focused look needs (its crop rendered here, on the caller's thread)."""
    region = chart_region(page, labelled["blocks"][k])
    if region is None or region.is_empty:
        return None
    lines = chart_lines(page, labelled, k, region)
    return {"page": page["page"], "k": k, "text": describe_chart(page, labelled["blocks"][k], region, lines),
            "allowed": {t["id"] for t in lines}, "jpeg": chart_jpeg(doc, page["page"] - 1, region)}


def chart_pass(job: dict, *, sha: str, provider: Provider, cache_dir: str | None, call=call_model) -> dict:
    """One chart's focused call: its answer, usage and time (or the error)."""
    t0 = time.time()
    parts = [{"text": CHART_PROMPT}, {"text": job["text"]},
             {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(job["jpeg"]).decode()}}]
    try:
        resp, cached = _cached_call(cache_dir, (sha, job["page"], f"chart{job['k']}", CHART_PROMPT + job["text"]),
                                    parts, CHART_SCHEMA, provider=provider, call=call)
        return {"answer": _answer(resp), "usage": _usage(resp), "cached": cached, "seconds": time.time() - t0}
    except LabelError as e:
        return {"error": str(e)[:200], "usage": {"in": 0, "out": 0, "thinking": 0}, "seconds": time.time() - t0}


def finish(labelled: dict, page: dict) -> dict:
    """After the charts are read: settle again (a chart only moves lines, so this changes nothing
    unless something went wrong), set every table's columns from where its lines are printed
    (tables.columns: a cell holding two columns' lines is split), check every chart, and record the
    final coverage."""
    meta = labelled.setdefault("meta", {})
    again = settle(labelled, page)
    cov = meta.setdefault("coverage", {"total": len(all_ids(page))})
    cov["doubles_kept_first"] = cov.get("doubles_kept_first", 0) + again["doubles_kept_first"]
    final = coverage(all_ids(page), labelled["blocks"])
    unassigned = sum(len(block_ids(b)) for b in labelled["blocks"] if b["type"] == "unassigned")
    cov.update({"assigned_once": final["once"] - unassigned, "unassigned": unassigned,
                "missing": len(final["missing"]), "doubled": len(final["doubled"])})
    before = after = 0
    for b in labelled["blocks"]:
        if b["type"] == "table":                # (its columns from where its lines are printed: tables.py)
            b["column_check"] = got = tables.columns(b, page)
            before += got["cells_over_bands_before"]
            after += got["cells_over_bands_after"]
    meta["tables"] = {"cells_over_bands_before": before, "cells_over_bands_after": after}
    flagged = 0
    for b in labelled["blocks"]:
        if b["type"] == "chart":
            b["check"] = check_chart(page, b, labelled["blocks"])
            flagged += not b["check"]["ok"]
    meta.setdefault("charts", {})["flagged"] = flagged
    areas = figure_areas(page, labelled["blocks"])
    far = other = 0
    for k, b in enumerate(labelled["blocks"]):
        if b["type"] in FIGURES:
            b["text_check"] = got = attach_check(page, k, labelled["blocks"], areas)
            far += len(got.get("far", ()))
            other += len(got.get("in_other_figure", ()))
    meta["figures"] = {"text_far": far, "text_in_other_figure": other}
    return labelled


def _failed(page: dict, provider: Provider, error: str, seconds: float) -> dict:
    ids = all_ids(page)
    return {"page": page["page"], "page_title": "", "title_ids": [], "page_role": "content",
            "blocks": [{"type": "unassigned", "ids": ids}],
            "meta": {"provider": provider.name, "model": provider.model, "prompt_version": PROMPT_VERSION,
                     "error": error[:300], "seconds": round(seconds, 2), "tokens_in": 0, "tokens_out": 0,
                     "tokens_thinking": 0, "coverage": {"total": len(ids)}}}


def label(pdf_bytes: bytes, pieces: list[dict], *, n_pages: int | None = None, provider: Provider | None = None,
          cache_dir: str | None = None, call=call_model, progress=None, on_page=None) -> list[dict]:
    """Label every page (pieces from pieces.pieces, or some of its pages: `n_pages` is then the
    document's page count): one model call per page, in parallel (as many at once as the provider
    takes), then one focused call per chart found, in parallel too. A page whose call fails comes
    back with every id in an "unassigned" block and the error in meta. `progress(page)` is called
    with each finished page; `on_page(done, total)` as each page's own call comes back (before the
    charts are read), so a caller can show the pages moving."""
    provider = provider or provider_from_env()
    cache_dir = cache_dir if cache_dir is not None else os.environ.get("V2_CACHE_DIR")
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    n = n_pages or len(pieces)
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        jpegs = [page_jpeg(doc, p["page"] - 1) for p in pieces]     # (rendering stays on this thread)

        done = [0]
        done_lock = threading.Lock()

        def one(k: int) -> dict:
            t0 = time.time()
            try:
                out = label_page(pieces[k], n, jpegs[k], sha=sha, provider=provider, cache_dir=cache_dir, call=call)
            except LabelError as e:
                out = _failed(pieces[k], provider, str(e), time.time() - t0)
            if on_page:
                with done_lock:
                    done[0] += 1
                    on_page(done[0], len(pieces))
            return out

        with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
            pages = list(ex.map(one, range(len(pieces))))
        jobs = [(k, job) for k, lp in enumerate(pages) if not lp["meta"].get("error")
                for bi, b in enumerate(lp["blocks"]) if b["type"] == "chart"
                for job in [chart_job(pieces[k], lp, bi, doc)] if job]
    finally:
        doc.close()

    def read(item):
        return chart_pass(item[1], sha=sha, provider=provider, cache_dir=cache_dir, call=call)

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        answers = list(ex.map(read, jobs))
    # (a page's charts from the last to the first: a chart block cut into several moves the ones after it)
    for (k, job), ans in sorted(zip(jobs, answers), key=lambda x: (x[0][0], -x[0][1]["k"])):
        meta = pages[k]["meta"]
        ch = meta.setdefault("charts", {"calls": 0, "seconds": 0.0, "errors": 0, "cached": 0})
        ch["calls"] += 1
        ch["seconds"] = round(ch["seconds"] + ans["seconds"], 2)
        ch["cached"] += bool(ans.get("cached"))
        for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
            meta[key] += ans["usage"][u]
        if "error" in ans:
            ch["errors"] += 1
            pages[k]["blocks"][job["k"]].setdefault("points", [])
            pages[k]["blocks"][job["k"]]["chart_pass_error"] = ans["error"]
        else:
            merge_chart(pages[k], job["k"], ans["answer"], job["allowed"])
    for k, lp in enumerate(pages):
        if not lp["meta"].get("error"):
            finish(lp, pieces[k])
        if progress:
            progress(lp)
    return pages
