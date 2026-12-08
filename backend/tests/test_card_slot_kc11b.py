"""A badge in the slot where like cards hold their badges is a picture of its own."""
from app.render import elements as E


def test_badges_in_the_same_slot_of_like_cards():
    card1, card2 = (31, 89, 425, 188), (31, 187, 425, 286)
    seal, logo = (62, 104, 133, 173), (46, 210, 151, 248)
    assert E._alike(card1, card2)
    assert E._same_slot(seal, card1, logo, card2)
    # a mark at the other end of its card is in another slot
    assert not E._same_slot((360, 104, 420, 173), card1, logo, card2)
