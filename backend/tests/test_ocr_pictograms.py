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
