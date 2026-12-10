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
version, the model and a hash of the request's text, so a rerun costs nothing. When the app's storage
is S3, each answer is also kept there (under v2-cache/, the same path as on disk), so the answers
outlive the container: a redeploy doesn't pay for them again.
"""

from __future__ import annotations

import base64
import concurrent.futures as cf
from collections import Counter
import copy
import hashlib
import json
import logging
import os
import random
import re
import statistics
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field

import pymupdf

from app.v2 import tables
from app.v2.pieces import all_ids

PROMPT_VERSION = "label-28"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
IMAGE_WIDTH = 1280
JPEG_QUALITY = 70
TRIES = 8
TIMEOUTS = 2                # a call that times out this many times is given up (then: the fallback provider)
CALL_TIMEOUT = 150.0        # seconds a call may take
MAX_OUTPUT_TOKENS = 65536
IMAGE_MAX_SIDE = 2048       # a very large page's picture: never more pixels than this on either side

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
PAGE_SCHEMA = _obj({"page_title": _STR, "title_ids": _IDS, "page_role": _one_of(PAGE_ROLES), "continues_previous": _BOOL,
                    "blocks": _arr(BLOCK_SCHEMA)})
REPAIR_TYPES = ["heading", *PLAIN_TYPES, "image"]
REPAIR_SCHEMA = _obj({"assign": _arr(_obj({"id": _STR, "block": _INT, "new_type": _one_of(REPAIR_TYPES)}))})
CHART_SCHEMA = _obj({"not_chart_ids": _IDS, "charts": _arr(_obj({
    "title_ids": _IDS, "title": _STR, "chart_kind": _one_of(CHART_KINDS), "description": _STR, "unit": _STR,
    "series": _arr(_STR), "values_printed": _BOOL,
    "points": _arr(_obj({"label": _STR, "series": _STR, "value": _STR, "value_id": {"type": "STRING", "nullable": True}})),
    "label_ids": _IDS, "note_ids": _IDS, "piece_ids": _IDS,
}))})

_POINT_TEXT = _obj({"label": _STR, "series": _STR, "value": _STR})
PICTURE_SCHEMA = _obj({"page_title": _STR, "page_role": _one_of(PAGE_ROLES), "blocks": _arr({"anyOf": [
    _obj({"type": _one_of(["heading"]), "level": _INT, "text": _STR}),
    _obj({"type": _one_of([t for t in PLAIN_TYPES if t != "decoration"]), "text": _STR}),
    _obj({"type": _one_of(["list"]), "ordered": _BOOL, "start": _INT, "items": _arr(_obj({"text": _STR, "level": _INT}))}),
    _obj({"type": _one_of(["kpi_tiles"]), "tiles": _arr(_obj({"value": _STR, "label": _STR}))}),
    _obj({"type": _one_of(["chart"]), "chart_kind": _one_of(CHART_KINDS), "description": _STR, "title": _STR,
          "unit": _STR, "series": _arr(_STR), "values_printed": _BOOL, "points": _arr(_POINT_TEXT), "notes": _STR}),
    _obj({"type": _one_of(["table"]), "title": _STR, "header_rows": _arr(_obj({"cells": _arr(_STR)})),
          "rows": _arr(_obj({"cells": _arr(_STR)})), "notes": _STR}),
    _obj({"type": _one_of(["diagram"]), "diagram_kind": _one_of(DIAGRAM_KINDS), "description": _STR, "title": _STR,
          "nodes": _arr(_obj({"text": _STR})), "edges": _arr(_obj({"from": _INT, "to": _INT})), "notes": _STR}),
    _obj({"type": _one_of(["image"]), "image_kind": _one_of(IMAGE_KINDS), "description": _STR, "caption": _STR}),
]})})

PICTURE_PROMPT = f"""You read ONE page of a PDF from its picture. This page has no usable text layer (a scanned page, or text drawn as shapes), so nothing on it can be copied: read it from the picture. Return the page as typed blocks in reading order, with every word and number exactly as printed, in the page's own language: never translate, correct, complete or summarise. If something can't be read, leave it out rather than guess.
Block types: heading (level 1 = the page's own title, 2 = a section heading, 3 = a sub-heading), paragraph, note, footnote, caption, quote, disclaimer, label, header_footer (only page numbers and running headers or footers): text. list: ordered, start, items (text, level). kpi_tiles: tiles (value, label). chart (chart_kind: {", ".join(CHART_KINDS)}): title, unit, series (legend names), values_printed, points (EVERY printed point: label, series, value exactly as printed; a point with no printed value gets value ""; never estimate from a bar's length), notes (its notes, callouts and source). table: title, header_rows and rows (one cell per column, as printed), notes. diagram (diagram_kind: {", ".join(DIAGRAM_KINDS)}): title, nodes (each node's text), edges (from, to: node indexes), notes. image (image_kind: {", ".join(IMAGE_KINDS)}): description (what it shows, in a few words of the page's language), caption. Each chart, table and diagram keeps all the text that explains it.
description: "" unless the kind is other_chart, other_diagram or other_image.
Also give page_title (the page's own title as printed, "" if none) and page_role: {", ".join(PAGE_ROLES)}."""

SECOND_SCHEMA = _obj({"points": _arr(_obj({"n": _INT, "label": _STR, "series": _STR, "value": _STR}))})
FIGURE_PROMPT = """You read ONE number printed in a picture cut from a page of a PDF: the number the picture is cut around (other print may show at its edges). Give it exactly as printed: every digit, the thousands separators and the decimal point as printed, a sign or brackets, and a % or unit mark printed with it. Never correct, round or complete it. If you can't read it with certainty, give ""."""
FIGURE_DATE_PROMPT = """You read ONE date printed in a picture cut from a page of a PDF: the date the picture is cut around (other print may show at its edges). Give it exactly as printed: the day (with its st, nd, rd or th if printed), the month as printed (a name or a number) and the year, with the separators as printed. Never correct, complete or reformat it. If you can't read it with certainty, give ""."""
FIGURE_SCHEMA = _obj({"value": _STR})
SECOND_PROMPT = """You check the values of ONE chart, cut from a page of a PDF. Below is the list of its slots, each with a number n, its category label and its series. For EACH listed slot, read the data label the chart prints for it (the number on or next to that bar, marker, slice or segment), exactly as printed (sign, decimals, % or unit mark as printed). If the chart prints no value for that slot, give "". Read only what is printed: never estimate a value from a bar's length or a line's height, and never use an axis tick. Answer every listed slot once, with its n, label and series as listed."""

PROMPT = f"""You label the pieces of ONE page of a PDF. You get the page as a picture and the list of every piece our code read from that page: its text lines (ids ending -t#), its images (-i#) and its drawn shapes (-d#), each with its box. Boxes are x0,y0,x1,y1 on a 0-1000 scale of the page's width and height, from the top-left corner, so you can find each piece on the picture.

Return the page as typed blocks in reading order (the order a reader reads the page). On a page set in columns or side-by-side panels, read each column whole before the next: a column's heading, then its own text and items, then the next column's heading (never two columns' headings back to back). Text at the top of the first column, before the page's first new heading or card, carries on from the page before: it comes first. A card (a number, a title and its parts, such as a description, an impact and actions) is read whole, its title then its own parts, before the next card. On a page set in rows (a logo or picture at the left of each row, its text at the right: awards, recognitions, partners), read row by row: the row's logo (a picture, or its words set as a logo), then that row's text, never another row's. Every heading, card title or panel title comes BEFORE its own text, items, tiles and pictures, never after them; a panel's picture, logo and caption stay with that panel's heading. Blocks hold piece ids; never retype a text line.

RULE 1, the most important: EVERY listed id goes in exactly ONE block. Never leave an id out, never put an id in two blocks or twice in one block, never invent an id. Images, shapes and text that carry no content of their own (backgrounds, frames, bands, rules, panels behind text, dividers, background pictures) go in a "decoration" block. Every image piece that shows something goes in an image block (or the chart, diagram or table it belongs to). A shape that is part of a chart, table or diagram (bars, slices, lines, gridlines, axes, cell fills, rules, boxes, arrows) goes in that block's ids.

RULE 2: every chart, table and diagram holds ALL the text that explains it: its title, its unit, the numbers and short texts printed on or beside it (values, callouts, growth figures, annotations), its notes and its source line. On a page with two figures, each keeps its own text: text explaining one figure never goes to another figure, and never floats off as a paragraph or footnote of the page. When unsure which figure a line explains, give it to the nearest figure on the page.

Block types:
- heading: level (1 = the page's own title, 2 = a section heading, 3 = a sub-heading), ids = its lines. A subtitle or tagline set next to or under the page's title (often in the same title bar, in another colour) is a heading of its own (level 2), placed right after the title block in reading order (wherever it is printed in the title bar): never decoration, never header_footer, never left out, never moved to the end.
- paragraph, note, footnote, caption, quote (a pull quote: a line from the text set again large, in a box or in colour), disclaimer, label (a short standalone label or tag), header_footer (ONLY page or slide numbers and the running header or footer repeated on every page, printed in the page's top or bottom margin, above or below all its content; a line repeated on other pages but set inside the content area, by a chart, table or diagram (a scope such as "Standalone Financials", a unit, a source), is that figure's note (note_ids), never header_footer; a date, place or name printed on a cover or divider page is content, a paragraph): ids = the block's text lines in reading order. A source line ("Source: ..."), a note starting with *, #, ^, a number or a letter, or a note that explains an abbreviation ("ABC: what it stands for") is a footnote, even when set at the page's foot next to the page number, never header_footer.
- list: lines that start with a list mark (a bullet, a dash, an arrow, or 1. a) i)) are list items, never a paragraph. ordered (true for numbered or lettered lists), start (the first number, 1 if unnumbered), items: one per list item, each with its ids (the item's mark and its lines) and level (1 = top level, 2 = nested).
- kpi_tiles: big numbers set as tiles or callouts with a short label: tiles, each with value_ids (the number's lines) and label_ids (its label's lines, with any qualifier printed under or beside the number, such as "(cumulative)" or "over the last 5 years"). One coloured box or callout is one tile, with all its lines; a tile's ids keep the order they are printed in, top to bottom (a small word printed above the number, such as "Over" or "Nearly", comes before it). An arrow or triangle printed next to a number (a rise or a fall), as a picture or a shape, is part of that number: its id goes in the same tile's value_ids (or the same block as the number), never decoration. A photo or picture set behind a tile or panel is decoration, never part of a chart. A tile belongs to the group whose coloured box or panel it sits in. Tiles set in groups under their own headings are one kpi_tiles block per group, placed right after its heading (a group's heading, then its tiles, then the next group's heading), never all headings first.
- chart (chart_kind: {", ".join(CHART_KINDS)}): ONE block per chart (charts side by side or stacked are separate blocks, each with its own title). title_ids = the chart's own title lines (printed above or beside it); ids = all its other pieces: its picture or shapes, axis labels and ticks, legend, category labels, every value and callout printed on or next to it, its notes and source lines (RULE 2). Assign every picture and shape to a chart by WHERE it sits on the page picture: a chart's picture is the one directly under its own title, in the same column (on a page with several charts, look at each title and take the picture right below it, never the one under another title). Its legend (a small picture or lines naming the series) belongs to the chart it sits under or beside, never a neighbour's, and is never an image or logo block. A frame, panel or background box that encloses other blocks (a box round bullet points) is decoration, never part of a chart. A picture of bars, lines or numbers is a chart's picture, never decoration. Its data is read in a later step.
- table (figures set in rows and columns, even a small grid without rules, such as two columns of growth figures under two headings): title_ids, header_rows and rows, each row as cells in order, each cell with its ids (an empty cell has ids []); note_ids = its notes and source lines (RULE 2); ids = the table's other pieces (rules, fills). Every column of the table is its own column: a header set over sub-columns (a year over "Number" and "Amount") is a header row of its own, its cell followed by empty cells over the other sub-columns, and the sub-column names are the next header row. Every row has one cell per printed column (under each year, for example, both its "Number" and its "Amount" columns); never put two figures of different columns in one cell. Each printed line that has its own values, and each sub-heading line (a group's name such as "Quoted" or a lender's name), is its own row: a sub-heading row has empty cells in the value columns. A label wrapped onto two lines is one row.
- diagram (diagram_kind: {", ".join(DIAGRAM_KINDS)}): title_ids, nodes in reading order (each node's ids: its text lines, and its own icon or image), edges between nodes by node index (from, to) when arrows or lines connect them; note_ids = its notes and source lines (RULE 2); ids = the diagram's other pieces (arrows, connectors, boxes). A model or framework drawn as connected boxes or shapes with their words (inputs feeding activities feeding outcomes, stages joined by arrows or lines, a central idea with its parts around it) is ONE diagram block with its nodes in reading order, even when its boxes hold numbers, short lists or figures: never split into KPI tiles, lists and paragraphs. Shapes set in a pattern (hexagons, a honeycomb, a circle or ring of boxes, cards joined by lines or arrows) are ONE diagram (framework_boxes, cycle, hub_and_spoke, or other_diagram with a description), kept as one unit with ALL their words: each shape's words are one node.
- image (image_kind: {", ".join(IMAGE_KINDS)}): ids = the image pieces of one picture, or of one strip or grid of pictures shown together (a row of 12 product packs is ONE image block holding all 12 ids), caption_ids = its caption (the line or lines set right under or beside it that describe it) or the text written on it. A caption belongs to the picture it touches or sits directly under or beside (the nearest picture edge, in the same column or row), never to a picture in another row, column or panel: on a page of many captioned pictures, pair each caption with its own picture by position. Pictures that touch or overlap one another (a product shot with its logo badge, a pack with its brand mark) together with the caption printed with them form ONE image block: ids = all its pictures in reading order, caption_ids = that caption. A logo set apart, touching no other picture, is a block of its own (logo). In a row or grid of pictures each with a caption printed under it, each caption is its own picture's caption_ids, never a list after the row. In a row of a logo and the text beside it (an award, a recognition, a partner), that text is the logo's caption_ids. A label printed on or under a picture is its caption, never the page title. A picture of a shape with words set on it (a chevron, banner, ribbon, arrow or coloured box drawn as a picture) is ONE unit with those words: put the picture's id in the same block or diagram node as its words (a node, a label, a heading or a KPI tile), never in decoration or an image block of its own. Product packs and packshots are product_photo.
- A matrix or scatter of numbered or labelled dots on two axes (a materiality matrix, a positioning map) is ONE block (chart scatter, or diagram matrix_quadrant) holding its axis labels, legend and every number on it, and nothing else: the columns of text set beside it (each topic's heading and description) are headings and paragraphs of their own.
- decoration: ids of pieces without content (see rule 1). A picture that shows something (a photo, a product or pack, a logo, a person, a place) is never decoration, however many there are.
description: "" unless the kind is other_chart, other_diagram or other_image: then say what it is.

Also give continues_previous: true when the page's first block carries on content from the page before (a sentence that starts mid-way, a table or list that continues without its title, a heading marked "contd."), else false. And page_title: the page's own title exactly as printed (its lines joined with a space), "" if the page has none; title_ids: ALL its lines and only its lines (a subtitle under it is a heading of its own), in reading order, with its number or mark ("Q7.", "3.2") and any separator ("|") printed in it. The page's title is the main heading of this page's content, not a running header repeated at the top of every page (the report's, chapter's or section's name there is header_footer); title_ids: those lines (they are also the level-1 heading block); page_role: {", ".join(PAGE_ROLES)} ("statement" for a financial statement page)."""

REPAIR_PROMPT = """You labelled the pieces of ONE page of a PDF into blocks (listed below by index, type and a sample of their text). Some piece ids were left out, put in more than one block, or (text lines) put in decoration though text is content. For EACH id listed under PROBLEM IDS, give the ONE block it belongs to: block = that block's index, or -1 for a new block of type new_type (new_type is used only with -1). Answer for every problem id, once each."""

CHART_PROMPT = f"""You read the chart in one area of a PDF page. You get a picture of the area, cut from the page at high resolution, the text lines our code read inside it, and the pictures and shapes that draw the chart, with ids and boxes (x0,y0,x1,y1 on a 0-1000 scale of the picture's width and height). The area may also show the edges of other content: use only what belongs to the chart.

The area may hold MORE THAN ONE chart (charts side by side or stacked, or a small chart beside a big one, each with its own categories, legend or title): then return each chart separately, in reading order. For each chart return:
- title_ids: the chart's own title lines (above or beside the chart); [] if none is among the listed lines.
- title: the chart's title as printed: its title lines' text, or read from the picture when it is printed only there; "" if it has none.
- chart_kind: {", ".join(CHART_KINDS)}; description: "" unless other_chart.
- unit: as printed ("%", "Rs cr", ...), "" if none. series: the legend's names in order ([] for a single series).
- values_printed: true if the chart prints its values as data labels (numbers on or next to its bars, markers, slices or segments; axis ticks don't count).
- points: first fix the chart's slots: its categories (the category labels as printed: when they are listed text lines, copy those lines exactly) and its series (the legend's names exactly as printed). Then give one point per slot that has a value PRINTED on the chart as a data label (a number on or next to a bar, a marker, a slice or a segment), in order (category by category, each category's series in legend order): label, series, value exactly as printed (sign, decimals, % as printed). Bind each value to its slot BY POSITION: the category whose label is under it, beside it or on its row, and the series by its colour or its place in the legend order. If a listed text line prints that value, value_id is that line's id (the line at that slot's place, whose text is exactly the value) and the value is that line's text: a value printed as a listed line is NEVER read from the picture. Only a value printed inside the picture and in no listed line is read there, with value_id null. A slot whose printed value you can't read: value "" (never guess). NEVER estimate a value from a bar's length or a line's height, and never list a point that has no printed value: a line or area chart whose line carries no printed values (a daily or monthly series) has NO points (values_printed false); its axis ticks are not values.
- label_ids: the chart's other text lines (category labels, axis ticks, legend entries, unit).
- note_ids: the chart's notes, source line, and the callouts or annotations printed on or beside it (a growth figure, "~3.2x", an arrow's text). Only this chart's own text: a line that explains another chart in the area is not this chart's.
- piece_ids: the listed pictures and shapes (ids ending -i# or -d#) that draw THIS chart: the picture directly under its title, its bars, lines, axes and legend. Leave out a picture that sits under another chart's title.
Also give not_chart_ids: the listed pictures and shapes that are part of NO chart: a frame or box round other content (bullet points, text panels), a picture set behind another block's words (a tile's or panel's backdrop photo), the page's background. [] if none.
Use each listed id at most once, and only ids from the lists."""


PARTS_SCHEMA = _obj({"diagrams": _arr(_obj({"diagram": _INT, "parts": _arr(_obj({"label_ids": _IDS,
                                                                                    "items": _arr(_obj({"ids": _IDS}))}))}))})
PARTS_PROMPT = """You read the diagrams of ONE page of a PDF (a framework, a cycle, a flow, a hub with its spokes, boxes joined by lines or arrows). Each diagram is listed below by its index, with its text lines (id | box | text); boxes are x0,y0,x1,y1 on a 0-1000 scale of the page. Look at the page picture and give, for EACH listed diagram, its parts in the order a reader follows it: its centre or first stage first, then around or along it as it is drawn (boxes in rows: row by row, left to right). A part is one box, shape, stage, segment or spoke of the diagram with the words that belong to it. label_ids = the line or lines that name the part (its heading, the words in its shape, pill or circle); items = what the part says about itself, each item one statement, bullet or figure printed as its own line or lines (ids in reading order), including a callout or text box joined to the part by a line or an arrow, or set right beside it; [] when it says nothing more. A part with no name of its own (a box of text only) has label_ids [] and its lines as items. The diagram's own title is no part. Use only the listed lines of that diagram, each line once, every listed line in some part."""
PAIR_SCHEMA = _obj({"charts": _arr(_obj({"block": _INT, "title_ids": _IDS, "piece_ids": _IDS}))})
PAIR_PROMPT = """You labelled the pieces of ONE page of a PDF. Its charts (listed below by block index, with their current title) were paired wrongly with their pictures. Look at the page picture and pair them again BY POSITION: a chart's title is printed directly above (or beside) its own picture, in the same column, with no other chart between them; its legend sits right under or beside it. For EACH listed chart give: block (its index), title_ids (its own title lines, from the listed lines) and piece_ids (the pictures and shapes that draw it: its bars or lines, its legend). Use every picture of bars, lines or numbers for some chart; a picture is never left out because it was in decoration. Use each id at most once."""

FOOTER_PROMPT = """You labelled the pieces of ONE page of a PDF into blocks (listed below by index, type and a sample of their text). The lines listed under LINES were put in a header_footer block, but header_footer is only for page numbers and running headers or footers printed in the page's top or bottom margin and repeated on other pages, and each listed line is not one: it appears on no other page of the document at that place, or it is set inside the page's content area (with content above and below it). For EACH listed line, give the ONE block it belongs to: block = the index of an existing block it is part of (a footnote, a heading, a paragraph, a caption; a line set by a chart, table or diagram, such as its scope, unit or source, goes to that figure's block), or -1 for a new block of type new_type (footnote for a source or a note, heading for a tagline or subtitle by the title, paragraph, caption, label...). Answer for every listed line, once each."""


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
    for im in (im for im in page["images"] if not im.get("hidden") and not im.get("plain")):
        lines.append(f"{im['id']} | {_scale(im['bbox'], w, h)} | {im['pixels'][0]}x{im['pixels'][1]}")
    if not any(not im.get("hidden") and not im.get("plain") for im in page["images"]):
        lines.append("(none)")
    lines += ["", "DRAWN SHAPES (id | box | fill | stroke | paths):"]
    for d in page["drawings"]:
        lines.append(f"{d['id']} | {_scale(d['bbox'], w, h)} | {d['fill'] or '-'} | {d['stroke'] or '-'} | {d['paths']}")
    if not page["drawings"]:
        lines.append("(none)")
    return "\n".join(lines)


def page_jpeg(doc: pymupdf.Document, number: int) -> bytes:
    """The page (0-based number) as a JPEG IMAGE_WIDTH pixels wide (a page much wider than tall, up
    to IMAGE_MAX_SIDE), never more than IMAGE_MAX_SIDE pixels on either side."""
    p = doc[number]
    w, h = max(p.rect.width, 1), max(p.rect.height, 1)
    zoom = min((IMAGE_WIDTH if w <= 1.5 * h else IMAGE_MAX_SIDE) / w, IMAGE_MAX_SIDE / h)
    return p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("jpeg", jpg_quality=JPEG_QUALITY)


def _block_sample(b: dict, text: dict) -> str:
    ids = block_ids(b)
    words = " / ".join(text[i] for i in ids if i in text)[:80]
    kind = b.get("chart_kind") or b.get("diagram_kind") or b.get("image_kind") or ""
    return f"{b['type']}{' ' + kind if kind else ''}: {words or ', '.join(ids[:4])}"


def describe_repair(page: dict, blocks: list[dict], missing: list[str], doubled: dict[str, list[int]],
                    was_decoration: set[str] = frozenset()) -> str:
    w, h = page["width"], page["height"]
    text = {t["id"]: t["text"] for t in page["text"]}
    by_id = {p["id"]: p for kind in ("text", "images", "drawings") for p in page[kind]}
    lines = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "", "BLOCKS:"]
    for k, b in enumerate(blocks):
        lines.append(f"{k} | {_block_sample(b, text)}")
    lines += ["", "PROBLEM IDS (id | box | what | problem):"]
    for i in missing:
        p = by_id[i]
        lines.append(f"{i} | {_scale(p['bbox'], w, h)} | {_what(p)} | "
                     + ("put in decoration, but text is content: give its block" if i in was_decoration else "in no block"))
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
    GMI_BASE_URL, GMI_MODEL); `gemini`: Google's own Gemini API (GEMINI_API_KEY, V2_GEMINI_MODEL,
    GEMINI_API; never GEMINI_MODEL, the AI double-check's model). `in_flight`: the most calls at once."""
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
        return Provider("gemini", os.environ.get("V2_GEMINI_MODEL") or DEFAULT_MODEL, os.environ.get("GEMINI_API_KEY", ""),
                        "", IN_FLIGHT["gemini"])
    raise ValueError(f"unknown provider {name!r}: gmi or gemini")


_GATES: dict[str, threading.BoundedSemaphore] = {}
_GATES_LOCK = threading.Lock()


def _gate(provider: Provider) -> threading.BoundedSemaphore:
    with _GATES_LOCK:
        if provider.name not in _GATES:
            _GATES[provider.name] = threading.BoundedSemaphore(provider.in_flight)
        return _GATES[provider.name]


def _http(url: str, body: dict, headers: dict, timeout: float = CALL_TIMEOUT) -> dict:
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


def seed_of(parts: list) -> int:
    """The decoding seed of a request: fixed by the request's own text. Temperature 0 alone leaves
    the provider a random seed per call, so the same page came back labelled differently from run to
    run; with a seed fixed by the request, the same request gets the same answer, and two requests
    that differ (a page's two independent readings) get independent seeds."""
    text = "\n".join(p["text"] for p in parts if "text" in p)
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16) % 2 ** 31


def _gemini_body(parts: list, schema: dict, thinking: bool, seed: int | None = None) -> dict:
    config = {"temperature": 0, "seed": seed_of(parts) if seed is None else seed,
              "responseMimeType": "application/json", "responseSchema": schema,
              "maxOutputTokens": MAX_OUTPUT_TOKENS}
    if thinking:
        config["thinkingConfig"] = {"thinkingLevel": "minimal"}
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}


def _gmi_body(parts: list, schema: dict, model: str, seed: int | None = None) -> dict:
    content = []
    for p in parts:
        if "text" in p:
            content.append({"type": "text", "text": p["text"]})
        else:
            d = p["inline_data"]
            content.append({"type": "image_url", "image_url": {"url": f"data:{d['mime_type']};base64,{d['data']}"}})
    name = "labelled_page" if "blocks" in schema.get("properties", {}) else "repair"
    return {"model": model, "temperature": 0, "seed": seed_of(parts) if seed is None else seed,
            "max_tokens": MAX_OUTPUT_TOKENS, "messages": [{"role": "user", "content": content}],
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
    timeouts = 0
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
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as e:
            last = f"{type(e).__name__}: {e}"
            timeouts += "timed out" in str(e) or isinstance(e, TimeoutError)
            if timeouts >= TIMEOUTS:
                break
        if k < TRIES - 1:
            sleep(wait)
    raise LabelError(f"gave up after {k + 1} tries: {last}")


def _cache_name(key_parts: tuple, provider: Provider) -> str:
    """An answer's name in the cache, named by everything the answer depends on: the PDF (sha256),
    the page, the provider and model, the prompt version and the request's text."""
    sha, page, kind, text = key_parts
    h = hashlib.sha256("\n".join((provider.name, provider.model, PROMPT_VERSION, text)).encode()).hexdigest()[:16]
    return "/".join((sha[:16], re.sub(r"[^\w.-]", "_", f"{provider.name}-{provider.model}"), PROMPT_VERSION,
                     f"p{page:03d}-{kind}-{h}.json"))


def _cache_path(cache_dir: str | None, key_parts: tuple, provider: Provider) -> str | None:
    """The file an answer is kept in (see _cache_name)."""
    if not cache_dir:
        return None
    return os.path.join(cache_dir, *_cache_name(key_parts, provider).split("/"))


# The cache's second layer: the app's object storage, when that is S3. The container's disk is
# replaced on every deploy; the bucket isn't. An answer is kept at v2-cache/<its name on disk>,
# outside tenants/ on purpose: like the disk cache it is keyed by the PDF's own sha256, so only
# someone holding the very same PDF can reach it. Lookups: disk, then one GET (no listing, no
# HEAD); a hit is copied to disk. Storage never fails a build: an error is logged and is a miss.
STORE_PREFIX = "v2-cache"
log = logging.getLogger(__name__)
_STORE_LOG = {"next": 0.0, "failed": 0}
_STORE_LOG_LOCK = threading.Lock()


def _store():
    """The app's object store when it is S3; None otherwise (local or no app settings: the disk
    cache alone, as before)."""
    try:
        from app import storage
        if storage.backend_kind() != "s3":
            return None
    except Exception:                       # (no app settings, e.g. the command-line labeller)
        return None
    try:
        return storage._backend()
    except Exception as e:  # noqa: BLE001 - a store that can't be opened is a miss
        _store_failed("open", "", e)
        return None


def _store_failed(what: str, key: str, e: Exception) -> None:
    """Logs a storage error (its kind and code; a key names no secret), at most once a minute."""
    with _STORE_LOG_LOCK:
        _STORE_LOG["failed"] += 1
        now = time.monotonic()
        if now < _STORE_LOG["next"]:
            return
        n, _STORE_LOG["failed"], _STORE_LOG["next"] = _STORE_LOG["failed"], 0, now + 60.0
    code = ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code") or ""
    log.warning("v2 cache: storage %s of %s failed (%s %s; %d failure(s) in the last minute); "
                "carrying on as a cache miss", what, key or "-", type(e).__name__, code, n)


def _write_kept(path: str, resp: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".tmp{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w") as f:
        json.dump(resp, f)
    os.replace(tmp, path)


def _store_get(cache_dir: str | None, key_parts: tuple, provider: Provider) -> dict | None:
    """The answer kept in the object store for this request and provider (one GET), copied to the
    disk cache; None: not there, no store, or the store failed."""
    path = _cache_path(cache_dir, key_parts, provider)
    store = _store() if path else None
    if store is None:
        return None
    key = f"{STORE_PREFIX}/{_cache_name(key_parts, provider)}"
    try:
        resp = json.loads(store.get(key))
    except Exception as e:  # noqa: BLE001 - not found, unreadable or a store error: a miss
        if str(e) != "not found":           # (StorageError "not found": simply not kept yet)
            _store_failed("read", key, e)
        return None
    try:
        _write_kept(path, resp)
    except OSError as e:
        _store_failed("copy to disk", key, e)
    return resp


def _keep(cache_dir: str | None, key_parts: tuple, provider: Provider, resp: dict) -> None:
    """Keeps a new answer on disk and, when the app's storage is S3, in the store too."""
    path = _cache_path(cache_dir, key_parts, provider)
    if not path:
        return
    _write_kept(path, resp)
    store = _store()
    if store is None:
        return
    key = f"{STORE_PREFIX}/{_cache_name(key_parts, provider)}"
    try:
        store.put(key, json.dumps(resp).encode(), "application/json")
    except Exception as e:  # noqa: BLE001 - the answer is still on disk; the build goes on
        _store_failed("write", key, e)


def _same_model(a: Provider, b: Provider) -> bool:
    """GMI names a model with its maker in front ("google/…"); Google's own API names it bare."""
    return a.model.rsplit("/", 1)[-1] == b.model.rsplit("/", 1)[-1]


def _cached_call(cache_dir: str | None, key_parts: tuple, parts: list, schema: dict, *, provider: Provider,
                 call=call_model, looked: bool = False) -> tuple[dict, bool]:
    """(response, from cache). `looked`: the object store was already asked for this one."""
    path = _cache_path(cache_dir, key_parts, provider)
    if path and os.path.exists(path):
        with open(path) as f:
            return json.load(f), True
    if not looked and (kept := _store_get(cache_dir, key_parts, provider)) is not None:
        return kept, True
    resp = call(parts, schema, provider=provider)
    _answer(resp)                               # (an answer that isn't JSON is never kept: LabelError)
    _keep(cache_dir, key_parts, provider, resp)
    return resp, False


def fallback_of(provider: Provider) -> Provider | None:
    """The provider to try when `provider` fails twice: Google's own API when its key is set."""
    if provider.name != "gemini" and os.environ.get("GEMINI_API_KEY"):
        return provider_from_env("gemini")
    return None


def _call_chain(cache_dir, key_parts, parts, schema, *, provider: Provider, call=call_model) -> tuple[dict, bool, Provider]:
    """(response, from cache, the provider that answered). An answer already kept for this very
    request is used first, whichever provider gave it, when it came from the same model: a page
    read once is not read again (and so not read differently) because the provider it went to
    changed. (Kept on disk first, then in the object store: each key is asked for there once.)
    Otherwise: the provider, once more, then the fallback provider. A call that fails every way
    raises LabelError with each reason."""
    back = [p for p in [fallback_of(provider)] if p]
    same = [provider] + [p for p in back if _same_model(p, provider)]
    for prov in same:
        path = _cache_path(cache_dir, key_parts, prov)
        if path and os.path.exists(path):
            with open(path) as f:
                return json.load(f), True, prov
    for prov in same:
        if (kept := _store_get(cache_dir, key_parts, prov)) is not None:
            return kept, True, prov
    errors = []
    for prov in [provider, provider] + back:
        try:
            resp, cached = _cached_call(cache_dir, key_parts, parts, schema, provider=prov, call=call,
                                        looked=prov in same)
            return resp, cached, prov
        except LabelError as e:
            errors.append(f"{prov.name}: {str(e)[:150]}")
    raise LabelError(" / ".join(errors))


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


def _title_lines(title: str, page: dict) -> list[str]:
    """The page's own lines that print a title the model gave without naming its lines: one line,
    or a run of lines one after another in the PDF's order, whose text (white space aside) is the
    title. [] when no such lines are found (a title printed only in a picture)."""
    want = "".join(title.split()).lower()
    if not want:
        return []
    lines = page["text"]
    for a in range(len(lines)):
        got = ""
        for b in range(a, min(len(lines), a + 6)):
            got += "".join(lines[b]["text"].split()).lower()
            if got == want:
                return [t["id"] for t in lines[a:b + 1]]
            if not want.startswith(got):
                break
    return []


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
    title_ids = [i for i in answer.get("title_ids") or () if i in known] or _title_lines(answer.get("page_title") or "", page)
    # (the page's title is its title lines' own text, never the model's retyping: a number "Q7." or a
    # separator "|" it leaves out would make it differ from the PDF)
    text = {t["id"]: t["text"] for t in page["text"]}
    title = " ".join(text[i] for i in title_ids if i in text) or answer.get("page_title") or ""
    cont = bool(answer.get("continues_previous"))
    if cont and blocks:
        blocks[0]["continues_previous"] = True
    return {"page": page["page"], "page_title": title, "title_ids": title_ids,
            "page_role": answer.get("page_role") or "content", "continues_previous": cont, "blocks": blocks,
            "_invented": len(made_up)}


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
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]


def _insert(labelled: dict, page: dict, extra: list[dict]) -> None:
    """Put new blocks among the page's blocks by where they are printed: before the first block
    that starts lower on the page (the content stream's order says nothing of it: a footer drawn
    from a slide's master comes first there)."""
    box = _boxes(page)

    def top(b: dict) -> float:
        return min((box[i][1] for i in block_ids(b) if i in box), default=float("inf"))
    blocks = labelled["blocks"]
    for b in sorted(extra, key=top):
        at = next((k for k, o in enumerate(blocks) if top(o) > top(b)), len(blocks))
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
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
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
    return {k: r for k, b in enumerate(blocks) if b["type"] in FIGURES and b.get("source") != "picture"
            for r in [figure_area(page, b, blocks)] if r}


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


def describe_chart(page: dict, block: dict, region: pymupdf.Rect, lines: list[dict], extra: list[str] = ()) -> str:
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
    own = [i for i in block_ids(block) if i in shapes] + [i for i in extra if i in shapes]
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
    doubled, except a picture or shape it says is part of no chart (not_chart_ids): that is decoration. Merge a page's chart blocks from the last to the first (the ones after k move)."""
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
            if shapes:      # (its own, or a loose picture or shape near it: loose_shapes)
                ok = i in own_set or (i in allowed and blocks[owner[i]]["type"] in ("image", "decoration"))
            else:
                ok = i in allowed and (owner.get(i) in (None, k) or blocks[owner[i]]["type"] in CLAIMABLE)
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
    left = [i for i in own if i not in used]
    # a picture or shape of the block that the close reading says is part of no chart (a frame round
    # other content, the page's backdrop) is decoration; whatever else it names for no chart stays
    unnamed = [i for i in (answer.get("not_chart_ids") or ()) if i in left and not _is_text(i)]
    made[0]["ids"] = [i for i in left if i not in unnamed] + made[0]["ids"]
    blocks[k:k + 1] = made
    if unnamed:
        deco = next((o for o in blocks if o["type"] == "decoration"), None)
        if deco is None:
            blocks.append({"type": "decoration", "ids": []})
            deco = blocks[-1]
        deco["ids"] += unnamed


def flag_unread(block: dict) -> int:
    """A point of a chart that prints its values whose value couldn't be read stays empty and is
    flagged for review (never filled in). Returns how many."""
    n = 0
    if block.get("values_printed"):
        for p in block.get("points") or ():
            if not (p.get("value") or "").strip():
                p["review"] = p["unread"] = True
                n += 1
    return n


def _picture_points(block: dict) -> list[dict]:
    """A chart's points with a printed value: the second read checks each slot's value, those read
    from the picture and those a text line prints alike (a value bound to the wrong slot shows)."""
    return [p for p in block.get("points") or () if (p.get("value") or "").strip()]


def second_job(page: dict, labelled: dict, k: int, doc: pymupdf.Document) -> dict | None:
    """What the second read of a chart's picture-only values needs (its crop rendered here)."""
    b = labelled["blocks"][k]
    pts = _picture_points(b)
    region = chart_region(page, b) if pts else None
    if region is None or region.is_empty:
        return None
    rows = "\n".join(f"{n} | {p['label']} | {p['series']}" for n, p in enumerate(pts))
    text = f"PAGE {page['page']}, the chart {b.get('title') or b.get('chart_kind') or ''}\nPOINTS (n | label | series):\n{rows}"
    return {"page": page["page"], "k": k, "text": text, "jpeg": chart_jpeg(doc, page["page"] - 1, region)}


def _same_value(a: str, b: str) -> bool:
    """Two readings of one printed value agree: the same characters, white space aside, any dash
    or minus sign read as "-"."""
    def norm(v: str) -> str:
        return re.sub(r"\s+", "", v or "").translate({0x2212: "-", 0x2013: "-", 0x2014: "-", 0x2012: "-"})
    return norm(a) == norm(b)


def apply_second(block: dict, answer: dict | None) -> tuple[int, int]:
    """Mark a chart's picture-only values by their second reading: the same value confirms it
    (confirmed_by_second_read); another value, or none, leaves it for review with both readings.
    Returns (confirmed, for review)."""
    got = {a.get("n"): a for a in (answer or {}).get("points") or () if isinstance(a.get("n"), int)}
    confirmed = review = 0
    for n, p in enumerate(_picture_points(block)):
        a = got.get(n)
        if a is not None and _same_value(a.get("value") or "", p["value"]):
            p["confirmed_by_second_read"] = True
            p.pop("review", None)
            confirmed += 1
        else:
            p["second_read"] = (a or {}).get("value")
            p["review"] = True
            review += 1
    return confirmed, review


def bind_values(page: dict, block: dict) -> int:
    """A point's value_id must print exactly its value. One that doesn't is bound to the chart's one
    unused line that does; with none (or several), its value_id is dropped and the point flagged
    for review, the line staying in the chart's ids. Returns how many points were rebound or
    flagged."""
    text = {t["id"]: t["text"] for t in page["text"]}
    mine = [i for i in block_ids(block) if i in text]
    had = [p.get("value_id") for p in block.get("points") or () if p.get("value_id")]
    # (a binding that holds keeps its line; every wrong one lets its line go before any is rebound)
    taken = {p.get("value_id") for p in block.get("points") or ()
             if p.get("value_id") and _same_value(text.get(p["value_id"], ""), p.get("value") or "")}
    n = 0
    for p in block.get("points") or ():
        vid = p.get("value_id")
        if not vid or _same_value(text.get(vid, ""), p.get("value") or ""):
            continue
        n += 1
        free = [i for i in mine if i not in taken and _same_value(text[i], p.get("value") or "")]
        if len(free) == 1:
            taken.discard(vid)
            p["value_id"] = free[0]
            taken.add(free[0])
            p["value_id_rebound"] = True
        else:
            p["value_id"] = None
            p["value_id_mismatch"] = vid
            p["review"] = True
    # (a line a point lets go stays the chart's: a label of it, never in no block)
    block.setdefault("ids", []).extend(i for i in dict.fromkeys(had) if i not in set(block_ids(block)))
    return n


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
    # (printed values are data labels: the reading's values_printed or a point's value line; an axis
    # tick is a number in its ids that says nothing of whether values are printed)
    own = [p.get("value_id") for p in block.get("points") or () if p.get("value_id")]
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

SCAN_CHARS = 20             # a page with fewer readable characters than this has no text layer...
SCAN_COVER = 0.5            # ...when pictures cover more than this share of it (pdf._classify's rule)
BAD_SHARE = 0.02            # a text layer with more unreadable characters than this share is unusable (idem)
PAGE_SIZED = 0.9            # a picture covering this share of the page is the page itself (a scan: pdf.PAGE_SIZED)


def picture_reason(page: dict) -> str | None:
    """Why a page must be read from its picture (no text layer, or an unusable one), or None."""
    from app.extraction.pdf import _bad_char
    chars = [c for t in page["text"] for c in t["text"] if not c.isspace()]
    bad = sum(1 for c in chars if _bad_char(c))
    area = max(page["width"] * page["height"], 1.0)
    cover = sum((b[2] - b[0]) * (b[3] - b[1]) for b in (im["bbox"] for im in page["images"])) / area
    # (no text at all under pictures or drawn shapes; or almost none over one page-sized picture, a
    # scan with a few printed marks. A page of photos with a short printed title keeps its text.)
    page_sized = any((im["bbox"][2] - im["bbox"][0]) * (im["bbox"][3] - im["bbox"][1]) >= PAGE_SIZED * area
                     for im in page["images"])
    if (not chars and (cover > SCAN_COVER or page["drawings"])) or (len(chars) < SCAN_CHARS and page_sized):
        return "no text layer: the page was read from its picture"
    if len(chars) >= SCAN_CHARS and bad / len(chars) > BAD_SHARE:
        return f"unusable text layer ({bad} of {len(chars)} characters unreadable): the page was read from its picture"
    return None


def _picture_blocks(answer: dict) -> list[dict]:
    """A page read from its picture: the model's blocks, each marked so (source "picture"), in the
    spec's shapes with text in place of ids (rows as lists of cell texts, nodes as texts)."""
    out = []
    for b in answer.get("blocks") or ():
        b = copy.deepcopy(b)
        for key in ("header_rows", "rows"):
            if key in b:
                b[key] = [list(r.get("cells") or []) for r in b[key] or ()]
        if "nodes" in b:
            b["nodes"] = [nd.get("text") or "" for nd in b["nodes"] or ()]
        if "points" in b:
            b["points"] = [{**pt, "value_id": None} for pt in b["points"] or ()]
        if not b.get("description"):
            b.pop("description", None)
        b["source"] = "picture"
        b["ids"] = []
        out.append(b)
    return out


def label_picture_page(page: dict, n_pages: int, img: dict, reason: str, *, sha: str, provider: Provider,
                       cache_dir: str | None, call, t0: float) -> dict:
    """A page with no usable text layer, read from its picture and flagged for review. Its pieces
    stay accounted for: its pictures in one image block, its shapes and unreadable lines in decoration."""
    text = f"PAGE {page['page']} of {n_pages} ({page['width']:g} x {page['height']:g} pt)."
    resp, cached, used = _call_chain(cache_dir, (sha, page["page"], "picture", PICTURE_PROMPT + text),
                                     [{"text": PICTURE_PROMPT}, {"text": text}, img], PICTURE_SCHEMA,
                                     provider=provider, call=call)
    answer = _answer(resp)
    usage = _usage(resp)
    blocks = _picture_blocks(answer)
    images = [im["id"] for im in page["images"] if not im.get("hidden") and not im.get("plain")]
    rest = [p["id"] for p in page["text"]] + [d["id"] for d in page["drawings"]] + \
        [im["id"] for im in page["images"] if im.get("hidden") or im.get("plain")]
    if images:
        blocks.append({"type": "image", "image_kind": "other_image", "ids": images,
                       "description": "the page's own pictures (the page was read from its picture)"})
    if rest:
        blocks.append({"type": "decoration", "ids": rest})
    ids = all_ids(page)
    review = [reason] + ([f"labelled by the fallback provider ({used.name})"] if used is not provider else [])
    return {"page": page["page"], "page_title": answer.get("page_title") or "", "title_ids": [],
            "page_role": answer.get("page_role") or "content", "read_from_picture": reason, "blocks": blocks,
            "meta": {"provider": used.name, "model": used.model, "prompt_version": PROMPT_VERSION, "cached": cached,
                     "seconds": round(time.time() - t0, 2), "review": review,
                     "tokens_in": usage["in"], "tokens_out": usage["out"], "tokens_thinking": usage["thinking"],
                     "coverage": {"total": len(ids), "first_pass": {"once": len(ids), "missing": 0, "doubled": 0,
                                                                     "invented": 0}, "repair": None,
                                  "unassigned": 0, "doubles_kept_first": 0}}}


def hide(labelled: dict, page: dict) -> None:
    """Pictures nobody sees (pieces marked hidden: covered whole by opaque pictures drawn after
    them) and pictures that show nothing (marked plain: one flat colour or a smooth gradient, a
    backdrop or a glow) are decoration: the model is never shown them, and no other block holds them."""
    hidden = [im["id"] for im in page["images"] if im.get("hidden") or im.get("plain")]
    if not hidden:
        return
    gone = set(hidden)
    for b in labelled["blocks"]:
        _drop(b, gone)
    deco = next((b for b in labelled["blocks"] if b["type"] == "decoration"), None)
    if deco is None:
        labelled["blocks"].append({"type": "decoration", "ids": []})
        deco = labelled["blocks"][-1]
    deco["ids"] += hidden
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]


def _kept(b: dict) -> bool:
    """A block worth keeping: it holds pieces, or it was read from the page's picture."""
    return bool(block_ids(b)) or b.get("source") == "picture"


def label_page(page: dict, n_pages: int, jpeg: bytes, *, sha: str, provider: Provider,
               cache_dir: str | None = None, call=call_model) -> dict:
    """Label one page: call, check coverage, repair once, settle. The labelled page carries its
    record in `meta` (its charts are read next: chart_pass). A page with no usable text layer is
    read from its picture instead (label_picture_page)."""
    t0 = time.time()
    reason = picture_reason(page)
    if reason:
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}
        return label_picture_page(page, n_pages, img, reason, sha=sha, provider=provider, cache_dir=cache_dir,
                                  call=call, t0=t0)
    text = describe(page, n_pages)
    img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}
    parts = [{"text": PROMPT}, {"text": text}, img]
    resp, cached, used = _call_chain(cache_dir, (sha, page["page"], "label", PROMPT + text), parts, PAGE_SCHEMA,
                                     provider=provider, call=call)
    usage = _usage(resp)
    review = [f"labelled by the fallback provider ({used.name})"] if used is not provider else []
    labelled = normalise(_answer(resp), page)
    hide(labelled, page)
    consistency = None
    if any(b["type"] in FIGURES for b in labelled["blocks"]) or any(c["chart_like"] for c in graphic_clusters(page)):
        # a page with figures is read twice, independently; when the readings disagree on its title or
        # its figures, one tie-break call that sees both decides by position
        labelled, consistency, more = second_reading(page, labelled, text, img, sha=sha, provider=used,
                                                     cache_dir=cache_dir, call=call)
        usage = {k: usage[k] + more[k] for k in usage}
    ids = all_ids(page)
    # (text is content: a line the model put in decoration goes to the repair call with the ids left out)
    in_deco = [i for b in labelled["blocks"] if b["type"] == "decoration" for i in b["ids"] if _is_text(i)]
    if in_deco:
        for b in labelled["blocks"]:
            if b["type"] == "decoration":
                _drop(b, set(in_deco))
        labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
    first = coverage(ids, labelled["blocks"])
    first_rec = {"once": first["once"], "missing": len(first["missing"]) - len(in_deco), "doubled": len(first["doubled"]),
                 "invented": labelled.pop("_invented", 0), "text_in_decoration": len(in_deco)}
    repaired = None
    if first["missing"] or first["doubled"]:
        rtext = describe_repair(page, labelled["blocks"], first["missing"], first["doubled"], set(in_deco))
        rparts = [{"text": REPAIR_PROMPT}, {"text": rtext}, img]
        try:
            rresp, rcached, _ = _call_chain(cache_dir, (sha, page["page"], "repair", REPAIR_PROMPT + rtext), rparts,
                                            REPAIR_SCHEMA, provider=used, call=call)
            ru = _usage(rresp)
            usage = {k: usage[k] + ru[k] for k in usage}
            apply_repair(labelled, page, _answer(rresp), first["missing"], first["doubled"])
            after = coverage(ids, labelled["blocks"])
            repaired = {"missing": len(after["missing"]), "doubled": len(after["doubled"]), "cached": rcached}
        except LabelError as e:
            repaired = {"error": str(e)[:200]}
    settled = settle(labelled, page)
    clusters, more = repair_clusters(page, labelled, img, "clusters", sha=sha, provider=used, cache_dir=cache_dir, call=call)
    usage = {k: usage[k] + more[k] for k in usage}
    backdrops_out(page, labelled)
    value_marks(page, labelled)
    labelled["meta"] = {
        "provider": used.name, "model": used.model, "prompt_version": PROMPT_VERSION, "cached": cached,
        "seconds": round(time.time() - t0, 2), "review": review,
        "tokens_in": usage["in"], "tokens_out": usage["out"], "tokens_thinking": usage["thinking"],
        "coverage": {"total": len(ids), "first_pass": first_rec, "repair": repaired, **settled},
        "consistency": consistency or {"agree": True, "tiebreak": None, "read_twice": False},
    }
    if clusters:
        labelled["meta"]["clusters"] = clusters
    return labelled


_NO_USE = {"in": 0, "out": 0, "thinking": 0}


def second_reading(page: dict, first: dict, text: str, img: dict, *, sha: str, provider: Provider,
                   cache_dir: str | None, call=call_model) -> tuple[dict, dict, dict]:
    """The page read a second time, independently (its own request, so its own seed); the two
    readings compared on the page's title and figures (figure_sig). When they differ, one tie-break
    call that sees both, with the pieces' positions, picks one. Returns (the reading kept, the
    record {agree, tiebreak, differ, reason}, the usage). A call that fails keeps the first reading."""
    usage = dict(_NO_USE)
    text_b = text + SECOND_MARK
    try:
        resp, _c, _p = _call_chain(cache_dir, (sha, page["page"], "label-b", PROMPT + text_b),
                                   [{"text": PROMPT}, {"text": text_b}, img], PAGE_SCHEMA, provider=provider, call=call)
    except LabelError as e:
        return first, {"agree": None, "tiebreak": None, "read_twice": False, "error": str(e)[:150]}, usage
    usage = _usage(resp)
    other = normalise(_answer(resp), page)
    hide(other, page)
    differ = _sig_diff(figure_sig(first, page), figure_sig(other, page))
    if not differ:
        return first, {"agree": True, "tiebreak": None, "read_twice": True}, usage
    if differ == ["figure pieces"]:
        # (the same figures with the same titles, told apart only by a few pictures or shapes: each
        # figure keeps every piece either reading gives it, so the answer does not hang on one reading)
        union_pieces(first, other, page)
        return first, {"agree": False, "tiebreak": "union", "differ": differ, "read_twice": True}, usage
    body = tie_text(page, [first, other])
    try:
        tresp, _c, _p = _call_chain(cache_dir, (sha, page["page"], "tie", TIE_PROMPT + body),
                                    [{"text": TIE_PROMPT}, {"text": body}, img], TIE_SCHEMA, provider=provider, call=call)
    except LabelError as e:
        return first, {"agree": False, "tiebreak": "A", "differ": differ, "read_twice": True, "error": str(e)[:150]}, usage
    tu = _usage(tresp)
    usage = {k: usage[k] + tu[k] for k in usage}
    got = _answer(tresp)
    choice = "B" if got.get("choice") == "B" else "A"
    return (other if choice == "B" else first), {"agree": False, "tiebreak": choice, "differ": differ, "read_twice": True,
                                                 "reason": (got.get("reason") or "")[:200]}, usage


def read_figures(crops: list[tuple[dict, bytes]], *, sha: str, provider: Provider, cache_dir: str | None,
                 call=call_model) -> tuple[dict[str, str | None], dict]:
    """One reading of each printed figure from its crop (the checks' tie-break for a value its
    OCR readings outvote), in its own kind (FIGURE_PROMPT; a date: FIGURE_DATE_PROMPT), with the
    picture only, never the value it is checked against, through the provider chain
    (_call_chain: the provider, once more, then the fallback) and the cache (by the crop's own
    bytes). Returns ({fid: what it read, or None when no call answered}, {asked, calls, cached,
    failed, usage})."""
    stats = {"asked": len(crops), "calls": 0, "cached": 0, "failed": 0, "usage": dict(_NO_USE)}
    lock = threading.Lock()

    def one(item: tuple[dict, bytes]) -> tuple[str, str | None]:
        f, png = item
        img = {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode()}}
        prompt = FIGURE_DATE_PROMPT if f.get("kind") == "date" else FIGURE_PROMPT    # (read in its own kind)
        key = prompt + "\n" + hashlib.sha256(png).hexdigest()
        try:
            resp, cached, _p = _call_chain(cache_dir, (sha, f["source"]["page"], "figure", key),
                                           [{"text": prompt}, img], FIGURE_SCHEMA, provider=provider, call=call)
            value = str(_answer(resp).get("value") or "")
        except LabelError:
            with lock:
                stats["failed"] += 1
            return f["id"], None
        with lock:
            stats["cached" if cached else "calls"] += 1
            if not cached:
                u = _usage(resp)
                stats["usage"] = {k: stats["usage"][k] + u.get(k, 0) for k in stats["usage"]}
        return f["id"], value
    if not crops:
        return {}, stats
    with cf.ThreadPoolExecutor(max_workers=max(1, min(provider.in_flight, len(crops)))) as ex:
        got = dict(ex.map(one, crops))
    return got, stats


def repair_clusters(page: dict, labelled: dict, img: dict, kind: str, *, sha: str, provider: Provider,
                    cache_dir: str | None, call=call_model) -> tuple[dict | None, dict]:
    """Chart-like groups of pictures and shapes left out of every figure (cluster_faults) go to one
    repair call that lists them with their boxes. Returns (the record or None, the usage)."""
    faults = cluster_faults(page, labelled)
    if not faults:
        return None, dict(_NO_USE)
    body = cluster_text(page, labelled, faults)
    try:
        resp, _c, _p = _call_chain(cache_dir, (sha, page["page"], kind, CLUSTER_PROMPT + body),
                                   [{"text": CLUSTER_PROMPT}, {"text": body}, img], CLUSTER_SCHEMA,
                                   provider=provider, call=call)
    except LabelError as e:
        return {"faults_before": len(faults), "error": str(e)[:150]}, dict(_NO_USE)
    moved = apply_clusters(labelled, page, _answer(resp), faults)
    return {"faults_before": len(faults), "moved": moved,
            "faults_after": len(cluster_faults(page, labelled))}, _usage(resp)


def chart_job(page: dict, labelled: dict, k: int, doc: pymupdf.Document) -> dict | None:
    """What a chart's focused look needs (its crop rendered here, on the caller's thread)."""
    region = chart_region(page, labelled["blocks"][k])
    if region is None or region.is_empty:
        return None
    lines = chart_lines(page, labelled, k, region)
    extra = loose_shapes(page, labelled, k, region)
    shapes = {p["id"] for kind in ("images", "drawings") for p in page[kind]}
    listed = {i for i in block_ids(labelled["blocks"][k]) if i in shapes} | {i for i in extra if i in shapes}
    return {"page": page["page"], "k": k, "text": describe_chart(page, labelled["blocks"][k], region, lines, extra),
            "allowed": {t["id"] for t in lines} | set(extra), "shapes": listed,
            "boxes": {i: _boxes(page)[i] for i in listed}, "gap": spacing(page),
            "jpeg": chart_jpeg(doc, page["page"] - 1, region)}


def loose_shapes(page: dict, labelled: dict, k: int, region: pymupdf.Rect) -> list[str]:
    """Pictures and shapes in a chart's crop that an image or decoration block holds and that stand
    nearer to this chart than to any other figure (a legend strip taken for a picture): the chart's
    close reading may take them."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    areas = figure_areas(page, blocks)
    out = []
    for kind in ("images", "drawings"):
        for p in page[kind]:
            o = owner.get(p["id"])
            if o is None or p.get("hidden") or p.get("plain") or blocks[o]["type"] not in ("image", "decoration") or not _inside(p["bbox"], region):
                continue
            near = min((_gap(p["bbox"], r) for r in areas.values()), default=0.0)
            if k in areas and _gap(p["bbox"], areas[k]) <= near and _gap(p["bbox"], areas[k]) < region.width:
                out.append(p["id"])
    return out


def chart_pass(job: dict, *, sha: str, provider: Provider, cache_dir: str | None, call=call_model) -> dict:
    """One chart area's focused reading, made twice independently (its own request each, so its own
    seed): when the two disagree on how many charts the area holds, their titles or their pieces
    (chart_sig), one tie-break call that sees both picks one. Returns the answer kept, usage, time
    and the record {agree, tiebreak} (or the error)."""
    t0 = time.time()
    pic = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(job["jpeg"]).decode()}}
    tag = f"{job['page']}.{job['k']}"
    try:
        resp, cached, used = _call_chain(cache_dir, (sha, job["page"], f"chart{job['k']}", CHART_PROMPT + job["text"]),
                                         [{"text": CHART_PROMPT}, {"text": job["text"]}, pic], CHART_SCHEMA,
                                         provider=provider, call=call)
    except LabelError as e:
        return {"error": str(e)[:200], "usage": dict(_NO_USE), "seconds": time.time() - t0}
    first = _answer(resp)
    usage = _usage(resp)
    out = {"answer": first, "usage": usage, "cached": cached, "provider": used.name,
           "consistency": {"agree": True, "tiebreak": None}}
    text_b = job["text"] + SECOND_MARK
    try:
        resp_b, _c, _p = _call_chain(cache_dir, (sha, job["page"], f"chart{job['k']}-b", CHART_PROMPT + text_b),
                                     [{"text": CHART_PROMPT}, {"text": text_b}, pic], CHART_SCHEMA,
                                     provider=provider, call=call)
        other = _answer(resp_b)
        usage = {k: usage[k] + v for k, v in _usage(resp_b).items()}
        shapes = set(job.get("shapes") or ())
        sa, sb = chart_sig(first, shapes), chart_sig(other, shapes)
        if sa != sb and [t for t, _p in sa] == [t for t, _p in sb]:
            # (the same charts with the same titles, told apart only by some pieces: each keeps the
            # pieces either reading gives it)
            out["answer"] = union_chart_pieces(first, other, shapes, job.get("boxes"), job.get("gap", 0.0))
            out["consistency"] = {"agree": False, "tiebreak": "union", "chart": tag}
        elif sa != sb:
            body = chart_tie_text(job, [first, other])
            tresp, _c, _p = _call_chain(cache_dir, (sha, job["page"], f"chart{job['k']}-tie", CHART_TIE_PROMPT + body),
                                        [{"text": CHART_TIE_PROMPT}, {"text": body}, pic], TIE_SCHEMA,
                                        provider=provider, call=call)
            usage = {k: usage[k] + v for k, v in _usage(tresp).items()}
            got = _answer(tresp)
            choice = "B" if got.get("choice") == "B" else "A"
            out["answer"] = other if choice == "B" else first
            out["consistency"] = {"agree": False, "tiebreak": choice, "chart": tag,
                                  "reason": (got.get("reason") or "")[:200]}
    except LabelError as e:
        out["consistency"] = {"agree": None, "tiebreak": None, "error": str(e)[:150]}
    out["usage"] = usage
    out["seconds"] = time.time() - t0
    return out


SHOWN_ZOOM = 2.0            # the page is drawn at this zoom to see which copies of a picture it shows
SHOWN_SIDE = 32             # a placement and its picture are compared on a grid this many samples across
SHOWN_MATCH = 0.5           # ...and the page shows it when they correlate at least this well (1 = the same)


def picture_match(own, seen) -> float | None:
    """How well a picture (PIL, RGBA) and what the page shows at its place (PIL, RGB) correlate,
    over the picture's opaque samples, colour by colour: 1 when the page shows that picture there,
    0 when it shows one flat colour. None when it can't be told (a picture of one colour, or
    nearly all see-through)."""
    a = own.resize((SHOWN_SIDE, SHOWN_SIDE))
    b = seen.resize((SHOWN_SIDE, SHOWN_SIDE))
    alpha = a.getchannel("A").tobytes()
    ra, rb = a.convert("RGB").tobytes(), b.convert("RGB").tobytes()
    xs: list[int] = []
    ys: list[int] = []
    for k, op in enumerate(alpha):
        if op >= 128:
            xs += ra[3 * k:3 * k + 3]
            ys += rb[3 * k:3 * k + 3]
    if len(xs) < 3 * SHOWN_SIDE * SHOWN_SIDE // 8:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = sum((x - mx) ** 2 for x in xs) ** 0.5
    sy = sum((y - my) ** 2 for y in ys) ** 0.5
    if sx < 1e-6:
        return None
    if sy < 1e-6:
        return 0.0                                 # (the page shows one flat colour there: not this picture)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def copies_shown(doc: pymupdf.Document, page: dict) -> int:
    """A picture the page places more than once (a logo strip laid down in layers, each clipped or
    covered in places) is shown only where the page's own pixels are that picture: each placement
    of such a picture is compared with what the page shows in its box (picture_match). A placement
    that doesn't show is marked `unseen_copy`, one that does `shown_copy`; unseen_copies_out acts
    on them after every model call (the calls saw the page's pieces unchanged, so their cached
    answers still serve). Only placements set upright and whole on the page are judged. Returns
    how many placements were judged unseen."""
    import io
    from PIL import Image
    ims = [im for im in page["images"] if im.get("xref") and im.get("data") and not im.get("plain")]
    count = Counter(im["xref"] for im in ims)
    # (and a picture placed once that the pieces call hidden, covered by what is painted after it:
    # a see-through overlay may have been taken for an opaque one)
    ims = [im for im in ims if count[im["xref"]] > 1 or im.get("hidden")]
    if not ims:
        return 0
    pg = doc[page["page"] - 1]
    if pg.rotation:
        return 0
    try:
        infos = [i for i in pg.get_image_info(xrefs=True) if i.get("xref")]
    except Exception:  # noqa: BLE001 - can't tell: every placement as it is
        return 0
    judged = []
    for im in ims:
        b = im["bbox"]
        info = next((i for i in infos if i["xref"] == im["xref"]
                     and all(abs(u - v) < 0.5 for u, v in zip(i["bbox"], b))), None)
        t = (info or {}).get("transform") or (0, 1, 1, 0, 0, 0)
        if info is not None and abs(t[1]) < 1e-3 and abs(t[2]) < 1e-3 and t[0] > 0 and t[3] > 0:
            judged.append(im)                      # (upright, unflipped, wholly on the page)
    if not judged:
        return 0
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(SHOWN_ZOOM, SHOWN_ZOOM), alpha=False)
    shot = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    files: dict = {}
    unseen = 0
    for im in judged:
        x0, y0, x1, y1 = (int(round(v * SHOWN_ZOOM)) for v in im["bbox"])
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        if im["xref"] not in files:
            try:
                files[im["xref"]] = Image.open(io.BytesIO(im["data"])).convert("RGBA")
            except Exception:  # noqa: BLE001 - can't tell: left as it is
                files[im["xref"]] = None
        if files[im["xref"]] is None:
            continue
        got = picture_match(files[im["xref"]], shot.crop((x0, y0, x1, y1)))
        if got is None:
            continue
        if count[im["xref"]] > 1:
            im["shown_copy" if got >= SHOWN_MATCH else "unseen_copy"] = True
            unseen += got < SHOWN_MATCH
        elif got >= SHOWN_MATCH:
            im["shown_hidden"] = True
    # (of hidden pictures shown one over another, only the one painted last is what shows)
    back = [im for im in page["images"] if im.get("shown_hidden")]
    for a in back:
        for b in back:
            if page["images"].index(b) > page["images"].index(a):
                ra, rb = pymupdf.Rect(a["bbox"]), pymupdf.Rect(b["bbox"])
                inter = ra & rb
                if not inter.is_empty and inter.width * inter.height >= 0.5 * min(ra.width * ra.height, rb.width * rb.height):
                    a.pop("shown_hidden", None)
    return unseen


def unseen_copies_out(page: dict, labelled: dict) -> int:
    """A placement of a picture that the page doesn't show (copies_shown) is no content. When a
    block holds it and a placement of the same picture that the page does show is in no content
    block, that one takes its place in the block (a logo strip's shown logo for its covered layer);
    otherwise it just leaves the block (a logo the strip never shows; a second copy of one shown
    once). It goes to decoration, marked hidden. Returns how many placements left their blocks."""
    unseen = {im["id"]: im for im in page["images"] if im.get("unseen_copy")}
    if not unseen:
        return 0
    blocks = labelled["blocks"]
    owner = _owner(blocks)

    def content(i: str) -> bool:
        return owner.get(i) is not None and blocks[owner[i]]["type"] not in STAY_PUT
    free = [im for im in page["images"] if im.get("shown_copy") and not content(im["id"])]
    moved = 0
    for i, im in unseen.items():
        if not content(i):
            continue
        b = blocks[owner[i]]
        twin = next((s for s in free if s["xref"] == im["xref"]), None)
        if twin is not None and i in (b.get("ids") or ()):
            free.remove(twin)
            for o in blocks:
                if o["type"] in STAY_PUT:
                    _drop(o, {twin["id"]})
            b["ids"][b["ids"].index(i)] = twin["id"]
            twin.pop("hidden", None)
            twin.pop("covered_copy", None)
        else:
            _drop(b, {i})
        moved += 1
    for im in unseen.values():
        im["hidden"] = True
        im.pop("covered_copy", None)
    hide(labelled, page)
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
    return moved


def finish(labelled: dict, page: dict) -> dict:
    """After the charts are read: settle again (a chart only moves lines, so this changes nothing
    unless something went wrong), set every table's columns from where its lines are printed
    (tables.columns: a cell holding two columns' lines is split), check every chart, and record the
    final coverage."""
    meta = labelled.setdefault("meta", {})
    # (a copy of a picture shown elsewhere, mostly covered by what is painted after it (pieces'
    # covered_copy), is hidden only now, after every model call: the calls saw the page's pieces
    # unchanged, so their cached answers still serve)
    covered = [im for im in page["images"] if im.get("covered_copy") and not im.get("hidden")]
    for im in covered:
        im["hidden"] = True
    if covered:
        hide(labelled, page)
        meta["covered_copies_hidden"] = len(covered)
    shown_back = [im for im in page["images"] if im.pop("shown_hidden", None) and im.get("hidden")]
    for im in shown_back:                         # (shown after all: a panel's photo again, panel_photos)
        im.pop("hidden", None)
    if shown_back:
        meta["hidden_pictures_shown"] = len(shown_back)
    tidy = {"unseen_copies_out": unseen_copies_out(page, labelled),
            "page_numbers_out": page_numbers_out(page, labelled),
            "backdrops_out": backdrops_out(page, labelled), "value_marks": value_marks(page, labelled),
            "logos_by_their_rows": logo_rows(page, labelled), "pictures_to_their_panels": panel_pictures(page, labelled),
            "pictures_under_their_headings": band_pictures(page, labelled),
            "diagrams_merged": merge_overlapping_diagrams(page, labelled),
            "diagrams_in_one_frame": diagrams_in_one_frame(page, labelled),
            "charts_took_their_pictures": charts_take_their_pictures(page, labelled),
            "photo_mosaic_one_figure": mosaic_to_one(page, labelled),
            "boxes_made_a_diagram": cards_to_diagram(page, labelled),
            "panel_pictures_out_of_decoration": panel_photos(page, labelled),
            "pictures_swapped_back": pictures_swapped_back(page, labelled),
            "pictures_in_their_headings_panels": pictures_under_headings(page, labelled),
            "text_by_its_columns": (by_columns := columns_in_order(page, labelled)),
            # (a page of running text put in its columns' order is read by them, not by panels)
            "blocks_in_their_headings_panels": 0 if by_columns else blocks_in_their_regions(page, labelled),
            "sections_in_print_order": 0 if by_columns else sections_in_print_order(page, labelled),
            "charts_row_by_row": charts_in_rows(page, labelled),
            "pictures_to_their_figures": pictures_to_their_figures(page, labelled),
            "headings_kept_to_their_style": headings_by_style(page, labelled),
            "marked_lines_made_a_list": marked_lines_to_list(page, labelled),
            "lists_nested_by_indent": lists_nested_by_indent(page, labelled),
            "list_heads_out": list_heads_out(page, labelled),
            "numbered_notes_apart": numbered_notes(page, labelled),
            "tagline_after_the_title": tagline_after_title(page, labelled),
            "kicker_over_the_title": kicker_over_title(page, labelled),
            "sentences_carried_over_columns": carried_over_columns(page, labelled),
            "one_caption_under_two_pictures": caption_under_two(page, labelled),
            "pictures_cut_at_their_captions": pictures_cut_at_captions(page, labelled),
            "pictures_cut_side_by_side": pictures_cut_side_by_side(page, labelled),
            "captions_paired_again": captions_paired_again(page, labelled),
            "pictures_paired_in_their_grid": caption_grid(page, labelled),
            "headings_made_their_panels_captions": headings_under_panels(page, labelled),
            "pictures_in_page_order": pictures_in_page_order(page, labelled),
            # (fix3's two tidy steps after fixl3's: each repeats safely, finding nothing the other already did)
            "marked_lines_made_lists": marked_lines(page, labelled),
            "top_headings_first": top_heading_first(page, labelled),
            # (after the headings under panels are made their captions: a caption read between two
            # panels no longer parts them)
            "framed_plots_returned_to_charts": charts_reclaim_framed_plot(page, labelled),
            "panels_read_left_to_right": panels_left_to_right(page, labelled)}
    if any(tidy.values()):
        meta["tidy"] = {k: v for k, v in tidy.items() if v}
    again = settle(labelled, page)
    cov = meta.setdefault("coverage", {"total": len(all_ids(page))})
    cov["doubles_kept_first"] = cov.get("doubles_kept_first", 0) + again["doubles_kept_first"]
    final = coverage(all_ids(page), labelled["blocks"])
    unassigned = sum(len(block_ids(b)) for b in labelled["blocks"] if b["type"] == "unassigned")
    cov.update({"assigned_once": final["once"] - unassigned, "unassigned": unassigned,
                "missing": len(final["missing"]), "doubled": len(final["doubled"])})
    before = after = 0
    for b in labelled["blocks"]:
        if b["type"] == "table" and b.get("source") != "picture":   # (its columns from where its lines are printed)
            b["column_check"] = got = tables.columns(b, page)
            before += got["cells_over_bands_before"]
            after += got["cells_over_bands_after"]
    meta["tables"] = {"cells_over_bands_before": before, "cells_over_bands_after": after}
    flagged = 0
    for b in labelled["blocks"]:
        if b["type"] == "chart" and b.get("source") != "picture":
            bind_values(page, b)
            b["check"] = check_chart(page, b, labelled["blocks"])
            flagged += not b["check"]["ok"]
    meta.setdefault("charts", {})["flagged"] = flagged
    areas = figure_areas(page, labelled["blocks"])
    far = other = 0
    for k, b in enumerate(labelled["blocks"]):
        if b["type"] in FIGURES and b.get("source") != "picture":
            b["text_check"] = got = attach_check(page, k, labelled["blocks"], areas)
            far += len(got.get("far", ()))
            other += len(got.get("in_other_figure", ()))
    misplaced = 0
    for b in labelled["blocks"]:
        if b["type"] == "image" and b.get("caption_ids") and b.get("source") != "picture":
            b["caption_check"] = got = caption_check(page, b, labelled["blocks"])
            misplaced += len(got.get("misplaced", ()))
    meta["figures"] = {"text_far": far, "text_in_other_figure": other, "captions_misplaced": misplaced}
    return labelled


def caption_check(page: dict, block: dict, blocks: list[dict]) -> dict:
    """A picture's caption lies by it (within the chart crop's margin of its pictures) and no
    nearer to another image block's pictures than to its own."""
    box = _boxes(page)
    own = _union([box[i] for i in block.get("ids") or () if i in box and not _is_text(i)])
    others = [_union([box[i] for i in o.get("ids") or () if i in box and not _is_text(i)])
              for o in blocks if o is not block and o["type"] == "image"]
    others = [r for r in others if r is not None]
    m = CHART_MARGIN * min(page["width"], page["height"])
    bad = []
    for i in block.get("caption_ids") or ():
        if own is None or i not in box:
            continue
        d = _gap(box[i], own)
        if d > m or any(_gap(box[i], r) < d for r in others):
            bad.append(i)
    return {"ok": not bad, **({"misplaced": bad} if bad else {})}


def _failed(page: dict, provider: Provider, error: str, seconds: float) -> dict:
    ids = all_ids(page)
    return {"page": page["page"], "page_title": "", "title_ids": [], "page_role": "content",
            "blocks": [{"type": "unassigned", "ids": ids}],
            "meta": {"provider": provider.name, "model": provider.model, "prompt_version": PROMPT_VERSION,
                     "error": error[:300], "review": ["the page could not be labelled: every piece is unassigned"], "seconds": round(seconds, 2), "tokens_in": 0, "tokens_out": 0,
                     "tokens_thinking": 0, "coverage": {"total": len(ids)}}}


RUNNING_PAGES = 4           # a title line on this many pages or more may be a running header
HEADER_SHARE = 0.5          # ...and on at least this share of the document's pages
TITLE_STYLE_SHARE = 0.6     # own titles share one style (colour, weight) when at least this share of them do
_DIGITS = re.compile(r"\d+")
_BARE = re.compile(r"[\W\divxlcdm_]*", re.I)     # a page number, bare: digits, roman numerals, marks


def _line_key(t: dict) -> str:
    return " ".join(_DIGITS.sub("#", t["text"]).lower().split())


def running_lines(all_pages: list[dict], near: float = CHART_MARGIN) -> set[str]:
    """Ids of text lines that repeat on another page at a similar place (the same words, any page
    number aside, their centres within `near` of the page's width and height): running headers and
    footers."""
    seen: dict[str, list[tuple[int, float, float, str]]] = {}
    for pg in all_pages:
        w, h = max(pg["width"], 1), max(pg["height"], 1)
        for t in pg["text"]:
            b = t["bbox"]
            seen.setdefault(_line_key(t), []).append((pg["page"], (b[0] + b[2]) / 2 / w, (b[1] + b[3]) / 2 / h, t["id"]))
    out = set()
    for places in seen.values():
        for n, x, y, i in places:
            if any(m != n and abs(x - x2) <= near and abs(y - y2) <= near for m, x2, y2, _ in places):
                out.add(i)
    return out


def page_counts(all_pages: list[dict]) -> dict[str, int]:
    """On how many pages each line's words (any page number aside) are printed."""
    out: dict[str, int] = {}
    for pg in all_pages:
        for key in {_line_key(t) for t in pg["text"]}:
            out[key] = out.get(key, 0) + 1
    return out


def lone_footers(page: dict, labelled: dict, running: set[str], counts: dict[str, int] | None = None,
                 least: int = RUNNING_PAGES) -> list[str]:
    """Lines of a page's header_footer blocks that are no running header or footer (a bare page
    number aside): they appear only on this page, or on fewer pages than a running header
    (`least`: RUNNING_PAGES, or every page of a shorter document; when `counts` is given: a note
    repeated on two slides), or they are set inside
    the page's content area, with content lines or figures above and below them (a running line
    sits in the top or bottom margin, above or below all content)."""
    text = {t["id"]: t["text"] for t in page["text"]}
    box = _boxes(page)
    content = [box[i] for b in labelled["blocks"] if b["type"] not in ("header_footer", "decoration", "image")
               for i in block_ids(b) if i in box and (_is_text(i) or b["type"] in FIGURES)]

    def inside(i: str) -> bool:
        y = (box[i][1] + box[i][3]) / 2
        return any(c[3] < y for c in content) and any(c[1] > y for c in content)
    few = {t["id"] for t in page["text"] if counts is not None and counts.get(_line_key(t), 0) < least}
    return [i for b in labelled["blocks"] if b["type"] == "header_footer" for i in block_ids(b)
            if i in text and not _BARE.fullmatch(text[i].strip()) and (i not in running or inside(i) or i in few)]


def footer_job(page: dict, labelled: dict, lone: list[str]) -> str:
    text = {t["id"]: t["text"] for t in page["text"]}
    w, h = page["width"], page["height"]
    box = _boxes(page)
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "", "BLOCKS:"]
    rows += [f"{k} | {_block_sample(b, text)}" for k, b in enumerate(labelled["blocks"])]
    rows += ["", "LINES (id | box | text):"] + [f"{i} | {_scale(box[i], w, h)} | {text[i]}" for i in lone]
    return "\n".join(rows)


def apply_footers(labelled: dict, page: dict, answer: dict | None, lone: list[str]) -> int:
    """Move the lone footer lines where the repair answer puts them; a line it doesn't answer for
    stays in its header_footer block. Returns how many moved."""
    blocks = labelled["blocks"]
    home = {i: k for k, b in enumerate(blocks) for i in block_ids(b) if i in lone}
    asked = set(lone)
    moves = {a.get("id"): a for a in (answer or {}).get("assign") or () if a.get("id") in asked}
    gone = set(moves)
    for b in blocks:
        if b["type"] == "header_footer":
            _drop(b, gone)
    new: dict[str, dict] = {}
    moved = 0
    for i in lone:
        a = moves.get(i)
        if a is None:
            continue
        k = a.get("block")
        if isinstance(k, int) and 0 <= k < len(blocks) and blocks[k]["type"] != "header_footer":
            blocks[k].setdefault("ids", []).append(i)
        elif isinstance(k, int) and 0 <= k < len(blocks):
            blocks[k]["ids"].append(i)                  # (it insists: back in its footer)
            continue
        else:
            t = a.get("new_type") or "footnote"
            if t == "header_footer":
                blocks[home[i]]["ids"].append(i)
                continue
            nb = new.setdefault(t, {"type": t, "ids": [], **({"level": 2} if t == "heading" else {})})
            nb["ids"].append(i)
        moved += 1
    if new:
        _insert(labelled, page, list(new.values()))
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
    return moved


def _diagram_lines(page: dict, b: dict) -> list[str]:
    """A diagram block's own text lines in its order (its nodes', then its other lines), its title not."""
    texts = {t["id"] for t in page.get("text") or ()}
    title = set(b.get("title_ids") or ())
    out: list[str] = []
    for node in b.get("nodes") or ():
        out += [i for i in (node.get("ids") if isinstance(node, dict) else node) or () if isinstance(i, str)]
    out += [i for i in b.get("ids") or () if isinstance(i, str)]
    return [i for i in dict.fromkeys(out) if i in texts and i not in title]


def parts_job(page: dict, labelled: dict) -> tuple[str, dict[int, list[str]]] | None:
    """The request text naming each diagram of the page (two text lines or more, read from the text
    layer) with its lines, and {block index: its lines}; None when the page has no such diagram."""
    w, h = page["width"], page["height"]
    texts = {t["id"]: t for t in page.get("text") or ()}
    diags = {j: got for j, b in enumerate(labelled.get("blocks") or ()) if b.get("type") == "diagram"
             and b.get("source") != "picture" for got in [_diagram_lines(page, b)] if len(got) >= 2}
    if not diags:
        return None
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt)."]
    for j, ids in diags.items():
        rows += ["", f"DIAGRAM {j} (id | box | text):"]
        rows += [f"{i} | {_scale(texts[i]['bbox'], w, h)} | {texts[i]['text']}" for i in ids]
    return "\n".join(rows), diags


def apply_parts(labelled: dict, answer: dict | None, diags: dict[int, list[str]]) -> int:
    """Each listed diagram's parts as the reading gives them (`parts`: label_ids and items, each
    item's ids), its own lines only, each once; a line the reading left out is a part of its own
    in its place. A diagram whose reading names under half of its lines keeps no parts (the page
    shows its nodes as they are). Returns the diagrams given parts."""
    done = 0
    for d in (answer or {}).get("diagrams") or ():
        j = d.get("diagram") if isinstance(d, dict) else None
        if j not in diags or labelled["blocks"][j].get("parts"):
            continue
        own = diags[j]
        used: set[str] = set()

        def keep(ids) -> list[str]:
            got = list(dict.fromkeys(i for i in ids or () if isinstance(i, str) and i in own and i not in used))
            used.update(got)
            return got
        parts = []
        for pt in d.get("parts") or ():
            if not isinstance(pt, dict):
                continue
            label = keep(pt.get("label_ids"))
            items = [got for it in pt.get("items") or () if isinstance(it, dict) for got in [keep(it.get("ids"))] if got]
            if label or items:
                parts.append({"label_ids": label, "items": [{"ids": x} for x in items]})
        if len(used) * 2 < len(own):
            continue
        for i in own:
            if i in used:
                continue
            # (a line left out: its own part, after the part holding the line before it)
            k = own.index(i)
            at = next((n + 1 for n in range(len(parts) - 1, -1, -1)
                       if any(x in own[:k] for x in parts[n]["label_ids"] + [y for it in parts[n]["items"] for y in it["ids"]])), 0)
            parts.insert(at, {"label_ids": [], "items": [{"ids": [i]}]})
            used.add(i)
        labelled["blocks"][j]["parts"] = parts
        done += 1
    return done


def pairing_faults(page: dict, labelled: dict) -> list[int]:
    """Chart blocks paired wrongly with their pictures: one with no picture or shape at all, or whose
    title lies away from its own picture (beyond the chart crop's margin) or nearer to another
    chart's picture than to its own."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    charts = [k for k, b in enumerate(blocks) if b["type"] == "chart" and b.get("source") != "picture"]
    if not charts:
        return []
    art = {k: _union([box[i] for i in block_ids(blocks[k]) if i in box and not _is_text(i)
                      and not (_framer(page, blocks[k], blocks))(box[i])]) for k in charts}
    m = CHART_MARGIN * min(page["width"], page["height"])
    # each chart's main picture (its largest), and its other pictures (legends, insets)
    def area(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    pics = {k: [i for i in block_ids(blocks[k]) if i in box and "-i" in i] for k in charts}
    main = {k: max(pics[k], key=lambda i: area(box[i])) if pics[k] else None for k in charts}
    bad = []
    for k in charts:
        if art[k] is None:
            bad.append(k)
            continue
        if main[k] and any(_gap(box[i], box[main[j]]) < _gap(box[i], box[main[k]])
                           for i in pics[k] if i != main[k] for j in charts if j != k and main[j]):
            bad.append(k)                       # (a legend nearer another chart's picture than its own)
            continue
        title = _union([box[i] for i in blocks[k].get("title_ids") or () if i in box])
        if title is None:
            continue
        mine = _gap(title, art[k])
        if mine > m or any(art[j] is not None and _gap(title, art[j]) < mine for j in charts if j != k):
            bad.append(k)
    return bad


def pair_by_position(page: dict, labelled: dict) -> int:
    """Charts paired with their pictures by where they are printed, in code, before any model call:
    each chart with a title line takes the main picture (each chart's largest) printed nearest
    under its title, overlapping it across by half the title's width, within the chart crop's
    margin. Kept only when every titled chart finds its own picture and the pairing faults drop
    (else the page stays as it was). Returns how many charts changed picture."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    charts = [k for k, b in enumerate(blocks) if b["type"] == "chart" and b.get("source") != "picture"]
    area = lambda i: (box[i][2] - box[i][0]) * (box[i][3] - box[i][1])  # noqa: E731
    main = {k: max((i for i in block_ids(blocks[k]) if "-i" in i and i in box), key=lambda i: (area(i), i), default=None)
            for k in charts}
    pics = [m for m in main.values() if m]
    titled = [k for k in charts if any(_is_text(i) and i in box for i in blocks[k].get("title_ids") or ())]
    if len(titled) < 2 or len(set(pics)) < len(titled):
        return 0
    m = CHART_MARGIN * min(page["width"], page["height"])
    want: dict[int, str] = {}
    for k in titled:
        t = _union([box[i] for i in blocks[k]["title_ids"] if i in box])
        under = [(box[p][1] - t.y1, p) for p in pics if box[p][1] >= t.y1 - t.height / 2 and box[p][1] - t.y1 <= m
                 and _overlap(t.x0, t.x1, box[p][0], box[p][2]) >= 0.5 * t.width]
        if not under:
            return 0
        want[k] = min(under)[1]
    if len(set(want.values())) < len(want) or all(want[k] == main[k] for k in want):
        return 0
    before = len(pairing_faults(page, labelled))
    keep = copy.deepcopy(labelled["blocks"])
    moving = {p for p in want.values()} | {main[k] for k in want if main[k]}
    for b in labelled["blocks"]:
        _drop(b, moving)
    for k, p in want.items():
        labelled["blocks"][k].setdefault("ids", []).append(p)
    left = [p for p in moving if p not in want.values()]           # (a main picture no title took: its chart keeps it)
    for p in left:
        k = next(k for k in charts if main[k] == p)
        labelled["blocks"][k]["ids"].append(p)
    if len(pairing_faults(page, labelled)) >= before:
        labelled["blocks"] = keep
        return 0
    return sum(1 for k in want if want[k] != main[k])


def pair_text(page: dict, labelled: dict, charts: list[int]) -> str:
    blocks = labelled["blocks"]
    text = {t["id"]: t for t in page["text"]}
    w, h = page["width"], page["height"]
    owner = _owner(blocks)
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "", "CHARTS (block | title now):"]
    for k in charts:
        b = blocks[k]
        rows.append(f"{k} | {b.get('title') or ' '.join(text[i]['text'] for i in b.get('title_ids') or () if i in text) or '(none)'}")
    rows += ["", "PICTURES AND SHAPES (id | box | what | in block):"]
    for kind in ("images", "drawings"):
        for p in page[kind]:
            if p.get("hidden") or p.get("plain"):
                continue
            o = owner.get(p["id"])
            if o is None or blocks[o]["type"] not in ("chart", "decoration", "image"):
                continue
            rows.append(f"{p['id']} | {_scale(p['bbox'], w, h)} | {_what(p)} | {o} {blocks[o]['type']}")
    rows += ["", "TEXT LINES THAT MAY BE TITLES (id | box | text | in block):"]
    for t in page["text"]:
        o = owner.get(t["id"])
        if o is not None and (blocks[o]["type"] == "chart" or blocks[o]["type"] in CLAIMABLE):
            rows.append(f"{t['id']} | {_scale(t['bbox'], w, h)} | {t['text']} | {o} {blocks[o]['type']}")
    return "\n".join(rows)


def apply_pairing(labelled: dict, page: dict, answer: dict | None, charts: list[int]) -> None:
    """Give each chart the title lines and pictures the pairing answer names, kept only when it
    leaves fewer pairing faults than before (else the page stays as it was: a repair never makes
    the pairing worse)."""
    before = len(pairing_faults(page, labelled))
    keep = copy.deepcopy(labelled["blocks"])
    _apply_pairing(labelled, page, answer, charts)
    if len(pairing_faults(page, labelled)) >= before:
        labelled["blocks"] = keep


def _apply_pairing(labelled: dict, page: dict, answer: dict | None, charts: list[int]) -> None:
    """Give each chart the title lines and pictures the pairing answer names (pictures only from
    charts, decoration or image blocks; lines only from charts' titles or plain text blocks)."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    used: set[str] = set()
    plan = []
    for a in (answer or {}).get("charts") or ():
        k = a.get("block")
        if k not in charts:
            continue
        pcs = [i for i in a.get("piece_ids") or () if i not in used and not _is_text(i) and i in owner
               and blocks[owner[i]]["type"] in ("chart", "decoration", "image")]
        tit = [i for i in a.get("title_ids") or () if i not in used and _is_text(i) and i in owner
               and (i in (blocks[owner[i]].get("title_ids") or ()) or blocks[owner[i]]["type"] in CLAIMABLE)
               and i not in (labelled.get("title_ids") or ())]
        used |= set(pcs) | set(tit)
        plan.append((k, pcs, tit))
    if not plan:
        return
    for b in blocks:
        _drop(b, used)
    for k, pcs, tit in plan:
        blocks[k]["ids"] = list(blocks[k].get("ids") or []) + pcs
        blocks[k]["title_ids"] = tit + list(blocks[k].get("title_ids") or [])
    labelled["blocks"] = [b for b in blocks if _kept(b) or b["type"] == "chart"]


CAPTION_SCHEMA = _obj({"images": _arr(_obj({"block": _INT, "caption_ids": _IDS}))})
CAPTION_PROMPT = """You labelled the pieces of ONE page of a PDF. Some captions sit by another picture than the one they were given to. Look at the page picture and pair each caption with its picture BY POSITION: a caption belongs to the picture it touches or sits directly under or beside (the nearest picture edge, in the same column or row), never a picture in another row, column or panel. For EACH listed picture block give its caption_ids (from the listed caption lines; [] if it has none). Use each caption line at most once."""


def caption_faults(page: dict, labelled: dict) -> list[int]:
    """Picture blocks whose caption lies away from them or nearer another picture (caption_check)."""
    return [k for k, b in enumerate(labelled["blocks"]) if b["type"] == "image" and b.get("caption_ids")
            and b.get("source") != "picture" and not caption_check(page, b, labelled["blocks"])["ok"]]


def caption_text(page: dict, labelled: dict, only: set[str] | None = None) -> tuple[str, list[int], set[str]]:
    blocks = labelled["blocks"]
    w, h = page["width"], page["height"]
    box = _boxes(page)
    text = {t["id"]: t["text"] for t in page["text"]}
    pics = [k for k, b in enumerate(blocks) if b["type"] == "image" and b.get("source") != "picture"]
    caps = [i for k in pics for i in blocks[k].get("caption_ids") or () if only is None or i in only]
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
            "PICTURE BLOCKS (block | pictures' box):"]
    for k in pics:
        r = _union([box[i] for i in blocks[k]["ids"] if i in box])
        if r is not None:
            rows.append(f"{k} | {_scale(r, w, h)}")
    rows += ["", "CAPTION LINES (id | box | text):"] + [f"{i} | {_scale(box[i], w, h)} | {text[i]}" for i in caps if i in text]
    return "\n".join(rows), pics, set(caps)


def apply_captions(labelled: dict, answer: dict | None, pics: list[int], caps: set[str]) -> None:
    """Give each picture block the caption lines the answer pairs it with (only lines that were
    captions already: a line no picture takes stays with the picture it had)."""
    blocks = labelled["blocks"]
    new: dict[int, list[str]] = {}
    used: set[str] = set()
    for a in (answer or {}).get("images") or ():
        k = a.get("block")
        if k in pics:
            got = [i for i in a.get("caption_ids") or () if i in caps and i not in used]
            used |= set(got)
            new[k] = got
    if not used:
        return
    for k in pics:
        keep = [i for i in blocks[k].get("caption_ids") or () if i not in used]
        blocks[k]["caption_ids"] = new.get(k, []) + keep



# ---------------------------------------------------------------------------------------------
# captions paired with their pictures by position (code); only the ambiguous ones go to the model

CLEAR = 0.5                 # a picture is clearly a caption's own when it is nearer than this share of the next one's gap
CAPTION_SIDE_PAGE = 3       # a page sets its captions under its pictures when this many of its clear captions do...
CAPTION_SIDE_SHARE = 0.8    # ...and they are at least this share of its clear captions


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def caption_units(page: dict, lines: list[str]) -> list[list[str]]:
    """Caption lines in units: lines set one under the other in one column (a gap under one line
    height, overlapping across) are one caption."""
    box = _boxes(page)
    lines = sorted((i for i in lines if i in box), key=lambda i: (box[i][1], box[i][0]))
    units: list[list[str]] = []
    for i in lines:
        b = box[i]
        h = b[3] - b[1]
        for u in units:
            last = box[u[-1]]
            if 0 <= b[1] - last[3] <= max(h, last[3] - last[1]) and \
                    _overlap(b[0], b[2], last[0], last[2]) >= 0.5 * min(b[2] - b[0], last[2] - last[0]):
                u.append(i)
                break
        else:
            units.append([i])
    return units


def caption_candidates(page: dict, unit: list[str], pictures: dict, ways: dict | None = None) -> list[tuple[float, int]]:
    """(gap, picture block) for each picture block a caption unit sits directly under, over, beside or
    on (any one of its pictures), in the same column or row, within the chart crop's margin; nearest
    first. `pictures`: {piece id or block: (block, box)}. `ways`, when given, gets each block's
    side: "under" (the caption under the picture), "over", "beside" or "on"."""
    box = _boxes(page)
    u = _union([box[i] for i in unit])
    m = CHART_MARGIN * min(page["width"], page["height"])
    best: dict[int, float] = {}
    for k, r in pictures.values():
        across = _overlap(u.x0, u.x1, r.x0, r.x1) >= 0.5 * min(u.width, r.width)
        down = _overlap(u.y0, u.y1, r.y0, r.y1) >= 0.5 * min(u.height, r.height)
        if _inside(list(u), r):
            gap, way = 0.0, "on"
        elif across and u.y0 >= r.y1 - u.height / 2:
            gap, way = max(0.0, u.y0 - r.y1), "under"      # under it
        elif across and u.y1 <= r.y0 + u.height / 2:
            gap, way = max(0.0, r.y0 - u.y1), "over"       # over it
        elif down:
            gap, way = max(0.0, u.x0 - r.x1, r.x0 - u.x1), "beside"   # beside it
        else:
            continue
        if gap <= m and gap < best.get(k, float("inf")):
            best[k] = gap
            if ways is not None:
                ways[k] = way
    return sorted((g, k) for k, g in best.items())


def pair_captions(page: dict, labelled: dict, by_side: bool = False,
                  stranded: bool = False) -> tuple[list[list[str]], set[str]]:
    """Give every caption line of the page's picture blocks to the picture it sits by (caption_candidates):
    when one picture is clearly nearest, code pairs them; when none is, the line stays where the
    labels put it; when two stand about as near, the unit is ambiguous (by_side: unless it stands
    as near the picture over it as one under it, on a page whose clear captions sit under their
    pictures (CAPTION_SIDE_PAGE of them, CAPTION_SIDE_SHARE of all): the picture over it).
    `stranded`: only a unit that sits by none of its own block's pictures moves (one the labels
    gave to a picture away from it), and only to a picture with no caption of its own; a unit by
    its own block stays, wherever another stands, unless it sits only over its own picture and
    under a picture with no caption, on a page whose captions sit under their pictures (by_side).
    Returns (the ambiguous units, for the caption call; the lines code paired)."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    pics = [k for k, b in enumerate(blocks) if b["type"] == "image" and b.get("source") != "picture"]
    # (each picture on its own: a block of several pictures set apart is near a caption by its nearest one)
    pictures = {i: (k, pymupdf.Rect(box[i])) for k in pics for i in blocks[k].get("ids") or () if i in box and not _is_text(i)}
    lines = [i for k in pics for i in blocks[k].get("caption_ids") or () if _is_text(i)]
    if not lines or len({k for k, _r in pictures.values()}) < 2:
        return [], set()
    home = {i: k for k in pics for i in blocks[k].get("caption_ids") or ()}
    # (stranded: a unit goes only to a picture with no caption of its own)
    taken = {k for k in pics if blocks[k].get("caption_ids")} if stranded else set()
    want: dict[str, int] = {}
    unclear, sides, overs, reach, merge = [], [], [], [], []
    for unit in caption_units(page, lines):
        ways: dict[int, str] = {}
        got = caption_candidates(page, unit, pictures, ways)
        if not got:
            continue
        stays = stranded and any(k == home.get(unit[0]) for _g, k in got)
        if stays and ways.get(home.get(unit[0])) == "over":
            overs.append((unit, got, ways))       # (by its own picture only from above it)
        if stays and ways.get(home.get(unit[0])) == "under":
            # (how far under its own picture the labels set a caption: a row's captions set level,
            # under a row of pictures, by the next row's)
            reach.append(min(g for g, k in got if k == home.get(unit[0])))
        if len(got) == 1 or got[0][0] < CLEAR * got[1][0]:
            if not stays and got[0][1] not in taken:
                for i in unit:
                    want[i] = got[0][1]
            sides.append(ways[got[0][1]])
            if ways[got[0][1]] == "under":
                reach.append(got[0][0])           # (how far under their pictures the page sets captions)
        elif not stays:
            unclear.append((unit, got, ways))
    # (a caption about as near a picture over it as one under it, on a page whose captions clearly
    # sit under their pictures: the picture over it, as the page sets its captions)
    under = sum(1 for w in sides if w == "under")
    left = []
    for unit, got, ways in unclear:
        near = [k for g, k in got if g < got[0][0] / CLEAR] if got[0][0] > 0 else [got[0][1]]
        ups = [k for k in near if ways.get(k) == "under"]
        if by_side and under >= CAPTION_SIDE_PAGE and under >= CAPTION_SIDE_SHARE * len(sides) and len(ups) == 1 and \
                all(ways.get(k) == "over" for k in near if k not in ups) and ups[0] not in taken:
            for i in unit:
                want[i] = ups[0]
        elif stranded and by_side and under >= CAPTION_SIDE_PAGE and under >= CAPTION_SIDE_SHARE * len(sides) \
                and len(ups) >= 2 and all(ways.get(k) == "over" for k in near if k not in ups) \
                and not set(ups) & taken and _side_by_side(blocks, ups, box):
            # (a caption under pictures set touching side by side, none captioned: one picture, its own)
            for i in unit:
                want[i] = min(ups)
            merge.append(sorted(ups))
        else:
            left.append(unit)
    unclear = left
    # (on such a page, a caption set over its own picture and under a picture with no caption of
    # its own is that picture's: "Inaugural UNDP-ICC Award" under its plaque, over the next row's globe)
    if by_side and under >= CAPTION_SIDE_PAGE and under >= CAPTION_SIDE_SHARE * len(sides):
        far = 2 * max(reach, default=0.0)       # (as far as twice the page's own captions sit under theirs)
        for unit, _got, _ways in overs:
            u = _union([box[i] for i in unit])
            over = sorted((u.y0 - r.y1, k) for k, r in pictures.values()
                          if k not in taken and _overlap(u.x0, u.x1, r.x0, r.x1) >= 0.5 * min(u.width, r.width)
                          and r.y1 - u.height / 2 <= u.y0 <= r.y1 + far)
            if over:
                for i in unit:
                    want[i] = over[0][1]
    moves = {i: k for i, k in want.items() if home.get(i) != k}
    if moves:
        for k in pics:
            blocks[k]["caption_ids"] = [i for i in blocks[k].get("caption_ids") or () if i not in moves]
        for i, k in sorted(moves.items(), key=lambda x: (box[x[0]][1], box[x[0]][0])):
            blocks[k].setdefault("caption_ids", []).append(i)
        for k in pics:
            blocks[k]["caption_ids"] = sorted(blocks[k]["caption_ids"], key=lambda i: (box[i][1], box[i][0]) if i in box else (0, 0))
    gone = []
    for ks in merge:
        for k in ks[1:]:
            blocks[ks[0]]["ids"] = list(blocks[ks[0]].get("ids") or ()) + list(blocks[k].get("ids") or ())
            gone.append(id(blocks[k]))
    if gone:
        blocks[:] = [b for b in blocks if id(b) not in gone]
    return unclear, set(want)


CAPTIONED_PANELS = ("chart", "table", "diagram", "image")   # what a page may caption from below


def _caption_sides(page: dict, p: dict, box: dict) -> tuple[int, int]:
    """(under, over): how many of a panel's own title and caption units stand under the rest of it,
    and how many over it (a unit printed on one of its pieces, a title inside its frame, is neither)."""
    caps = [i for i in list(p.get("title_ids") or ()) + list(p.get("caption_ids") or ()) if i in box and _is_text(i)]
    rest = [box[i] for i in block_ids(p) if i in box and i not in caps]
    if not caps or not rest:
        return 0, 0
    r = _union(rest)
    under = over = 0
    for unit in caption_units(page, caps):
        u = _union([box[i] for i in unit])
        if any(_inside(list(u), pymupdf.Rect(b)) for b in rest):
            continue
        if u.y0 >= r.y1 - u.height / 2:
            under += 1
        elif u.y1 <= r.y0 + u.height / 2:
            over += 1
    return under, over


def _captions_by_side(page: dict, panels: list[dict]) -> tuple[int, int]:
    """(under, over): how many of the panels' own title and caption units stand under the rest of
    their panel, and how many over it (_caption_sides)."""
    box = _boxes(page)
    sides = [_caption_sides(page, p, box) for p in panels]
    return sum(u for u, _o in sides), sum(o for _u, o in sides)


def headings_under_panels(page: dict, labelled: dict) -> int:
    """On a page that sets its panels' captions under them, a heading printed right under a panel (a
    chart, table, diagram or picture) is that panel's caption, not the title of what is read after it:
    it becomes a caption block read right after the panel (after the last of them, when it is printed
    under two side by side).

    A heading stands under a panel when one of the panel's own pieces (not its title or caption lines)
    is printed over it, across at least a quarter of the narrower of the two (a caption shared by two
    panels side by side reaches into each), its foot at most two of the heading's lines above the
    heading's top (or reaching down into it by at most one line), the panels over it standing over its
    middle, and the heading within their width (by a line at most: a section's bar reaching out past
    them heads what is under it). A panel whose own caption already stands under it takes none: a
    heading under that is the next part's. It is a clear caption when nothing is
    printed under it within its width but the page's notes and furniture; it is a caption too when what is printed
    first under it is another panel's piece, further from it than the panel over it (the next row's
    panel, itself captioned from below). The page sets its captions under its panels when
    CAPTION_SIDE_PAGE of its captions (the clear ones, and the panels' own titles and captions under
    them) are, and at least CAPTION_SIDE_SHARE of those set under or over their panels. Returns how
    many headings became captions."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    panels = [b for b in blocks if b["type"] in CAPTIONED_PANELS and b.get("source") != "picture"]
    if not panels:
        return 0
    owner = {i: k for k, b in enumerate(blocks) for i in block_ids(b)}
    is_panel = {id(b) for b in panels}
    furniture = {i for b in blocks if b["type"] in STAY_PUT for i in block_ids(b)}
    notes = {i for b in blocks if b["type"] in ("footnote", "note") for i in block_ids(b)}

    # (a panel is its own pieces, not its title or caption lines; one whose own caption already stands
    # under it takes no heading for a caption: what is printed under that caption is no longer its own)
    body = {id(p): [i for i in block_ids(p) if i in box
                    and i not in set(p.get("title_ids") or ()) | set(p.get("caption_ids") or ())] for p in panels}
    captioned = {id(p) for p in panels if _caption_sides(page, p, box)[0]}

    def across(a, b) -> bool:                     # (a caption shared by two panels reaches into each)
        return _overlap(a[0], a[2], b[0], b[2]) >= 0.25 * min(a[2] - a[0], b[2] - b[0])
    found: list[tuple[dict, list[dict], bool]] = []          # (heading, the panels over it, clear)
    for h in blocks:
        own = [i for i in block_ids(h) if i in box and _is_text(i)]
        if h["type"] != "heading" or not own or set(block_ids(h)) & title:
            continue
        u = list(_union([box[i] for i in own]))
        line = max(box[i][3] - box[i][1] for i in own)
        over, reach, span = [], [], []
        for p in panels:
            if id(p) in captioned:
                continue
            near = [i for i in body[id(p)] if i not in own and across(box[i], u)
                    and box[i][1] < u[1] and -line <= u[1] - box[i][3] <= 2 * line]
            if near:
                over.append((min(u[1] - box[i][3] for i in near), p))
                reach += [box[i] for i in near]
                span += [box[i] for i in body[id(p)]]
        # (the panels over it stand over its middle: it is no caption set beside them)
        if not over or not min(b[0] for b in reach) <= (u[0] + u[2]) / 2 <= max(b[2] for b in reach):
            continue
        # (and it stands within their width: a heading reaching out past them heads what is under it)
        if u[0] < min(b[0] for b in span) - line or u[2] > max(b[2] for b in span) + line:
            continue
        under = sorted((box[i][1] - u[3], i) for i in box if i not in own and i not in furniture
                       and box[i][1] >= u[3] - 0.5 * line and _overlap(box[i][0], box[i][2], u[0], u[2]) > 0)
        if all(i in notes for _g, i in under):
            found.append((h, [p for _g, p in over], True))
        elif under[0][1] in owner and id(blocks[owner[under[0][1]]]) in is_panel and under[0][0] > min(g for g, _p in over):
            found.append((h, [p for _g, p in over], False))
    if not found:
        return 0
    under, over = _captions_by_side(page, panels)
    under += sum(1 for _h, _ps, clear in found if clear)
    if under < CAPTION_SIDE_PAGE or under < CAPTION_SIDE_SHARE * (under + over):
        return 0
    made: dict[int, int] = {}                     # (a panel: how many captions now follow it)
    for h, ps, _clear in sorted(found, key=lambda f: min(box[i][1] for i in block_ids(f[0]) if i in box)):
        blocks.remove(h)
        last = max(ps, key=lambda p: next(k for k, b in enumerate(blocks) if b is p))
        k = next(k for k, b in enumerate(blocks) if b is last) + 1 + made.get(id(last), 0)
        blocks.insert(k, {"type": "caption", "ids": list(h.get("ids") or ())})
        made[id(last)] = made.get(id(last), 0) + 1
    return len(found)


def _side_by_side(blocks: list[dict], ks: list[int], box: dict) -> bool:
    """Picture blocks set touching side by side on one row: each the next one's neighbour, their
    heights overlapping by half the smaller, no gap between them wider than a tenth of the narrower."""
    rs = sorted((r for r in (_union([box[i] for i in blocks[k].get("ids") or () if i in box and not _is_text(i)])
                             for k in ks) if r is not None), key=lambda r: r.x0)
    if len(rs) != len(ks):
        return False
    return all(_overlap(a.y0, a.y1, b.y0, b.y1) >= 0.5 * min(a.height, b.height)
               and b.x0 - a.x1 <= 0.1 * min(a.width, b.width) for a, b in zip(rs, rs[1:]))


def captions_paired_again(page: dict, labelled: dict) -> int:
    """After the post-steps that make, cut or move picture blocks (a panel's photos out of the
    decoration, pictures cut at their captions), each caption line that sits by none of its own
    block's pictures goes again to the picture it clearly sits by, when that picture has no
    caption of its own (pair_captions, stranded: code only, the nearest picture clearly nearer
    than any other); any other line stays where it is. Returns how many lines moved."""
    before = {i: k for k, b in enumerate(labelled["blocks"]) if b["type"] == "image" for i in b.get("caption_ids") or ()}
    pair_captions(page, labelled, by_side=True, stranded=True)
    after = {i: k for k, b in enumerate(labelled["blocks"]) if b["type"] == "image" for i in b.get("caption_ids") or ()}
    return sum(1 for i, k in after.items() if before.get(i) != k)


def apply_title(labelled: dict, page: dict, answer: dict, running: list[str]) -> None:
    """A page whose title was a running header: the running line becomes header_footer, and the
    page's own title is the lines the answer names ("" when no new topic starts on the page)."""
    text = {t["id"]: t["text"] for t in page["text"]}
    own = [i for i in answer.get("title_ids") or () if i in text and i not in running]
    blocks = labelled["blocks"]
    gone = set(running)
    for b in blocks:
        _drop(b, gone)
    foot = next((b for b in blocks if b["type"] == "header_footer"), None)
    if foot is None:
        blocks.insert(0, {"type": "header_footer", "ids": []})
        foot = blocks[0]
    foot["ids"] = list(running) + foot["ids"]
    labelled["title_ids"] = own
    labelled["page_title"] = " ".join(text[i] for i in own)
    for b in blocks:                              # (its own title's heading is the page's top heading)
        if b["type"] == "heading" and own and set(own) & set(b["ids"]):
            b["level"] = 1
    labelled["blocks"] = [b for b in blocks if _kept(b)]



# ---------------------------------------------------------------------------------------------
# stability: graphic groups found by code, two independent readings of a page's figures, a tie-break

SECOND_MARK = "\n(READING B: a second, independent reading of the same page.)"
TIE_SCHEMA = _obj({"reason": _STR, "choice": _one_of(["A", "B"])})
TIE_PROMPT = """Two independent readings of ONE page of a PDF disagree on the page's title or on its figures (charts, diagrams, tables): how many there are, their titles, or which pictures and shapes each one holds. Both readings are listed below: each figure with its title, its box and its pictures and shapes (ids with boxes, x0,y0,x1,y1 on a 0-1000 scale of the page's width and height). Look at the page picture and decide which reading is right, BY POSITION:
- each chart is a figure of its own: its pictures or shapes sit directly under or beside its own title, in the same column. Charts printed apart (each with its own title, legend or categories) are never one figure, and one chart is never cut into two;
- every picture of bars, lines, slices, axes or plotted numbers is part of a figure, never left in no figure;
- the page's title is the main heading of this page's content as printed, not a running header repeated on every page and not a label on a picture; a page that only carries on the previous page's topic (a table or text continued, a heading marked "contd.") continues it.
reason: a few words. choice: A or B."""
CHART_TIE_PROMPT = """Two independent readings of the chart area below disagree on how many charts it holds, their titles, or which pictures and shapes draw each one. The area's text lines, pictures and shapes are listed with ids and boxes (x0,y0,x1,y1 on a 0-1000 scale of the picture), then both readings. Look at the picture and decide which reading is right, BY POSITION: each chart's pictures and shapes sit directly under or beside its own title; charts printed apart (each with its own title, legend or categories) are separate charts; one chart is never cut in two; a picture of bars, lines or plotted numbers belongs to a chart. reason: a few words. choice: A or B."""
CLUSTER_SCHEMA = _obj({"groups": _arr(_obj({"group": _INT, "block": _INT, "chart_kind": _one_of(CHART_KINDS),
                                            "title_ids": _IDS}))})
CLUSTER_PROMPT = """You labelled the pieces of ONE page of a PDF into blocks (listed below by index, type and a sample of their text). Our code found the GROUPS of pictures and shapes listed below: pictures and shapes that touch one another, with numbers or labels printed by them, the way a chart is drawn. Each group, or part of it, was put in decoration or in no block. Look at the page picture and, for EACH group, say where its listed pieces belong, BY POSITION: block = the index of the chart, diagram or table they are part of (the one whose title and other parts they sit with); -1 when they draw a chart of their own (then chart_kind, and title_ids: that chart's own title lines, printed right above or beside it, from the listed lines; [] if its title is only in the picture); -2 when they really carry no content (a backdrop behind text, a frame, a photo, a pattern). chart_kind is read only with -1. Answer for every group, once each."""
BACKGROUND = 0.5            # a picture or shape covering this share of the page is its background (in no group)
NUMBERISH = 24              # a text line this short with a digit in it may print a value, a tick or a category


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().split())


def spacing(page: dict) -> float:
    """The page's own spacing: the median type size of its text lines (1% of its shorter side when
    it has no text)."""
    sizes = sorted(float(t.get("size") or 0) for t in page["text"] if t.get("size"))
    return sizes[len(sizes) // 2] if sizes else 0.01 * min(page["width"], page["height"])


def graphic_clusters(page: dict) -> list[dict]:
    """The page's visible pictures and drawn shapes in groups: pieces that touch or nearly touch (a
    gap no wider than the page's own spacing) are one group; a background (a picture or shape
    covering half the page or more) joins none. Each group: id (g1, g2... from the top of the
    page), ids, box, and chart_like: it holds a picture or a shape of several paths, with two or
    more short lines holding a digit (values, ticks, categories) inside it or by it."""
    area = max(page["width"] * page["height"], 1.0)
    items = [p for p in page["images"] if not p.get("hidden") and not p.get("plain")] + list(page["drawings"])
    items = [p for p in items if (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]) < BACKGROUND * area]
    if not items:
        return []
    gap = spacing(page)
    parent = list(range(len(items)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            if _gap(items[a]["bbox"], items[b]["bbox"]) <= gap:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[dict]] = {}
    for k, p in enumerate(items):
        groups.setdefault(find(k), []).append(p)
    out = []
    for members in groups.values():
        r = _union([p["bbox"] for p in members])
        near = [t for t in page["text"] if len(t["text"].strip()) <= NUMBERISH and _number(t["text"])
                and _gap(t["bbox"], r) <= gap]
        drawn = any("pixels" in p or (p.get("paths") or 0) >= 3 for p in members)
        out.append({"ids": [p["id"] for p in members], "box": r, "chart_like": drawn and len(near) >= 2})
    out.sort(key=lambda c: (round(c["box"].y0), round(c["box"].x0)))
    for k, c in enumerate(out, 1):
        c["id"] = f"g{k}"
    return out


def _encloses_text(page: dict, b, held: set[str]) -> bool:
    """A box that encloses running text of the given blocks (a frame, a panel, a backdrop behind
    words), not only short lines with a digit (values printed on a chart's picture)."""
    return any(_inside(t["bbox"], pymupdf.Rect(b)) for t in page["text"] if t["id"] in held
               and not (len(t["text"].strip()) <= NUMBERISH and _number(t["text"])))


def cluster_faults(page: dict, labelled: dict) -> list[dict]:
    """Chart-like groups of pictures and shapes (graphic_clusters) that the labels leave out of
    every figure: a whole group in decoration or in no block, or a picture of a group whose other
    pieces are a figure's, itself in decoration or in no block. A piece that frames or backs the
    text of non-figure blocks is no part of it. Each fault: the group and its loose pieces."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    held = {i for b in blocks if b["type"] not in FIGURES for i in block_ids(b) if _is_text(i)}
    box = _boxes(page)
    out = []
    for c in graphic_clusters(page):
        if not c["chart_like"]:
            continue
        types = {i: (blocks[owner[i]]["type"] if i in owner else None) for i in c["ids"]}
        loose = [i for i in c["ids"] if types[i] in (None, "decoration", "unassigned")
                 and not _encloses_text(page, box[i], held)]
        in_fig = [i for i in c["ids"] if types[i] in FIGURES]
        if in_fig:
            loose = [i for i in loose if "-i" in i]          # (a picture beside a figure's own pieces)
        elif any(types[i] not in (None, "decoration", "unassigned") for i in c["ids"]):
            loose = []                                         # (a group held by an image or text block)
        if loose:
            out.append({**c, "loose": loose})
    return out


def cluster_text(page: dict, labelled: dict, faults: list[dict]) -> str:
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    w, h = page["width"], page["height"]
    text = {t["id"]: t["text"] for t in page["text"]}
    by_id = {p["id"]: p for kind in ("text", "images", "drawings") for p in page[kind]}
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "", "BLOCKS:"]
    rows += [f"{k} | {_block_sample(b, text)}" for k, b in enumerate(blocks)]
    rows += ["", "GROUPS (group | box | its pieces: id box what, now in block):"]
    for n, f in enumerate(faults):
        parts = "; ".join(f"{i} {_scale(by_id[i]['bbox'], w, h)} {_what(by_id[i])}, in "
                          f"{(str(owner[i]) + ' ' + blocks[owner[i]]['type']) if i in owner else 'no block'}" for i in f["loose"])
        rows.append(f"{n} | {_scale(f['box'], w, h)} | {parts}")
    title = set(labelled.get("title_ids") or ())
    rows += ["", "LINES THAT MAY BE A NEW CHART'S TITLE (id | box | text):"]
    for f in faults:
        r = f["box"]
        for t in page["text"]:
            if t["id"] in title or t["id"] not in owner or blocks[owner[t["id"]]]["type"] not in CLAIMABLE:
                continue
            if _gap(t["bbox"], r) <= 3 * spacing(page):
                rows.append(f"{t['id']} | {_scale(t['bbox'], w, h)} | {t['text']}")
    return "\n".join(dict.fromkeys(rows))


def apply_clusters(labelled: dict, page: dict, answer: dict | None, faults: list[dict]) -> int:
    """Put each group's loose pieces where the answer says: into a figure block, or a new chart block
    of their own (with its title lines, taken from plain text blocks), or leave them (-2). Returns
    how many groups moved."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    title = set(labelled.get("title_ids") or ())
    moved = 0
    new = []
    for a in (answer or {}).get("groups") or ():
        n, k = a.get("group"), a.get("block")
        if not isinstance(n, int) or not 0 <= n < len(faults) or faults[n].get("done") or not isinstance(k, int):
            continue
        faults[n]["done"] = True
        loose = set(faults[n]["loose"])
        if 0 <= k < len(blocks) and blocks[k]["type"] in FIGURES:
            for b in blocks:
                _drop(b, loose)
            blocks[k].setdefault("ids", []).extend(i for i in faults[n]["loose"])
            moved += 1
        elif k == -1:
            tit = [i for i in a.get("title_ids") or () if _is_text(i) and i in owner and i not in title
                   and blocks[owner[i]]["type"] in CLAIMABLE]
            for b in blocks:
                _drop(b, loose | set(tit))
            new.append({"type": "chart", "chart_kind": a.get("chart_kind") or "other_chart", "title_ids": tit,
                        "ids": list(faults[n]["loose"]), "from_group": True})
            moved += 1
    if new:
        _insert(labelled, page, new)
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b) or b["type"] == "chart"]
    return moved


def backdrops_out(page: dict, labelled: dict) -> list[str]:
    """A picture in a chart block that also holds drawn shapes (its bars), where the picture backs
    running text of the page's other blocks (a tile's or panel's background photo), is decoration:
    it never draws that chart. Returns the pictures moved."""
    blocks = labelled["blocks"]
    held = {i for b in blocks if b["type"] not in FIGURES for i in block_ids(b) if _is_text(i)}
    box = _boxes(page)
    gone = []
    for b in blocks:
        if b["type"] != "chart" or not any("-d" in i for i in block_ids(b)):
            continue
        gone += [i for i in block_ids(b) if "-i" in i and i in box and _encloses_text(page, box[i], held)]
    if gone:
        for b in blocks:
            _drop(b, set(gone))
        deco = next((b for b in blocks if b["type"] == "decoration"), None)
        if deco is None:
            blocks.append({"type": "decoration", "ids": []})
            deco = blocks[-1]
        deco["ids"] += gone
        labelled["blocks"] = [b for b in blocks if _kept(b) or b["type"] == "chart"]
    return gone


def value_marks(page: dict, labelled: dict) -> list[str]:
    """A small picture or shape (an arrow or triangle) printed right beside a line holding a number,
    on its row, that was put in decoration, in no block, or in a chart printed away from it (apart
    from all the chart's other pieces): it is part of that value (a fall or a rise), so it joins the
    line's block (in KPI tiles, that tile's value). Returns the marks moved."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    lines = [t for t in page["text"] if _number(t["text"]) and t["id"] in owner
             and blocks[owner[t["id"]]]["type"] not in ("decoration", "header_footer", "unassigned")]
    moved = []
    box = _boxes(page)
    gap = spacing(page)

    def stray(i: str) -> bool:                    # (a chart's piece printed away from all its other pieces)
        b = blocks[owner[i]]
        if b["type"] != "chart":
            return False
        rest = [box[j] for j in block_ids(b) if j != i and not _is_text(j) and j in box]
        return bool(rest) and all(_gap(box[i], r) > gap for r in rest)
    for p in [im for im in page["images"] if not im.get("hidden") and not im.get("plain")] + list(page["drawings"]):
        if owner.get(p["id"]) is not None and blocks[owner[p["id"]]]["type"] not in ("decoration", "unassigned") \
                and not stray(p["id"]):
            continue
        b = p["bbox"]
        for t in lines:
            tb = t["bbox"]
            hgt = max(tb[3] - tb[1], 1.0)
            small = (b[2] - b[0]) <= 2 * hgt and (b[3] - b[1]) <= 2 * hgt
            on_row = tb[1] <= (b[1] + b[3]) / 2 <= tb[3]
            if small and on_row and _gap(b, tb) <= hgt:
                k = owner[t["id"]]
                if p["id"] in owner:
                    _drop(blocks[owner[p["id"]]], {p["id"]})
                tile = next((tl for tl in blocks[k].get("tiles") or () if t["id"] in (tl.get("value_ids") or [])
                             or t["id"] in (tl.get("label_ids") or [])), None)
                if tile is not None:
                    tile["value_ids"] = list(tile.get("value_ids") or []) + [p["id"]]
                else:
                    blocks[k].setdefault("ids", []).append(p["id"])
                moved.append(p["id"])
                break
    if moved:
        labelled["blocks"] = [b for b in blocks if _kept(b) or b["type"] == "chart"]
    return moved


ROW_TEXT = ("paragraph", "label", "caption", "quote", "note")


def logo_rows(page: dict, labelled: dict) -> int:
    """A logo with no caption set at the left of a row of text (an award's or a partner's logo, then
    its sentence) comes right before that row's text in reading order: the text block beside it on
    its row (overlapping half the smaller height, to its right, clearly the nearest), which no
    other picture stands beside. Text never moves, only the picture.
    Returns how many pictures moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)

    def area(b: dict, text: bool):
        return _union([box[i] for i in block_ids(b) if i in box and _is_text(i) == text])
    pics = [b for b in blocks if b["type"] == "image" and b.get("image_kind") == "logo" and not b.get("caption_ids")
            and b.get("source") != "picture"]
    texts = [b for b in blocks if b["type"] in ROW_TEXT]
    beside: dict[int, list[int]] = {}
    for p_ in pics:
        r = area(p_, False)
        if r is None:
            continue
        got = []
        for t_ in texts:
            t = area(t_, True)
            if t is None or t.x0 < r.x1 - 0.25 * r.width:
                continue
            if _overlap(r.y0, r.y1, t.y0, t.y1) >= 0.5 * min(r.height, t.height):
                got.append((max(0.0, t.x0 - r.x1), id(t_)))
        if len(got) == 1 or (len(got) > 1 and sorted(got)[0][0] < CLEAR * sorted(got)[1][0]):
            beside.setdefault(sorted(got)[0][1], []).append(id(p_))
    moved = 0
    for tid, ps in beside.items():
        if len(ps) != 1:
            continue
        p_ = next(b for b in labelled["blocks"] if id(b) == ps[0])
        rest = [b for b in labelled["blocks"] if b is not p_]
        at = next(k for k, b in enumerate(rest) if id(b) == tid)
        new = rest[:at] + [p_] + rest[at:]
        if new != labelled["blocks"] or [id(b) for b in new] != [id(b) for b in labelled["blocks"]]:
            moved += [id(b) for b in new] != [id(b) for b in labelled["blocks"]]
            labelled["blocks"][:] = new
    return moved


MAIN_GAP = 3.0              # a chart picture is a plot when it is this many times larger than every smaller one


def _same_chart(a: dict, b: dict) -> bool:
    """Two chart blocks that read the same data: the same series and the same points (category,
    series, value), at least one of them printed (one chart found twice, from two areas)."""
    pa = [(p.get("label"), p.get("series"), p.get("value")) for p in a.get("points") or ()]
    pb = [(p.get("label"), p.get("series"), p.get("value")) for p in b.get("points") or ()]
    return bool(pa) and pa == pb and list(a.get("series") or []) == list(b.get("series") or [])


def regroup_charts(page: dict, labelled: dict) -> dict | None:
    """By position, after the charts' readings. (1) A chart found twice (two blocks reading the same
    data) is one block. (2) On a page of several charts drawn as pictures and shapes, when as many
    pieces stand out as plots (each MAIN_GAP times larger than every smaller piece) as there are
    charts: each chart keeps the one plot it alone holds; the plots left go to the charts left by
    where their own text lines are printed (nearest); every smaller piece (a legend, a label
    picture, a swatch) goes to the chart of the plot it touches or stands nearest to. Text lines
    and points never move. Returns what was done, or None."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    done: dict = {}
    charts = [b for b in blocks if b["type"] == "chart" and b.get("source") != "picture"]
    merged = 0
    for b in list(charts):
        twin = next((o for o in charts if o is not b and _same_chart(o, b) and charts.index(o) < charts.index(b)), None)
        if twin is None:
            continue
        keep, gone = (twin, b) if (twin.get("title") or twin.get("title_ids") or not (b.get("title") or b.get("title_ids"))) else (b, twin)
        values = {p.get("value_id") for p in keep.get("points") or () if p.get("value_id")}
        extra = [i for i in block_ids(gone) if i not in set(block_ids(keep)) and i not in values]
        keep["title_ids"] = list(keep.get("title_ids") or []) + [i for i in gone.get("title_ids") or () if i in extra]
        keep["note_ids"] = list(keep.get("note_ids") or []) + [i for i in gone.get("note_ids") or () if i in extra]
        rest = set(keep["title_ids"]) | set(keep["note_ids"])
        keep["ids"] = list(keep.get("ids") or []) + [i for i in extra if i not in rest]
        if not keep.get("title") and gone.get("title"):
            keep["title"] = gone["title"]
        charts.remove(gone)
        blocks.remove(gone)
        merged += 1
    if merged:
        done["twins_merged"] = merged
    if len(charts) < 2:
        return done or None
    pool = [i for b in charts for i in block_ids(b) if not _is_text(i) and i in box]
    area = {i: (box[i][2] - box[i][0]) * (box[i][3] - box[i][1]) for i in pool}
    ranked = sorted(pool, key=lambda i: -area[i])
    n = len(charts)
    if len(ranked) <= n or area[ranked[n - 1]] < MAIN_GAP * area[ranked[n]]:
        # (no clear plots by size: each chart's largest picture is its plot, and a piece of a chart that
        # touches another chart's plot but not its own goes to that chart)
        plots = {k: max((i for i in block_ids(b) if "-i" in i and i in area), key=lambda i: (area[i], i), default=None)
                 for k, b in enumerate(charts)}
        moved = 0
        for k, b in enumerate(charts):
            own = plots[k]
            for i in [i for i in block_ids(b) if i in area and i != own]:
                if own is not None and _gap(box[i], box[own]) == 0:
                    continue
                to = [j for j, m in plots.items() if j != k and m and _gap(box[i], box[m]) == 0]
                if len(to) == 1:
                    _drop(b, {i})
                    charts[to[0]].setdefault("ids", []).append(i)
                    moved += 1
        if moved:
            done["pieces_moved"] = moved
        return done or None
    mains = ranked[:n]
    owner = {i: k for k, b in enumerate(charts) for i in block_ids(b)}
    plot: dict[int, str] = {}
    for m in mains:                                   # (a plot its chart alone holds, with no other plot)
        k = owner[m]
        if sum(1 for x in mains if owner[x] == k) == 1:
            plot[k] = m
    left = [m for m in mains if m not in plot.values()]
    free = [k for k in range(n) if k not in plot]
    while left and free:
        def near(k: int, m: str) -> float:
            lines = [box[i] for i in block_ids(charts[k]) if _is_text(i) and i in box]
            return min((_gap(t, box[m]) for t in lines), default=float("inf"))
        k, m = min(((k, m) for k in free for m in left), key=lambda km: (near(*km), km[0], ranked.index(km[1])))
        if near(k, m) == float("inf"):
            k = free[0]
        plot[k] = m
        free.remove(k)
        left.remove(m)
    if left or free:
        return done or None
    home = {m: k for k, m in plot.items()}

    def centre(b):
        return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)

    def dist(i: str, m: str) -> tuple:
        (ax, ay), (bx, by) = centre(box[i]), centre(box[m])
        return (_gap(box[i], box[m]), (ax - bx) ** 2 + (ay - by) ** 2)
    want = {m: home[m] for m in mains}
    for i in pool:
        if i not in want:
            want[i] = home[min(mains, key=lambda m: dist(i, m))]
    moves = {i: k for i, k in want.items() if owner[i] != k}
    if not moves:
        return done or None
    for i, k in moves.items():
        _drop(charts[owner[i]], {i})
    for i, k in sorted(moves.items(), key=lambda x: pool.index(x[0])):
        charts[k].setdefault("ids", []).append(i)
    done["pieces_moved"] = len(moves)
    return done


PANEL_SHARE = 0.6           # a frame is a figure's panel when this share of the text lines it encloses are that figure's


def panel_pictures(page: dict, labelled: dict) -> int:
    """Pictures sit in the panel they are printed in. A frame (a drawn shape or picture that encloses
    two or more text lines, not the page's background) is the panel of the figure block that holds
    most of the lines it encloses. A picture of a figure block whose centre lies in the smallest
    such panel of ANOTHER figure block, and the frame itself, move to that figure (a photo given to
    the panel beside its own). Only pieces of figure blocks move. Returns how many moved."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    box = _boxes(page)
    area_p = max(page["width"] * page["height"], 1.0)
    shapes = [p for p in [im for im in page["images"] if not im.get("hidden") and not im.get("plain")] + list(page["drawings"])
              if (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]) < BACKGROUND * area_p]
    panels = []
    for f in shapes:
        r = pymupdf.Rect(f["bbox"])
        held = [owner.get(t["id"]) for t in page["text"] if _inside(t["bbox"], r)]
        if len(held) < 2:
            continue
        figs = [k for k in held if k is not None and blocks[k]["type"] in FIGURES]
        top = max(set(figs), key=lambda k: (figs.count(k), -k)) if figs else None
        if top is not None and figs.count(top) >= PANEL_SHARE * len(held):
            panels.append((r.width * r.height, f["id"], r, top))
    if not panels:
        return 0
    moves: dict[str, int] = {}
    for _a, fid, _r, k in panels:
        if owner.get(fid) is not None and owner[fid] != k and blocks[owner[fid]]["type"] in FIGURES:
            moves[fid] = k
    for im in page["images"]:
        i = im["id"]
        if i not in owner or blocks[owner[i]]["type"] not in FIGURES or im.get("hidden") or im.get("plain"):
            continue
        inside = sorted((a, k) for a, fid, r, k in panels if fid != i and _inside(im["bbox"], r))
        if inside and inside[0][1] != owner[i]:
            moves[i] = inside[0][1]
    for i, k in moves.items():
        _drop(blocks[owner[i]], {i})
    for i, k in sorted(moves.items(), key=lambda x: (box[x[0]][1], box[x[0]][0])):
        blocks[k].setdefault("ids", []).append(i)
    return len(moves)


def band_pictures(page: dict, labelled: dict) -> int:
    """Pictures of a page of panels under their own headings (diagram blocks, each headed by its
    title or its first node's first line) sit under their own panel's heading: a diagram's picture
    goes to the diagram whose heading is the nearest one above the picture's centre, in the same
    column (its lines' extent across overlapping the picture). Only pictures move, only between diagram blocks. Returns how
    many moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    heads = {}
    for k, b in enumerate(blocks):
        if b["type"] != "diagram":
            continue
        lines = [i for i in b.get("title_ids") or () if _is_text(i) and i in box]
        if not lines:
            first = next((n for n in b.get("nodes") or () if any(_is_text(i) for i in n)), [])
            lines = [i for i in first if _is_text(i) and i in box][:1]
        if lines:                                 # (its heading's top; its column: all its lines across)
            cols = _union([box[i] for i in block_ids(b) if _is_text(i) and i in box])
            heads[k] = pymupdf.Rect(cols.x0, _union([box[i] for i in lines]).y0, cols.x1, cols.y1)
    if len(heads) < 2:
        return 0
    owner = _owner(blocks)
    moves = {}
    for im in page["images"]:
        i = im["id"]
        k0 = owner.get(i)
        if k0 is None or blocks[k0]["type"] != "diagram" or im.get("hidden") or im.get("plain"):
            continue
        b = im["bbox"]
        cy = (b[1] + b[3]) / 2
        above = [(h.y0, k) for k, h in heads.items() if h.y0 <= cy and _overlap(h.x0, h.x1, b[0], b[2]) > 0]
        if above:
            k = max(above)[1]
            if k != k0:
                moves[i] = k
    for i, k in moves.items():
        _drop(blocks[owner[i]], {i})
    for i, k in sorted(moves.items(), key=lambda x: (box[x[0]][1], box[x[0]][0])):
        blocks[k].setdefault("ids", []).append(i)
    return len(moves)


OVERLAP_SHARE = 0.5         # two diagrams overlapping on this share of the smaller one's area are one composition


def merge_overlapping_diagrams(page: dict, labelled: dict) -> int:
    """Two diagram blocks whose areas (their pictures' and shapes', else all their pieces') overlap
    on half the smaller one's area or more, together covering less than half the page, are one composition (a photo grid and the collage set
    into it): one block, at the first one's place, its nodes and pieces in reading order (the
    first's, the blocks read between them as nodes, then the second's), when the blocks read
    between them lie inside the two; else they stay apart. Returns how many merged."""
    blocks = labelled["blocks"]
    box = _boxes(page)

    page_area = max(page["width"] * page["height"], 1.0)

    def area(b: dict):
        g = [box[i] for i in block_ids(b) if i in box and not _is_text(i)]
        return _union(g) or _union([box[i] for i in block_ids(b) if i in box])
    merged = 0
    k = 0
    while k < len(blocks):
        a = blocks[k]
        if a["type"] != "diagram" or a.get("source") == "picture":
            k += 1
            continue
        ra = area(a)
        for j in range(k + 1, len(blocks)):
            b = blocks[j]
            if b["type"] != "diagram" or b.get("source") == "picture":
                continue
            rb = area(b)
            if ra is None or rb is None:
                continue
            inter = _overlap(ra.x0, ra.x1, rb.x0, rb.x1) * _overlap(ra.y0, ra.y1, rb.y0, rb.y1)
            if inter < OVERLAP_SHARE * min(ra.width * ra.height, rb.width * rb.height) or inter <= 0:
                continue
            # (the blocks read between them must lie inside the composition too: they join it as nodes,
            # in their place, so nothing is read out of order; otherwise the two stay apart)
            whole = _union([list(ra), list(rb)])
            if whole.width * whole.height > BACKGROUND * page_area:
                continue                          # (a figure over most of the page: its parts stay apart)
            between = [o for o in blocks[k + 1:j] if o["type"] not in ("decoration", "header_footer")]
            if not all(all(_inside(box[i], whole) for i in block_ids(o) if i in box) for o in between):
                continue
            for key in ("title_ids", "note_ids", "ids"):
                a[key] = list(a.get(key) or []) + [i for i in b.get(key) or () if i not in (a.get(key) or [])]
            nodes = list(a.get("nodes") or []) + [[i for i in block_ids(o) if _is_text(i)] for o in between]
            nodes = [n for n in nodes if n]
            a["ids"] += [i for o in between for i in block_ids(o) if not _is_text(i)]
            n0 = len(nodes)
            a["nodes"] = nodes + list(b.get("nodes") or [])
            a["edges"] = list(a.get("edges") or []) + [{"from": e.get("from", 0) + n0, "to": e.get("to", 0) + n0}
                                                       for e in b.get("edges") or ()]
            labelled["blocks"] = blocks = [o for o in blocks if o is not b and not any(o is x for x in between)]
            merged += 1
            break
        else:
            k += 1
    return merged


def _area_of(b: dict, box: dict) -> pymupdf.Rect | None:
    return _union([box[i] for i in block_ids(b) if i in box])


def diagrams_in_one_frame(page: dict, labelled: dict) -> int:
    """Two or more diagram blocks printed inside one drawn shape (a frame or a group of shapes
    behind them, not the page itself) that holds nothing else of the page's content are one
    composition (the overlapping circles of one strategy, labelled as a box each): one diagram
    block at the first one's place, untitled, their nodes in order (each one's title lines the
    first node of its part), the frame with it. Returns how many blocks were merged into another."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    page_area = max(page["width"] * page["height"], 1.0)
    title = set(labelled.get("title_ids") or ())
    diags = [b for b in blocks if b["type"] == "diagram" and b.get("source") != "picture" and _area_of(b, box)]
    if len(diags) < 2:
        return 0
    owner = _owner(blocks)
    frames = sorted((pymupdf.Rect(d["bbox"]) for d in page["drawings"]
                     if (d["bbox"][2] - d["bbox"][0]) * (d["bbox"][3] - d["bbox"][1]) < PAGE_SIZED * page_area
                     and owner.get(d["id"]) is not None and blocks[owner[d["id"]]]["type"] in STAY_PUT),
                    key=lambda r: r.width * r.height)
    frame_ids = {tuple(pymupdf.Rect(d["bbox"])): d["id"] for d in page["drawings"]}
    fits = []
    for f in frames:
        inside = [b for b in diags if _inside(list(_area_of(b, box)), f)]
        if len(inside) < 2:
            continue
        others = [b for b in blocks if b["type"] not in STAY_PUT and not any(b is x for x in inside)
                  and not set(block_ids(b)) & title and any(i in box and _inside(box[i], f) for i in block_ids(b))]
        if not others:
            fits.append((-len(inside), f.width * f.height, f, inside))
    # (the frame holding the most of them, the smallest such)
    for _n, _a, f, inside in sorted(fits, key=lambda x: (x[0], x[1]))[:1]:
        a = inside[0]
        nodes: list[list[str]] = []
        for b in inside:
            if b.get("title_ids"):
                nodes.append(list(b["title_ids"]))      # (each part's own title opens its nodes)
            nodes += [list(n) for n in b.get("nodes") or [] if n]
        a["title_ids"] = []
        merged_ids = list(a.get("ids") or [])
        for b in inside[1:]:
            merged_ids += [i for i in b.get("ids") or () if i not in merged_ids]
            merged_ids += [i for i in b.get("note_ids") or () if i not in merged_ids]
        fid = frame_ids.get(tuple(f))
        if fid is not None:
            for o in blocks:
                if o["type"] in STAY_PUT:
                    _drop(o, {fid})
            merged_ids.append(fid)
        a["nodes"] = [n for n in nodes if n]
        a["ids"] = merged_ids
        a["edges"] = []
        a["composition"] = len(inside)
        labelled["blocks"] = [o for o in blocks if o is a or not any(o is x for x in inside)]
        labelled["blocks"] = [o for o in labelled["blocks"] if _kept(o)]
        return len(inside) - 1
    return 0


MOSAIC_BLOCKS = 4           # picture blocks whose pictures overlap one another, at least this many, in
                            # two rows or more and two columns or more: one mosaic
MOSAIC_BEHIND = 0.8         # a shape lying this share of its area or more on the mosaic is behind it (its
                            # coloured columns and bands); a page's background or header bar is not


def mosaic_to_one(page: dict, labelled: dict) -> int:
    """Picture blocks whose pictures overlap one another (photos laid edge to edge in a grid, each
    cut to its tile), MOSAIC_BLOCKS or more, in two rows and two columns at least, are one figure:
    the grid with its column headings, row labels and tile captions. Its area is the pictures'
    box with the drawn shapes behind it (the grid's coloured columns and row bands: shapes lying
    MOSAIC_BEHIND of their area on the pictures' box); every block printed wholly inside that area
    joins it. They
    become one diagram block at the first one's place: each block's lines and pictures a node, in
    reading order, the shapes behind it its own (never the page's background: a shape covering half
    the page or more). Returns how many blocks joined it."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    pics = {}
    for k, b in enumerate(blocks):
        if b["type"] == "image" and b.get("source") != "picture":
            for i in b.get("ids") or ():
                if _is_picture(i) and i in box:
                    pics[i] = k
    ids = list(pics)
    groups: list[set[str]] = []
    for i in ids:
        r = pymupdf.Rect(box[i])
        hit = [g for g in groups if any(r.intersects(pymupdf.Rect(box[j])) and not (r & pymupdf.Rect(box[j])).is_empty
                                         for j in g)]
        merged = {i}.union(*hit) if hit else {i}
        groups = [g for g in groups if not any(g is h for h in hit)] + [merged]
    for g in sorted(groups, key=len, reverse=True):
        ks = sorted({pics[i] for i in g})
        if len(ks) < MOSAIC_BLOCKS:
            continue
        cents = [((box[i][0] + box[i][2]) / 2, (box[i][1] + box[i][3]) / 2) for i in g]
        h = min(box[i][3] - box[i][1] for i in g)
        w = min(box[i][2] - box[i][0] for i in g)
        if max(c[1] for c in cents) - min(c[1] for c in cents) < h / 2 or max(c[0] for c in cents) - min(c[0] for c in cents) < w / 2:
            continue                                   # (one row or one column: no grid)
        area = _union([box[i] for i in g])
        owner = _owner(blocks)
        page_area = max(page["width"] * page["height"], 1.0)
        behind = [d for d in page["drawings"] if owner.get(d["id"]) is not None and blocks[owner[d["id"]]]["type"] in STAY_PUT
                  and (lambda r: r.width * r.height < BACKGROUND * page_area
                       and _overlap(r.x0, r.x1, area.x0, area.x1) * _overlap(r.y0, r.y1, area.y0, area.y1)
                       >= MOSAIC_BEHIND * max(r.width * r.height, 1e-6))(pymupdf.Rect(d["bbox"]))]
        whole = _union([list(area)] + [d["bbox"] for d in behind])
        title = set(labelled.get("title_ids") or ())
        members = [k for k, b in enumerate(blocks) if b["type"] not in STAY_PUT and not set(block_ids(b)) & title
                   and block_ids(b) and all(i in box and _inside(box[i], whole) for i in block_ids(b))]
        if not set(ks) <= set(members):
            continue
        first = min(members)
        grid = {"type": "diagram", "diagram_kind": "framework_boxes", "title_ids": [], "note_ids": [],
                "nodes": [list(block_ids(blocks[k])) for k in members],
                "ids": [d["id"] for d in behind], "mosaic": len(members)}
        for o in blocks:
            if o["type"] in STAY_PUT:
                _drop(o, set(grid["ids"]))
        out = [grid if k == first else b for k, b in enumerate(blocks) if k == first or k not in members]
        labelled["blocks"] = [b for b in out if _kept(b)]
        return len(members)
    return 0


def _bars_by_their_labels(page: dict, ids: list[str]) -> list[dict]:
    """The points a bar chart prints as text: its categories are the lines of its lowest row (two
    or more lines side by side, the row under every other line), its values the other lines that
    are a number; each value goes to the category whose middle it stands over (nearer it than half
    the space between two categories). Only when every category gets exactly one value. []
    otherwise."""
    from app.extraction.numbers import try_parse_number
    box = _boxes(page)
    text = {t["id"]: t["text"] for t in page["text"]}
    lines = [i for i in ids if i in text and i in box]
    if len(lines) < 4:
        return []
    low = max(lines, key=lambda i: box[i][1])
    h = box[low][3] - box[low][1]
    cats = sorted((i for i in lines if abs(box[i][1] - box[low][1]) <= h / 2), key=lambda i: box[i][0])
    vals = [i for i in lines if i not in cats and try_parse_number(text[i].strip()) is not None]
    if len(cats) < 2 or len(vals) != len(cats) or any(box[v][3] > box[low][1] for v in vals):
        return []
    mid = lambda i: (box[i][0] + box[i][2]) / 2  # noqa: E731
    step = min(mid(b) - mid(a) for a, b in zip(cats, cats[1:]))
    out = []
    for c in cats:
        near = [v for v in vals if abs(mid(v) - mid(c)) < step / 2]
        if len(near) != 1:
            return []
        out.append({"label": text[c].strip(), "series": "", "value": text[near[0]].strip(), "value_id": near[0]})
    return out


def charts_take_their_pictures(page: dict, labelled: dict) -> int:
    """Chart blocks that hold only their titles, on a page where their pictures sit in one
    picture block (or decoration) and their numbers and years in one text block: each chart takes
    the picture its title is printed on or right above (in its column, the nearest), and the
    lines, pictures and shapes printed inside that picture's area (and the strip under it, the
    chart crop's margin deep, where its categories are printed). Done only when every such
    chart finds a picture of its own. A chart that has no points then gets the ones its printed
    labels give (_bars_by_their_labels). Returns how many charts took a picture."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    bare = [b for b in blocks if b["type"] == "chart" and b.get("source") != "picture"
            and not any(not _is_text(i) for i in block_ids(b)) and any(i in box for i in block_ids(b))]
    if len(bare) < 2:
        return 0
    owner = _owner(blocks)
    free = [im for im in page["images"] if not im.get("hidden") and not im.get("plain") and im["id"] in owner
            and blocks[owner[im["id"]]]["type"] in ("image", "decoration")]
    got: dict[int, str] = {}
    for b in bare:
        t = _union([box[i] for i in block_ids(b) if i in box])
        cx, cy = (t.x0 + t.x1) / 2, (t.y0 + t.y1) / 2
        cand = []
        for im in free:
            r = pymupdf.Rect(im["bbox"])
            if r.x0 <= cx <= r.x1 and (r.y0 <= cy <= r.y1 or 0 <= r.y0 - t.y1 <= 2 * t.height):
                cand.append((abs(r.y0 - t.y0) + abs(r.x0 - t.x0), im["id"]))
        if not cand:
            return 0
        got[id(b)] = min(cand)[1]
    if len(set(got.values())) != len(got):
        return 0
    taken: set[str] = set(got.values())
    m = CHART_MARGIN * min(page["width"], page["height"])
    pictures = [pymupdf.Rect(box[i]) for i in got.values()]
    for b in bare:
        own = pymupdf.Rect(box[got[id(b)]])
        # (its area: its picture, and the strip under it where its categories are printed, up to the next picture)
        below = min([p_.y0 for p_ in pictures if p_.y0 >= own.y1 - 1 and _overlap(p_.x0, p_.x1, own.x0, own.x1) > 0]
                    + [own.y1 + m])
        r = pymupdf.Rect(own.x0, own.y0, own.x1, max(own.y1, min(own.y1 + m, below)))
        mine = [got[id(b)]]
        for o in blocks:
            if any(o is x for x in bare) or set(block_ids(o)) & title:
                continue
            if o["type"] not in ("label", "paragraph", "image", "decoration"):
                continue
            for i in block_ids(o):
                if i in taken or i not in box:
                    continue
                c = ((box[i][0] + box[i][2]) / 2, (box[i][1] + box[i][3]) / 2)
                if r.x0 <= c[0] <= r.x1 and r.y0 <= c[1] <= r.y1 and (_is_text(i) or o["type"] != "label"):
                    mine.append(i)
        taken.update(mine)
        for o in blocks:
            if not any(o is x for x in bare):
                _drop(o, set(mine))
        b["ids"] = list(b.get("ids") or []) + mine
        if not b.get("points"):
            pts = _bars_by_their_labels(page, [i for i in mine if _is_text(i)])
            if pts:
                b["points"] = pts
                b["series"] = []
                b["points_from_layout"] = True
    labelled["blocks"] = [o for o in blocks if _kept(o) or o["type"] in FIGURES]
    return len(bare)


PLAIN_TEXT = ("heading", "paragraph", "list", "label", "note", "caption")
STAY_PUT = ("decoration", "header_footer", "unassigned")
CARD_LINES = 12             # a box holding more lines than this is a text panel, not a diagram's box
CARDS = 3                   # boxes in a row or column, alike in size, that make a diagram of boxes


def cards_to_diagram(page: dict, labelled: dict) -> int:
    """Boxes with words on them laid out as a row, a column or a grid are a diagram of boxes. Drawn
    boxes in decoration (not the page's background), each enclosing a heading and its words (two to
    CARD_LINES lines, all held by plain text blocks; a box drawn twice counts once), alike in size (within twice each other's area) and
    aligned (the same top or the same left, within the page's spacing), CARDS or more of them,
    become one diagram block (framework_boxes): one node per box, in reading order (row by row),
    each holding the pictures set in it and its text lines; the boxes are its pieces. It takes the
    place of the first block that held its text. Returns the boxes folded (0 when none)."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    area_p = max(page["width"] * page["height"], 1.0)
    gap = spacing(page)
    boxes: dict[tuple, list[str]] = {}
    for d in page["drawings"]:
        o = owner.get(d["id"])
        b = d["bbox"]
        a = (b[2] - b[0]) * (b[3] - b[1])
        if o is None or blocks[o]["type"] != "decoration" or a >= BACKGROUND * area_p or a <= 0:
            continue
        boxes.setdefault(tuple(round(v) for v in b), []).append(d["id"])
    by_lines: dict[tuple, tuple] = {}
    for key, ids in sorted(boxes.items(), key=lambda kv: (kv[0][2] - kv[0][0]) * (kv[0][3] - kv[0][1])):
        r = pymupdf.Rect(key)
        lines = [t["id"] for t in page["text"] if _inside(t["bbox"], r)]
        if len(lines) < 2 or len(lines) > CARD_LINES:
            continue
        kinds = [blocks[owner[i]]["type"] if owner.get(i) is not None else None for i in lines]
        # (a card: a heading and its words, in headings and paragraphs; a box of bullet lists is a
        # text panel, read as text)
        if not all(k in PLAIN_TEXT and k != "list" for k in kinds) or "heading" not in kinds or all(k == "heading" for k in kinds):
            continue
        if tuple(lines) in by_lines:              # (a box drawn twice, fill and frame: one card, both shapes)
            by_lines[tuple(lines)][1].extend(ids)
        else:
            by_lines[tuple(lines)] = (r, list(ids), lines)
    cards = list(by_lines.values())
    best: list = []
    for r, _ids, _l in cards:
        a = r.width * r.height
        for side in ("top", "left"):
            row = [c for c in cards if 0.5 <= (c[0].width * c[0].height) / a <= 2.0
                   and abs((c[0].y0 if side == "top" else c[0].x0) - (r.y0 if side == "top" else r.x0)) <= gap]
            if len(row) > len(best):
                best = row
    if len(best) < CARDS:
        return 0
    best.sort(key=lambda c: (round(c[0].y0 / max(gap, 1.0)), c[0].x0))
    taken = {i for _r, _ids, lines in best for i in lines}
    nodes = []
    pics = []
    for r, _ids, lines in best:
        inside = [im["id"] for im in page["images"] if im["id"] in owner and blocks[owner[im["id"]]]["type"] in ("image", "decoration")
                  and not im.get("hidden") and not im.get("plain") and _inside(im["bbox"], r)]
        pics += inside
        nodes.append(inside + lines)
    shapes = [i for _r, ids, _l in best for i in ids]
    first = min(owner[i] for i in taken)
    anchor_block = blocks[first]
    gone = taken | set(pics) | set(shapes)
    for b in blocks:
        _drop(b, gone)
    diagram = {"type": "diagram", "diagram_kind": "framework_boxes", "title_ids": [], "nodes": nodes, "edges": [],
               "note_ids": [], "ids": shapes, "from_boxes": True}
    at = next((k for k, b in enumerate(blocks) if b is anchor_block), len(blocks))
    blocks.insert(at, diagram)
    labelled["blocks"] = [b for b in blocks if _kept(b)]
    return len(best)


def marked_lines(page: dict, labelled: dict) -> int:
    """A paragraph whose lines start with a list mark ("▪ Dairy, Snacks…", "▪ Atta performance…") is a
    list, as the page prints it: an item per marked line, a line with no mark carrying on the item
    above it. Never a paragraph whose first line has no mark (a mark inside running text). Returns
    how many paragraphs became lists."""
    from app.extraction.pdf import lead_list_mark
    text = {t["id"]: str(t.get("text") or "") for t in page["text"]}
    made = 0
    for k, b in enumerate(labelled["blocks"]):
        if b.get("type") != "paragraph":
            continue
        ids = block_ids(b)
        if len(ids) < 2 or any(i not in text or not text[i].strip() for i in ids):
            continue
        marked = [bool(lead_list_mark(text[i])) for i in ids]
        if not marked[0] or sum(marked) < 2:
            continue
        items: list[dict] = []
        for i, m in zip(ids, marked):
            if m or not items:
                items.append({"ids": [i], "level": 1})
            else:
                items[-1]["ids"].append(i)
        labelled["blocks"][k] = {"type": "list", "ordered": False, "start": 1, "items": items, "ids": []}
        made += 1
    return made


def top_heading_first(page: dict, labelled: dict) -> int:
    """A heading printed in the page's top band, above every other word of the page but its title (a
    slide's tagline set beside its title), reads first: before the page's other blocks, wherever the
    reading listed it. Returns how many moved."""
    blocks = labelled["blocks"]
    box = {t["id"]: t["bbox"] for t in page["text"] if str(t.get("text") or "").strip()}
    title = set(labelled.get("title_ids") or [])
    content = [b for b in blocks if b.get("type") not in ("header_footer", "decoration")]

    def words(b: dict) -> list:
        return [box[i] for i in block_ids(b) if i in box]
    moved = 0
    for b in list(content):
        if b.get("type") != "heading" or title & set(block_ids(b)) or not words(b):
            continue
        foot = max(w[3] for w in words(b))
        others = [o for o in content if o is not b and not (title & set(block_ids(o))) and words(o)]
        if not others or any(min(w[1] for w in words(o)) < foot for o in others):
            continue
        first = next(k for k, o in enumerate(blocks) if any(o is x for x in others))
        at = next(k for k, o in enumerate(blocks) if o is b)
        if at > first:
            blocks.insert(first, blocks.pop(at))
            moved += 1
    return moved


def charts_in_rows(page: dict, labelled: dict) -> int:
    """A page's charts are read row by row: rows from the top (charts whose drawn areas share half
    the smaller one's height are one row), left to right in a row. The charts keep the places they
    fill among the page's blocks; only their order among themselves changes. Returns how many
    moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    slots = [k for k, b in enumerate(blocks) if b["type"] == "chart"]
    # (where each chart is drawn: its pictures and shapes, else all its pieces; but where a chart
    # holds a shape that reaches over another chart's lines (a frame or backdrop round several
    # charts, a neighbour's legend), where its own lines are printed: its title, labels and values)
    def drawn(k: int) -> pymupdf.Rect | None:
        return _union([box[i] for i in block_ids(blocks[k]) if i in box and not _is_text(i)]) \
            or _union([box[i] for i in block_ids(blocks[k]) if i in box])
    rect = {k: drawn(k) for k in slots}
    lines = {k: [i for i in block_ids(blocks[k]) if _is_text(i) and i in box] for k in slots}
    by_text = set()
    for k in slots:
        others = [box[i] for j in slots if j != k for i in lines[j]]
        if len(lines[k]) >= 2 and rect[k] is not None and any(_inside(t, rect[k]) for t in others):
            by_text.add(k)
    for k in by_text:
        rect[k] = _union([box[i] for i in lines[k]])
    slots = [k for k in slots if rect[k] is not None]
    if len(slots) < 2:
        return 0
    rows: list[list[int]] = []
    for k in sorted(slots, key=lambda k: (rect[k].y0, rect[k].x0)):
        r = rect[k]
        row = next((rw for rw in rows if any(_overlap(r.y0, r.y1, rect[j].y0, rect[j].y1)
                                               >= 0.5 * min(r.height, rect[j].height) for j in rw)), None)
        if row is None:
            rows.append([k])
        else:
            row.append(k)
    # (left to right by where most of a chart lies: the middle of its pieces' centres, so a rule or
    # baseline drawn under a whole row of charts, given to one of them, doesn't move it to the left)
    def across(k: int) -> float:
        xs = sorted((box[i][0] + box[i][2]) / 2 for i in (lines[k] if k in by_text else block_ids(blocks[k])) if i in box)
        return xs[len(xs) // 2] if xs else rect[k].x0
    order = [k for rw in rows for k in sorted(rw, key=lambda k: (across(k), rect[k].x0))]
    if order == slots:
        return 0
    new = list(blocks)
    for slot, k in zip(slots, order):
        new[slot] = blocks[k]
    labelled["blocks"] = new
    return sum(1 for a, b in zip(slots, order) if a != b)


SIDE_PANELS = ("chart", "table", "diagram")     # panels read left to right when set side by side


def charts_reclaim_framed_plot(page: dict, labelled: dict) -> int:
    """Return a chart's printed plot when its complete set of point labels and values was assigned
    to a neighboring diagram. Require a drawing enclosing the chart title and all those lines,
    separate from the diagram's actual images."""
    blocks = labelled["blocks"]
    charts = [b for b in blocks if b["type"] == "chart" and b.get("title_ids") and len(b.get("points") or ()) >= 2
              and set(block_ids(b)) == set(b["title_ids"])]
    diagrams = [b for b in blocks if b["type"] == "diagram" and b.get("nodes") and not b.get("edges")]
    if not charts or not diagrams:
        return 0
    boxes = {i: pymupdf.Rect(box) for i, box in _boxes(page).items()}
    text = {t["id"]: _norm(t["text"]) for t in page["text"]}
    moved = 0
    for chart in charts:
        expected = [_norm("" if pt.get(key) is None else str(pt[key]))
                    for pt in chart["points"] for key in ("label", "value")]
        # Each printed point can be linked to one original line without guessing among duplicates.
        if "" in expected or len(set(expected)) != len(expected):
            continue
        for diagram in diagrams:
            owned = block_ids(diagram)
            node_ids = {i for node in diagram["nodes"] for i in node}
            if node_ids != {i for i in owned if i in text} or len(node_ids) != len(expected):
                continue
            by_text = {text[i]: i for i in node_ids}
            if set(by_text) != set(expected):
                continue
            plot_ids = set(chart["title_ids"]) | node_ids
            if not plot_ids <= boxes.keys():
                continue
            ink = _union([boxes[i] for i in plot_ids])
            photos = [boxes[i] for i in owned if "-i" in i and i in boxes]
            drawings = [i for i in owned if "-d" in i and i in boxes]
            frames = [boxes[i] for i in drawings if boxes[i].contains(ink)
                      and not any(boxes[i].intersects(photo) for photo in photos)
                      and not any(_inside(boxes[t], boxes[i]) for t in text.keys() - plot_ids)]
            if not photos or not frames:
                continue
            frame = max(frames, key=lambda box: box.get_area())
            take = node_ids | {i for i in drawings if frame.contains(boxes[i])}
            _drop(diagram, take)
            diagram["nodes"] = [node for node in diagram["nodes"] if node]
            chart.setdefault("ids", []).extend(i for i in owned if i in take)
            for pt in chart["points"]:
                pt["value_id"] = by_text[_norm(str(pt["value"]))]
            moved += 1
            break
    return moved


def panels_left_to_right(page: dict, labelled: dict) -> int:
    """Two panels (charts, tables, diagrams) read one right after the other, set side by side in one
    row (their printed lines share half the smaller one's height, the two apart across), the later
    read standing wholly left of the earlier: they are read left to right, as printed (CMD p13: the
    per-capita chart was read before the penetration table printed left of it). Where a panel is
    printed: its own text lines (a shape the labels gave it may reach under its neighbour: a
    title's rule drawn with the next one's), else its pictures and shapes. Returns how many pairs
    were turned round."""
    blocks = labelled["blocks"]
    box = _boxes(page)

    def where(b: dict) -> pymupdf.Rect | None:
        ids = [i for i in block_ids(b) if i in box]
        return _union([box[i] for i in ids if _is_text(i)]) or _union([box[i] for i in ids])
    turned, k = 0, 0
    while k + 1 < len(blocks):
        a, b = blocks[k], blocks[k + 1]
        if a["type"] in SIDE_PANELS and b["type"] in SIDE_PANELS and a.get("source") != "picture" \
                and b.get("source") != "picture":
            ra, rb = where(a), where(b)
            if ra is not None and rb is not None and rb.x1 <= ra.x0 and \
                    _overlap(ra.y0, ra.y1, rb.y0, rb.y1) >= 0.5 * min(ra.height, rb.height):
                blocks[k], blocks[k + 1] = b, a
                turned += 1
                k += 2
                continue
        k += 1
    return turned


TEXT_TYPES = ("heading", "paragraph", "list", "note", "footnote", "quote", "label", "caption", "disclaimer")


def xy_order(boxes: dict[str, list[float]], gutter: float, columns: list | None = None) -> list[str]:
    """The reading order of text lines laid out in columns (a recursive X-Y cut): a set of lines
    that a clear vertical strip (wider than `gutter`, crossed by no line) parts is read column by
    column, left to right; otherwise it is cut where no line lies across it, top to bottom; one
    line at a time in the end. Each vertical cut's columns are added to `columns`."""
    def cut(ids: list[str]) -> list[str]:
        if len(ids) < 2:
            return ids
        for axis, gap in ((0, gutter), (1, 0.0)):
            spans = sorted((boxes[i][axis], boxes[i][axis + 2], i) for i in ids)
            groups: list[list[str]] = [[spans[0][2]]]
            reach = spans[0][1]
            for a, z, i in spans[1:]:
                if a - reach > gap:
                    groups.append([])
                groups[-1].append(i)
                reach = max(reach, z)
            if len(groups) > 1:
                if axis == 0 and columns is not None:
                    columns.append(groups)
                return [i for g in groups for i in cut(g)]
        return sorted(ids, key=lambda i: (boxes[i][1], boxes[i][0]))
    return cut(list(boxes))


def columns_in_order(page: dict, labelled: dict) -> int:
    """A page of running text set in columns (a report's spread of risk cards, two pages of two
    columns each) is read column by column, each from the top. When the labels read a column
    out of its top-to-bottom order (a column's opening lines, carried on from the column or page
    before, put after the blocks below them), the page's text blocks are put in the columns'
    order (xy_order of their lines; each block where its own first line stands). Only on a page
    whose content is all text, and never the page's title block; decoration and running lines
    stay where they are. Returns how many blocks moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    if any(b["type"] not in TEXT_TYPES and b["type"] not in STAY_PUT and block_ids(b) for b in blocks):
        return 0
    slots = [k for k, b in enumerate(blocks) if b["type"] in TEXT_TYPES and not set(block_ids(b)) & title
             and any(_is_text(i) and i in box for i in block_ids(b))]
    if len(slots) < 3:
        return 0
    lines = {i: box[i] for k in slots for i in block_ids(blocks[k]) if _is_text(i) and i in box}
    first = {k: next(i for i in block_ids(blocks[k]) if i in lines) for k in slots}
    cols: list = []
    order = xy_order(lines, spacing(page), cols)
    # (columns of running text: a cut into columns that each hold two blocks' first lines or more)
    starts = set(first.values())
    if not any(sum(1 for g in groups if len(starts & set(g)) >= 2) >= 2 for groups in cols):
        return 0
    at = {i: n for n, i in enumerate(order)}
    # (out of order: a block put after another whose first line stands below its own, in the same
    # column: the two first lines overlap across)
    def above(a: int, b: int) -> bool:
        la, lb_ = lines[first[a]], lines[first[b]]
        return _overlap(la[0], la[2], lb_[0], lb_[2]) > 0 and lb_[3] <= la[1] and at[first[b]] < at[first[a]]
    if not any(above(a, b) for n, a in enumerate(slots) for b in slots[n + 1:]):
        return 0
    new_order = sorted(slots, key=lambda k: at[first[k]])
    if new_order == slots:
        return 0
    moved = [blocks[k] for k in new_order]
    out = list(blocks)
    for slot, b in zip(slots, moved):
        out[slot] = b
    labelled["blocks"] = out
    return sum(1 for a, b in zip(slots, new_order) if a != b)


def _clear_strips(spans: list[tuple[float, float]], lo: float, hi: float) -> list[tuple[float, float]]:
    """The x-ranges between lo and hi that no span crosses, left to right."""
    out, at = [], lo
    for a, z in sorted(spans):
        if z <= at:
            continue
        if a > at:
            out.append((at, min(a, hi)))
        at = max(at, z)
        if at >= hi:
            break
    if at < hi:
        out.append((at, hi))
    return [(a, z) for a, z in out if z > a]


def _panel_columns(page: dict, heads: list[dict], hbox: dict) -> dict[int, tuple[float | None, float | None]]:
    """Headings set side by side on one row head panels whose edges are the gutters printed between
    them: for each two neighbours on a row, the clear vertical strips between their facing edges
    (else between their middles) in what is printed under the row (down to the next row of
    headings; a backdrop or frame across both middles parts nothing): each panel reaches to the
    strip nearest to it. A heading centred over its panel
    so owns the panel's lines and pictures that start left of the heading itself. The row's first
    panel reaches left to the page's edge, unless a strip at least as wide as the row's gutters
    stands between (a column of its own). {id(heading): (left or None, right or None)}; None where
    no clear strip parts two neighbours (the heading's own edge then)."""
    box = _boxes(page)
    gap = spacing(page)
    own = {i for h in heads for i in block_ids(h)}
    rows: list[list[dict]] = []
    for h in sorted(heads, key=lambda h: (hbox[id(h)].y0, hbox[id(h)].x0)):
        r = hbox[id(h)]
        row = next((row for row in rows if any(_overlap(r.y0, r.y1, hbox[id(o)].y0, hbox[id(o)].y1) > 0 for o in row)), None)
        (row.append(h) if row is not None else rows.append([h]))
    tops = sorted(min(hbox[id(h)].y0 for h in row) for row in rows)
    out: dict[int, tuple[float | None, float | None]] = {}
    for row in rows:
        if len(row) < 2:
            continue
        row.sort(key=lambda h: hbox[id(h)].x0)
        top = min(hbox[id(h)].y0 for h in row)
        low = max(hbox[id(h)].y1 for h in row)
        bottom = next((t for t in tops if t > low), page["height"])
        mids = [(hbox[id(h)].x0 + hbox[id(h)].x1) / 2 for h in row]
        spans = [(b[0], b[2]) for i, b in box.items() if i not in own and top <= (b[1] + b[3]) / 2 < bottom
                 and sum(1 for m in mids if b[0] < m < b[2]) < 2]
        edges: list[tuple[float, float] | None] = []      # (the left one's right edge, the right one's left edge)
        widths = []
        for n, (a, z) in enumerate(zip(mids, mids[1:])):
            # (between the two headings' facing edges first; else anywhere between their middles;
            # each panel reaches to the gutter nearest to it: a column between them that is headed
            # on another row is neither's)
            near = hbox[id(row[n])].x1, hbox[id(row[n + 1])].x0

            def wide(got: list) -> list:              # (a gap between two words or pictures is no gutter)
                return [s for s in got if s[1] - s[0] >= 0.5 * gap]
            strips = (wide(_clear_strips(spans, *near)) if near[0] < near[1] else []) or wide(_clear_strips(spans, a, z))
            if not strips:
                edges.append(None)
                continue
            edges.append(((strips[0][0] + strips[0][1]) / 2, (strips[-1][0] + strips[-1][1]) / 2))
            widths += [s[1] - s[0] for s in (strips[0], strips[-1])]
        if not widths:
            continue
        # (the first panel's left edge: the page's, unless a gutter as wide as the row's stands between)
        lead = [s for s in _clear_strips(spans, 0.0, mids[0]) if s[0] > 0 and s[1] - s[0] >= min(widths)]
        first_left = lead[-1][1] if lead else 0.0
        for n, h in enumerate(row):
            left = first_left if n == 0 else (edges[n - 1][1] if edges[n - 1] else None)
            right = (edges[n][0] if edges[n] else None) if n < len(edges) else None
            out[id(h)] = (left, right)
    return out


BANNER_TALL = 3.0       # a heading's banner is at most this many times the heading's own height


def _own_spans(page: dict, heads: list[dict], hbox: dict) -> dict[int, tuple[float, float]]:
    """Each heading's own span across, {id(heading): (left, right)}: a heading set centred on a banner
    of its own (a shown picture or a filled shape behind it, wider than it by a type size or more and
    at most BANNER_TALL times its height, holding it whole, its middle within half a type size of the
    heading's, holding no other text line, no page background) spans the banner (its panel is centred
    under it); else its own box. The narrowest such banner counts."""
    gap = spacing(page)
    area = page["width"] * page["height"]
    own = {i for h in heads for i in block_ids(h)}
    texts = [t["bbox"] for t in page["text"] if t["id"] not in own]
    grounds = [p["bbox"] for p in page["images"] if not p.get("hidden") and not p.get("plain")] + [
        d["bbox"] for d in page["drawings"] if d.get("fill")]
    out: dict[int, tuple[float, float]] = {}
    for h in heads:
        r = hbox[id(h)]
        mid = (r.x0 + r.x1) / 2
        fits = [g for g in grounds if g[0] <= r.x0 + 0.5 and r.x1 - 0.5 <= g[2] and g[1] <= r.y0 + 0.5 and r.y1 - 0.5 <= g[3]
                and g[2] - g[0] >= r.width + gap and g[3] - g[1] <= BANNER_TALL * r.height
                and abs((g[0] + g[2]) / 2 - mid) <= 0.5 * gap
                and (g[2] - g[0]) * (g[3] - g[1]) < BACKGROUND * area
                and not any(_inside(t, pymupdf.Rect(g)) for t in texts)
                and not any(o is not h and _inside(list(hbox[id(o)]), pymupdf.Rect(g)) for o in heads)]
        g = min(fits, key=lambda g: g[2] - g[0]) if fits else None
        out[id(h)] = (g[0], g[2]) if g else (r.x0, r.x1)
    return out


def _heading_bands(page: dict, heads: list[dict], hbox: dict, title=None) -> dict[int, tuple[float, float]]:
    """Each section heading's column band, {id(heading): (left, right)}, worked out in print order
    (top to bottom) so that a band can follow the bands of the headings above it:
    - headings side by side on one row (panels) reach from gutter to gutter (_panel_columns);
    - a heading alone on its row whose nearest heading above (across its width) is a panel's: set
      inside one panel's column while the panels beside it carry on level with it (a card's
      sub-heading), that column's band; set across two or more panels' columns of that row (a
      heading over a panel as wide as theirs), their bands together;
    - else from its left edge (less two line gaps) to the next heading on its row, or the page's edge
      (each heading's own span: a heading set centred on a banner of its own spans the banner,
      _own_spans);
    and any of them ends where the content of a column headed on a row above begins, right of it
    (or begins where it ends, left of it), when that content carries on down beside this heading,
    on its row, and no heading is set in that column (or across most of it) below its own down to
    this one (the names under a heading set higher up in the next column are that heading's); a
    tagline set on the page title's row (title: the title's box) heads no such column. (Content:
    text lines and shown pictures, not a backdrop, printed on the heading's own row.)"""
    gap = spacing(page)
    panels = _panel_columns(page, heads, hbox)
    own = {i for h in heads for i in block_ids(h)}
    marks = [t["bbox"] for t in page["text"] if t["id"] not in own] + [
        im["bbox"] for im in page["images"] if not im.get("hidden") and not im.get("plain")
        and (im["bbox"][2] - im["bbox"][0]) * (im["bbox"][3] - im["bbox"][1]) < BACKGROUND * page["width"] * page["height"]]

    def level(lo: float, hi: float, r) -> bool:       # (something printed in that band on r's row)
        return any(lo <= (m[0] + m[2]) / 2 <= hi and _overlap(m[1], m[3], r.y0, r.y1) > 0 for m in marks)
    band: dict[int, tuple[float, float]] = {}
    paneled: set[int] = set()           # (headings whose band comes from a row of panels)
    span = _own_spans(page, heads, hbox)
    for h in sorted(heads, key=lambda h: (hbox[id(h)].y0, hbox[id(h)].x0)):
        r = hbox[id(h)]
        # (where no gutter is found: from the heading's own span (its banner's, when it is set centred
        # on one) to the next heading's on its row)
        right = min((span[id(o)][0] for o in heads if o is not h and hbox[id(o)].x0 > r.x0
                     and _overlap(r.y0, r.y1, hbox[id(o)].y0, hbox[id(o)].y1) > 0), default=page["width"])
        left = span[id(h)][0] - 2 * gap
        got = panels.get(id(h))
        if got:                         # (side by side: the panel's own edges, from the gutters under the row)
            left = left if got[0] is None else min(r.x0 - 2 * gap, got[0])
            right = right if got[1] is None else got[1]
            paneled.add(id(h))
        else:
            need = min(gap, 0.5 * r.width)
            over = [o for o in heads if id(o) in band and hbox[id(o)].y1 <= r.y0 + 0.5 * r.height
                    and _overlap(r.x0, r.x1, *band[id(o)]) > need]
            low = max(over, key=lambda o: hbox[id(o)].y0) if over else None
            if low is not None and id(low) in paneled:
                lr = hbox[id(low)]
                row = [o for o in over if id(o) in paneled and _overlap(hbox[id(o)].y0, hbox[id(o)].y1, lr.y0, lr.y1) > 0]
                beside = [o for o in heads if id(o) in paneled and o is not low and id(o) in band
                          and _overlap(hbox[id(o)].y0, hbox[id(o)].y1, lr.y0, lr.y1) > 0]
                if len(row) > 1:        # (across several: a heading over a panel as wide as theirs)
                    left, right = min(band[id(o)][0] for o in row), max(band[id(o)][1] for o in row)
                    paneled.add(id(h))
                elif any(level(*band[id(o)], r) for o in beside):   # (inside one panel's column: a card's sub-heading)
                    left = min(max(left, band[id(low)][0]), r.x0)   # (never short of the heading itself)
                    right = max(min(right, band[id(low)][1]), r.x1)
                    paneled.add(id(h))
        # (a column headed on a row above whose content carries on down beside this heading, on
        # its row, and is headed again nowhere down to it: this heading's column ends where that
        # content begins, right of it, or begins where it ends, left of it)
        for o in heads:
            if id(o) not in band or hbox[id(o)].y1 > r.y0:
                continue
            ro, (lo, hi) = hbox[id(o)], band[id(o)]
            if title is not None and _overlap(ro.y0, ro.y1, title.y0, title.y1) >= 0.5 * min(ro.height, title.height):
                continue                # (a tagline set on the page title's row heads no column)
            def heads_it(k: dict) -> bool:  # (a heading set in that column, or one whose column spans most of it)
                kb = band.get(id(k))
                return lo <= (hbox[id(k)].x0 + hbox[id(k)].x1) / 2 <= hi or (
                    kb is not None and _overlap(kb[0], kb[1], lo, hi) >= 0.5 * (hi - lo))
            if any(k is not o and ro.y1 <= hbox[id(k)].y0 <= r.y1 and heads_it(k) for k in heads):
                continue                # (that column is headed again below its own heading, or holds this one)
            beside = [m for m in marks if lo <= (m[0] + m[2]) / 2 <= hi and _overlap(m[1], m[3], r.y0, r.y1) > 0]
            if beside and all(m[0] >= r.x1 for m in beside):
                right = min(right, min(m[0] for m in beside))
            if beside and all(m[2] <= r.x0 for m in beside):
                left = max(left, max(m[2] for m in beside))
        band[id(h)] = (left, right)
    return band


def _heading_homes(page: dict, labelled: dict):
    """(the page's section headings (the title's aside), their boxes by id(block), home(box)):
    home gives the heading whose panel a box stands in. A heading set at the left of the box's
    row labels that row (unless rows=False: text set beside a heading in the next column is
    that column's); else it is the heading printed nearest above the box's middle in the
    same column (each heading's column band: _heading_bands); None when no heading stands above
    it."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    gap = spacing(page)
    title = set(labelled.get("title_ids") or ())
    heads = [b for b in blocks if b["type"] == "heading" and not set(block_ids(b)) & title]
    hbox = {id(h): _union([box[i] for i in block_ids(h) if i in box]) for h in heads}
    heads = [h for h in heads if hbox[id(h)] is not None]
    band = _heading_bands(page, heads, hbox, _union([box[i] for i in title if i in box]))

    def column(h: dict) -> tuple[float, float]:
        return band[id(h)]

    def home(b, rows: bool = True):
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        # (a heading printed on the box itself (a panel's title set on its photo) is its own)
        on = [(hbox[id(h)].y0, n) for n, h in enumerate(heads) if hbox[id(h)].width < b[2] - b[0]
              and _inside(list(hbox[id(h)]), pymupdf.Rect(b))]
        if on:
            return heads[min(on)[1]]
        # (a heading set at the left of the picture's row labels that row; else the nearest above)
        row = [(b[0] - hbox[id(h)].x1, n) for n, h in enumerate(heads)
               if _overlap(b[1], b[3], hbox[id(h)].y0, hbox[id(h)].y1) > 0 and hbox[id(h)].x1 <= b[0] + gap
               and column(h)[0] <= cx <= column(h)[1]]
        if row and rows:
            return heads[min(row)[1]]
        above = [(hbox[id(h)].y0, n) for n, h in enumerate(heads) if hbox[id(h)].y0 <= cy
                 and column(h)[0] <= cx <= column(h)[1]]
        return heads[max(above)[1]] if above else None
    return heads, hbox, home


REGION_TYPES = ("paragraph", "list", "label", "caption", "quote", "image", "table")   # (a page's notes and footnotes stay)


def _with_notes(page: dict, labelled: dict, b: dict) -> bool:
    """Is a block set right on the page's notes (a footnote's lead-in, such as a "Note:" line set
    on its first line): its lines and a footnote block's stacked within half a line's height,
    overlapping across?"""
    box = _boxes(page)
    u = _union([box[i] for i in block_ids(b) if i in box and _is_text(i)])
    if u is None:
        return False
    for f in labelled["blocks"]:
        if f is b or f["type"] != "footnote":
            continue
        r = _union([box[i] for i in block_ids(f) if i in box and _is_text(i)])
        if r is None or _overlap(u.x0, u.x1, r.x0, r.x1) <= 0:
            continue
        line = min(u.height, min(box[i][3] - box[i][1] for i in block_ids(f) if i in box and _is_text(i)))
        if max(r.y0 - u.y1, u.y0 - r.y1) <= 0.5 * line:
            return True
    return False


def sections_in_print_order(page: dict, labelled: dict) -> int:
    """A section heading printed above a heading whose panel reaches over its column, but read
    after it: its section (the heading and the blocks read after it, up to the next heading; the
    page's furniture stays) goes right before that heading, as printed ("Non-Executive Directors"
    and its names, set at the top of the right column, before "Board Committees", whose tables
    run across both columns under it). The lower heading's panel reaches over the column when its
    band (_heading_bands) covers the upper heading's middle and its own blocks, printed below it,
    stand under the upper heading across half its width (a section beside it in another column
    reaches no further than its own column and stays). Returns how many sections moved."""
    blocks = labelled["blocks"]
    title = set(labelled.get("title_ids") or ())
    box = _boxes(page)
    heads = [b for b in blocks if b["type"] == "heading" and not set(block_ids(b)) & title
             and _union([box[i] for i in block_ids(b) if i in box]) is not None]
    if len(heads) < 2:
        return 0
    hbox = {id(h): _union([box[i] for i in block_ids(h) if i in box]) for h in heads}
    band = _heading_bands(page, heads, hbox)

    def reaches(gk: int, nxt: int, g, h) -> bool:
        # (G's own blocks, printed below G, stand under H across half its width: G's panel
        # carries on under H's column; a block the labels read after G but printed above it is
        # no sign of that)
        for b in blocks[gk + 1:nxt]:
            u = _union([box[i] for i in block_ids(b) if i in box]) if b["type"] not in STAY_PUT else None
            if u is not None and u.y0 >= max(g.y0, h.y1) and _overlap(u.x0, u.x1, h.x0, h.x1) >= 0.5 * h.width:
                return True
        return False
    moved = 0
    for _ in range(len(heads)):
        at = [k for k, b in enumerate(blocks) if any(b is h for h in heads)]
        hit = None
        for n, gk in enumerate(at):
            g = hbox[id(blocks[gk])]
            lo, hi = band[id(blocks[gk])]
            nxt = at[n + 1] if n + 1 < len(at) else len(blocks)
            for hk in at[n + 1:]:
                h = hbox[id(blocks[hk])]
                if h.y1 <= g.y0 and lo <= (h.x0 + h.x1) / 2 <= hi and reaches(gk, nxt, g, h):
                    hit = (gk, hk)
                    break
            if hit:
                break
        if not hit:
            break
        gk, hk = hit
        end = next((j for j in range(hk + 1, len(blocks)) if any(blocks[j] is h for h in heads)), len(blocks))
        section = [b for b in blocks[hk:end] if b["type"] not in STAY_PUT]
        rest = [b for b in blocks if not any(b is x for x in section)]
        g = blocks[gk]
        k = next(j for j, b in enumerate(rest) if b is g)
        blocks[:] = rest[:k] + section + rest[k:]
        moved += 1
    return moved


def _inside_band(page: dict, b: dict, band: tuple[float, float]) -> bool:
    """A table whose words and figures stand within a heading's column band (a type size's slack):
    one set wider, over the columns beside it (a table across a two-column page under both), is no
    single column's."""
    box = _boxes(page)
    cells = [i for r in (b.get("header_rows") or []) + (b.get("rows") or []) for c in r
             for i in (c if isinstance(c, list) else (c or {}).get("ids") or ()) if _is_text(i) and i in box]
    if not cells:
        return False
    u = _union([box[i] for i in cells])
    slack = max(box[i][3] - box[i][1] for i in cells)
    return band[0] - slack <= u.x0 and u.x1 <= band[1] + slack


def _text_cells(b: dict) -> bool:
    """A table with words or figures in its cells (one of pictures or shapes only is a picture,
    set where the labels read it)."""
    return any(_is_text(i) for r in (b.get("header_rows") or []) + (b.get("rows") or []) for c in r
               for i in (c if isinstance(c, list) else (c or {}).get("ids") or ()))


def _captioned_below(page: dict, b: dict, h: dict, heads: list[dict], hbox: dict, home, furniture=frozenset()) -> bool:
    """Is a block headed from below: a heading of its own column (a heading whose column holds
    the block's middle) set under it nearer than the heading above it whose panel it stands in
    (h), and heading no lines of its own under it? (A page whose headings are its panels'
    captions, printed under them.)"""
    box = _boxes(page)
    u = _union([box[i] for i in block_ids(b) if i in box])
    if u is None:
        return False
    cx = (u.x0 + u.x1) / 2
    band = _heading_bands(page, heads, hbox)
    under = [o for o in heads if hbox[id(o)].y0 >= u.y1 - 0.5 * hbox[id(o)].height and band[id(o)][0] <= cx <= band[id(o)][1]]
    if not under:
        return False
    nxt = min(under, key=lambda o: hbox[id(o)].y0)
    if hbox[id(nxt)].y0 - u.y1 >= u.y0 - hbox[id(h)].y1:
        return False
    # (a heading with lines of its own right under it heads them: it is no caption of the block over
    # it; the page's furniture under it, its number, heads nothing)
    n, (lo, hi) = hbox[id(nxt)], band[id(nxt)]
    mine = set(block_ids(b)) | set(block_ids(nxt)) | set(furniture)
    return not any(t["id"] not in mine and n.y1 - 0.5 * n.height <= t["bbox"][1] < n.y1 + n.height
                   and lo <= (t["bbox"][0] + t["bbox"][2]) / 2 <= hi for t in page["text"])


def _stays_read(page: dict, labelled: dict, b: dict, home, hbox: dict) -> bool:
    """Does a text block stay where it is read, whatever heading's panel its first line stands in
    (home: _heading_homes)? So it does when it is printed across the gutter between two panels side
    by side, one end in each (a band set between rows of panels is neither panel's); when its
    first line and its middle stand in different headings' panels (it straddles them: where it
    belongs is the reading's call); and when it is set right on the page's notes (_with_notes)."""
    box = _boxes(page)
    own = [i for i in block_ids(b) if i in box]
    u = _union([box[i] for i in own if _is_text(i)])
    if not own or u is None:
        return False
    a = box[own[0]]
    ends = [home([x, a[1], x + 1.0, a[3]], rows=False) for x in (u.x0, u.x1 - 1.0)]
    if all(e is not None for e in ends) and ends[0] is not ends[1]:
        e0, e1 = hbox[id(ends[0])], hbox[id(ends[1])]
        if _overlap(e0.y0, e0.y1, e1.y0, e1.y1) > 0:        # (two panels side by side on one row)
            return True
    if home(list(u), rows=False) is not home(a, rows=False):
        return True
    return _with_notes(page, labelled, b)


def blocks_in_their_regions(page: dict, labelled: dict) -> int:
    """On a page whose section headings stand side by side (two or more on one row: panels in
    columns), each heading owns what is printed in its panel (_heading_homes): below it, before
    the next heading of its column, from its left edge to the next heading on its row. A text
    block stands where its first line does; a picture block where its pictures and shapes do,
    cut into one block per panel when they stand in several (each caption with the part it sits
    by; a caption standing in no part's panel becomes a caption block of its own there). A block
    read under another heading than the one whose panel it stands in goes to that heading's
    blocks, before the first of them printed below it. The page's title, its headings, figures
    and running lines never move. Returns how many blocks (or parts) moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    heads, hbox, home = _heading_homes(page, labelled)
    furniture = {i for x in blocks if x["type"] in STAY_PUT for i in block_ids(x)}
    bands = _heading_bands(page, heads, hbox)
    if len(heads) < 2 or not any(_overlap(hbox[id(a)].y0, hbox[id(a)].y1, hbox[id(b)].y0, hbox[id(b)].y1) > 0
                                 for n, a in enumerate(heads) for b in heads[n + 1:]):
        return 0
    title = set(labelled.get("title_ids") or ())
    is_head = {id(h) for h in heads}

    def section(k: int):
        return next((blocks[j] for j in range(k, -1, -1) if id(blocks[j]) in is_head), None)

    def anchor(b: dict) -> list[float] | None:
        own = [i for i in block_ids(b) if i in box]
        return box[own[0]] if own else None
    plan: dict[int, list[tuple[dict, dict]]] = {}    # block index: [(block or part, the heading it stands under)]
    for k, b in enumerate(blocks):
        if b["type"] not in REGION_TYPES or id(b) in is_head or b.get("source") == "picture" or set(block_ids(b)) & title:
            continue
        cur = section(k)
        if b["type"] != "image":
            a = anchor(b)
            h = home(a, rows=False) if a else None
            if h is not None and h is not cur and not _stays_read(page, labelled, b, home, hbox) and \
                    not (b["type"] == "table" and (not _text_cells(b) or not _inside_band(page, b, bands[id(h)])
                                                    or _captioned_below(page, b, h, heads, hbox, home, furniture))):
                plan[k] = [(b, h)]
            continue
        pics = [i for i in b.get("ids") or () if i in box and not _is_text(i)]
        where = {i: home(box[i]) for i in pics}
        if not pics or any(h is None for h in where.values()):
            continue
        groups: dict[int, list[str]] = {}
        for i in pics:
            groups.setdefault(id(where[i]), []).append(i)
        owners = [where[g[0]] for g in groups.values()]
        if len(groups) == 1 and owners[0] is cur and all(
                (lambda h: h is None or h is cur)(home(_union([box[i] for i in u]), rows=False))
                for u in caption_units(page, list(b.get("caption_ids") or []))):
            continue
        parts = [{**{x: v for x, v in b.items() if x not in ("ids", "caption_ids")},
                  "ids": g + ([i for i in b.get("ids") or () if i not in pics] if n == 0 else []), "caption_ids": []}
                 for n, g in enumerate(groups.values())]
        loose: list[tuple[dict, dict]] = []
        rects = {n: (n, _union([box[i] for i in g])) for n, g in enumerate(groups.values())}
        for u in caption_units(page, list(b.get("caption_ids") or [])):
            uh = home(_union([box[i] for i in u]), rows=False)
            got = [(gap, n) for gap, n in caption_candidates(page, u, rects) if owners[n] is uh]
            if got:
                parts[got[0][1]]["caption_ids"] += u
            elif uh is not None and all(o is not uh for o in owners):
                loose.append(({"type": "caption", "ids": list(u)}, uh))
            else:
                parts[0]["caption_ids"] += u
        plan[k] = list(zip(parts, owners)) + loose
    if not plan:
        return 0
    # (what stands under the heading it is read under keeps its place; the rest goes to its own)
    kept: list[dict] = []
    moving: list[tuple[dict, dict]] = []
    for k, b in enumerate(blocks):
        if k not in plan:
            kept.append(b)
            continue
        cur = section(k)
        for part, h in plan[k]:
            (kept.append(part) if h is cur else moving.append((part, h)))
    for part, h in moving:
        _put_under(page, kept, part, h, is_head)
    labelled["blocks"] = [b for b in kept if _kept(b)]
    return len(moving)


def _put_under(page: dict, blocks: list[dict], part: dict, h: dict, is_head: set[int]) -> None:
    """Put a block into heading h's blocks (the blocks after h, up to the next of the headings
    is_head names, the running lines that close them aside), before the first of them printed
    below its first piece."""
    box = _boxes(page)

    def anchor(b: dict) -> list[float] | None:
        own = [i for i in block_ids(b) if i in box]
        return box[own[0]] if own else None
    hk = next(j for j, o in enumerate(blocks) if o is h)
    end = next((j for j in range(hk + 1, len(blocks)) if id(blocks[j]) in is_head), len(blocks))
    while end > hk + 1 and blocks[end - 1]["type"] in STAY_PUT:
        end -= 1
    a = anchor(part)
    at = next((j for j in range(hk + 1, end) if a and anchor(blocks[j]) and anchor(blocks[j])[1] > a[1]), end)
    blocks.insert(at, part)


PICTURE_HOLDERS = ("image", "chart", "diagram", "kpi_tiles")


def _is_picture(i: str) -> bool:
    return re.match(r"^p\d+-i\d+$", i) is not None


def pictures_swapped_back(page: dict, labelled: dict) -> int:
    """Two blocks that each hold one picture and no data read from it (an image, a chart with no
    points yet, KPI tiles shown as a picture), read under different headings of the page, where
    each one's picture is printed under the OTHER one's heading: they take back each other's (a
    chart given the tiles' picture under the next question, and the tiles given the chart). A
    drawn shape of such a block printed under no heading, or another heading than its picture
    (the page's rule across its top), goes to decoration. Returns how many pictures moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    heads, _hbox, home = _heading_homes(page, labelled)
    if len(heads) < 2:
        return 0
    is_head = {id(h) for h in heads}

    def section(k: int):
        return next((blocks[j] for j in range(k, -1, -1) if id(blocks[j]) in is_head), None)
    one: dict[int, str] = {}
    for k, b in enumerate(blocks):
        if b["type"] not in PICTURE_HOLDERS or b.get("source") == "picture" or b.get("points"):
            continue
        pics = [i for i in block_ids(b) if _is_picture(i) and i in box]
        if len(pics) == 1:
            one[k] = pics[0]
    pairs = []
    for a in sorted(one):
        for c in sorted(one):
            if c <= a or any(a in p_ or c in p_ for p_ in pairs):
                continue
            sa, sc = section(a), section(c)
            if sa is None or sc is None or sa is sc:
                continue
            if home(box[one[a]], rows=False) is sc and home(box[one[c]], rows=False) is sa:
                pairs.append((a, c))
    if not pairs:
        return 0
    deco = next((b for b in blocks if b["type"] == "decoration"), None)
    for a, c in pairs:
        swap = {one[a]: one[c], one[c]: one[a]}
        for k in (a, c):
            for holder, key in _slots(blocks[k]):
                holder[key] = [swap.get(i, i) for i in holder[key]]
        for k in (a, c):
            b = blocks[k]
            pic = one[c] if k == a else one[a]
            hp = home(box[pic], rows=False)
            stray = [i for i in b.get("ids") or () if not _is_text(i) and not _is_picture(i) and i in box
                     and home(box[i], rows=False) is not hp]
            if stray:
                _drop(b, set(stray))
                if deco is None:
                    blocks.append({"type": "decoration", "ids": []})
                    deco = blocks[-1]
                deco["ids"] += stray
    return 2 * len(pairs)


def pictures_under_headings(page: dict, labelled: dict) -> int:
    """On a page of panels under their own headings, each picture block sits in the panel of its
    heading: the heading set at the left of the picture's row (a row's label), else the heading
    printed nearest above it in the same column (a heading's column runs from its left edge to the
    next heading on its row, or the page's edge). A picture block whose
    pictures sit under different headings stays as labelled. Each block goes to the end of its
    heading's section (the blocks read
    after that heading, up to the next heading). Text never moves, only picture blocks. Returns how
    many picture blocks moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    heads, _hbox, where_is = _heading_homes(page, labelled)
    if len(heads) < 2:
        return 0

    def home(i: str):
        return where_is(box[i])
    moved = 0
    for b in [b for b in blocks if b["type"] == "image" and b.get("source") != "picture"]:
        pics = [i for i in b.get("ids") or () if i in box and not _is_text(i)]
        if not pics:
            continue
        where = {i: home(i) for i in pics}
        if any(h is None for h in where.values()):
            continue
        groups: dict[int, list[str]] = {}
        for i in pics:
            groups.setdefault(id(where[i]), []).append(i)
        if len(groups) > 1:
            continue                                  # (pictures under several headings: left as labelled)
        parts = [{**{k: v for k, v in b.items() if k not in ("ids", "caption_ids")}, "ids": g, "caption_ids": []}
                 for g in groups.values()]
        owners = [where[g[0]] for g in groups.values()]
        if len(parts) == 1:
            parts[0]["caption_ids"] = list(b.get("caption_ids") or [])
        else:
            rects = {n: (n, _union([box[i] for i in g])) for n, g in enumerate(groups.values())}
            for u in caption_units(page, list(b.get("caption_ids") or [])):
                got = caption_candidates(page, u, rects)
                parts[got[0][1] if got else 0]["caption_ids"] += u
        # (out of its place: each part goes to the end of its heading's section)
        blocks = labelled["blocks"]
        at = next(k for k, o in enumerate(blocks) if o is b)
        cur = max((k for k, o in enumerate(blocks[:at]) if any(o is h for h in heads)), default=None)
        if len(parts) == 1 and cur is not None and blocks[cur] is owners[0]:
            continue                                  # (already in its own heading's section)
        del blocks[at]
        for part, h in zip(parts, owners):
            hk = next(k for k, o in enumerate(blocks) if o is h)
            end = next((k for k in range(hk + 1, len(blocks)) if any(blocks[k] is o for o in heads)), len(blocks))
            while end > hk + 1 and blocks[end - 1]["type"] in STAY_PUT:
                end -= 1
            blocks.insert(end, part)
        moved += 1
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
    return moved


def panel_photos(page: dict, labelled: dict) -> int:
    """A picture put in decoration that only a panel's heading is printed over (no paragraph, list
    or tile text on it) shows that panel: it is the panel's picture, an image block right after
    that heading. A picture behind running text or numbers stays a backdrop. Returns how many."""
    blocks = labelled["blocks"]
    owner = _owner(blocks)
    area_p = max(page["width"] * page["height"], 1.0)
    title = set(labelled.get("title_ids") or ())
    made = 0
    for im in page["images"]:
        i = im["id"]
        b = im["bbox"]
        if owner.get(i) is None or blocks[owner[i]]["type"] != "decoration" or im.get("hidden") or im.get("plain"):
            continue
        if (b[2] - b[0]) * (b[3] - b[1]) >= BACKGROUND * area_p:
            continue
        on = [t["id"] for t in page["text"] if _inside(t["bbox"], pymupdf.Rect(b))]
        heads = {owner.get(t) for t in on}
        if not on or any(h is None or blocks[h]["type"] != "heading" for h in heads) or set(on) & title:
            continue
        head = blocks[max(heads)]
        _drop(blocks[owner[i]], {i})
        at = next(k for k, o in enumerate(blocks) if o is head) + 1
        while at < len(blocks) and blocks[at].get("panel_picture"):
            at += 1                               # (after the panel's pictures placed before it, in page order)
        blocks.insert(at, {"type": "image", "image_kind": "photo", "ids": [i], "caption_ids": [], "panel_picture": True})
        owner = _owner(blocks)
        made += 1
    if made:
        labelled["blocks"] = [b for b in blocks if _kept(b)]
    return made


def page_numbers_out(page: dict, labelled: dict) -> int:
    """A bare page number (digits, roman numerals and marks only) held by a figure is the page's
    number: it goes to a header_footer block, never into a chart, table or diagram (its cut would
    reach the page's corner). Returns how many moved."""
    blocks = labelled["blocks"]
    text = {t["id"]: t["text"] for t in page["text"]}
    gone = [i for b in blocks if b["type"] in FIGURES for i in block_ids(b)
            if i in text and _BARE.fullmatch(text[i].strip()) and any(c.isdigit() for c in text[i])
            and i not in {p.get("value_id") for p in b.get("points") or ()}
            and not any(i in row_cell for row in (b.get("rows") or []) + (b.get("header_rows") or []) for row_cell in row)]
    box = _boxes(page)
    # (only a number printed in the page's top or bottom margin: above or below all the figure's other pieces)
    keep = []
    for i in gone:
        b = next(o for o in blocks if i in block_ids(o))
        rest = [box[j] for j in block_ids(b) if j != i and j in box]
        if rest and (box[i][1] >= max(r[3] for r in rest) or box[i][3] <= min(r[1] for r in rest)):
            keep.append(i)
    if not keep:
        return 0
    for b in blocks:
        _drop(b, set(keep))
    foot = next((b for b in blocks if b["type"] == "header_footer"), None)
    if foot is None:
        blocks.append({"type": "header_footer", "ids": []})
        foot = blocks[-1]
    foot["ids"] += keep
    labelled["blocks"] = [b for b in blocks if _kept(b) or b["type"] in FIGURES]
    return len(keep)


def figure_sig(labelled: dict, page: dict) -> dict:
    """What two readings of a page must agree on: its title, whether it carries on the page before,
    and its figures (each one's type, title and, for charts and diagrams, its pictures and shapes)."""
    text = {t["id"]: t["text"] for t in page["text"]}
    figs = []
    for b in labelled["blocks"]:
        if b["type"] not in FIGURES or b.get("source") == "picture":
            continue
        title = _norm(" ".join(text.get(i, "") for i in b.get("title_ids") or ()))
        graphic = [] if b["type"] == "table" else sorted(i for i in block_ids(b) if not _is_text(i))
        figs.append([b["type"], title, graphic])
    return {"title": _norm(labelled.get("page_title")), "continues_previous": bool(labelled.get("continues_previous")),
            "figures": sorted(figs)}


def _sig_diff(a: dict, b: dict) -> list[str]:
    out = []
    if a["title"] != b["title"]:
        out.append("title")
    if a["continues_previous"] != b["continues_previous"]:
        out.append("continues_previous")
    if len(a["figures"]) != len(b["figures"]):
        out.append("figure count")
    elif [f[:2] for f in a["figures"]] != [f[:2] for f in b["figures"]]:
        out.append("figure titles")
    elif a["figures"] != b["figures"]:
        out.append("figure pieces")
    return out


def union_pieces(first: dict, other: dict, page: dict | None = None) -> None:
    """Two readings with the same figures (types and titles alike): each figure of the first takes
    the pictures and shapes the second's matching figure holds too (matched in the order of
    (type, title)), from wherever the first had put them, when they touch the figure's own pictures
    and shapes (within the page's spacing: never a piece printed away from it, such as an arrow by
    a tile's number)."""
    box = _boxes(page) if page else {}
    gap = spacing(page) if page else 0.0
    def key(b: dict) -> tuple:
        return b["type"], " ".join(i for i in b.get("title_ids") or ())
    fa = sorted((b for b in first["blocks"] if b["type"] in FIGURES and b.get("source") != "picture"), key=key)
    fb = sorted((b for b in other["blocks"] if b["type"] in FIGURES and b.get("source") != "picture"), key=key)
    for a, b in zip(fa, fb):
        have = set(block_ids(a))
        extra = [i for i in block_ids(b) if not _is_text(i) and i not in have]
        if page:
            own = [box[i] for i in have if not _is_text(i) and i in box]
            extra = [i for i in extra if i in box and any(_gap(box[i], r) <= gap for r in own)]
        if not extra:
            continue
        for o in first["blocks"]:
            if o is not a:
                _drop(o, set(extra))
        a.setdefault("ids", []).extend(extra)
    first["blocks"] = [b for b in first["blocks"] if _kept(b) or b["type"] in FIGURES]


def tie_text(page: dict, readings: list[dict]) -> str:
    """Both readings of a page, as the tie-break call reads them: title, then each figure with its
    title, box and pictures and shapes; then the pictures and shapes in no figure of that reading
    that the other reading puts in one."""
    w, h = page["width"], page["height"]
    box = _boxes(page)
    text = {t["id"]: t["text"] for t in page["text"]}
    by_id = {p["id"]: p for kind in ("images", "drawings") for p in page[kind]}
    in_fig = [{i for b in r["blocks"] if b["type"] in FIGURES for i in block_ids(b) if not _is_text(i)} for r in readings]
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale."]
    for n, (tag, r) in enumerate(zip("AB", readings)):
        owner = _owner(r["blocks"])
        rows += ["", f"READING {tag}:", f"  page title: {r.get('page_title') or '(none)'}"
                 + (f" (lines {', '.join(r.get('title_ids') or [])})" if r.get("title_ids") else ""),
                 f"  continues the page before: {'yes' if r.get('continues_previous') else 'no'}"]
        figs = [b for b in r["blocks"] if b["type"] in FIGURES]
        for j, b in enumerate(figs, 1):
            title = " ".join(text.get(i, "") for i in b.get("title_ids") or ()) or "(none among the lines)"
            shapes = [i for i in block_ids(b) if not _is_text(i) and i in by_id]
            area = _union([box[i] for i in block_ids(b) if i in box])
            kind = b.get("chart_kind") or b.get("diagram_kind") or ""
            listed = ", ".join(f"{i} {_scale(by_id[i]['bbox'], w, h)}" for i in shapes[:30])
            more = f" and {len(shapes) - 30} more" if len(shapes) > 30 else ""
            rows.append(f"  figure {j}: {b['type']} {kind} | title: {title} | box "
                        f"{_scale(area, w, h) if area is not None else '-'} | pictures and shapes: {listed or 'none'}{more}")
        if not figs:
            rows.append("  figures: none")
        # (by position, then id: the request is the same on every run, whatever order the set holds)
        other = sorted(in_fig[1 - n] - in_fig[n], key=lambda i: (box[i][1], box[i][0], i))
        if other:
            rows.append("  in no figure here: " + ", ".join(
                f"{i} {_scale(by_id[i]['bbox'], w, h)} ({r['blocks'][owner[i]]['type'] if i in owner else 'no block'})"
                for i in other if i in by_id))
    return "\n".join(rows)


def chart_sig(answer: dict, shapes: set[str]) -> list:
    """What two readings of a chart area must agree on: how many charts, their titles, their pieces."""
    out = []
    for c in (answer or {}).get("charts") or ():
        title = _norm(c.get("title")) or _norm(" ".join(c.get("title_ids") or ()))
        out.append([title, sorted(i for i in c.get("piece_ids") or () if i in shapes)])
    return sorted(out)


def union_chart_pieces(first: dict, other: dict, shapes: set[str], boxes: dict | None = None, gap: float = 0.0) -> dict:
    """The first reading of a chart area, each chart with the pictures and shapes the second
    reading's chart of the same title holds too (none of them then part of no chart), when `boxes`
    are given only those touching the chart's own pieces (within `gap`)."""
    out = copy.deepcopy(first)

    def title(c: dict) -> str:
        return _norm(c.get("title")) or _norm(" ".join(c.get("title_ids") or ()))
    pairs = zip(sorted(out.get("charts") or [], key=title), sorted((other or {}).get("charts") or [], key=title))
    taken: set[str] = set()
    for a, b in pairs:
        got = list(a.get("piece_ids") or [])
        more = [i for i in b.get("piece_ids") or () if i in shapes and i not in got]
        if boxes:
            mine = [boxes[i] for i in got if i in boxes]
            more = [i for i in more if i in boxes and any(_gap(boxes[i], r) <= gap for r in mine)]
        got += more
        a["piece_ids"] = got
        taken |= set(got)
    for c in out.get("charts") or ():          # (a piece one chart takes leaves the others)
        mine = [i for i in c.get("piece_ids") or ()]
        c["piece_ids"] = [i for i in mine if i in taken]
    seen: set[str] = set()
    for c in out.get("charts") or ():
        c["piece_ids"] = [i for i in c["piece_ids"] if not (i in seen or seen.add(i))]
    out["not_chart_ids"] = [i for i in out.get("not_chart_ids") or () if i not in taken]
    return out


def chart_tie_text(job: dict, answers: list[dict]) -> str:
    rows = [job["text"]]
    for tag, a in zip("AB", answers):
        rows += ["", f"READING {tag}:"]
        charts = (a or {}).get("charts") or []
        for j, c in enumerate(charts, 1):
            pcs = [i for i in c.get("piece_ids") or () if i in job["shapes"]]
            rows.append(f"  chart {j}: {c.get('chart_kind') or ''} | title: {c.get('title') or '(none)'}"
                        f" ({', '.join(c.get('title_ids') or []) or 'no title line'}) | {len(c.get('points') or [])} points"
                        f" | pictures and shapes: {', '.join(pcs) or 'none'}")
        if not charts:
            rows.append("  charts: none")
        rest = [i for i in (a or {}).get("not_chart_ids") or () if i in job["shapes"]]
        if rest:
            rows.append(f"  part of no chart: {', '.join(rest)}")
    return "\n".join(rows)


# ---------------------------------------------------------------------------------------------
# post-steps on a page's own geometry and styles (no model call)

SMALLER = 0.85              # a line set this much smaller than a heading's own lines is no part of it
_MARKED = re.compile(r"^\s*([^\w\s(\[{'\"‘“‹«$€£¥₹%#*+])\s+\S")


def _style(t: dict) -> tuple:
    return round(float(t.get("size") or 0) * 2) / 2, bool(t.get("bold")), t.get("colour")


def _lettered(text: str) -> bool:
    return any(ch.isalpha() for ch in text)


def headings_by_style(page: dict, labelled: dict) -> int:
    """A heading block (not the page's title) that holds lines set much smaller than its own
    largest lines (a tile's label and a description run into a card's name), or a bare number set
    apart from it (a card's badge), keeps only its heading lines; the others are blocks of their
    own, after it, in the order they are printed: a run of lines in one style is a paragraph (two
    lines or more) or a label. A small mark set right by a heading line (a footnote mark) stays.
    Returns how many blocks were made."""
    text = {t["id"]: t for t in page["text"]}
    title = set(labelled.get("title_ids") or ())
    out: list[dict] = []
    made = 0
    box = _boxes(page)
    for b in labelled["blocks"]:
        every = list(b.get("ids") or ())
        ids = [i for i in every if i in text]
        if b["type"] != "heading" or set(every) & title or len(ids) < 2:
            out.append(b)
            continue
        lettered = [i for i in ids if _lettered(text[i]["text"])]
        if not lettered:
            out.append(b)
            continue
        big = max(float(text[i]["size"] or 0) for i in lettered)
        keep = [i for i in lettered if float(text[i]["size"] or 0) >= SMALLER * big]

        def by_keep(i: str) -> bool:                # (set on a heading line's row, right by it)
            a = text[i]["bbox"]
            return any(_overlap(a[1], a[3], text[k]["bbox"][1], text[k]["bbox"][3]) > 0.5 * min(a[3] - a[1], text[k]["bbox"][3] - text[k]["bbox"][1])
                       and _gap(a, text[k]["bbox"]) <= big for k in keep)
        styles = {_style(text[k]) for k in keep}
        cut = [i for i in ids if i not in keep and not by_keep(i)
               and (float(text[i]["size"] or 0) < SMALLER * big
                    or (not _lettered(text[i]["text"]) and _style(text[i]) not in styles))]
        if not cut or not [i for i in ids if i not in cut]:
            out.append(b)
            continue
        # (a shape or picture behind a line that leaves goes with it: a badge's disc with its number)
        backs = {i: next((c for c in cut if _inside(box[c], pymupdf.Rect(box[i]))), None) for i in every
                 if i not in text and i in box}
        head = {**b, "ids": [i for i in every if i not in cut and backs.get(i) is None]}
        runs: list[list[str]] = []
        for i in sorted(cut, key=lambda i: (text[i]["bbox"][1], text[i]["bbox"][0])):
            last = runs[-1][-1] if runs else None
            if last and _style(text[last]) == _style(text[i]) and _lettered(text[i]["text"]) == _lettered(text[last]["text"]) \
                    and 0 <= text[i]["bbox"][1] - text[last]["bbox"][3] <= text[last]["bbox"][3] - text[last]["bbox"][1]:
                runs[-1].append(i)
            else:
                runs.append([i])
        # (the parts in the order they are printed: a page range over a contents entry before it, a
        # card's label and description under its name after it)
        parts = [(min(text[i]["bbox"][1] for i in head["ids"] if i in text), 0, head)]
        for r in runs:
            parts.append((text[r[0]]["bbox"][1], 1, {"type": "paragraph" if len(r) > 1 else "label",
                                                      "ids": r + [i for i, c in backs.items() if c in r]}))
            made += 1
        # (a part on the heading's own first row reads after it)
        top = parts[0][0]
        hh = min(text[i]["bbox"][3] - text[i]["bbox"][1] for i in head["ids"] if i in text)
        out += [p for _y, _k, p in sorted(parts, key=lambda x: (x[0] if abs(x[0] - top) > 0.5 * hh else top, x[1]))]
    labelled["blocks"] = out
    return made


def marked_lines_to_list(page: dict, labelled: dict) -> int:
    """A paragraph whose lines start with list marks (two or more lines with the same mark, the
    first line among them) is a list: each marked line starts an item, a line without a mark
    carries on the item above; marks set further right are a level deeper. Returns how many."""
    text = {t["id"]: t for t in page["text"]}
    made = 0
    for k, b in enumerate(labelled["blocks"]):
        ids = list(b.get("ids") or ())
        if b["type"] != "paragraph" or len(ids) < 2 or any(i not in text for i in ids):
            continue
        marks = [_MARKED.match(text[i]["text"]) for i in ids]
        if not marks[0]:
            continue
        same = [m.group(1) for m in marks if m]
        if max(same.count(c) for c in set(same)) < 2:
            continue
        lefts = sorted({round(text[i]["bbox"][0]) for i, m in zip(ids, marks) if m})
        items: list[dict] = []
        for i, m in zip(ids, marks):
            if m:
                x = round(text[i]["bbox"][0])
                level = 1 + sum(1 for v in lefts if v < x - spacing(page) / 2)
                items.append({"ids": [i], "level": min(level, 3)})
            else:
                items[-1]["ids"].append(i)
        labelled["blocks"][k] = {"type": "list", "ordered": False, "start": 1, "items": items,
                                 **({"continues_previous": True} if b.get("continues_previous") else {})}
        made += 1
    return made


def lists_nested_by_indent(page: dict, labelled: dict) -> int:
    """A list's levels as printed, by its marked lines' indents: a later line of an item that starts
    with a list mark (a dash, a symbol or a bullet: never text's own & or /) and is set at least a
    type size further right than the item's first line starts a sub-item (a line without a mark
    carries on the item above it); an item whose first line is marked and set that much further
    right than the item above it, under it, is a level deeper than that item (an item set back to
    an indent above takes that indent's level; marks a few points out of line stay siblings).
    Under an item whose own first line has no mark (a lead-in, "…contribution towards:"), its marked
    lines are its points wherever they are set right of it (a quarter of a type size: more than
    the slack of a wrapped line's start), the way they nest under it. Levels only ever deepen (to
    3 at most); items side by side in columns are not stacked, so they nest nothing. Returns how
    many items are new or set deeper."""
    text = {t["id"]: t for t in page["text"]}
    gap = spacing(page)                   # (a level deeper: set at least a type size further right)

    def deeper(x: float, of: float, lead: bool) -> bool:
        """Set a level deeper than a line at `of`: a type size further right, or under a lead-in
        (`lead`: a line with no mark) a quarter of one."""
        return x > of + (gap / 4 if lead else gap)

    def marked(i: str) -> bool:                # (a list mark: a dash, a symbol or a bullet, never text's & or /)
        m = _MARKED.match(text[i]["text"]) if i in text else None
        if not m:
            return False
        ch = m.group(1)
        return unicodedata.category(ch) in ("Pd", "Sm", "So") or "BULLET" in unicodedata.name(ch, "")
    made = 0
    for b in labelled["blocks"]:
        if b["type"] != "list" or not b.get("items"):
            continue
        before = {(tuple(it.get("ids") or ()), int(it.get("level") or 1)) for it in b["items"]}
        out: list[dict] = []
        for it in b["items"]:
            ids = list(it.get("ids") or ())
            first = next((i for i in ids if i in text), None)
            if first is None:
                out.append(it)
                continue
            cur = {**it, "ids": []}
            out.append(cur)
            for j, i in enumerate(ids):
                if j and i in text and marked(i) and deeper(text[i]["bbox"][0], text[first]["bbox"][0], not marked(first)):
                    cur = {"ids": [i], "level": int(it.get("level") or 1)}
                    out.append(cur)
                else:
                    cur["ids"].append(i)
        stack: list[tuple[float, int, bool]] = []    # (indent, level, a lead-in) of the items above, outermost first
        prev = None
        for it in out:
            first = next((i for i in it.get("ids") or () if i in text), None)
            if first is None:
                continue
            r = text[first]["bbox"]
            lvl = int(it.get("level") or 1)
            under = prev is not None and r[1] >= prev[1] and r[0] < prev[2]
            if not under:
                stack = []
            while stack and r[0] < stack[-1][0] - gap:
                stack.pop()
            if stack and marked(first):
                x, top, lead = stack[-1]
                want = top + 1 if deeper(r[0], x, lead) else top
                if want > lvl:
                    it["level"] = lvl = min(want, 3)
            if not stack or r[0] > stack[-1][0] + gap:
                stack.append((r[0], lvl, not marked(first)))
            prev = r
        b["items"] = out
        made += sum(1 for it in out if (tuple(it.get("ids") or ()), int(it.get("level") or 1)) not in before)
    return made


LIST_HEAD_SIZE = 1.15       # an unmarked first line set this many times its marked items' type size heads the list


def _list_marked(t: dict) -> bool:
    """A line that starts with a list mark, or is a list mark alone (a dash, a symbol or a bullet)."""
    s = str(t.get("text") or "").strip()
    if _MARKED.match(s):
        return True
    return len(s) == 1 and (unicodedata.category(s) in ("Pd", "Sm", "So") or "BULLET" in unicodedata.name(s, ""))


def list_heads_out(page: dict, labelled: dict) -> int:
    """A list whose first item is a line with no list mark, set above the items after it in a larger
    type (LIST_HEAD_SIZE times theirs), while those items start with list marks (two or more, and
    most of them), is headed by that line: a column's or panel's title read as its first item. The
    line becomes a heading block right before the list. Returns how many lists lost such a line."""
    text = {t["id"]: t for t in page["text"]}
    title = set(labelled.get("title_ids") or ())
    out: list[dict] = []
    made = 0
    for b in labelled["blocks"]:
        items = b.get("items") or []
        out.append(b)
        if b["type"] != "list" or len(items) < 3:
            continue
        first = [i for i in items[0].get("ids") or () if i in text]
        rest = [r for it in items[1:] if (r := [i for i in it.get("ids") or () if i in text])]
        if not first or set(first) & title or _list_marked(text[first[0]]) or not rest:
            continue
        marked = [r for r in rest if _list_marked(text[r[0]])]
        if len(marked) < 2 or 2 * len(marked) < len(rest):
            continue
        size = statistics.median(float(text[r[0]]["size"] or 0) for r in marked)
        if not size or min(float(text[i]["size"] or 0) for i in first) < LIST_HEAD_SIZE * size:
            continue
        if max(text[i]["bbox"][3] for i in first) > min(text[r[0]]["bbox"][1] for r in rest) + 1:
            continue                              # (set above the items, not beside them)
        out[-1:] = [{"type": "heading", "level": 2, "ids": list(items[0].get("ids") or ())},
                    {**b, "items": items[1:]}]
        made += 1
    labelled["blocks"] = out
    return made


NOTE_TYPES = ("paragraph", "footnote", "note")
_NOTE_MARK = re.compile(r"^[(\[]?(\d{1,3}|[A-Za-z]|[ivxlcdm]{1,6}|[IVXLCDM]{1,6})[.)\]]$")
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def _mark_counts(marks: list[str]) -> bool:
    """Lone marks ("(1)", "b.", "(iii)") counting up by one, read as numbers, letters or roman numerals."""
    got = [_NOTE_MARK.match(m.strip()).group(1) for m in marks]

    def roman(s: str) -> int | None:
        v = [_ROMAN.get(c) for c in s.lower()]
        if None in v:
            return None
        return sum(-x if k + 1 < len(v) and x < v[k + 1] else x for k, x in enumerate(v))
    reads = [[int(g) if g.isdigit() else None for g in got],
             [ord(g.lower()) - 96 if len(g) == 1 and g.isalpha() else None for g in got],
             [roman(g) if g.isalpha() else None for g in got]]
    return any(None not in r and all(b == a + 1 for a, b in zip(r, r[1:])) for r in reads)


def numbered_notes(page: dict, labelled: dict) -> int:
    """A text block holding two or more lone number marks ("(1)", "2.", "(b)") set one under the
    other at one indent, each with text on its row to its right, counting up by one, is a run of
    numbered notes read as one block: each mark starts a block of the block's type (the mark, its
    row and the lines under it, up to the next mark's row); lines above the first mark (a lead-in
    such as "Notes:") stay a block of their own. Returns how many blocks were added."""
    text = {t["id"]: t for t in page["text"]}
    out: list[dict] = []
    made = 0
    for b in labelled["blocks"]:
        ids = list(b.get("ids") or ())
        if b["type"] not in NOTE_TYPES or len(ids) < 4 or any(i not in text for i in ids):
            out.append(b)
            continue

        def row_of(m: str, i: str) -> bool:
            a, c = text[m]["bbox"], text[i]["bbox"]
            return _overlap(a[1], a[3], c[1], c[3]) > 0.5 * min(a[3] - a[1], c[3] - c[1])
        marks = sorted((m for m in ids if _NOTE_MARK.match(text[m]["text"].strip())
                        and any(i != m and text[i]["bbox"][0] >= text[m]["bbox"][2] and row_of(m, i) for i in ids)),
                       key=lambda m: text[m]["bbox"][1])
        size = max((float(text[m]["size"] or 0) for m in marks), default=0.0)
        if len(marks) < 2 or not _mark_counts([text[m]["text"] for m in marks]) \
                or max(text[m]["bbox"][0] for m in marks) - min(text[m]["bbox"][0] for m in marks) > size:
            out.append(b)
            continue
        tops = [text[m]["bbox"][1] - 0.5 * (text[m]["bbox"][3] - text[m]["bbox"][1]) for m in marks]
        groups: list[list[str]] = [[] for _ in range(len(marks) + 1)]
        for i in ids:
            if i not in marks:
                groups[sum(1 for t in tops if text[i]["bbox"][1] >= t)].append(i)
        keep = {k: v for k, v in b.items() if k not in ("ids", "continues_previous")}
        parts = []
        for g, gids in enumerate(groups):
            gids = ([marks[g - 1]] if g else []) + gids
            if gids:
                parts.append({**keep, "ids": gids, **({"continues_previous": True} if b.get("continues_previous") and not parts else {})})
        out += parts
        made += len(parts) - 1
    labelled["blocks"] = out
    return made


GRID_TYPES = NOTE_TYPES
GRID_GAP = 1.5              # a gap this many type sizes wide between two lines on a row sets them in separate columns
GRID_ROWS = 3               # rows with lines in two columns or more, at least this many, make a grid...
GRID_COLUMNS = 3            # ...set at this many column starts or more, each shared by two of those rows or more
GRID_SCHEMA = _obj({"kind": _one_of(["table", "columns"])})
GRID_PROMPT = """You labelled ONE page of a PDF. The lines listed below were read as ONE text block, but they are set in aligned columns. Look at the page picture and say what they are, BY HOW THEY READ: "table" when they form a table, each row read across (an item and its parts side by side on one row, such as a name, a separator and its description, its wrapped lines staying in their own column); "columns" when they are running text set in columns side by side, each column read top to bottom on its own (sentences that carry on down a column)."""


def _grid_rows(ts: list[dict]) -> list[list[dict]]:
    """Lines in rows (their boxes overlapping on half the smaller height), top to bottom, each left to right."""
    rows: list[tuple[list[float], list[dict]]] = []
    for t in sorted(ts, key=lambda t: (t["bbox"][1], t["bbox"][0])):
        b = t["bbox"]
        for box, row in rows:
            if _overlap(b[1], b[3], box[1], box[3]) > 0.5 * min(b[3] - b[1], box[3] - box[1]):
                row.append(t)
                box[1], box[3] = min(box[1], b[1]), max(box[3], b[3])
                break
        else:
            rows.append(([b[0], b[1], b[2], b[3]], [t]))
    return [sorted(row, key=lambda t: t["bbox"][0]) for _box, row in rows]


def _grid_cells(row: list[dict]) -> list[list[dict]]:
    cells: list[list[dict]] = []
    for t in row:
        size = float(t["size"] or (t["bbox"][3] - t["bbox"][1]))
        if cells and t["bbox"][0] - cells[-1][-1]["bbox"][2] < GRID_GAP * size:
            cells[-1].append(t)
        else:
            cells.append([t])
    return cells


def text_grid(page: dict, block: dict) -> dict | None:
    """A text block's lines set in aligned columns (lone note marks aside): GRID_ROWS rows or more
    with lines in two columns or more (GRID_GAP apart), at GRID_COLUMNS column starts or more, each
    start shared by two such rows. Returns the grid as rows of cells by column, from its first such
    row to its last, with the rows under it that only carry on a column's text, or None."""
    text = {t["id"]: t for t in page["text"]}
    ts = [text[i] for i in block.get("ids") or () if i in text and not _NOTE_MARK.match(text[i]["text"].strip())]
    if len(ts) < 2 * GRID_ROWS:
        return None
    size = statistics.median(float(t["size"] or (t["bbox"][3] - t["bbox"][1])) for t in ts)
    rows = [_grid_cells(r) for r in _grid_rows(ts)]
    starts: list[list] = []
    for k, cells in enumerate(rows):
        if len(cells) < 2:
            continue
        for c in cells:
            x = c[0]["bbox"][0]
            hit = next((s for s in starts if abs(s[0] - x) <= size), None)
            if hit is None:
                starts.append([x, {k}])
            else:
                hit[1].add(k)
    cols = sorted(s[0] for s in starts if len(s[1]) >= 2)
    if len(cols) < GRID_COLUMNS:
        return None
    at = lambda c: max((j for j, x in enumerate(cols) if x <= c[0]["bbox"][0] + size), default=0)
    anchors = [k for k, cells in enumerate(rows) if len(cells) >= 2
               and all(any(abs(c[0]["bbox"][0] - x) <= size for x in cols) for c in cells)]
    if len(anchors) < GRID_ROWS:
        return None
    out: list[list[list[str]]] = []
    for k in range(anchors[0], len(rows)):
        cells = rows[k]
        carry = out and all(at(c) > 0 for c in cells) and (k > anchors[-1] or len(cells) == 1)
        if k > anchors[-1] and not carry:
            break
        if carry:                                 # (a column's text carried onto the next line)
            for c in cells:
                out[-1][at(c)] += [t["id"] for t in c]
            continue
        row: list[list[str]] = [[] for _ in cols]
        for c in cells:
            row[at(c)] += [t["id"] for t in c]
        out.append(row)
    return {"rows": out, "ids": [i for r in out for c in r for i in c]}


def _segments(ids: list[str], box: dict, gutter: float) -> list[list[str]]:
    """Lines in their reading segments: a clear vertical strip wider than `gutter` (crossed by no line)
    parts columns, each read on its own, left to right; bands of rows (parted by a gap of half the
    gutter) with no such strip read as one segment, top to bottom."""
    def split(ids: list[str], axis: int, gap: float) -> list[list[str]]:
        spans = sorted((box[i][axis], box[i][axis + 2], i) for i in ids)
        groups, reach = [[spans[0][2]]], spans[0][1]
        for a, z, i in spans[1:]:
            if a - reach > gap:
                groups.append([])
            groups[-1].append(i)
            reach = max(reach, z)
        return groups
    if len(ids) < 2:
        return [ids]
    cols = split(ids, 0, gutter)
    if len(cols) > 1:
        return [s for g in cols for s in _segments(g, box, gutter)]
    bands = split(ids, 1, gutter / 2)
    if len(bands) == 1:
        return [sorted(ids, key=lambda i: (box[i][1], box[i][0]))]
    out: list[list[str]] = []
    run: list[str] = []
    for g in bands:
        sub = _segments(g, box, gutter) if len(g) > 1 else [g]
        if len(sub) == 1:
            run += sorted(sub[0], key=lambda i: (box[i][1], box[i][0]))
        else:
            if run:
                out.append(run)
                run = []
            out += sub
    if run:
        out.append(run)
    return out


def side_by_side_stacks(page: dict, labelled: dict) -> int:
    """A paragraph holding stacks of short lines set side by side (two or more, each of two lines or
    more of words, sharing a right edge or a centre but not a left edge, as signatories are printed:
    each one's mark, title and number under each other) is read column by column: each segment of it
    (_segments: columns parted by a clear strip, read left to right) a paragraph of its own, and a
    segment parted again where a gap wider than a line falls between two of its lines. A grid whose
    columns share left edges (text_grid) is not this. Run after every call (each request's text stays
    as it was). Returns how many paragraphs were added."""
    text = {t["id"]: t for t in page["text"]}
    box = _boxes(page)
    gutter = spacing(page)
    added = 0
    out: list[dict] = []
    for b in labelled["blocks"]:
        ids = [i for i in b.get("ids") or () if i in text and i in box]
        if b["type"] != "paragraph" or len(ids) < 4 or len(ids) != len(b.get("ids") or ()) or text_grid(page, b):
            out.append(b)
            continue
        segs = _segments(ids, box, gutter)
        size = statistics.median(float(text[i]["size"] or (box[i][3] - box[i][1])) for i in ids)

        def stack(seg: list[str]) -> bool:
            if len(seg) < 2 or any(sum(c.isalpha() for c in text[i]["text"]) < 2 for i in seg):
                return False
            lefts = [box[i][0] for i in seg]
            rights = [box[i][2] for i in seg]
            mids = [(box[i][0] + box[i][2]) / 2 for i in seg]
            return max(lefts) - min(lefts) > size and (max(rights) - min(rights) <= size or max(mids) - min(mids) <= size)
        stacks = [g for g in segs if stack(g)]
        side = any(_overlap(min(box[i][1] for i in a), max(box[i][3] for i in a),
                            min(box[i][1] for i in c), max(box[i][3] for i in c)) > 0
                   for n, a in enumerate(stacks) for c in stacks[n + 1:])
        if len(stacks) < 2 or not side:
            out.append(b)
            continue
        parts: list[list[str]] = []
        for g in segs:
            g = sorted(g, key=lambda i: (box[i][1], box[i][0]))
            parts.append([g[0]])
            for a, c in zip(g, g[1:]):
                if box[c][1] - box[a][3] > max(box[a][3] - box[a][1], box[c][3] - box[c][1]):
                    parts.append([])
                parts[-1].append(c)
        keep = {k: v for k, v in b.items() if k not in ("ids", "continues_previous")}
        out += [{**keep, "ids": g, **({"continues_previous": True} if b.get("continues_previous") and n == 0 else {})}
                for n, g in enumerate(parts)]
        added += len(parts) - 1
    labelled["blocks"] = out
    return added


HEAD_OVER = 0.8             # a heading this share of whose width lies over a block's is set over that block's column


def headings_over_their_blocks(page: dict, labelled: dict) -> int:
    """A heading read right after a block it is printed over (wholly above it, HEAD_OVER of its width
    within the block's) heads that block: it goes before it. Blocks set clear of the heading's column
    (no part of their width under it), decoration and running lines are passed over to find that block;
    a block that already has a heading over its column right before it keeps its own. Never the page's
    title. Run after every call (each request's text stays as it was). Returns how many headings moved."""
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    moved = 0

    def area(b: dict) -> list[float] | None:
        got = [box[i] for i in block_ids(b) if i in box]
        return list(_union(got)) if got else None
    k = 0
    while k < len(labelled["blocks"]):
        blocks = labelled["blocks"]
        h = blocks[k]
        k += 1
        if h["type"] != "heading" or set(block_ids(h)) & title or not (hb := area(h)):
            continue
        j = k - 2
        while j >= 0 and (blocks[j]["type"] in STAY_PUT or not (a := area(blocks[j]))
                          or _overlap(a[0], a[2], hb[0], hb[2]) <= 0):
            j -= 1
        if j < 0 or blocks[j]["type"] == "heading":
            continue
        a = area(blocks[j])
        if a[1] < hb[3] or _overlap(a[0], a[2], hb[0], hb[2]) < HEAD_OVER * (hb[2] - hb[0]):
            continue
        before = next((blocks[i] for i in range(j - 1, -1, -1) if blocks[i]["type"] not in STAY_PUT and area(blocks[i])), None)
        if before is not None and before["type"] == "heading" and (pb := area(before)) and pb[3] <= a[1] \
                and _overlap(pb[0], pb[2], a[0], a[2]) >= HEAD_OVER * (pb[2] - pb[0]):
            continue
        labelled["blocks"] = blocks[:j] + [h] + blocks[j:k - 1] + blocks[k:]
        moved += 1
    return moved


CENTRED_ROWS = 4            # a paragraph of this many rows or more, each set centred, may be separate statements
CENTRED_SCHEMA = _obj({"kind": _one_of(["paragraph", "items"]), "groups": _arr(_obj({"ids": _IDS}))})
CENTRED_PROMPT = """You labelled ONE page of a PDF. The lines listed below were read as ONE paragraph; they are set centred, one under another. Look at the page picture and say how they read: "paragraph" when they are one running text (its sentences carry on from line to line); "items" when they are separate statements set one under another (awards, facts, figures, names), each of one line or more. For items, give groups: each statement's line ids, in reading order, every listed line in exactly one group."""


def centred_lines(page: dict, block: dict) -> list[list[str]] | None:
    """A paragraph's lines set centred one under another (CENTRED_ROWS rows or more, their centres
    within a type size of one another, their left edges spread over three type sizes or more): its
    rows of line ids, top to bottom, or None."""
    text = {t["id"]: t for t in page["text"]}
    ts = [text[i] for i in block.get("ids") or () if i in text]
    if block.get("type") != "paragraph" or len(ts) < CENTRED_ROWS:
        return None
    rows = _grid_rows(ts)
    if len(rows) < CENTRED_ROWS:
        return None
    size = statistics.median(float(t["size"] or (t["bbox"][3] - t["bbox"][1])) for t in ts)
    boxes = [(min(t["bbox"][0] for t in r), max(t["bbox"][2] for t in r)) for r in rows]
    centres = [(a + b) / 2 for a, b in boxes]
    if max(centres) - min(centres) > size or max(a for a, _b in boxes) - min(a for a, _b in boxes) < 3 * size:
        return None
    return [[t["id"] for t in r] for r in rows]


def centred_job(page: dict, block: dict) -> str:
    return grid_job(page, block)


def apply_centred(labelled: dict, k: int, rows: list[list[str]], answer: dict | None) -> int:
    """The model's statements as blocks of the paragraph's type, one each, in reading order, when it
    reads the lines as items and its groups hold every line once, each a run of consecutive rows.
    Returns how many blocks were added."""
    if not answer or answer.get("kind") != "items":
        return 0
    order = [i for r in rows for i in r]
    row_of = {i: n for n, r in enumerate(rows) for i in r}
    groups = [[i for i in g.get("ids") or () if i in row_of] for g in answer.get("groups") or ()]
    groups = [g for g in groups if g]
    if len(groups) < 2 or sorted(i for g in groups for i in g) != sorted(order):
        return 0
    groups.sort(key=lambda g: min(row_of[i] for i in g))
    spans = [sorted({row_of[i] for i in g}) for g in groups]
    if any(s != list(range(s[0], s[-1] + 1)) for s in spans) or any(a[-1] >= b[0] for a, b in zip(spans, spans[1:])):
        return 0
    b = labelled["blocks"][k]
    rest = [i for i in b.get("ids") or () if i not in row_of]       # (a picture or shape in it stays with the first)
    keep = {x: v for x, v in b.items() if x not in ("ids", "continues_previous")}
    parts = [{**keep, "ids": sorted(g, key=order.index) + (rest if n == 0 else []),
              **({"continues_previous": True} if b.get("continues_previous") and n == 0 else {})} for n, g in enumerate(groups)]
    labelled["blocks"][k:k + 1] = parts
    return len(parts) - 1


def grid_job(page: dict, block: dict) -> str:
    text = {t["id"]: t for t in page["text"]}
    w, h = page["width"], page["height"]
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
            "LINES (id | box | type size | style | text):"]
    for i in block.get("ids") or ():
        if i in text:
            t = text[i]
            style = " ".join(x for x in ("bold" if t["bold"] else "", t["colour"]) if x)
            rows.append(f"{i} | {_scale(t['bbox'], w, h)} | {t['size']:g} | {style} | {t['text']}")
    return "\n".join(rows)


def apply_grid(page: dict, labelled: dict, k: int, grid: dict) -> bool:
    """The grid of block k as a table block in its place: the block's lines above the grid stay a
    block of its type before the table, its other lines one after it. Returns True when made."""
    b = labelled["blocks"][k]
    text = {t["id"]: t for t in page["text"]}
    held = set(grid["ids"])
    top = min(text[i]["bbox"][1] for i in held)
    ids = list(b.get("ids") or ())
    above = [i for i in ids if i not in held and (i not in text or text[i]["bbox"][1] < top)]
    below = [i for i in ids if i not in held and i not in above]
    keep = {x: v for x, v in b.items() if x not in ("ids", "continues_previous")}
    table = {"type": "table", "title_ids": [], "header_rows": [], "rows": grid["rows"], "note_ids": [], "ids": [],
             "from_text_grid": True}
    cols = max((len(r) for r in grid["rows"]), default=0)
    table["column_check"] = tables.columns(table, page)
    if table["column_check"].get("bands", cols) < cols:
        # (the grid's columns are where its lines start on their rows; the bands of tables.columns join
        # every line's span, so a line set across two of them — a group's name over its sub-items' column —
        # folds them into one: the grid's own cells stand)
        table["rows"] = [[list(c) for c in r] for r in grid["rows"]]
        table["column_check"] = {**table["column_check"], "grid_columns_kept": cols}
    parts = ([{**keep, "ids": above, **({"continues_previous": True} if b.get("continues_previous") else {})}] if above else []) + \
        [table] + ([{**keep, "ids": below}] if below else [])
    labelled["blocks"][k:k + 1] = parts
    return True


def tagline_after_title(page: dict, labelled: dict) -> int:
    """A heading printed on the page title's own row (a tagline in the title bar) reads right after
    the title, wherever the labels put it. Returns 1 when one moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    head = next((b for b in blocks if b["type"] == "heading" and set(block_ids(b)) & title), None)
    tr = _union([box[i] for i in title if i in box])
    if head is None or tr is None:
        return 0
    tags = []
    for b in blocks:
        r = _union([box[i] for i in block_ids(b) if i in box]) if b["type"] == "heading" and b is not head else None
        if r is not None and not set(block_ids(b)) & title and _overlap(r.y0, r.y1, tr.y0, tr.y1) >= 0.5 * min(r.height, tr.height):
            tags.append(b)
    if not tags:
        return 0
    # (only in a title band of its own: no other content line is set on the title's or the taglines' rows)
    band = _union([list(tr)] + [box[i] for b in tags for i in block_ids(b) if i in box])
    mine = set(title) | {i for b in tags for i in block_ids(b)}
    furniture = {i for b in blocks if b["type"] in STAY_PUT for i in block_ids(b)}
    if any(_is_text(t["id"]) and t["id"] not in mine and t["id"] not in furniture
           and band.y0 <= (t["bbox"][1] + t["bbox"][3]) / 2 <= band.y1 for t in page["text"]):
        return 0
    rest = [b for b in blocks if not any(b is t for t in tags)]
    tk = next(k for k, o in enumerate(rest) if o is head)
    new = rest[:tk + 1] + tags + rest[tk + 1:]
    if all(x is y for x, y in zip(new, blocks)):
        return 0
    labelled["blocks"] = new
    return len(tags)


def kicker_over_title(page: dict, labelled: dict) -> int:
    """A line printed over the page's title, alone on its row, centred on the title's own axis and
    set in the title's own style (size, weight, colour), that the labels read as the first line of
    a paragraph, is a heading of its own (level 2), right where it is: the title's kicker (the kind
    of document it heads). Returns 1 when one was made."""
    text = {t["id"]: t for t in page["text"]}
    title = [i for i in labelled.get("title_ids") or () if i in text]
    if not title:
        return 0
    tb = _union([text[i]["bbox"] for i in title])
    style = _style(text[title[0]])
    for k, b in enumerate(labelled["blocks"]):
        ids = list(b.get("ids") or ())
        if b["type"] != "paragraph" or not ids or ids[0] not in text:
            continue
        t = text[ids[0]]
        r = t["bbox"]
        alone = not any(o["id"] != t["id"] and _overlap(r[1], r[3], o["bbox"][1], o["bbox"][3]) > 0 for o in page["text"])
        if r[3] <= tb.y0 and alone and _style(t) == style and _lettered(t["text"]) \
                and abs((r[0] + r[2]) / 2 - (tb.x0 + tb.x1) / 2) <= spacing(page):
            labelled["blocks"][k:k + 1] = [{"type": "heading", "level": 2, "ids": [ids[0]]}] + (
                [{**b, "ids": ids[1:]}] if ids[1:] else [])
            return 1
    return 0


def _ends_open(s: str) -> bool:
    s = s.rstrip()
    return bool(s) and s[-1] not in ".!?:;)" and not s.endswith("”")


def carried_over_columns(page: dict, labelled: dict) -> int:
    """A sentence cut at the foot of a column carries on at the head of the next column: a list or
    paragraph whose first line starts in lower case, with no list mark, at the top of a column to
    the right of where the text block read before it ends (its last line ending mid-sentence),
    joins that block's last item or lines. Returns how many joined."""
    blocks = labelled["blocks"]
    text = {t["id"]: t for t in page["text"]}
    joined = 0
    k = 1
    while k < len(blocks):
        b = blocks[k]
        prev = next((j for j in range(k - 1, -1, -1) if blocks[j]["type"] not in STAY_PUT), None)
        a = blocks[prev] if prev is not None else None
        first = (b.get("items") or [{}])[0].get("ids") if b["type"] == "list" else b.get("ids")
        if a is None or b["type"] not in ("list", "paragraph") or a["type"] not in ("list", "paragraph") or not first:
            k += 1
            continue
        last = (a.get("items") or [{}])[-1].get("ids") if a["type"] == "list" else a.get("ids")
        if not last or first[0] not in text or last[-1] not in text:
            k += 1
            continue
        f, l = text[first[0]], text[last[-1]]
        s = f["text"].lstrip()
        if not (s[:1].islower() and not _MARKED.match(f["text"]) and _ends_open(l["text"])
                and f["bbox"][0] >= l["bbox"][2] - spacing(page) and f["bbox"][1] < l["bbox"][1]):
            k += 1
            continue
        target = a["items"][-1]["ids"] if a["type"] == "list" else a["ids"]
        target += first
        if b["type"] == "list":
            b["items"] = b["items"][1:]
            # (the carried-over item's own sub-items stay nested under it)
            if a["type"] == "list" and b["items"] and int(b["items"][0].get("level") or 1) > 1:
                a["items"] += b["items"]
                b["items"] = []
            if not b["items"]:
                del blocks[k]
                joined += 1
                continue
        else:
            del blocks[k]
            joined += 1
            continue
        joined += 1
        k += 1
    return joined


def _caps(b: dict) -> list[str]:
    return [i for i in b.get("caption_ids") or () if _is_text(i)]


GRID_CAPTIONS = 3           # a grid of captioned pictures: a row of this many captions or more, each under its own pictures
GRID_WIDEST = 1.5           # a decoration picture standing in the grid is no wider than this many of its widest shots


def _grid_captions(page: dict, lines: list[str]) -> list[list[str]]:
    """Caption lines in units, as caption_units sets them, also when a line's box reaches up into the
    one above it by under half its height (tight leading)."""
    box = _boxes(page)
    units: list[list[str]] = []
    for i in sorted((i for i in lines if i in box), key=lambda i: (box[i][1], box[i][0])):
        b = box[i]
        h = b[3] - b[1]
        for u in units:
            last = box[u[-1]]
            if -0.5 * min(h, last[3] - last[1]) <= b[1] - last[3] <= max(h, last[3] - last[1]) and \
                    _overlap(b[0], b[2], last[0], last[2]) >= 0.5 * min(b[2] - b[0], last[2] - last[0]):
                u.append(i)
                break
        else:
            units.append([i])
    return units


def caption_grid(page: dict, labelled: dict) -> int:
    """A grid of captioned pictures — product shots set in rows, each named by the caption printed
    under it — pairs every picture with the caption printed under it by the page's geometry, the
    labels' pairing aside: they can deal a row out wrong (two products' captions in one block, a shot
    under its neighbour's name, a shot left in the page's decoration). The captions are the units
    (_grid_captions) of the page's picture blocks' caption lines; a row of the grid is the captions
    whose lines share height (one reaching into the next), and one row holds GRID_CAPTIONS or more. A
    picture's caption is in the nearest row of captions below its middle: the one whose middle is
    nearest its own (no further off than the wider of the two). The grid's pictures are those of its
    captioned blocks; an uncaptioned picture block, or a picture the labels left in the page's
    decoration (no copy covered or hidden or set where a shot is, no wider than GRID_WIDEST of its
    widest shots), standing in a row's band (from the top of its captioned shots down to its
    captions, within the captions' width) is a shot of it too. Done only when every caption gets a
    picture, every captioned block's picture has a caption, those blocks hold no other words, and
    nothing else of the page is read among them; the grid is then one block per caption, read row by
    row, in the place of the first of them. Returns how many pictures changed block."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    imgs = {im["id"]: im for im in page["images"]}

    def pics(b) -> list[str]:
        return [i for i in b.get("ids") or () if i in imgs and i in box and not imgs[i].get("hidden")]
    shots = [k for k, b in enumerate(blocks) if b["type"] == "image" and b.get("source") != "picture"]
    capd = [k for k in shots if _caps(blocks[k])]
    lines = list(dict.fromkeys(i for k in capd for i in _caps(blocks[k]) if i in box))
    units = _grid_captions(page, lines)
    if len(units) < GRID_CAPTIONS:
        return 0
    if any(_is_text(i) and i not in lines for k in capd for i in blocks[k].get("ids") or ()):
        return 0
    ub = [_union([box[i] for i in u]) for u in units]
    rows: list[list[int]] = []
    for x in sorted(range(len(units)), key=lambda x: (ub[x].y0, ub[x].x0)):
        near = [r for r in rows if any(min(ub[x].y1, ub[y].y1) > max(ub[x].y0, ub[y].y0) for y in r)]
        for r in near:
            rows.remove(r)
        rows.append([x] + [y for r in near for y in r])
    rows.sort(key=lambda r: min(ub[y].y0 for y in r))
    if max(len(r) for r in rows) < GRID_CAPTIONS:
        return 0
    tops = [min(ub[x].y0 for x in r) for r in rows]
    x0, x1 = min(u.x0 for u in ub), max(u.x1 for u in ub)

    def row_of(i: str) -> int | None:
        cy = (box[i][1] + box[i][3]) / 2
        below = [r for r, t in enumerate(tops) if t >= cy]
        return min(below, key=lambda r: tops[r]) if below else None
    where: dict[str, int] = {}
    for k in capd:
        for i in pics(blocks[k]):
            r = row_of(i)
            if r is None:
                return 0
            where[i] = r
    if not where:
        return 0
    band = {r: min(box[i][1] for i, q in where.items() if q == r) for r in set(where.values())}
    widest = max(box[i][2] - box[i][0] for i in where)

    def in_band(i: str) -> int | None:
        r = row_of(i)
        cx, cy = (box[i][0] + box[i][2]) / 2, (box[i][1] + box[i][3]) / 2
        return r if r in band and cy >= band[r] and x0 <= cx <= x1 else None
    joined = [k for k in shots if k not in capd and pics(blocks[k]) and all(in_band(i) is not None for i in pics(blocks[k]))]
    for k in joined:
        for i in pics(blocks[k]):
            where[i] = in_band(i)
    deco = {}
    for k, b in enumerate(blocks):
        if b["type"] != "decoration":
            continue
        for i in b.get("ids") or ():
            im = imgs.get(i)
            if im is None or i not in box or im.get("hidden") or im.get("covered_copy") or im.get("plain"):
                continue
            if any(all(abs(box[i][c] - box[j][c]) <= 1.0 for c in range(4)) for j in where):
                continue                          # (a copy set where a shot is)
            if box[i][2] - box[i][0] <= GRID_WIDEST * widest and in_band(i) is not None:
                deco[i] = k
                where[i] = in_band(i)
    # each picture to the caption of its row nearest its middle
    got: dict[int, list[str]] = {x: [] for x in range(len(units))}
    for i, r in where.items():
        cx = (box[i][0] + box[i][2]) / 2
        x = min(rows[r], key=lambda y: abs((ub[y].x0 + ub[y].x1) / 2 - cx))
        if abs((ub[x].x0 + ub[x].x1) / 2 - cx) > max(ub[x].width, box[i][2] - box[i][0]):
            return 0
        got[x].append(i)
    if any(not v for v in got.values()):
        return 0
    used = sorted(capd + joined)
    hidden = ("header_footer", "decoration")
    if any(blocks[k]["type"] not in hidden for k in range(used[0], used[-1] + 1) if k not in used):
        return 0
    holder = {i: k for k in used for i in pics(blocks[k])}
    new = []
    for r in rows:
        for x in sorted(r, key=lambda y: ub[y].x0):
            ids = sorted(got[x], key=lambda i: (box[i][1], box[i][0]))
            olds = Counter(holder[i] for i in ids if i in holder).most_common()
            src = blocks[olds[0][0]] if olds else {}
            kinds = Counter(blocks[holder[i]].get("image_kind") for i in ids if i in holder and blocks[holder[i]].get("image_kind"))
            nb = {"type": "image", "image_kind": kinds.most_common(1)[0][0] if kinds else "product_photo",
                  "ids": ids, "caption_ids": list(units[x])}
            if src.get("description"):
                nb["description"] = src["description"]
            new.append(nb)
    # (the blocks' other pieces — a drawn mark among the shots — go with the shot they lie on, else the first)
    for k in used:
        for i in blocks[k].get("ids") or ():
            if i in where or _is_text(i) or i not in box:
                continue
            c = ((box[i][0] + box[i][2]) / 2, (box[i][1] + box[i][3]) / 2)
            nb = next((nb for nb in new if any(box[j][0] <= c[0] <= box[j][2] and box[j][1] <= c[1] <= box[j][3]
                                               for j in nb["ids"] if j in where)), new[0])
            nb["ids"].append(i)
    old = [(sorted(pics(blocks[k])), sorted(_caps(blocks[k]))) for k in used if _caps(blocks[k])]
    if old == [(sorted(i for i in nb["ids"] if i in where), sorted(nb["caption_ids"])) for nb in new] and not deco and not joined:
        return 0
    moved = sum(1 for nb in new for i in nb["ids"] if i in where and (i not in holder or set(_caps(blocks[holder[i]])) != set(nb["caption_ids"])))
    for i, k in deco.items():
        blocks[k]["ids"] = [j for j in blocks[k]["ids"] if j != i]
    keep = [b for k, b in enumerate(blocks) if k not in used]
    at = sum(1 for k in range(used[0]) if k not in used)
    emptied = {id(blocks[k]) for k in set(deco.values()) if not blocks[k]["ids"]}
    blocks[:] = [b for b in keep[:at] + new + keep[at:] if id(b) not in emptied]
    return moved


def caption_under_two(page: dict, labelled: dict) -> int:
    """A caption printed under two picture blocks read one after the other (the second has no
    caption; one caption unit of the first stands right under both blocks' pictures, within a chart
    margin, across from each): both pictures are what the caption describes, one block, so the
    caption reads after both. Returns how many joined."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    joined = 0
    k = 0
    while k + 1 < len(blocks):
        a, b = blocks[k], blocks[k + 1]
        if a["type"] != "image" or b["type"] != "image" or not _caps(a) or _caps(b) or a.get("source") == "picture" \
                or b.get("source") == "picture":
            k += 1
            continue
        pa = _union([box[i] for i in a.get("ids") or () if i in box and not _is_text(i)])
        pb = _union([box[i] for i in b.get("ids") or () if i in box and not _is_text(i)])
        m = CHART_MARGIN * min(page["width"], page["height"])

        def under_both(u: list[str]) -> bool:      # (one caption, set right under both blocks' pictures)
            cap = _union([box[i] for i in u if i in box])
            tol = 0.5 * cap.height
            return all(r.y1 <= cap.y0 + tol and cap.y0 - r.y1 <= m and _overlap(cap.x0, cap.x1, r.x0, r.x1) > 0
                       for r in (pa, pb))
        if pa is None or pb is None or not any(under_both(u) for u in caption_units(page, _caps(a))):
            k += 1
            continue
        a["ids"] = list(a["ids"]) + [i for i in b["ids"] if i not in a["ids"]]
        del blocks[k + 1]
        joined += 1
    return joined


def pictures_cut_at_captions(page: dict, labelled: dict) -> int:
    """A picture block whose pictures stand in two tiers with one of its captions printed between
    them is two pictures: the tier above with the captions above the lower tier, the tier below
    with the rest. A short paragraph or caption read right after it and printed right under the
    lower tier (within a chart margin, across from it) is that tier's caption. Returns how many
    blocks were cut."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    m = CHART_MARGIN * min(page["width"], page["height"])
    made = 0
    k = 0
    while k < len(blocks):
        b = blocks[k]
        pics = [i for i in b.get("ids") or () if i in box and not _is_text(i)]
        if b["type"] != "image" or b.get("source") == "picture" or len(pics) < 2 or not _caps(b):
            k += 1
            continue
        units = caption_units(page, _caps(b))
        split = None
        for u in units:
            r = _union([box[i] for i in u])
            up = [i for i in pics if box[i][3] <= r.y0 + 0.5 * r.height]
            down = [i for i in pics if box[i][1] >= r.y1 - 0.5 * r.height]
            if up and down and len(up) + len(down) == len(pics):
                split = (r, up, down)
                break
        if split is None:
            k += 1
            continue
        r, up, down = split
        low = _union([box[i] for i in down])
        # (each part's caption lines in the order the block read them: units of lines set tight can
        # interleave, and a caption read out of its own order is a caption rewritten)
        above = {i for u in units for i in u if _union([box[j] for j in u]).y0 < low.y0}
        caps_up = [i for i in _caps(b) if i in above]
        caps_down = [i for i in _caps(b) if i not in above]
        first = {**b, "ids": [i for i in b["ids"] if i in up or (i not in pics)], "caption_ids": caps_up}
        second = {x: v for x, v in b.items() if x not in ("ids", "caption_ids", "description")}
        second.update({"ids": down, "caption_ids": caps_down})
        blocks[k:k + 1] = [first, second]
        made += 1
        nxt = blocks[k + 2] if k + 2 < len(blocks) else None
        if nxt is not None and not caps_down and nxt["type"] in ("paragraph", "caption", "label") and nxt.get("ids") \
                and all(_is_text(i) and i in box for i in nxt["ids"]) and len(nxt["ids"]) <= 2:
            nr = _union([box[i] for i in nxt["ids"]])
            if 0 <= nr.y0 - low.y1 + 0.5 * nr.height <= m + nr.height and _overlap(nr.x0, nr.x1, low.x0, low.x1) > 0.5 * nr.width:
                second["caption_ids"] = list(nxt["ids"])
                del blocks[k + 2]
        k += 2
    return made


def _sets_captions_under(page: dict, blocks: list[dict]) -> bool:
    """Does the page set its pictures' captions under them: CAPTION_SIDE_PAGE of its picture blocks'
    caption units stand under their pictures, and at least CAPTION_SIDE_SHARE of those set under or
    over them (_captions_by_side)?"""
    under, over = _captions_by_side(page, [b for b in blocks if b["type"] == "image" and b.get("source") != "picture"])
    return under >= CAPTION_SIDE_PAGE and under >= CAPTION_SIDE_SHARE * (under + over)


def pictures_cut_side_by_side(page: dict, labelled: dict) -> int:
    """A picture block whose pictures stand in groups side by side, parted by a gap wider than its
    caption lines' height, every caption of it printed under one group (its middle within the
    group's width): one picture per group, each with its own caption lines in reading order
    (Nimyle and Nimwash with "Nimyle / Floor Cleaner" and "Nimwash / Fruits & Veggie Cleaner",
    read as one picture under one scrambled caption). A group with no caption of its own that stands
    over another picture block's caption (that caption under it across half its width) goes to that
    block when the caption is printed under that block's own pictures too (the second Mangaldeep
    pack, read with Sunrise's); when it is printed over them, under the group only, on a page that
    sets its captions under its pictures (_sets_captions_under), it is the group's own caption: the
    group is a picture of its own, with that caption (the Aashirvaad ghee jar, read with Dark
    Fantasy's pouch, its caption given to the nuggets under it). A caption of the block printed under
    none of its groups (one the labels gave it from another picture) goes with the group it stands
    over (else the first), for the caption pairing to place. A caption between two groups, or a group
    with no caption under it, leaves the block as it is. Returns how many blocks were cut or gave
    pictures away."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    made, k = 0, 0
    while k < len(blocks):
        b = blocks[k]
        pics = sorted((i for i in b.get("ids") or () if i in box and not _is_text(i)), key=lambda i: box[i][0])
        caps = [i for i in _caps(b) if i in box]
        if b["type"] != "image" or b.get("source") == "picture" or len(pics) < 2 or not caps:
            k += 1
            continue
        gap = max(box[i][3] - box[i][1] for i in caps)
        groups: list[list[str]] = []
        for i in pics:
            if groups and box[i][0] <= max(box[j][2] for j in groups[-1]) + gap:
                groups[-1].append(i)
            else:
                groups.append([i])
        if len(groups) < 2:
            k += 1
            continue
        spans = [(min(box[i][0] for i in g), max(box[i][2] for i in g), max(box[i][3] for i in g)) for g in groups]

        def set_under(r, x0: float, x1: float, y1: float) -> bool:     # (a caption unit printed right under a span)
            return _overlap(r.x0, r.x1, x0, x1) >= 0.5 * (x1 - x0) and y1 - 0.5 * r.height <= r.y0 <= y1 + 2 * r.height
        home: dict[str, int] = {}
        stray: list[str] = []
        for u in caption_units(page, caps):
            r = _union([box[i] for i in u])
            mid = (r.x0 + r.x1) / 2
            at = [n for n, (x0, x1, y1) in enumerate(spans) if x0 <= mid <= x1 and r.y0 >= y1 - 0.5 * r.height]
            if not at and all(r.y0 < y1 - 0.5 * r.height for _x0, _x1, y1 in spans):
                stray.append(u)             # (printed under none of them: the caption pairing places it)
                continue
            if len(at) != 1:
                home = {}
                break
            home.update({i: at[0] for i in u})
        if not home or len(home) + sum(len(u) for u in stray) < len(caps):
            k += 1
            continue
        given: dict[int, int] = {}          # (a group with no caption: the block whose caption is under it)
        own_caps: dict[int, tuple[int, list[str]]] = {}
        for n in sorted(set(range(len(groups))) - set(home.values())):
            x0, x1, y1 = spans[n]
            under = []
            for j, x in enumerate(blocks):
                if j == k or x["type"] != "image" or x.get("source") == "picture":
                    continue
                own = [box[i] for i in x.get("ids") or () if i in box and not _is_text(i)]
                for u in caption_units(page, [i for i in _caps(x) if i in box]):
                    r = _union([box[i] for i in u])
                    if set_under(r, x0, x1, y1):
                        under.append((r.y0 - y1, j, u, any(set_under(r, o[0], o[2], o[3]) for o in own)))
            if not under:
                break
            _gap, j, u, theirs = min(under, key=lambda x: (x[0], x[1]))
            if theirs:
                given[n] = j
            elif _sets_captions_under(page, blocks) and not any(set(u) & set(v) for _j, v in own_caps.values()):
                own_caps[n] = (j, u)        # (printed under the group only, over that block's pictures: its own)
            else:
                break
        if len(set(home.values())) + len(given) + len(own_caps) < len(groups):
            k += 1
            continue
        for n, j in given.items():
            blocks[j]["ids"] = list(blocks[j].get("ids") or ()) + groups[n]
        for n, (j, u) in own_caps.items():
            blocks[j]["caption_ids"] = [i for i in blocks[j].get("caption_ids") or () if i not in u]
            home.update({i: n for i in u})
        for u in stray:                     # (with the group it stands over, else the first)
            r = _union([box[i] for i in u])
            reach = sorted((-_overlap(r.x0, r.x1, x0, x1), n) for n, (x0, x1, _y1) in enumerate(spans) if n not in given)
            home.update({i: reach[0][1] if reach and reach[0][0] < 0 else -1 for i in u})
        caps = caps + [i for _j, u in own_caps.values() for i in u]
        kept = [g for n, g in enumerate(groups) if n not in given]
        if len(kept) < 2:
            gone = {i for n in given for i in groups[n]}
            b["ids"] = [i for i in b["ids"] if i not in gone]
            made += 1
            k += 1
            continue
        order = {n: m for m, n in enumerate(n for n in range(len(groups)) if n not in given)}
        order[-1] = 0
        parts = []
        for m, g in enumerate(kept):
            part = {x: v for x, v in b.items() if x not in ("ids", "caption_ids", "description")}
            part["ids"] = [i for i in b["ids"] if i in g or (m == 0 and i not in pics)]
            part["caption_ids"] = sorted((i for i in caps if order[home[i]] == m), key=lambda i: (box[i][1], box[i][0]))
            parts.append(part)
        if b.get("description"):
            parts[0]["description"] = b["description"]
        blocks[k:k + 1] = parts
        made += 1
        k += len(parts)
    return made


XY_TOUCH = 0.1              # boxes overlapping by less than this share of their median size are apart


def _xy_rects(rects: dict[int, pymupdf.Rect], pref: str) -> list[int]:
    """An X-Y cut of boxes (keys), cut wherever a clear strip parts them: `cols` cuts across first
    (columns, then each from the top), `rows` cuts down first (rows, then each left to right)."""
    def split(keys: list[int], axis: int) -> list[list[int]]:
        lo, hi = ("x0", "x1") if axis == 0 else ("y0", "y1")
        spans = sorted(keys, key=lambda k: getattr(rects[k], lo))
        sizes = sorted(getattr(rects[k], hi) - getattr(rects[k], lo) for k in keys)
        tol = XY_TOUCH * sizes[len(sizes) // 2]          # (boxes that only just touch are apart)
        groups = [[spans[0]]]
        reach = getattr(rects[spans[0]], hi)
        for k in spans[1:]:
            if getattr(rects[k], lo) > reach - tol:
                groups.append([])
            groups[-1].append(k)
            reach = max(reach, getattr(rects[k], hi))
        return groups

    def cut(keys: list[int]) -> list[int]:
        if len(keys) < 2:
            return keys
        for axis in ((0, 1) if pref == "cols" else (1, 0)):
            groups = split(keys, axis)
            if len(groups) > 1:
                return [k for g in groups for k in cut(g)]
        return sorted(keys, key=lambda k: (rects[k].y0, rects[k].x0))
    return cut(list(rects))


def _lcs(a: list, b: list) -> int:
    row = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b):
            cur = row[j + 1]
            row[j + 1] = prev + 1 if x == y else max(row[j + 1], row[j])
            prev = cur
    return row[-1]


GRID_OVERLAP = 0.15          # pictures of a grid overlap one another on less than this share of the smaller


def pictures_in_page_order(page: dict, labelled: dict) -> int:
    """A run of three or more picture blocks read one after another (a grid or mosaic of captioned
    photos, set apart from one another) is read in an order the page's own columns and rows give
    (column by column, or row by row): when the labels' order is neither, the run takes the one
    nearest to it. Returns how many blocks moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    moved = 0
    k = 0
    while k < len(blocks):
        j = k
        while j < len(blocks) and blocks[j]["type"] == "image" and blocks[j].get("source") != "picture":
            j += 1
        run = list(range(k, j))
        k = max(j, k + 1)
        if len(run) < 3:
            continue
        # (where the pictures stand: a caption the labels gave to another picture moves no box)
        rects = {n: _union([box[i] for i in blocks[n].get("ids") or () if i in box and not _is_text(i)])
                 or _union([box[i] for i in block_ids(blocks[n]) if i in box]) for n in run}
        if any(r is None for r in rects.values()):
            continue
        if any((rects[a] & rects[b]).get_area() > GRID_OVERLAP * min(rects[a].get_area(), rects[b].get_area())
               for x, a in enumerate(run) for b in run[x + 1:] if rects[a].intersects(rects[b])):
            continue
        orders = [_xy_rects(rects, p) for p in ("cols", "rows")]
        if run in orders:
            continue

        def score(o: list[int]) -> tuple[int, int]:
            same = next((n for n, (x, y) in enumerate(zip(o, run)) if x != y), len(run))
            return _lcs(o, run), same
        best = max(orders, key=score)
        part = [blocks[n] for n in best]
        blocks[run[0]:run[-1] + 1] = part
        moved += sum(1 for x, y in zip(best, run) if x != y)
    return moved


def pictures_to_their_figures(page: dict, labelled: dict) -> int:
    """On a page of figures set side by side, each under its own title (a chart beside a panel of
    logos), a picture a chart holds that stands under another figure's title, in that figure's
    column (_panel_columns), belongs to that figure: a picture its title is printed on is the
    title's backdrop (the figure's ids); any other goes into the figure: a diagram's node of its
    own (filling the nodes the labels left empty first, in reading order), else its ids. An image
    block standing wholly there fills a diagram's empty nodes as well. Returns how many moved."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    figs = [b for b in blocks if b["type"] in FIGURES and b.get("source") != "picture"
            and any(_is_text(i) and i in box for i in b.get("title_ids") or ())]
    if len(figs) < 2 or not any(b["type"] == "chart" for b in figs):
        return 0
    heads = [{"type": "heading", "ids": [i for i in b["title_ids"] if _is_text(i) and i in box]} for b in figs]
    owner = {id(h): f for h, f in zip(heads, figs)}
    _h, _hb, home = _heading_homes(page, {"blocks": heads, "title_ids": []})

    def fig_of(i: str):
        h = home(box[i], rows=False)
        return owner.get(id(h)) if h is not None else None
    moves: list[tuple[str, dict, dict]] = []
    for f in figs:
        if f["type"] != "chart":
            continue
        frames = _framer(page, f, blocks)
        for i in f.get("ids") or ():
            if _is_picture(i) and i in box:
                g = fig_of(i)
                # (a picture lying on the chart's own pictures or shapes is part of it: a map's legend)
                own = [box[j] for j in f.get("ids") or () if j != i and j in box and not _is_text(j) and not frames(box[j])]
                if g is not None and g is not f and not any(pymupdf.Rect(box[i]).intersects(pymupdf.Rect(o)) for o in own):
                    moves.append((i, f, g))
    empty = {id(g): sum(1 for n in g.get("nodes") or () if not n) for g in figs if g["type"] == "diagram"}
    taken: list[dict] = []
    for b in blocks:
        pics = [i for i in b.get("ids") or () if _is_picture(i) and i in box]
        if b["type"] != "image" or b.get("source") == "picture" or not pics or _caps(b) or len(block_ids(b)) != len(pics):
            continue
        gs = {id(g): g for g in [fig_of(i) for i in pics]}
        g = next(iter(gs.values())) if len(gs) == 1 else None
        if g is not None and g["type"] == "diagram" and empty.get(id(g), 0) >= len(pics) + sum(
                1 for _i, _f, g2 in moves if g2 is g and not _backdrop(page, _i, g)):
            moves += [(i, b, g) for i in pics]
            taken.append(b)
    if not moves:
        return 0
    for g in {id(g): g for _i, _f, g in moves}.values():
        mine = [(i, f) for i, f, g2 in moves if g2 is g]
        for i, f in mine:
            _drop(f, {i})
        back = [i for i, _f in mine if _backdrop(page, i, g)]
        rest = [i for i, _f in mine if i not in back]
        g["ids"] = list(g.get("ids") or []) + back
        if g["type"] == "diagram":
            rects = {n: pymupdf.Rect(box[i]) for n, i in enumerate(rest)}
            order = [rest[n] for n in _xy_rects(rects, "rows")] if rects else []
            nodes = g.setdefault("nodes", [])
            for i in order:
                slot = next((n for n in nodes if not n), None)
                (slot.append(i) if slot is not None else nodes.append([i]))
        else:
            g["ids"] += rest
    labelled["blocks"] = [b for b in blocks if _kept(b) or b["type"] in FIGURES]
    return len(moves)


def _backdrop(page: dict, i: str, fig: dict) -> bool:
    """Is picture i printed under a figure's title lines (a banner the title is set on)?"""
    box = _boxes(page)
    r = pymupdf.Rect(box[i])
    return any(_inside(box[t], r) for t in fig.get("title_ids") or () if t in box)


# ---------------------------------------------------------------------------------------------
# a targeted repair call: text blocks scattered over a page's panels, grouped again by panel

PANELS_SCHEMA = _obj({"blocks": _arr({"anyOf": [
    _obj({"type": _one_of(["heading"]), "level": _INT, "ids": _IDS}),
    _obj({"type": _one_of(["paragraph", "label", "note", "footnote", "caption"]), "ids": _IDS}),
    _obj({"type": _one_of(["list"]), "ordered": _BOOL, "start": _INT, "items": _arr(_obj({"ids": _IDS, "level": _INT}))}),
    _obj({"type": _one_of(["kpi_tiles"]), "tiles": _arr(_obj({"value_ids": _IDS, "label_ids": _IDS}))}),
    _obj({"type": _one_of(["image"]), "image_kind": _one_of(IMAGE_KINDS), "ids": _IDS, "caption_ids": _IDS}),
]})})
PANELS_PROMPT = """You labelled the pieces of ONE page of a PDF, but some of its blocks hold lines printed in several separate places of the page (panels, cards, tiles or columns, each with its own words), so they read as one run-on text. Below are those pieces: text lines and pictures, with ids, boxes (x0,y0,x1,y1 on a 0-1000 scale of the page's width and height), type size and style. Look at the page picture and group them again BY WHERE THEY ARE PRINTED. Return blocks in reading order: each panel or card whole before the next (panels side by side left to right, then the next row; cards stacked in a column top to bottom), and inside it: its title, its picture, its text, then its labels and tiles. Every block holds pieces of ONE panel or card only.
Block types: heading (a panel's title: level 2; a card's title inside a panel: level 3), paragraph (sentences), list (lines that start with a list mark: one item each), label (a short tag or status set apart), kpi_tiles (a number with the words that say what it is: one tile per number, value_ids = the number's lines, label_ids = its own words, such as its target, year or what it counts), footnote, image (a listed picture: ids = its picture ids, caption_ids = [], image_kind).
Use EVERY listed id exactly once, never an id that is not listed."""
SCATTER_PLACES = 3          # a text block whose lines stand in this many separate places or more is scattered
SCATTER_TYPES = ("paragraph", "label", "caption", "note", "quote", "heading")
SCATTER_SHARE = 0.8         # ...when they hold at least this share of the text lines in their area


def text_places(page: dict, ids: list[str]) -> list[list[str]]:
    """A block's text lines in the places they stand: lines set one under another (a gap under
    1.5 line heights, overlapping across) or side by side on one row (a gap under 2 line heights)
    are one place."""
    box = _boxes(page)
    ids = [i for i in ids if _is_text(i) and i in box]
    parent = {i: i for i in ids}

    def find(i: str) -> str:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for n, a in enumerate(ids):
        A = box[a]
        for b in ids[n + 1:]:
            B = box[b]
            ha, hb = A[3] - A[1], B[3] - B[1]
            h = max(ha, hb)
            across = _overlap(A[0], A[2], B[0], B[2]) > 0 and max(A[1], B[1]) - min(A[3], B[3]) <= 1.5 * h
            row = _overlap(A[1], A[3], B[1], B[3]) > 0.5 * min(ha, hb) and max(A[0], B[0]) - min(A[2], B[2]) <= 2 * h
            if across or row:
                parent[find(a)] = find(b)
    out: dict[str, list[str]] = {}
    for i in ids:
        out.setdefault(find(i), []).append(i)
    return list(out.values())


def _panel_of(page: dict, r: pymupdf.Rect):
    """The smallest filled shape or picture (smaller than half the page) a place stands in."""
    area_p = page["width"] * page["height"]
    cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
    shapes = [d["bbox"] for d in page["drawings"] if d.get("fill")] + [im["bbox"] for im in page["images"] if not im.get("plain")]
    got = [b for b in shapes if (b[2] - b[0]) * (b[3] - b[1]) < 0.5 * area_p and b[0] <= cx <= b[2] and b[1] <= cy <= b[3]]
    return tuple(min(got, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))) if got else None


def scattered(page: dict, labelled: dict) -> list[int]:
    """The page's text blocks scattered over its panels: a block (not the title) whose worded lines
    stand in SCATTER_PLACES places or more, in that many different panels (filled shapes or
    pictures) or more, with text running over two lines or more in that many places; and the
    scattered blocks hold SCATTER_SHARE of the text lines in their area. When one is, every text block of the page whose lines stand in
    SCATTER_PLACES places or more goes with it to the repair call. [] when none is."""
    box = _boxes(page)
    title = set(labelled.get("title_ids") or ())
    text = {t["id"]: t["text"] for t in page["text"]}
    spread, hit = [], False
    for k, b in enumerate(labelled["blocks"]):
        ids = list(b.get("ids") or ())
        if b["type"] not in SCATTER_TYPES or set(ids) & title or b.get("source") == "picture":
            continue
        places = text_places(page, ids)
        if len(places) < SCATTER_PLACES:
            continue
        spread.append(k)
        worded = [g for g in places if any(_lettered(text.get(i, "")) for i in g)]
        panels = {_panel_of(page, _union([box[i] for i in g])) for g in worded}
        running = [g for g in worded if len(g) >= 2]         # (text running over lines, not a repeated tag)
        hit = hit or (len(running) >= SCATTER_PLACES and len(panels) >= SCATTER_PLACES)
    if not hit:
        return []
    # (only where they hold the area's text: regrouping a few of its blocks would set them apart
    # from the blocks read with them)
    lines = {i for k in spread for i in labelled["blocks"][k].get("ids") or () if _is_text(i) and i in box}
    area = _union([box[i] for i in lines])
    furniture = {i for b in labelled["blocks"] if b["type"] in STAY_PUT for i in block_ids(b)}
    inside = {t["id"] for t in page["text"] if t["id"] not in furniture and t["id"] not in title and _inside(t["bbox"], area)}
    return spread if len(lines) >= SCATTER_SHARE * len(inside | lines) else []


def _shown_picture(page: dict, im: dict) -> bool:
    """A picture that shows: not plain, and not hidden unless only plain pictures (overlays) lie
    over it (a see-through overlay taken for an opaque cover)."""
    if im.get("plain"):
        return False
    if not im.get("hidden") or im.get("shown_hidden"):
        return True
    r = pymupdf.Rect(im["bbox"])
    later = page["images"][page["images"].index(im) + 1:]
    return not any(not o.get("plain") and (r & pymupdf.Rect(o["bbox"])).get_area() >= 0.5 * r.get_area() for o in later)


def panels_job(page: dict, labelled: dict, spread: list[int]) -> tuple[str, list[str], list[str]] | None:
    """(the repair request, the text ids it regroups, the pictures it may place) for a page's
    scattered blocks, with the pictures that stand in their area."""
    box = _boxes(page)
    w, h = page["width"], page["height"]
    blocks = labelled["blocks"]
    lines = [i for k in spread for i in blocks[k].get("ids") or () if _is_text(i) and i in box]
    area = _union([box[i] for i in lines])
    if area is None:
        return None
    owner = _owner(blocks)
    pics = [im["id"] for im in page["images"] if im["id"] in owner and _shown_picture(page, im)
            and _inside(im["bbox"], area) and blocks[owner[im["id"]]]["type"] in ("image", "decoration")]
    text = {t["id"]: t for t in page["text"]}
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
            "TEXT LINES (id | box | type size | style | text):"]
    for i in sorted(lines, key=lambda i: (box[i][1], box[i][0])):
        t = text[i]
        style = " ".join(x for x in ("bold" if t["bold"] else "", "italic" if t["italic"] else "", t["colour"]) if x)
        rows.append(f"{i} | {_scale(t['bbox'], w, h)} | {t['size']:g} | {style} | {t['text']}")
    rows += ["", "PICTURES (id | box):"] + [f"{i} | {_scale(box[i], w, h)}" for i in pics] if pics else []
    return "\n".join(rows), lines, pics


def apply_panels(page: dict, labelled: dict, answer: dict | None, spread: list[int], lines: list[str],
                 pics: list[str]) -> dict:
    """The repair call's blocks in place of the scattered blocks (where the first of them was), with
    the pictures it placed (out of their blocks; a hidden one it placed is shown). Every regrouped
    line is used once: a line it leaves out joins the block slot printed nearest to it; a line or
    picture it names twice stays in the first. Kept as labelled when the answer uses fewer than half
    the lines. Returns what was done."""
    if not answer:
        return {"applied": False, "reason": "no answer"}
    box = _boxes(page)
    allowed_text, allowed_pics = set(lines), set(pics)
    seen: set[str] = set()
    out: list[dict] = []
    for b in answer.get("blocks") or ():
        b = copy.deepcopy(b)
        typ = b.get("type")
        ok = allowed_pics if typ == "image" else allowed_text
        for holder, key in list(_slots(b)):
            holder[key] = [i for i in holder[key] if isinstance(i, str) and (i in ok or (typ == "image" and key == "caption_ids"
                           and i in allowed_text)) and not (i in seen or seen.add(i))]
        if typ == "image":
            b = {"type": "image", "image_kind": b.get("image_kind") or "photo", "ids": b.get("ids") or [],
                 "caption_ids": b.get("caption_ids") or []}
        elif typ == "list":
            b["items"] = [it for it in b.get("items") or () if it.get("ids")]
        elif typ == "kpi_tiles":
            b["tiles"] = [t for t in b.get("tiles") or () if t.get("value_ids") or t.get("label_ids")]
        if block_ids(b):
            out.append(b)
    used = {i for b in out for i in block_ids(b) if _is_text(i)}
    if len(used) < 0.5 * len(lines):
        return {"applied": False, "reason": f"the answer placed {len(used)} of {len(lines)} lines"}
    missing = [i for i in lines if i not in used]
    for i in missing:
        best = None
        for b in out:
            if b["type"] == "image":
                continue
            for holder, key in _slots(b):
                r = _union([box[j] for j in holder[key] if j in box])
                if r is not None and (best is None or _gap(box[i], r) < best[0]):
                    best = (_gap(box[i], r), holder, key)
        if best is None:
            out.append({"type": "paragraph", "ids": [i]})
        else:
            best[1][best[2]].append(i)
    placed = {i for b in out if b["type"] == "image" for i in b["ids"]}
    blocks = labelled["blocks"]
    gone = set(lines) | placed
    keep = []
    for k, b in enumerate(blocks):
        if k in spread:
            continue
        _drop(b, gone)
        if _kept(b) or b["type"] in FIGURES:
            keep.append(b)
    pos = sum(1 for k in range(spread[0]) if k not in spread and (_kept(blocks[k]) or blocks[k]["type"] in FIGURES))
    labelled["blocks"] = keep[:pos] + out + keep[pos:]
    shown = 0
    for im in page["images"]:
        if im["id"] in placed and im.get("hidden"):
            im.pop("hidden", None)
            shown += 1
    return {"applied": True, "blocks": len(out), "lines": len(lines), "left_out": len(missing),
            "pictures_placed": len(placed), "hidden_shown": shown}


# ---------------------------------------------------------------------------------------------
# a targeted repair call: a table row holding only a label, set right under the row above

ROWS_SCHEMA = _obj({"rows": _arr(_obj({"n": _INT, "continues": _BOOL}))})
ROWS_PROMPT = """You labelled a table on ONE page of a PDF into rows. Some rows (listed below, each with the row printed right above it) hold a row label and no values, and are set right under the row above. Look at the page picture and, for EACH listed row, say whether its label carries on the label of the row above (the same item, its label wrapped onto another line: continues = true) or starts an item, a sub-item or a heading of its own (continues = false). A row label printed over several lines is ONE row, with its values on that one row (just as a column header printed over several lines is ONE column header); each printed item (such as a), b), (i), (ii)) is its own row. Answer for every listed row, once each, with its n."""
# ---------------------------------------------------------------------------------------------
# a targeted repair call: an item read under the heading of another column

HOMES_SCHEMA = _obj({"items": _arr(_obj({"n": _INT, "heading": _INT}))})
HOMES_PROMPT = """You labelled the pieces of ONE page of a PDF into blocks, in reading order. The page is set in columns or panels, each under its own heading (listed under HEADINGS with their boxes). Each block listed under ITEMS is read under a heading printed in ANOTHER column than the item itself. Look at the page picture and, for EACH listed item, give the heading it is printed under, BY POSITION: heading = the index of the heading of the column, panel or card the item stands in (in the item's own column: the nearest heading above it, or the heading set at the left of its row); -1 when it stands under none of the listed headings (a band printed across several panels, a note on the whole page). Answer for every listed item, once each, with its n."""
COLUMN_SHARE = 0.5          # an item with less than this share of its width in its heading's column is read in another column


def off_column(page: dict, labelled: dict) -> list[int]:
    """The blocks read under a heading printed in another column: on a page whose section headings
    stand side by side (blocks_in_their_regions' pages), a text or picture block (REGION_TYPES)
    with less than COLUMN_SHARE of its width in the column band (_heading_bands) of the heading it
    is read under, unless its own geometry keeps it where it is read: printed across the gutter
    between two panels side by side, or (text) _stays_read. Their indexes; [] when none is."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    heads, hbox, home = _heading_homes(page, labelled)
    if len(heads) < 2 or not any(_overlap(hbox[id(a)].y0, hbox[id(a)].y1, hbox[id(b)].y0, hbox[id(b)].y1) > 0
                                 for n, a in enumerate(heads) for b in heads[n + 1:]):
        return []
    title = set(labelled.get("title_ids") or ())
    band = _heading_bands(page, heads, hbox, _union([box[i] for i in title if i in box]))
    is_head = {id(h) for h in heads}
    cur, out = None, []
    for k, b in enumerate(blocks):
        if id(b) in is_head:
            cur = b
            continue
        if cur is None or b["type"] not in REGION_TYPES or b.get("source") == "picture" or set(block_ids(b)) & title:
            continue
        u = _union([box[i] for i in block_ids(b) if i in box])
        if u is None or u.width <= 0 or _overlap(u.x0, u.x1, *band[id(cur)]) >= COLUMN_SHARE * u.width:
            continue
        cy = (u.y0 + u.y1) / 2
        ends = [home([x, cy - 0.5, x + 1.0, cy + 0.5], rows=False) for x in (u.x0, u.x1 - 1.0)]
        if all(e is not None for e in ends) and ends[0] is not ends[1] and _overlap(
                hbox[id(ends[0])].y0, hbox[id(ends[0])].y1, hbox[id(ends[1])].y0, hbox[id(ends[1])].y1) > 0:
            continue                    # (across the gutter between two panels side by side)
        if b["type"] != "image" and _stays_read(page, labelled, b, home, hbox):
            continue
        out.append(k)
    return out


def homes_job(page: dict, labelled: dict, items: list[int]) -> str:
    """The repair request for a page's off_column items: the page's section headings and the items,
    each with its box, its text (or its pictures) and the heading it is read under."""
    blocks = labelled["blocks"]
    box = _boxes(page)
    text = {t["id"]: t["text"] for t in page["text"]}
    w, h = page["width"], page["height"]
    heads, hbox, _home = _heading_homes(page, labelled)
    is_head = {id(x): n for n, x in enumerate(heads)}
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
            "HEADINGS (index | box | text):"]
    rows += [f"{n} | {_scale(list(hbox[id(x)]), w, h)} | " + " ".join(text.get(i, "") for i in block_ids(x)) for n, x in enumerate(heads)]
    rows += ["", "ITEMS (n | type | box | text | read under heading):"]
    for n, k in enumerate(items):
        b = blocks[k]
        ids = [i for i in block_ids(b) if i in box]
        words = " ".join(text[i] for i in ids if i in text)
        pics = sum(1 for i in ids if not _is_text(i))
        said = (words[:160] + ("..." if len(words) > 160 else "")) if words else ""
        if pics:
            said = f"{pics} picture(s)" + (f"; {said}" if said else "")
        cur = next((is_head[id(blocks[j])] for j in range(k, -1, -1) if id(blocks[j]) in is_head), -1)
        rows.append(f"{n} | {b['type']} | {_scale(list(_union([box[i] for i in ids])), w, h)} | {said} | {cur}")
    return "\n".join(rows)


def apply_homes(page: dict, labelled: dict, answer: dict | None, items: list[int]) -> int:
    """Each listed item the call puts under another heading of the page than the one it is read
    under goes to that heading's blocks (_put_under); -1, or its own heading, leaves it. Returns
    how many moved."""
    if not answer:
        return 0
    blocks = labelled["blocks"]
    heads, _hbox, _home = _heading_homes(page, labelled)
    is_head = {id(x) for x in heads}
    got = {}
    for x in answer.get("items") or ():
        n, hd = x.get("n"), x.get("heading")
        if isinstance(n, int) and isinstance(hd, int) and 0 <= n < len(items) and 0 <= hd < len(heads) and n not in got:
            got[n] = heads[hd]
    moving = []
    for n, k in enumerate(items):
        b = blocks[k]
        cur = next((blocks[j] for j in range(k, -1, -1) if id(blocks[j]) in is_head), None)
        if n in got and got[n] is not cur:
            moving.append((b, got[n]))
    gone = {id(b) for b, _h in moving}
    kept = [b for b in blocks if id(b) not in gone]
    for b, hd in moving:
        _put_under(page, kept, b, hd, is_head)
    labelled["blocks"] = kept
    return len(moving)


_FIGURE_LINE = re.compile(r"^\s*[(\[]?[-–−+]?\s*\W{0,2}\s*\d[\d.,\s]*[%)\]]?\s*$")


def label_only_rows(page: dict, labelled: dict) -> list[tuple[int, int]]:
    """(table block, row) of each body row that holds text only in its first cell, no figures, set
    right under the row above (its first line within half a line's height of that row's label,
    across from it), where the row above prints figures: a row label wrapped onto a line the
    labels made a row of its own, or a sub-heading. For the rows call to tell apart."""
    text = {t["id"]: t for t in page["text"]}
    out = []
    for k, b in enumerate(labelled["blocks"]):
        if b["type"] != "table" or b.get("source") == "picture":
            continue
        rows = b.get("rows") or []
        for r in range(1, len(rows)):
            row, above = rows[r], rows[r - 1]
            if not row or not above or not row[0] or any(i in text for c in row[1:] for i in c):
                continue
            if not any(i in text and _FIGURE_LINE.match(text[i]["text"]) for c in above[1:] for i in c):
                continue
            mine = [text[i]["bbox"] for i in row[0] if i in text]
            over = [text[i]["bbox"] for i in above[0] if i in text]
            if not mine or not over:
                continue
            top = min(m[1] for m in mine)
            last = max(over, key=lambda o: o[3])
            h = last[3] - last[1]
            if -0.5 * h <= top - last[3] <= 0.5 * h and _overlap(min(m[0] for m in mine), max(m[2] for m in mine), last[0], last[2]) > 0:
                out.append((k, r))
    return out


def row_carries_on(page: dict, labelled: dict, f: tuple[int, int]) -> bool:
    """Does a flagged row's label plainly carry on the row above's (tables.wrapped_on)?"""
    text = {t["id"]: t for t in page["text"]}
    rows = labelled["blocks"][f[0]]["rows"]
    above = [text[i] for i in rows[f[1] - 1][0] if i in text]
    mine = [text[i] for i in rows[f[1]][0] if i in text]
    if not above or not mine:
        return False
    last = max(above, key=lambda t: t["bbox"][3])
    first = min(mine, key=lambda t: (t["bbox"][1], t["bbox"][0]))
    return tables.wrapped_on(last["text"], first["text"])


def rows_job(page: dict, labelled: dict, flagged: list[tuple[int, int]]) -> str:
    text = {t["id"]: t for t in page["text"]}
    w, h = page["width"], page["height"]

    def line(ids: list[str]) -> str:
        got = [text[i] for i in ids if i in text]
        r = _union([t["bbox"] for t in got])
        return f"{_scale(list(r), w, h)} | " + " ".join(t["text"] for t in got) if got else "(none)"
    rows = [f"PAGE {page['page']} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
            "ROWS (n | the row above: its label's box | its label | the listed row: its label's box | its label):"]
    for n, (k, r) in enumerate(flagged):
        b = labelled["blocks"][k]
        rows.append(f"{n} | above: {line(b['rows'][r - 1][0])} | row: {line(b['rows'][r][0])}")
    return "\n".join(rows)


def apply_rows(labelled: dict, answer: dict | None, flagged: list[tuple[int, int]]) -> int:
    """The rows the call says carry on the row above join it, cell by cell. Returns how many."""
    if not answer:
        return 0
    yes = {int(x.get("n", -1)) for x in answer.get("rows") or () if x.get("continues") is True}
    joined = 0
    for n, (k, r) in sorted(enumerate(flagged), key=lambda x: (x[1][0], -x[1][1])):
        if n not in yes:
            continue
        rows = labelled["blocks"][k]["rows"]
        above, row = rows[r - 1], rows[r]
        above += [[] for _ in range(len(row) - len(above))]
        for c, ids in enumerate(row):
            above[c] = list(above[c]) + list(ids)
        del rows[r]
        joined += 1
    return joined


OWN_TITLE_SCHEMA = _obj({"title_ids": _IDS, "continues_previous": _BOOL})
OWN_TITLE_PROMPT = """You labelled ONE page of a PDF whose pages carry a running header (the document's, chapter's or statement's name repeated at the top of every page), so that header is not the page's own title. Give:
- title_ids: the lines of the first top-level heading that STARTS a new topic on this page (a note's or section's number and name, such as "12. Borrowings", or a topic's own title), from the listed lines, in reading order. Never a running header, a label on a picture or chart, or a column or row heading of a table. A heading that repeats the previous page's topic, marked as continued, starts no new topic. [] if no new topic starts on this page.
- continues_previous: true when no new topic starts on this page (it only carries on the topic of the page before: a table, list or text continued, or a heading marked continued); false when a new topic starts on it."""


NO_TITLE_SCHEMA = _obj({"title_ids": _IDS, "continues_previous": _BOOL})
NO_TITLE_PROMPT = """You labelled ONE page of a PDF whose other pages each print their own title, but found no title on this page. The title of the page before it is given below. Look at the page picture and give:
- title_ids: the lines printed as this page's own title: the heading that names the page's topic, set apart as its name (larger, bolder, in a box or band of its own), from the listed lines, in reading order. Never a running header or footer, a logo's words, a chart's or tile's own title, labels or values, a photo's caption, or a list item. [] if the page prints no title of its own.
- continues_previous: true when the page only carries on the topic of the page before (more of the same subject); false when it starts a topic of its own, with or without a printed title."""


def untitled_pages(pages: list[dict], pieces: list[dict]) -> list[int]:
    """In a document whose pages carry their own titles (TITLED_SHARE of them), the pages given no
    title that the labels say carry nothing on from the page before (a content page, read from its
    text, not the first one): each is asked for its own title."""
    ok = [k for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")]
    if not ok or sum(1 for k in ok if pages[k].get("title_ids")) < TITLED_SHARE * len(ok):
        return []
    return [k for k in ok if k > 0 and pieces[k]["text"] and not pages[k].get("title_ids")
            and pages[k].get("continues_previous") is False and pages[k].get("page_role") == "content"]


def apply_no_title(labelled: dict, page: dict, answer: dict, running: set[str]) -> dict:
    """An untitled page's answer: its own title as the answer names it (apply_own_title: the page's
    title and top heading, so it starts its own section), or none. A page with no printed title that
    the first read says starts a new topic (continues_previous false: why it was asked) is a topic of
    its own (new_topic: assemble gives it a section of its own, named by its page number), whatever the
    answer says of continuing; the answer's continues_previous decides only when the first read gave
    no topic signal. Returns what was set."""
    cont = bool(answer.get("continues_previous")) and labelled.get("continues_previous") is not False
    got = apply_own_title(labelled, page, {"title_ids": answer.get("title_ids") or [],
                                           "continues_previous": cont}, running)
    labelled.pop("new_topic", None)
    if not got["title"] and not cont:
        labelled["new_topic"] = True
    return got


def header_lines(labelled: dict, running: set[str]) -> set[str]:
    """The page's running header and footer lines: lines of its header_footer blocks that repeat at
    the same place on other pages."""
    return {i for b in labelled["blocks"] if b["type"] == "header_footer" for i in block_ids(b) if i in running}


def apply_own_title(labelled: dict, page: dict, answer: dict, running: set[str]) -> dict:
    """The page's own title and continuation, as the own-title answer gives them: the title's lines
    (never a running line) become the page's title and its top heading; a page where no new topic
    starts carries on the page before. Returns what was set."""
    text = {t["id"]: t["text"] for t in page["text"]}
    own = [i for i in answer.get("title_ids") or () if i in text and i not in running]
    box = _boxes(page)
    for k in range(1, len(own)):                  # (one heading: its lines set one under the other, never
        a, b = box[own[k - 1]], box[own[k]]       # a second heading of another column or further down)
        if not (0 <= b[1] - a[3] <= max(a[3] - a[1], b[3] - b[1]) or _overlap(a[1], a[3], b[1], b[3]) > 0) or \
                (_overlap(a[0], a[2], b[0], b[2]) <= 0 and _gap(a, b) > max(a[3] - a[1], b[3] - b[1])):
            own = own[:k]
            break
    cont = bool(answer.get("continues_previous")) and not own
    labelled["title_ids"] = own
    labelled["page_title"] = " ".join(text[i] for i in own)
    labelled["continues_previous"] = cont
    blocks = labelled["blocks"]
    if own:
        held = [b for b in blocks if set(own) & set(block_ids(b))]
        if held and all(b["type"] == "heading" for b in held):
            for b in held:
                b["level"] = 1
        else:
            for b in blocks:
                _drop(b, set(own))
            _insert(labelled, page, [{"type": "heading", "level": 1, "ids": own}])
    for b in labelled["blocks"]:
        b.pop("continues_previous", None)
    if cont and labelled["blocks"]:
        labelled["blocks"][0]["continues_previous"] = True
    labelled["blocks"] = [b for b in labelled["blocks"] if _kept(b)]
    return {"title": labelled["page_title"], "continues_previous": cont}


def pages_printing(page: dict, ids: list[str], all_pages: list[dict]) -> int:
    """On how many pages every one of these lines of `page` is printed (any page number aside): a title
    of two lines is repeated where both its lines are."""
    keys = {_line_key(t) for t in page["text"] if t["id"] in ids}
    return sum(1 for pg in all_pages if keys and keys <= {_line_key(t) for t in pg["text"]})


def in_top_band(page: dict, ids: list[str]) -> bool:
    """Lines printed in the page's top band, where a running header sits: starting on the rows set
    together at the page's top — the row of its topmost text line, grown down over each line that
    starts within the rows so far (a header's second line, a header element set beside it)."""
    box = _boxes(page)
    got = [box[i] for i in ids if i in box]
    if not got or not page["text"]:
        return False
    lines = sorted((t["bbox"] for t in page["text"]), key=lambda b: (b[1], b[0]))
    foot = lines[0][3]
    for b in lines[1:]:
        if b[1] > foot:
            break
        foot = max(foot, b[3])
    return _union(got).y0 <= foot


def same_size_everywhere(all_pages: list[dict], page: dict, ids: list[str], near: float = CHART_MARGIN) -> bool:
    """A repeated line printed in the same type size on every page that repeats it at that place (a
    running header is one template line; a topic's title set larger on its first page is not)."""
    text = {t["id"]: t for t in page["text"]}
    lines = [text[i] for i in ids if i in text]
    if not lines:
        return False
    key = _line_key(lines[0])
    w, h = max(page["width"], 1), max(page["height"], 1)
    x, y = (lines[0]["bbox"][0] + lines[0]["bbox"][2]) / 2 / w, (lines[0]["bbox"][1] + lines[0]["bbox"][3]) / 2 / h
    sizes = {round(float(lines[0]["size"]), 1)}
    for pg in all_pages:
        pw, ph = max(pg["width"], 1), max(pg["height"], 1)
        for t in pg["text"]:
            if _line_key(t) == key:
                tx, ty = (t["bbox"][0] + t["bbox"][2]) / 2 / pw, (t["bbox"][1] + t["bbox"][3]) / 2 / ph
                if abs(tx - x) <= near and abs(ty - y) <= near:
                    sizes.add(round(float(t["size"]), 1))
    return max(sizes) - min(sizes) <= 0.5


def topic_style_titles(pages: list[dict], pieces: list[dict], running: set[str]) -> None:
    """The document's topic titles share one style (colour and weight). When most own titles (pages
    asked for their own title, at least three) share one, an own title in another style is a
    sub-heading: the page carries on; and a page given no title whose first line in that style is
    a heading (or a figure's title) and repeats no earlier title takes it as its title."""
    asked = [k for k in range(len(pages)) if "own_title" in pages[k]["meta"]]
    style = {t["id"]: (t["colour"], bool(t["bold"])) for pg in pieces for t in pg["text"]}
    votes = Counter(style[pages[k]["title_ids"][0]] for k in asked if pages[k].get("title_ids"))
    if not votes or sum(votes.values()) < 3:
        return
    topic, n = votes.most_common(1)[0]
    if n < TITLE_STYLE_SHARE * sum(votes.values()):
        return
    seen: list[str] = []
    for k, lp in enumerate(pages):
        if k in asked:
            ids = lp.get("title_ids") or []
            if ids and style.get(ids[0]) != topic:
                lp["meta"]["own_title"]["not_in_topic_style"] = lp["page_title"]
                apply_own_title(lp, pieces[k], {"title_ids": [], "continues_previous": True}, set())
            elif not ids:
                hf = header_lines(lp, running)
                heads = {i for b in lp["blocks"] if b["type"] == "heading" for i in block_ids(b)} | \
                        {i for b in lp["blocks"] if b["type"] in FIGURES for i in b.get("title_ids") or ()}
                cand = [t for t in sorted(pieces[k]["text"], key=lambda t: (t["bbox"][1], t["bbox"][0]))
                        if t["id"] in heads and style[t["id"]] == topic and t["id"] not in hf
                        and not any(_norm(t["text"]).startswith(x) or _norm(t["text"]) in x for x in seen)]
                if cand:
                    lp["meta"]["own_title"]["from_topic_style"] = True
                    apply_own_title(lp, pieces[k], {"title_ids": [cand[0]["id"]], "continues_previous": False}, hf)
        t = _norm(lp.get("page_title"))
        if t:
            seen.append(t)


EDGE = 2 * CHART_MARGIN      # a line within this share of the page's width or height from an edge stands at that edge


def _at_edge(b: list[float], page: dict) -> bool:
    w, h = max(page["width"], 1), max(page["height"], 1)
    return b[0] <= EDGE * w or b[2] >= (1 - EDGE) * w or b[1] <= EDGE * h or b[3] >= (1 - EDGE) * h


def _page_number(text: str) -> int | None:
    """A printed page number's value: digits, or a roman numeral, marks around it aside ("- 12 -", "XLVIII")."""
    core = text.strip().strip("-–—|·•.,:()[] ").lower()
    if core.isdigit() and len(core) <= 4:
        return int(core)
    if not core or not re.fullmatch(r"m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})", core):
        return None
    val = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    total, top = 0, 0
    for ch in reversed(core):
        total += -val[ch] if val[ch] < top else val[ch]
        top = max(top, val[ch])
    return total


def running_headers_everywhere(pages: list[dict], pieces: list[dict], near: float = CHART_MARGIN) -> int:
    """A line the document prints at one place, in one size, on many pages (RUNNING_PAGES or more,
    and at least HEADER_SHARE of the pages read) is a running header or footer on all of them when
    most of those pages read it so (header_footer): a page that read it as a heading, paragraph
    or label (shown as its first heading) reads it as a running line too. One place is also its
    mirror across the page's middle (facing pages set their running lines on the outer side). The
    page numbers, a bare number on each page (digits or a roman numeral) at one place or its mirror,
    counting with the pages, are running lines alike. A line set sideways along a page's edge,
    repeated so, is the pages' furniture whatever block it was read in (a figure's included).
    Never a page's own title. Returns how many lines moved."""
    ok = [k for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")]
    if len(ok) < RUNNING_PAGES:
        return 0
    seen: dict[str, list[tuple[int, dict]]] = {}
    for k in ok:
        for t in pieces[k]["text"]:
            if not _BARE.fullmatch(t["text"].strip()):
                seen.setdefault(_line_key(t), []).append((k, t))
            elif (v := _page_number(t["text"])) is not None:
                # (a page number: grouped by how far the printed numbers run from the PDF's own; the key,
                # holding digits, is no line's key)
                seen.setdefault(f"page number {v - pieces[k]['page']}", []).append((k, t))
    moved = 0
    for places in seen.values():
        if len({k for k, _t in places}) < max(RUNNING_PAGES, HEADER_SHARE * len(ok)):
            continue

        def at(k: int, t: dict) -> tuple[float, float]:
            b, pg = t["bbox"], pieces[k]
            return (b[0] + b[2]) / 2 / max(pg["width"], 1), (b[1] + b[3]) / 2 / max(pg["height"], 1)
        # (the largest set of them printed at one place, or its mirror, in one size)
        best: list[tuple[int, dict]] = []
        for k0, t0 in places:
            x0, y0 = at(k0, t0)
            same = [(k, t) for k, t in places if min(abs(at(k, t)[0] - x0), abs(at(k, t)[0] - (1 - x0))) <= near
                    and abs(at(k, t)[1] - y0) <= near and abs(float(t["size"]) - float(t0["size"])) <= 0.5]
            if len(same) > len(best):
                best = same
        best = list({k: (k, t) for k, t in best}.values())         # (one line a page)
        if len(best) < max(RUNNING_PAGES, HEADER_SHARE * len(ok)):
            continue
        kind = {}
        for k, t in best:
            owner = next((b for b in pages[k]["blocks"] if t["id"] in block_ids(b)), None)
            kind[k] = owner["type"] if owner else None
        # (a line set sideways along a page's edge, repeated so, is the page's furniture however it was read)
        edge = all(t.get("turned") and _at_edge(t["bbox"], pieces[k]) for k, t in best)
        if not edge and 2 * sum(1 for v in kind.values() if v == "header_footer") <= len(best):
            continue
        for k, t in best:
            lp = pages[k]
            movable = ("heading", "paragraph", "label") + (("note", "footnote", "caption", "unassigned", *FIGURES) if edge else ())
            if kind[k] not in movable or t["id"] in (lp.get("title_ids") or ()):
                continue
            for b in lp["blocks"]:
                _drop(b, {t["id"]})
            hf = next((b for b in lp["blocks"] if b["type"] == "header_footer"), None)
            if hf is None:
                lp["blocks"].append({"type": "header_footer", "ids": []})
                hf = lp["blocks"][-1]
            hf["ids"].append(t["id"])
            lp["blocks"] = [b for b in lp["blocks"] if _kept(b)]
            lp["meta"]["running_header_as_on_other_pages"] = lp["meta"].get("running_header_as_on_other_pages", 0) + 1
            moved += 1
    return moved


TITLED_SHARE = 0.75          # a document whose pages carry their own titles: at least this share of them do


def heading_titles(pages: list[dict], pieces: list[dict]) -> int:
    """In a document whose pages carry their own titles, a page given none (its title printed only
    inside a picture) that doesn't carry on the page before and opens with a heading, before any
    running text, chart or table: that heading is its title, so the page starts its own section.
    Returns how many pages got one."""
    ok = [k for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")]
    if not ok or sum(1 for k in ok if pages[k].get("title_ids")) < TITLED_SHARE * len(ok):
        return 0
    made = 0
    for k in ok:
        lp = pages[k]
        if lp.get("title_ids") or lp.get("continues_previous") is not False or lp.get("page_role") != "content":
            continue
        text = {t["id"]: t["text"] for t in pieces[k]["text"]}
        for b in lp["blocks"]:
            if b["type"] in STAY_PUT or b["type"] in ("image", "kpi_tiles"):
                continue
            ids = [i for i in block_ids(b) if i in text]
            if b["type"] == "heading" and ids:
                lp["title_ids"] = ids
                lp["page_title"] = " ".join(text[i] for i in ids)
                lp["meta"]["title_from_first_heading"] = True
                made += 1
            break
    return made


def label(pdf_bytes: bytes, pieces: list[dict], *, n_pages: int | None = None, provider: Provider | None = None,
          cache_dir: str | None = None, call=call_model, progress=None, all_pieces: list[dict] | None = None,
          on_page=None) -> list[dict]:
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
        # header_footer lines that repeat on no other page are no running lines: one repair call per page
        running = running_lines(all_pieces or pieces)
        counts = page_counts(all_pieces or pieces)
        lone = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
                for got in [lone_footers(pieces[k], lp, running, counts, min(RUNNING_PAGES, n))] if got}

        def refoot(k: int):
            text = footer_job(pieces[k], pages[k], lone[k])
            img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
            try:
                resp, _c, _p = _call_chain(cache_dir, (sha, pieces[k]["page"], "footer", FOOTER_PROMPT + text),
                                           [{"text": FOOTER_PROMPT}, {"text": text}, img], REPAIR_SCHEMA,
                                           provider=provider, call=call)
                return k, _answer(resp), _usage(resp)
            except LabelError:
                return k, None, {"in": 0, "out": 0, "thinking": 0}

        with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
            for k, answer, usage in ex.map(refoot, sorted(lone)):
                meta = pages[k]["meta"]
                meta["footers"] = {"lone": len(lone[k]), "moved": apply_footers(pages[k], pieces[k], answer, lone[k])}
                for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                    meta[key] += usage[u]
        # charts paired wrongly with their pictures: first by position in code, then one pairing
        # repair call per page for what is still wrong
        for k, lp in enumerate(pages):
            if not lp["meta"].get("error") and not lp.get("read_from_picture"):
                got = pair_by_position(pieces[k], lp)
                if got:
                    lp["meta"]["charts_paired_by_position"] = got
        faults = {k: bad for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
                  for bad in [pairing_faults(pieces[k], lp)] if bad}

        def repair_pairs(k: int, kind: str = "pairs"):
            charts = [i for i, b in enumerate(pages[k]["blocks"]) if b["type"] == "chart"]
            text = pair_text(pieces[k], pages[k], charts)
            img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
            try:
                resp, _c, _p = _call_chain(cache_dir, (sha, pieces[k]["page"], kind, PAIR_PROMPT + text),
                                           [{"text": PAIR_PROMPT}, {"text": text}, img], PAIR_SCHEMA,
                                           provider=provider, call=call)
                return k, charts, _answer(resp), _usage(resp)
            except LabelError:
                return k, charts, None, {"in": 0, "out": 0, "thinking": 0}

        with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
            for k, charts, answer, usage in ex.map(repair_pairs, sorted(faults)):
                apply_pairing(pages[k], pieces[k], answer, charts)
                meta = pages[k]["meta"]
                meta["pairing"] = {"faults_before": len(faults[k]), "faults_after": len(pairing_faults(pieces[k], pages[k]))}
                for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                    meta[key] += usage[u]
        # captions given to another picture than the one they sit by: one caption pairing call per page
        # (code pairs each caption with the picture it clearly sits by; only the rest goes to the call)
        cap_faults, ask = {}, {}
        for k, lp in enumerate(pages):
            if lp["meta"].get("error") or lp.get("read_from_picture"):
                continue
            before = caption_faults(pieces[k], lp)
            unclear, paired = pair_captions(pieces[k], lp)
            left = {i for b in lp["blocks"] if b["type"] == "image" and b.get("caption_ids")
                    for i in caption_check(pieces[k], b, lp["blocks"]).get("misplaced", ())}
            left |= {i for u in unclear for i in u}
            left -= paired
            if before or paired or left:
                lp["meta"]["captions"] = {"faults_before": len(before), "by_position": len(paired), "asked": len(left),
                                          "faults_after": len(caption_faults(pieces[k], lp))}
            if left:
                cap_faults[k], ask[k] = before, left

        def repair_captions(k: int):
            text, pics, caps = caption_text(pieces[k], pages[k], ask[k])
            img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
            try:
                resp, _c, _p = _call_chain(cache_dir, (sha, pieces[k]["page"], "captions", CAPTION_PROMPT + text),
                                           [{"text": CAPTION_PROMPT}, {"text": text}, img], CAPTION_SCHEMA,
                                           provider=provider, call=call)
                return k, pics, caps, _answer(resp), _usage(resp)
            except LabelError:
                return k, pics, caps, None, {"in": 0, "out": 0, "thinking": 0}

        with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
            for k, pics, caps, answer, usage in ex.map(repair_captions, sorted(cap_faults)):
                apply_captions(pages[k], answer, pics, caps)
                meta = pages[k]["meta"]
                meta["captions"]["faults_after"] = len(caption_faults(pieces[k], pages[k]))
                for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                    meta[key] += usage[u]
        # a title that is a running header (the same line at the same place on other pages): the page's
        # own title asked for, one call per page
        def run_title(k: int) -> list[str]:
            ids = pages[k].get("title_ids") or []
            if not ids or not all(i in running for i in ids):
                return []
            # (a topic's title carried over a few slides or pages is that topic's title: a running
            # header is printed on RUNNING_PAGES pages or more, and on at least half the document's)
            on = pages_printing(pieces[k], ids, all_pieces or pieces)
            return ids if on >= RUNNING_PAGES and on >= HEADER_SHARE * n else []
        retitle = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
                   for got in [run_title(k)] if got}

        # (a repeated title is the running header only when it is printed in the page's top band, on the
        # row of its topmost line: a topic's title set below the running header, however many pages
        # repeat it, stays the page's title, and its pages join as one section)
        for k in sorted(retitle):
            meta = pages[k]["meta"]
            if not in_top_band(pieces[k], retitle[k]) or not same_size_everywhere(all_pieces or pieces, pieces[k], retitle[k]):
                meta["title_repeats"] = "kept: the page's own title, carried over several pages"
                continue
            apply_title(pages[k], pieces[k], {"title_ids": []}, retitle[k])
            meta["title_was_running_header"] = True

        # a page of a document with running headers (its top line is one) that was given no title at all:
        # its own title is the first heading that starts a new topic on it (a note's number and name);
        # a page where no new topic starts only carries on the page before
        def needs_own(k: int) -> bool:
            lp, page = pages[k], pieces[k]
            if lp["meta"].get("error") or lp.get("read_from_picture") or not page["text"]:
                return False
            if lp.get("title_ids"):
                return False
            top = min(page["text"], key=lambda t: (t["bbox"][1], t["bbox"][0]))
            return top["id"] in running

        def ask_own(k: int):
            page = pieces[k]
            w, h = page["width"], page["height"]
            hf = header_lines(pages[k], running)
            rows = [f"PAGE {page['page']} of {n} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.", "",
                    "LINES (id | box | type size | style | text):"]
            for t in page["text"]:
                if t["id"] in hf:
                    continue
                style = " ".join(x for x in ("bold" if t["bold"] else "", t["colour"]) if x)
                rows.append(f"{t['id']} | {_scale(t['bbox'], w, h)} | {t['size']:g} | {style} | {t['text']}")
            body = "\n".join(rows)
            img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
            try:
                resp, _c, _p = _call_chain(cache_dir, (sha, page["page"], "own-title", OWN_TITLE_PROMPT + body),
                                           [{"text": OWN_TITLE_PROMPT}, {"text": body}, img], OWN_TITLE_SCHEMA,
                                           provider=provider, call=call)
                return k, _answer(resp), _usage(resp)
            except LabelError:
                return k, None, dict(_NO_USE)

        with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
            for k, answer, usage in ex.map(ask_own, [k for k in range(len(pages)) if needs_own(k)]):
                meta = pages[k]["meta"]
                for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                    meta[key] += usage[u]
                if answer is not None:
                    meta["own_title"] = apply_own_title(pages[k], pieces[k], answer, header_lines(pages[k], running))
        # (the document's topic titles share one style: topic_style_titles; then a repeated title)
        topic_style_titles(pages, pieces, running)
        seen: list[str] = []
        for k, lp in enumerate(pages):
            t = _norm(lp.get("page_title"))
            if t and (lp["meta"].get("own_title") or {}).get("title") and any(t.startswith(x) for x in seen):
                for b in lp["blocks"]:
                    if b["type"] == "heading" and set(b.get("ids") or ()) & set(lp.get("title_ids") or ()):
                        b["level"] = 2
                lp["title_ids"], lp["page_title"], lp["continues_previous"] = [], "", True
                for b in lp["blocks"]:
                    b.pop("continues_previous", None)
                if lp["blocks"]:
                    lp["blocks"][0]["continues_previous"] = True
                lp["meta"]["own_title"].update(continues_previous=True, same_topic_as_page_before=True)
            elif t:
                seen.append(t)
        heading_titles(pages, pieces)
        # a page still without a title in a document whose pages carry their own, that carries nothing
        # on from the page before: its own title asked for, one call per such page, in page order (each
        # request names the page before's title as it stands once that page's own answer is in)
        for k in untitled_pages(pages, pieces):
            page = pieces[k]
            w, h = page["width"], page["height"]
            hf = header_lines(pages[k], running)
            before = pages[k - 1].get("page_title") if pieces[k - 1]["page"] == page["page"] - 1 else None
            rows = [f"PAGE {page['page']} of {n} ({w:g} x {h:g} pt). Boxes are x0,y0,x1,y1 on a 0-1000 scale.",
                    f"TITLE OF THE PAGE BEFORE: {before or '(none)'}", "",
                    "LINES (id | box | type size | style | text):"]
            for t in page["text"]:
                if t["id"] in hf:
                    continue
                style = " ".join(x for x in ("bold" if t["bold"] else "", t["colour"]) if x)
                rows.append(f"{t['id']} | {_scale(t['bbox'], w, h)} | {t['size']:g} | {style} | {t['text']}")
            body = "\n".join(rows)
            img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
            meta = pages[k]["meta"]
            try:
                resp, cached, prov = _call_chain(cache_dir, (sha, page["page"], "no-title", NO_TITLE_PROMPT + body),
                                                 [{"text": NO_TITLE_PROMPT}, {"text": body}, img], NO_TITLE_SCHEMA,
                                                 provider=provider, call=call)
                answer, usage, by = _answer(resp), _usage(resp), prov.name
            except LabelError:
                answer, usage, cached, by = None, dict(_NO_USE), False, None
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
            if answer is None:
                meta.setdefault("review", []).append("a page with no title could not be asked for its own")
                continue
            meta["no_title"] = {**apply_no_title(pages[k], page, answer, hf), "cached": cached, "by": by}
    finally:
        doc.close()

    def read_charts(select) -> None:
        """The focused reading of every chart block `select(block)` picks, merged into its page."""
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            jobs = [(k, job) for k, lp in enumerate(pages) if not lp["meta"].get("error")
                    for bi, b in enumerate(lp["blocks"]) if b["type"] == "chart" and select(b)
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
            if ans.get("provider") and ans["provider"] != provider.name:
                meta.setdefault("review", []).append(f"a chart read by the fallback provider ({ans['provider']})")
            if "error" in ans:
                ch["errors"] += 1
                meta.setdefault("review", []).append("a chart's close reading failed: its points are missing")
                pages[k]["blocks"][job["k"]].setdefault("points", [])
                pages[k]["blocks"][job["k"]]["chart_pass_error"] = ans["error"]
            else:
                con = meta.setdefault("consistency", {}).setdefault("charts", {"agree": 0, "tiebreak": 0})
                got = ans.get("consistency") or {}
                con["agree"] += got.get("agree") is True
                if got.get("tiebreak"):
                    con["tiebreak"] += 1
                    con.setdefault("tiebreaks", []).append({k2: got[k2] for k2 in ("chart", "tiebreak", "reason") if k2 in got})
                merge_chart(pages[k], job["k"], ans["answer"], job["allowed"])

    read_charts(lambda b: True)
    # the charts as the close reading cut them (one block may have held several): paired again where
    # a chart's title or legend lies nearer another chart's picture than its own
    after = {k: bad for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
             for bad in [pairing_faults(pieces[k], lp)] if bad}
    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, charts, answer, usage in ex.map(lambda k: repair_pairs(k, "pairs-after"), sorted(after)):
            apply_pairing(pages[k], pieces[k], answer, charts)
            meta = pages[k]["meta"]
            meta["pairing_after_charts"] = {"faults_before": len(after[k]),
                                            "faults_after": len(pairing_faults(pieces[k], pages[k]))}
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
    # chart-like groups of pictures and shapes that the charts' readings left out of every figure
    # (a chart's reading may call a neighbouring chart "part of no chart"): one repair call per page,
    # then the focused reading of each chart it makes
    def regroup(k: int):
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        return k, *repair_clusters(pieces[k], pages[k], img, "clusters-after", sha=sha, provider=provider,
                                   cache_dir=cache_dir, call=call)
    todo = [k for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")]
    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, rec, usage in ex.map(regroup, todo):
            if rec:
                pages[k]["meta"]["clusters_after_charts"] = rec
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                pages[k]["meta"][key] += usage[u]
    read_charts(lambda b: bool(b.get("from_group")))
    # one chart found twice is one block; plots, legends and label pictures regrouped by position
    for k, lp in enumerate(pages):
        if not lp["meta"].get("error") and not lp.get("read_from_picture"):
            got = regroup_charts(pieces[k], lp)
            if got:
                lp["meta"]["charts_regrouped"] = got
    # a second, independent read of every value read only from a chart's picture
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        seconds = [(k, job) for k, lp in enumerate(pages) if not lp["meta"].get("error")
                   for bi, b in enumerate(lp["blocks"]) if b["type"] == "chart" and b.get("source") != "picture"
                   for job in [second_job(pieces[k], lp, bi, doc)] if job]
    finally:
        doc.close()

    def reread(item):
        job = item[1]
        t0 = time.time()
        parts = [{"text": SECOND_PROMPT}, {"text": job["text"]},
                 {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(job["jpeg"]).decode()}}]
        try:
            resp, cached, _ = _call_chain(cache_dir, (sha, job["page"], f"second{job['k']}", SECOND_PROMPT + job["text"]),
                                          parts, SECOND_SCHEMA, provider=provider, call=call)
            return {"answer": _answer(resp), "usage": _usage(resp), "seconds": time.time() - t0}
        except LabelError as e:
            return {"answer": None, "error": str(e)[:200], "usage": {"in": 0, "out": 0, "thinking": 0},
                    "seconds": time.time() - t0}

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        rereads = list(ex.map(reread, seconds))
    for (k, job), ans in zip(seconds, rereads):
        meta = pages[k]["meta"]
        sr = meta.setdefault("second_read", {"charts": 0, "points": 0, "confirmed": 0, "review": 0, "errors": 0})
        confirmed, review = apply_second(pages[k]["blocks"][job["k"]], ans["answer"])
        sr["charts"] += 1
        sr["points"] += confirmed + review
        sr["confirmed"] += confirmed
        sr["review"] += review
        sr["errors"] += "error" in ans
        for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
            meta[key] += ans["usage"][u]
    # (after every call: which placements of a picture placed more than once the page really shows)
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        for k, lp in enumerate(pages):
            if not lp["meta"].get("error") and not lp.get("read_from_picture"):
                try:
                    got = copies_shown(doc, pieces[k])
                except Exception:  # noqa: BLE001 - can't tell: every placement as the pieces have it
                    got = 0
                if got:
                    lp["meta"]["copies_unseen"] = got
    finally:
        doc.close()
    # text blocks scattered over a page's panels (run on): one targeted repair call per such page,
    # grouping their lines (and the pictures among them) again by panel; other pages make no call
    spread = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
              for got in [scattered(pieces[k], lp)] if got}

    def regroup_panels(k: int):
        job = panels_job(pieces[k], pages[k], spread[k])
        if job is None:
            return k, None, None, dict(_NO_USE), False, None
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "panels", PANELS_PROMPT + job[0]),
                                             [{"text": PANELS_PROMPT}, {"text": job[0]}, img], PANELS_SCHEMA,
                                             provider=provider, call=call)
            return k, job, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return k, job, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, job, answer, usage, cached, by in ex.map(regroup_panels, sorted(spread)):
            meta = pages[k]["meta"]
            rec = {"blocks_scattered": len(spread[k])}
            if job is not None:
                rec.update(apply_panels(pieces[k], pages[k], answer, spread[k], job[1], job[2]))
                rec.update({"cached": cached, "by": by, "tokens_in": usage["in"], "tokens_out": usage["out"]})
            meta["panels"] = rec
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
    # table rows holding only a label set right under the row above (a wrapped label, or a
    # sub-heading): one targeted call per page that has them, the rows that carry on are joined
    flagged = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
               for got in [label_only_rows(pieces[k], lp)] if got}
    # (a row whose label plainly carries on the label above, its bracket left open or its first
    # word in lower case, needs no call)
    sure = {k: [n for n, f in enumerate(flagged[k]) if row_carries_on(pieces[k], pages[k], f)] for k in flagged}
    ask = {k: [f for n, f in enumerate(flagged[k]) if n not in sure[k]] for k in flagged}

    def ask_rows(k: int):
        if not ask[k]:
            return k, {"rows": []}, dict(_NO_USE), True, "code"
        text = rows_job(pieces[k], pages[k], ask[k])
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "rows", ROWS_PROMPT + text),
                                             [{"text": ROWS_PROMPT}, {"text": text}, img], ROWS_SCHEMA,
                                             provider=provider, call=call)
            return k, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return k, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, answer, usage, cached, by in ex.map(ask_rows, sorted(flagged)):
            meta = pages[k]["meta"]
            yes = set(sure[k]) | {flagged[k].index(ask[k][int(x.get("n", -1))]) for x in (answer or {}).get("rows") or ()
                                  if x.get("continues") is True and 0 <= int(x.get("n", -1)) < len(ask[k])}
            joined = apply_rows(pages[k], {"rows": [{"n": n, "continues": True} for n in sorted(yes)]}, flagged[k])
            meta["table_rows"] = {"label_only": len(flagged[k]), "by_code": len(sure[k]), "asked": len(ask[k]),
                                  "joined": joined, "cached": cached, "by": by, "tokens_in": usage["in"],
                                  "tokens_out": usage["out"]}
            if answer is None:
                meta.setdefault("review", []).append("a table row holding only a label could not be checked")
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
    # (after every call, so each request's text, and its cached answer, stays as it was: running
    # lines read as content on a few pages)
    running_headers_everywhere(pages, pieces)
    for k, lp in enumerate(pages):
        if not lp["meta"].get("error"):
            unread = sum(flag_unread(b) for b in lp["blocks"] if b["type"] == "chart")
            if unread:
                lp["meta"].setdefault("second_read", {"charts": 0, "points": 0, "confirmed": 0, "review": 0,
                                                      "errors": 0})["unread"] = unread
            finish(lp, pieces[k])
    # a text block whose lines are set in aligned columns (text_grid): one targeted call per such block,
    # asking whether it is a table (each row read across) or text in columns; a table becomes a table block
    grid_found = {(k, j): g for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
                  for j, b in enumerate(lp["blocks"]) if b["type"] in GRID_TYPES for g in [text_grid(pieces[k], b)] if g}

    def ask_grid(key: tuple[int, int]):
        k, j = key
        text = grid_job(pieces[k], pages[k]["blocks"][j])
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "grid", GRID_PROMPT + text),
                                             [{"text": GRID_PROMPT}, {"text": text}, img], GRID_SCHEMA,
                                             provider=provider, call=call)
            return key, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return key, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        got = list(ex.map(ask_grid, sorted(grid_found)))
    for (k, j), answer, usage, cached, by in sorted(got, key=lambda x: (x[0][0], -x[0][1])):   # (later blocks first)
        meta = pages[k]["meta"]
        kind = (answer or {}).get("kind")
        made = kind == "table" and apply_grid(pieces[k], pages[k], j, grid_found[(k, j)])
        meta.setdefault("text_grids", []).append({"block": j, "kind": kind, "table": bool(made), "cached": cached, "by": by})
        if answer is None:
            meta.setdefault("review", []).append("lines set in columns could not be checked as a table")
        for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
            meta[key] += usage[u]
    # a paragraph whose lines are set centred one under another (centred_lines): one targeted call per such
    # paragraph, asking whether it is one running text or separate statements; statements become blocks of their own
    cen = {(k, j): rows for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
           for j, b in enumerate(lp["blocks"]) for rows in [centred_lines(pieces[k], b)] if rows}

    def ask_centred(key: tuple[int, int]):
        k, j = key
        text = centred_job(pieces[k], pages[k]["blocks"][j])
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "centred", CENTRED_PROMPT + text),
                                             [{"text": CENTRED_PROMPT}, {"text": text}, img], CENTRED_SCHEMA,
                                             provider=provider, call=call)
            return key, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return key, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        got = list(ex.map(ask_centred, sorted(cen)))
    for (k, j), answer, usage, cached, by in sorted(got, key=lambda x: (x[0][0], -x[0][1])):   # (later blocks first)
        meta = pages[k]["meta"]
        made = apply_centred(pages[k], j, cen[(k, j)], answer)
        meta.setdefault("centred_lines", []).append({"block": j, "kind": (answer or {}).get("kind"), "added": made,
                                                     "cached": cached, "by": by})
        if answer is None:
            meta.setdefault("review", []).append("centred lines could not be checked as separate statements")
        for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
            meta[key] += usage[u]
    # items read, after every post-step, under the heading of another column than their own
    # (off_column): one targeted repair call per page that has them, each item put under the
    # heading the call says it is printed under; other pages make no call
    off = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
           for got in [off_column(pieces[k], lp)] if got}

    def ask_homes(k: int):
        text = homes_job(pieces[k], pages[k], off[k])
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "homes", HOMES_PROMPT + text),
                                             [{"text": HOMES_PROMPT}, {"text": text}, img], HOMES_SCHEMA,
                                             provider=provider, call=call)
            return k, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return k, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, answer, usage, cached, by in ex.map(ask_homes, sorted(off)):
            meta = pages[k]["meta"]
            moved = apply_homes(pieces[k], pages[k], answer, off[k])
            meta["columns"] = {"off_column": len(off[k]), "moved": moved, "cached": cached, "by": by,
                               "tokens_in": usage["in"], "tokens_out": usage["out"]}
            if answer is None:
                meta.setdefault("review", []).append("an item read under another column's heading could not be checked")
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
    # every diagram's parts, each part's name and what it says: one targeted call per page with a
    # diagram, so the web page carries a diagram shown as printed as text too
    pj = {k: got for k, lp in enumerate(pages) if not lp["meta"].get("error") and not lp.get("read_from_picture")
          for got in [parts_job(pieces[k], lp)] if got}

    def ask_parts(k: int):
        text = pj[k][0]
        img = {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpegs[k]).decode()}}
        try:
            resp, cached, prov = _call_chain(cache_dir, (sha, pieces[k]["page"], "parts", PARTS_PROMPT + text),
                                             [{"text": PARTS_PROMPT}, {"text": text}, img], PARTS_SCHEMA,
                                             provider=provider, call=call)
            return k, _answer(resp), _usage(resp), cached, prov.name
        except LabelError as e:
            return k, None, dict(_NO_USE), False, str(e)[:120]

    with cf.ThreadPoolExecutor(max(1, provider.in_flight)) as ex:
        for k, answer, usage, cached, by in ex.map(ask_parts, sorted(pj)):
            meta = pages[k]["meta"]
            meta["diagram_parts"] = {"diagrams": len(pj[k][1]), "given": apply_parts(pages[k], answer, pj[k][1]),
                                     "cached": cached, "by": by}
            for key, u in (("tokens_in", "in"), ("tokens_out", "out"), ("tokens_thinking", "thinking")):
                meta[key] += usage[u]
    # (after every call: signatories set side by side, read column by column)
    for k, lp in enumerate(pages):
        if not lp["meta"].get("error") and not lp.get("read_from_picture"):
            if (got := side_by_side_stacks(pieces[k], lp)):
                lp["meta"]["side_by_side_stacks"] = got
            if (got := headings_over_their_blocks(pieces[k], lp)):
                lp["meta"]["headings_over_their_blocks"] = got
    if progress:
        for lp in pages:
            progress(lp)
    return pages
