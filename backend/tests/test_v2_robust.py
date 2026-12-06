"""v2 on odd PDFs: the robustness run's findings, one test each."""

from app.v2.verify import same_text


def test_a_title_with_a_zero_width_space_in_the_pdf_is_the_same_title():
    # the PDF sets "Ltd.​" (a zero-width space after it); the model types the title without it
    assert same_text("Procter & Gamble Hygiene and Health Care Ltd.", "Procter & Gamble Hygiene and Health Care Ltd.​")
    assert same_text("Annual Re­port", "Annual Report")          # a soft hyphen
    assert not same_text("Annual Report", "Annual Reports")


def test_a_title_in_full_width_or_compatibility_characters_is_the_same_title():
    # a Japanese PDF prints full-width digits and brackets and a Kangxi radical; the model types
    # the ordinary forms
    assert same_text("2026年3月期第2四半期決算", "2026年３月期第２四半期決算")
    assert same_text("所在地別営業利益（６ヶ月累計）", "所在地別営業利益(６ヶ月累計)")
    assert same_text("中国事業/金融セグメント", "中国事業/\u2fa6融セグメント")
    assert not same_text("2026年3月期", "2026年4月期")
