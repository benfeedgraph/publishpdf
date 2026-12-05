"""Round 11 (dk) rules, each decided from the PDF's own structure:

- a blank bar dropped from a page goes as a picture, not only as an id among its texts;
- a box drawn as a plain or graded image to hold words is no photo behind a passage, even where it
  lies on the slide's full-page template photo;
- an image its clip hides entirely is not on the page;
- the page's top row of title-sized type holds its title when a panel's name lower down is set only
  a little larger;
- a pie drawn with shapes (slices meeting at one middle) is one chart with its labels;
- a card's two-piece icon makes no chart of three marks;
- a list is read whole, a picture beside it after its last point;
- a pie's slices make one chart; framed columns are read whole; bullet points set in columns are
  read down each column."""
from __future__ import annotations

import io

import pymupdf
from PIL import Image

from app.extraction import layout, page_titles
from app.extraction.layout import ChartEl, TextEl
from app.extraction.pdf import Word


# ---------------------------------------------------------------------------------------------
# a blank bar's picture section goes, its words stay as text

def test_dropping_a_bar_drops_its_picture_and_keeps_its_caption_as_text():
    from app.render.site import drop_pictures
    secs = [{"type": "picture", "picture": "p2", "caption": ["t3"]},
            {"type": "picture", "picture": "p1", "caption": []},
            {"type": "paragraph", "ids": ["t4"]}]
    out = drop_pictures(secs, ["p2"])
    assert out == [{"type": "paragraph", "ids": ["t3"]}, {"type": "picture", "picture": "p1", "caption": []},
                   {"type": "paragraph", "ids": ["t4"]}]
    assert drop_pictures(secs, []) == secs


