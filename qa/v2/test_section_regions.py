from collections import Counter
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from checks import Static, count_seq, printed_column_text, toks
from section_regions import split_page_text


def static(s):
    parsed = Static()
    parsed.raw = "<main>" + s + "</main>"
    parsed.feed(parsed.raw)
    parsed.close()
    return parsed


def test_split_source_page_and_alias():
    first = static('<section data-section="s1" data-pages="1 2"><p id="p1">Neighbor 101</p>'
                   '<p id="p2">Opening 202</p><aside data-nocheck="">666</aside></section>')
    second = static('<p class="v2-pm" data-nocheck="page">Page 2</p>'
                    '<h1 class="web-sec-title">Printed 203</h1><section data-section="s2" data-pages="2 3">'
                    '<p>Continuation 204</p><table><tbody data-page="2"><tr><td>205</td></tr></tbody>'
                    '<tbody data-page="3"><tr><td>Neighbor 303</td></tr></tbody></table>'
                    '<footer>666</footer></section><footer>666</footer>')
    assert Counter(split_page_text({"a": first, "b": second, "": second})[2].split()) == Counter(
        "Opening 202 Printed 203 Continuation 204 205".split())


def test_deleted_content_stays_missing_and_an_alias_is_not_a_second_section():
    first = static('<section data-section="a" data-pages="1 2"><p id="p1">999</p><p id="p2">Opening</p></section>')
    second = static('<section data-section="b" data-pages="2"></section><footer>999</footer>')
    assert split_page_text({"a": first, "": first}) == {}
    assert split_page_text({"a": first, "b": second})[2].strip() == "Opening"


def test_wrapped_printed_cell_allowance_detects_an_extra_web_heading():
    def line(order, text, x, y, width):
        return {"text": text, "order": order, "bbox": [x, y, x + width, y + 10]}
    top = line(0, "FY 2025-26", 10, 20, 55)
    bottom = line(1, "(Current Financial Year)", 5, 30, 65)
    distant = line(1, "(Current Financial Year)", 5, 70, 65)
    adjacent_column = line(1, "(Current Financial Year)", 110, 30, 65)
    full = line(2, "FY 2025-26 (Current Financial Year)", 10, 60, 90)
    words = toks(full["text"])
    source = printed_column_text([{"lines": [top, bottom, full]}, {"lines": [top, adjacent_column]},
                                  {"lines": [top, distant]}, {"lines": [top]}, {"lines": [bottom]}])
    assert count_seq(source, words) == 2
    printed = " " + " ".join(words) + " "
    assert count_seq(printed * 3, words) > count_seq(source, words)


def test_approximate_chart_callout_has_its_own_reading_position():
    from checks import check_order, order_tokens
    def source(i, text):
        return {"text": text, "block": i, "size": 10, "bold": False,
                "order": i, "gorder": i, "bbox": [10, i * 25, 180, i * 25 + 12]}
    lines = [source(0, "Opening note"), source(1, "Revenue exceeds 320 cr."),
             source(2, "Network expands"), source(3, "~320 cr."), source(4, "Final note")]
    assert order_tokens("~320 cr.") == order_tokens("≈ 320 cr.") != order_tokens("320 cr.")
    without_graphic_text = "Opening note Revenue exceeds 320 cr. Network expands Final note"
    result = check_order(lines, without_graphic_text)
    assert result["pass"] and result["lines_found"] == 4
    assert check_order(lines, "Opening note Revenue exceeds 320 cr. Network expands ≈320 cr. Final note")["score"] == 1
    assert not check_order(lines, "~320 cr. " + without_graphic_text)["pass"]


def test_existing_section_title_can_only_account_for_its_own_numbers():
    from checks import repeated_heading_content, toks
    title = "Sustainability 2.0 Ambitions"
    headings = {" ".join(toks(title))}
    lines = [{"text": title}, {"text": "Use recycled plastic across packaging by 2030"}]
    assert repeated_heading_content(lines, headings, title)[1] == {"2.0"}
    assert not repeated_heading_content(lines, set(), title)[1]
    assert not repeated_heading_content(lines + [{"text": "Water consumption 2.0 million litres"}], headings, title)[1]
    assert not repeated_heading_content(lines, headings, 'Different page title')[1]
