"""On a scanned (OCR'd) slide, the icons beside the figures are not read as words."""
from app.extraction import noise
from app.extraction.pdf import PageData, Word


def _w(t, box, conf):
    return Word(t, box, conf=conf, size=box[3] - box[1])


def _page(words):
    return PageData(3, 960, 540, "ocr", words, "no text layer (scanned page)")


# A KPI tile grid read by OCR: an icon left of each figure, the figure and its label beside it
# (the words, boxes and confidences OCR gives on such a slide).
TILES = [
    _w("net", (40, 105, 100, 151), 0.43), _w("69,481", (119, 118, 192, 140), 0.9), _w("cr.", (201, 122, 224, 136), 0.96),
    _w("Gross", (118, 149, 162, 162), 0.97), _w("Revenue", (168, 149, 235, 162), 0.96),
    _w("la", (352, 99, 421, 169), 0.31), _w("Margins", (444, 168, 507, 186), 0.93), _w("37%", (534, 169, 567, 182), 0.97),
    _w("LX", (38, 262, 91, 293), 0.7), _w("25+", (114, 263, 153, 282), 0.91),
    # a coin stack read as a dash, then a tile's title in large type further right on its line
    _w("—", (364, 264, 397, 290), 0.64), _w("Consistently", (443, 267, 559, 288), 0.96),
    _w("Amongst", (753, 263, 853, 285), 0.96),
    _w("World-class", (113, 293, 205, 314), 0.97), _w("Mother", (114, 318, 174, 332), 0.83),
    _w("<>", (35, 416, 95, 459), 0.59), _w("60", (114, 429, 140, 447), 0.97), _w("lakh", (148, 428, 193, 447), 0.97),
    _w("S", (678, 445, 709, 479), 0.8), _w("7", (715, 445, 745, 469), 0.82),
    _w("Global", (754, 422, 825, 442), 0.97), _w("exemplar", (833, 422, 937, 446), 0.97),
    _w("Sustainability", (773, 453, 879, 471), 0.97), _w("supported", (114, 484, 194, 501), 0.96),
]


def test_icons_read_as_letters_are_dropped_and_the_tiles_words_stay():
    gone = {w.text for w in noise.pictogram_words(_page(TILES))}
    assert gone == {"net", "la", "LX", "—", "<>", "S", "7"}
    junk = noise.ocr_junk_words(_page(TILES))
    kept = [w.text for w in TILES if id(w) not in junk]
    assert kept == ["69,481", "cr.", "Gross", "Revenue", "Margins", "37%", "25+", "Consistently", "Amongst",
                    "World-class", "Mother",
                    "60", "lakh", "Global", "exemplar", "Sustainability", "supported"]


def test_a_large_heading_and_a_large_figure_read_less_surely_are_kept():
    words = TILES + [
        # a big heading: its words share the line at the same height
        _w("Strong", (300, 20, 400, 60), 0.8), _w("Growth", (410, 20, 520, 60), 0.92),
        # a big figure on its own: a well-formed number is never an icon
        _w("4,812", (600, 300, 700, 350), 0.7),
    ]
    gone = {w.text for w in noise.pictogram_words(_page(words))}
    assert not gone & {"Strong", "Growth", "4,812"}


def test_a_text_layer_page_is_left_alone():
    p = _page(TILES)
    p.method = "text_layer"
    assert noise.ocr_junk_words(p) == set()


# ---- tiles: a scanned slide is read tile by tile, each figure with its label

from app.extraction import layout  # noqa: E402


def _grid():
    """Three rows of three tiles, a figure over its label, as OCR reads such a slide."""
    ws = []
    for r, y in enumerate((110, 265, 425)):
        for c, x in enumerate((118, 444, 763)):
            ws.append(_w(f"{r}{c},481", (x, y, x + 70, y + 22), 0.95))
            ws.append(_w("cr.", (x + 80, y + 4, x + 100, y + 18), 0.96))
            ws.append(_w("Gross", (x, y + 32, x + 44, y + 45), 0.97))
            ws.append(_w(f"Label{r}{c}", (x + 50, y + 32, x + 117, y + 45), 0.96))
    return ws


def test_a_scanned_tile_grid_is_read_tile_by_tile_row_by_row():
    tiles = layout.ocr_tiles(_grid())
    assert len(tiles) == 9
    texts = [" ".join(w.text for ln in layout.group_lines(t) for w in ln) for t in tiles]
    assert texts[0] == "00,481 cr. Gross Label00" and texts[1] == "01,481 cr. Gross Label01"
    assert texts[3].startswith("10,481") and texts[8].startswith("22,481")
    els = layout.analyse_page(_page(_grid()), set(), 14.0)
    paras = [" ".join(w.text for w in e.words) for e in els if isinstance(e, layout.TextEl)]
    assert paras[:3] == texts[:3]                 # the page's reading order keeps them tile by tile


def test_a_small_scanned_table_is_not_tiles():
    # a label column and two columns of numbers under their years: columns of numbers, not tiles
    ws = []
    for k, lab in enumerate(("FY23", "Revenue", "EBITDA", "PAT")):
        y = 100 + 20 * k
        ws.append(_w(lab, (100, y, 160, y + 12), 0.95))
        ws.append(_w("2023" if not k else f"{k},234", (300, y, 340, y + 12), 0.95))
        ws.append(_w("2024" if not k else f"{k},567", (400, y, 440, y + 12), 0.95))
    assert layout.ocr_tiles(ws) == []


def test_running_text_in_one_column_is_not_tiles():
    ws = [_w(t, (100 + 60 * i, 100 + 16 * r, 150 + 60 * i, 112 + 16 * r), 0.95)
          for r in range(6) for i, t in enumerate(("Our", "revenue", "grew", "12%", "this", "year"))]
    assert layout.ocr_tiles(ws) == []


def test_a_real_word_or_a_signed_figure_read_unsurely_is_never_an_icon():
    words = TILES + [_w("Sensory", (700, 161, 749, 193), 0.17), _w("9%", (443, 205, 454, 222), 0.55)]
    gone = {w.text for w in noise.pictogram_words(_page(words))}
    assert not gone & {"Sensory", "9%"}


def test_two_figures_side_by_side_each_over_its_note_are_two_tiles():
    ws = [_w("95,000", (70, 330, 150, 350), 0.95), _w("cr.", (155, 333, 175, 348), 0.96),
          _w("year", (60, 356, 90, 366), 0.95), _w("cumulative", (95, 356, 160, 366), 0.95), _w("generation", (165, 356, 230, 366), 0.95),
          _w("102,000", (420, 330, 510, 350), 0.95), _w("cr.", (515, 333, 535, 348), 0.96),
          _w("year", (410, 356, 440, 366), 0.95), _w("cumulative", (445, 356, 510, 366), 0.95), _w("payout", (515, 356, 560, 366), 0.95)]
    tiles = [" ".join(w.text for ln in layout.group_lines(t) for w in ln) for t in layout.ocr_tiles(ws)]
    assert tiles == ["95,000 cr. year cumulative generation", "102,000 cr. year cumulative payout"]


def test_a_headings_first_word_read_tall_is_not_an_icon():
    words = TILES + [_w("Hes", (256, 348, 292, 391), 0.58), _w("YOU", (295, 353, 325, 378), 0.96),
                     _w("FALL", (327, 353, 358, 382), 0.97)]
    assert "Hes" not in {w.text for w in noise.pictogram_words(_page(words))}
