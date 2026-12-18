"""The area mode's check of every click: the block under the point is the kind the user agreed to.

Pictures are drawn here as a game board and the things that must not pass for its lit cell.
"""

from PIL import Image, ImageDraw

from openskydive_bridge.color_block import agreed, changed, find, grow, matches
from openskydive_bridge.region_guard import grid, lines_in, new_text, outside, over, placed_lines_in, wordy

GREY, BLUE, WHITE = (200, 200, 200), (47, 107, 255), (255, 255, 255)
AREA = (100, 100, 500, 500)  # the board: 8 x 8 cells of 50 px, 40 px of colour each


def board(lit=((2, 3),), size=(700, 640), colour=BLUE, cell=40):
    image = Image.new("RGB", size, (245, 245, 245))
    draw = ImageDraw.Draw(image)
    for c in range(8):
        for r in range(8):
            x, y = AREA[0] + c * 50 + 5, AREA[1] + r * 50 + 5
            fill = colour if (c, r) in lit else GREY
            draw.rectangle((x, y, x + (cell if (c, r) in lit else 40) - 1, y + (cell if (c, r) in lit else 40) - 1),
                           fill=fill)
    draw.rectangle((20, 20, 300, 60), fill=(30, 30, 30))  # a title bar with the score
    return image


def middle(c, r):
    return AREA[0] + c * 50 + 25, AREA[1] + r * 50 + 25


def kept():
    block = agreed(board(), *middle(2, 3), AREA, [])
    assert not isinstance(block, str), block
    return block


def test_the_lit_cell_is_agreed_with_its_colour_and_size_and_another_lit_cell_matches():
    block = kept()
    assert block.size == (40, 40) and block.colour == BLUE
    assert "40x40 px of colour #2f6bff" in block.describe()
    moved = board(lit=((6, 1),))
    assert not isinstance(matches(moved, *middle(6, 1), AREA, block, []), str)


def test_a_buy_a_life_button_of_the_same_colour_does_not_pass_for_the_cell():
    image = board(lit=())
    draw = ImageDraw.Draw(image)
    draw.rectangle((305, 255, 344, 294), fill=BLUE)  # the cell's colour and size
    draw.text((308, 268), "+1", fill=WHITE)  # with words on it
    why = matches(image, 325, 275, AREA, kept(), [])
    assert isinstance(why, str) and "not of one even colour" in why


def test_the_same_colour_at_another_size_does_not_pass():
    for cell in (30, 48):
        image = board(lit=((4, 4),), cell=cell)
        why = matches(image, AREA[0] + 4 * 50 + 5 + cell // 2, AREA[1] + 4 * 50 + 5 + cell // 2, AREA, kept(), [])
        assert isinstance(why, str) and "not about 40x40 px" in why, (cell, why)


def test_a_block_with_text_the_recognition_found_does_not_pass_even_when_even():
    image = board(lit=((4, 4),))
    x, y = middle(4, 4)
    lines = [("Bonus", (x - 15, y - 6, x + 15, y + 6))]  # faint text: the colour stays even, the recognition saw it
    why = matches(image, x, y, AREA, kept(), lines)
    assert isinstance(why, str) and "text on the block" in why and "Bonus" in why


def test_a_dimming_overlay_changes_the_colour_and_does_not_pass():
    image = board(lit=((4, 4),))
    dimmed = Image.blend(image, Image.new("RGB", image.size, (0, 0, 0)), 0.3)
    why = matches(dimmed, *middle(4, 4), AREA, kept(), [])
    assert isinstance(why, str) and "is not the agreed one" in why


def test_a_point_on_the_grey_or_on_a_whole_coloured_area_is_not_a_target():
    assert isinstance(matches(board(), *middle(0, 0), AREA, kept(), []), str)  # a grey cell: another colour
    flooded = Image.new("RGB", (700, 640), BLUE)
    assert "larger than a target" in grow(flooded, 300, 300, AREA)
    assert isinstance(agreed(flooded, 300, 300, AREA, []), str)


def test_a_clicked_cell_that_went_grey_has_changed_and_one_lit_again_has_not():
    block = kept()
    assert changed(board(lit=()), block)
    assert not changed(board(), block)


# --- around and over the area ----------------------------------------------------------------------------------


def test_a_score_changing_outside_is_not_a_change_but_a_dialog_is():
    before = board()
    score = board()
    ImageDraw.Draw(score).rectangle((520, 20, 560, 40), fill=(0, 0, 0))  # one block of the score
    content = before.size
    assert outside(grid(before, content), grid(score, content), AREA) is None
    dialog = board()
    ImageDraw.Draw(dialog).rectangle((0, 545, 700, 570), fill=(20, 20, 20))  # a thin bar across the bottom
    assert "wide or tall" in outside(grid(before, content), grid(dialog, content), AREA)
    page = Image.new("RGB", content, (10, 120, 10))
    assert "parts of the window around the area changed" in outside(grid(before, content), grid(page, content), AREA)


def test_a_cell_lighting_is_not_something_over_the_area_but_a_layer_over_it_is():
    before, after = board(), board(lit=((6, 6),))
    content = before.size
    assert over(grid(before, content), grid(after, content), AREA) is None
    covered = board()
    ImageDraw.Draw(covered).rectangle((120, 150, 420, 380), fill=(255, 255, 255))  # a game-over card
    assert "covering" in over(grid(before, content), grid(covered, content), AREA)


LINE = (200, 300, 300, 316)  # where a line of the area was read: 100 x 16 px


def at(text, box=LINE, dx=0, dy=0):
    """A recognised line, as ``placed_lines_in`` gives it, moved by (dx, dy) px."""
    return text, (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)


def put(*texts):
    return [at(text) for text in texts]


def test_new_words_in_the_area_stop_it_and_a_counting_score_does_not():
    area_lines = placed_lines_in([("Score 12", (110, 110, 170, 125)), ("Menu", (600, 20, 640, 35))], AREA)
    assert area_lines == [("Score 12", (110, 110, 170, 125))]
    assert lines_in([("Score 12", (110, 110, 170, 125)), ("Menu", (600, 20, 640, 35))], AREA) == ["Score 12"]
    assert new_text(area_lines, [("Score 13", (110, 110, 170, 125))]) is None
    assert "Game over" in new_text(area_lines, [("Score 13", (110, 110, 170, 125)), at("Game over")])


def test_lines_with_no_letter_or_digit_are_misreadings_not_new_text():
    # Seen on a desktop: a plain board with no text stopped after 6 good clicks on a read "||". A line of
    # symbols alone ("?", "✕", "⚠") is skipped too: the docs say so.
    for noise in ("||", "|", "-", "·", " | | ", "—", ".:", "?", "✕", "⚠"):
        assert new_text([], put(noise)) is None, noise
        assert new_text(put("Score 12"), [at("Score 13"), at(noise, dy=80)]) is None, noise  # wherever it is
    assert "'|| ok'" in new_text([], put("|| ok"))  # a letter beside the noise is still new


def test_a_misreading_of_a_line_agreed_to_in_its_place_is_not_new_text():
    # Seen on a desktop: "Buy a life", in the area when the user agreed, read later as "buy a lite".
    for reading in ("buy a lite", "Buy a Life", "Buy  a  life", "Buy a Iife", "Buy a !ife"):
        assert new_text(put("Buy a life"), put(reading)) is None, reading
    for known, reading in (("Collect all the stars", "CoIlect all the stars"), ("Cancel", "Canccl"),
                           ("Remove", "Removc"),
                           ("Unlock", "Vnlock")):
        assert new_text(put(known), put(reading)) is None, reading


def test_a_misreading_is_the_same_line_when_its_box_moved_by_a_few_px():
    reference = put("Buy a life")
    for dx, dy, wider in ((3, 0, 0), (-3, 2, 0), (0, -4, 0), (4, 4, 6), (-5, -3, -8)):
        box = (LINE[0] + dx, LINE[1] + dy, LINE[2] + dx + wider, LINE[3] + dy)
        assert new_text(reference, [("buy a lite", box)]) is None, (dx, dy, wider)


def test_a_line_near_an_old_one_somewhere_else_is_new_text():
    # A new button "Buy a lift" or "Buy 1 life" under, above or beside "Buy a life" is not a misreading of it.
    reference = put("Buy a life")
    for text in ("Buy a lift", "Buy 1 life", "buy a lite"):
        for dx, dy in ((0, 24), (0, -20), (0, 60), (0, 10), (120, 0), (-110, 0), (60, 0)):  # (0, 10): over half a line
            assert f"{text!r}" in new_text(reference, [at("Buy a life"), at(text, dx=dx, dy=dy)]), (text, dx, dy)


def test_real_new_text_still_stops_short_words_and_a_changed_line_included():
    for known, reading in (("Buy a life", "You lost a life"), ("Buy a life", "Buy a kite"),
                           ("Buy a life", "Buy 2 lives"), ("Collect all the stars", "Collect all the coins"),
                           ("Collect all the stars", "Collect all the cards"),
                           # one letter, but not a look-alike: a word changed, not misread
                           ("Buy a life", "Buy a lift"), ("Not available", "Now available"),
                           ("You win!", "You won!"), ("You lose", "You lost"),
                           # a character added or taken away is never a misreading
                           ("Cancel", "Cancel?"), ("Buy a life", "Buy a life."), ("Buy a life", "Buy a lie"),
                           ("Cancel", "Canccl?"),  # a look-alike and a character added
                           ("Buy a life", "Buy a !ite"),  # two look-alikes: two misreadings in one line are not taken
                           # a digit in either line: digits are merged, so only an exact match holds
                           ("1 item", "99 items"), ("Buy a life", "Buy a 1ife"),
                           ("Level 5 cleared", "Level 5 cIeared"),
                           # one CJK character is a word
                           ("请勿关闭电源", "请关闭电源"), ("是否允许删除", "是否不允许删除"),
                           ("Wi-Fi 已关闭 now", "Wi-Fi 已关闭 nou"), ("Delete ファイル", "DeIete ファイル")):
        assert f"{reading!r}" in new_text(put(known), put(reading)), (known, reading)
    for short, reference in (("OK", []), ("Win", ["Score 12"]), ("x2", []), ("Stars", ["Start"]),
                             ("ok!", ["OK"]), ("Lives 2", ["Score 12"])):
        assert new_text(put(*reference), put(short)) is not None, short
    assert new_text(put("Lives 3"), put("Lives 2")) is None  # numbers aside, as before
    assert new_text(put("1 item"), put("99 item")) is None  # as before: digit runs are merged


def test_a_misreading_needs_a_reference_line_of_6_characters_or_more():
    assert new_text(put("Titles"), put("Titlcs")) is None  # 6 characters
    assert "'Tilcs'" in new_text(put("Tiles"), put("Tilcs"))  # 5: must be read exactly


def test_an_exact_copy_of_an_old_line_elsewhere_is_not_caught_as_before():
    assert new_text(put("Buy a life"), [at("Buy a life"), at("Buy a life", dy=60)]) is None


def test_a_block_that_grew_or_shrank_beyond_the_size_limit_has_changed_and_one_within_it_has_not():
    # R7: the colour stays, so only its size tells the click had an effect.
    block = kept()
    assert not changed(board(cell=40), block) and not changed(board(cell=44), block)  # 10%: the same block
    for cell in (48, 30):  # 20% larger, 25% smaller
        image = board(cell=cell)
        assert not isinstance(agreed(image, *middle(2, 3), AREA, []), str)  # still an even block of the colour
        assert changed(image, block), cell


def test_the_agreed_block_is_found_anywhere_in_the_area_or_not_at_all():
    block = kept()
    found = find(board(lit=((7, 0),)), AREA, block, [])
    assert found is not None and found.box == (455, 105, 495, 145)
    assert find(board(lit=()), AREA, block, []) is None  # nothing lit
    assert find(board(lit=((7, 0),), colour=(255, 140, 0)), AREA, block, []) is None  # another colour
    assert find(board(lit=((7, 0),), cell=24), AREA, block, []) is None  # another size
    assert find(board(lit=((7, 0),)), (100, 100, 400, 500), block, []) is None  # only outside this area
    labelled = [("x2", (460, 110, 480, 130))]
    assert find(board(lit=((7, 0),)), AREA, block, labelled) is None  # text on it


def test_a_line_with_a_letter_is_words_and_numbers_alone_are_not():
    assert wordy("Buy a life") and wordy("x2") and wordy("Score 12")
    assert not wordy("1250") and not wordy("1,250") and not wordy("+1") and not wordy("12:30") and not wordy("")
