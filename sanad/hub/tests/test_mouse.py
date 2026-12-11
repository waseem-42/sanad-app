"""Jarvis and the mouse (2026-11-26): "click the Discord icon", "click it", "where's my mouse".
conftest fakes the screen (blank 2560x1440), the local model (finds things in the middle, names them "Test button")
and actions._mouse (records instead of moving the real pointer)."""
import time

import pytest

from jarvis import brain
from jarvis import screen
from conftest import FakeHub, ask


REAL = {"capture": screen.capture, "grab_plain": screen.grab_plain, "pointer_place": screen.pointer_place}  # before conftest fakes them


def mouse(pressed):
    return [p for p in pressed if p[0] == "mouse"]


def test_the_real_screen_functions_on_a_fake_screen(monkeypatch, tmp_path):
    """capture / grab_plain / pointer_place with only Windows faked (2026-11-26: an edit once dropped half of
    capture() and every test still passed, because they all fake it)."""
    from PIL import Image, ImageGrab
    monkeypatch.setattr(screen, "_physical", lambda: ([(0, 0, 2560, 1440)], (2400, 1400), (0, 0, 1280, 720)))
    monkeypatch.setattr(ImageGrab, "grab", lambda all_screens=True: Image.new("RGB", (2560, 1440), "white"))
    monkeypatch.setattr(screen, "SHOT_DIR", tmp_path)
    path, where, ring = REAL["capture"]("bottom_right")
    assert where == "the bottom right of the screen" and ring and Image.open(path).size == (1408, 792)
    img, box = REAL["grab_plain"]("top_left")
    assert box == (0, 0, 1408, 792) and img.size == (1408, 792)
    assert REAL["pointer_place"]() == ((2400, 1400), "near the bottom right of the screen")


@pytest.mark.parametrize("said,target,kind,move", [
    ("Click the Discord icon.", "discord icon", "left", False),
    ("click on the save button", "save button", "left", False),
    ("Double click the downloads folder.", "downloads folder", "double", False),
    ("Double-click the downloads folder.", "downloads folder", "double", False),
    ("Right click the desktop.", "desktop", "right", False),
    ("Press the save button on my screen.", "save button on my screen", "left", False),
    ("Move the mouse to the close button.", "close button", "left", True),
    ("Can you click the X at the top right?", "x at the top right", "left", False),
    ("Hover over the settings icon.", "settings icon", "left", True),
])
async def test_click_phrases(jarvis, said, target, kind, move):
    reply, tools, _ = await ask(jarvis, said)
    assert tools == ["click_on_screen"], (said, reply)
    args = jarvis.tools[0][1]
    assert args["target"] == target and args["button"] == kind and args["move_only"] is move


# hub.log 2026-11-26 on a Google results page: "Choose the first one, how to make a big game alone." went to the LLM
# (it explained how to make a game); "Press the first one in the screen." found Chrome on the taskbar
@pytest.mark.parametrize("said,target", [
    ("Choose the first one, how to make a big game alone.", "the first one how to make a big game alone"),
    ("Open the second video.", "the second video"),
    ("Play the first result.", "the first result"),
    ("Select the last one.", "the last one"),
    ("Press the first one.", "the first one"),
    ("Okay, pick the 2nd link.", "the 2nd link"),
    ("Go to the top result.", "the top result"),
    ("I want the first video on this page.", "the first video on this page"),
    ("Let's watch the third one.", "the third one"),
])
async def test_pick_by_order(jarvis, said, target):
    reply, tools, _ = await ask(jarvis, said)
    assert tools == ["click_on_screen"], (said, reply)
    assert jarvis.tools[0][1]["target"] == target


@pytest.mark.parametrize("said", ["Open the first tab.", "Play the first sound.", "Open Chrome.", "Play music.",
                                  "Press the top right corner.", "Complete the first task.", "Press enter."])
async def test_not_a_pick(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    if said == "Open the first tab.":
        return                                  # not a list item: the LLM decides (a tab / its own tools)
    assert "click_on_screen" not in tools, (said, jarvis.tools)


@pytest.mark.parametrize("target,parsed", [
    ("first one, how to make a big game alone", ("first", "", "how to make a big game alone")),
    ("the first one how to make a big game alone", ("first", "", "how to make a big game alone")),
    ("first video you see", ("first", "video", "")),
    ("the second video", ("second", "video", "")),
    ("first one in the screen", ("first", "", "")),
    ("last one", ("last", "", "")),
    ("top result", ("first", "result", "")),
    ("2nd link", ("second", "link", "")),
    ("the third search result", ("third", "search result", "")),
    ("the first video called cats and dogs", ("first", "video", "cats and dogs")),
    ("first tab", None), ("first icon on the taskbar", None), ("the top right corner", None),
    ("top bar", None), ("Discord icon", None)])
def test_parse_ordinal(target, parsed):
    assert brain.parse_ordinal(target) == parsed


async def test_click_the_first_one(monkeypatch, no_real_pc):
    """An ordinal: the model is asked for the title of that item in the page's list, and Jarvis clicks it and says
    its name (no name check: "first" is never in a title)."""
    asked = []

    async def eyes(self, img, text, max_tokens=120):
        asked.append(text)
        if "bbox_2d" in text:
            return '[{"bbox_2d": [600, 280, 780, 310], "label": "x"}]'    # the first result, high on the page
        return "How To Make A Big Game"
    monkeypatch.setattr(brain.Brain, "_ask_image", eyes)
    b = brain.Brain(FakeHub())
    out = await b.call_tool("click_on_screen", {"target": "first video you see in the screen"})
    assert out == "Clicked How To Make A Big Game."
    assert "the title of the first video in the main list of the window (the topmost one;" in asked[0]
    assert mouse(no_real_pc) == [("mouse", 1766, 425, "left", 1)]


async def test_first_one_on_the_taskbar_is_not_clicked(monkeypatch, no_real_pc):
    """What went wrong live: "first one" -> Chrome on the taskbar. The taskbar is never a list's first item."""
    async def eyes(self, img, text, max_tokens=120):
        if "bbox_2d" in text:
            return '[{"bbox_2d": [440, 965, 460, 990], "label": "x"}]'
        return "Google Chrome"
    monkeypatch.setattr(brain.Brain, "_ask_image", eyes)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": "the first one"})
    assert out.startswith("I'm not sure.") and [m[3:] for m in mouse(no_real_pc)] == [("left", 0)]


async def test_first_one_with_its_title_finds_the_title(monkeypatch, no_real_pc):
    asked = []

    async def eyes(self, img, text, max_tokens=120):
        asked.append(text)
        return '[{"bbox_2d": [600, 280, 780, 310]}]' if "bbox_2d" in text else "How To Make A Big Game (Alone)"
    monkeypatch.setattr(brain.Brain, "_ask_image", eyes)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen",
                                                 {"target": "the first one how to make a big game alone"})
    assert asked[0].startswith("Locate how to make a big game alone in")
    assert out == "Clicked How To Make A Big Game."               # _name_at keeps 6 words


@pytest.mark.parametrize("said,kind", [("Click.", "left"), ("Click it.", "left"), ("Double click here.", "double"),
                                       ("Right click there.", "right"), ("Yes, click it.", "left"),
                                       ("Leck.", "left")])          # hub.log 2026-11-26
async def test_click_where_the_pointer_is(jarvis, said, kind):
    await ask(jarvis, said)
    assert jarvis.tools == [("click_on_screen", {"target": "here", "button": kind})]


@pytest.mark.parametrize("said", ["Press enter.", "Press control shift T.", "Press the soundboard button.",
                                  "Open Chrome.", "What's under my mouse?", "Turn off the screen.",
                                  "Yes.", "Okay."])
async def test_not_a_click(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert "click_on_screen" not in tools, (said, jarvis.tools)


async def test_where_is_my_mouse(jarvis):
    reply, tools, _ = await ask(jarvis, "Where is my mouse?")
    assert tools == ["where_is_mouse"]
    assert (await ask(jarvis, "where's the cursor"))[1] == ["where_is_mouse"]


async def test_where_is_mouse_looks_around_the_pointer(monkeypatch):
    seen = {}

    async def look(self, question, region="", deliver="say", stream=False):
        seen.update(question=question, region=region)
        return "Your pointer is on the Discord icon."
    monkeypatch.setattr(brain.Brain, "look_at_screen", look)
    b = brain.Brain(FakeHub())
    out = await b.call_tool("where_is_mouse", {})
    assert out == "It's near the top left of the screen. Your pointer is on the Discord icon."
    assert seen["region"] == "mouse"
    spoken = []

    async def voice(part):
        spoken.append(part)
    b._on_sentence = voice                    # a voice request: where at once, then what it's on
    await b.call_tool("where_is_mouse", {})
    assert spoken == ["It's near the top left of the screen.", "Your pointer is on the Discord icon."] and b.streamed


@pytest.mark.parametrize("target,label,same", [
    ("the Discord icon on the taskbar", "Discord", True), ("the start button", "Start menu", True),
    ("the mic", "Microphone", True), ("the X", "Close button", True), ("the settings gear", "Settings", True),
    ("the clock", "5:41 AM", True), ("the time", "11/26/2026", True),       # live: the clock named by its time
    ("the clock", "Time", True),
    ("the Discord icon on the taskbar", "Edge browser", False), ("the word Commit", "and", False),
    ("the close button", "Copy", False), ("the icon", "Chrome", False), ("Discord", "", False)])
def test_names_match(target, label, same):
    assert brain.names_match(target, label) is same


@pytest.mark.parametrize("text,box", [
    ('```json\n[\n\t{"bbox_2d": [485, 960, 497, 993], "label": "Discord"}\n]\n```', [485, 960, 497, 993]),
    ("[]", None), ("I can't see it.", None), ('[{"bbox_2d": [0, 0, 1000, 1000]}]', None),
    ('[{"bbox_2d": [10.5, 20, 30, 40.2]}]', [10, 20, 30, 40])])
def test_parse_box(text, box):
    assert brain.parse_box(text) == box


async def test_click_when_sure(monkeypatch, no_real_pc):
    async def name(self, img, x, y):
        return "Save button"
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    b = brain.Brain(FakeHub())
    out = await b.call_tool("click_on_screen", {"target": "the save button"})
    assert out == "Clicked Save button."
    assert mouse(no_real_pc) == [("mouse", 1280, 720, "left", 1)]       # the middle of the fake 2560x1440 screen
    assert b._click_offer is None


async def test_says_what_was_asked_when_the_name_differs(monkeypatch, no_real_pc):
    async def name(self, img, x, y):
        return "Time"                       # live: the clock was named "Time" -> "Clicked Time."
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    assert await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": "the clock"}) == "Clicked the clock."


async def test_double_and_right(monkeypatch, no_real_pc):
    async def name(self, img, x, y):
        return "Downloads folder"
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    b = brain.Brain(FakeHub())
    out = await b.call_tool("click_on_screen", {"target": "downloads", "button": "double"})
    assert out == "Double-clicked Downloads folder."
    out = await b.call_tool("click_on_screen", {"target": "downloads", "button": "right"})
    assert out == "Right-clicked Downloads folder."
    assert [m[3:] for m in mouse(no_real_pc)] == [("left", 2), ("right", 1)]


async def test_not_sure_moves_and_asks_then_yes_clicks(monkeypatch, no_real_pc):
    """The model points at something else ("Edge browser" for Discord): no click, the pointer goes there, then
    "yes" / "click" clicks where the pointer is."""
    async def name(self, img, x, y):
        return "Edge browser"
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    b = brain.Brain(FakeHub())
    out = await b.call_tool("click_on_screen", {"target": "the Discord icon"})
    assert out == "I'm not sure. The pointer is on what looks like Edge browser. Say click to click it."
    assert [m[3:] for m in mouse(no_real_pc)] == [("left", 0)]           # moved only
    assert b._click_offer and b._click_offer[0] == "left"
    assert await b.quick("Yes.") == "Clicked."                          # pointer_place is faked at (500, 400)
    assert mouse(no_real_pc)[-1] == ("mouse", 500, 400, "left", 1)
    assert await b.quick("Yes.") != "Clicked."                          # the offer is used up


async def test_offer_expires(no_real_pc):
    b = brain.Brain(FakeHub())
    b._click_offer = ("left", time.time() - brain.CLICK_OFFER_S - 1)
    await b.quick("Yes.")
    assert not mouse(no_real_pc)


@pytest.mark.parametrize("target", ["the delete button", "Send", "the buy now button"])
async def test_risky_things_only_get_the_pointer(monkeypatch, no_real_pc, target):
    async def name(self, img, x, y):
        return target.replace("the ", "")
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": target})
    assert out.endswith("Say click to click it.") and [m[3:] for m in mouse(no_real_pc)] == [("left", 0)]


async def test_move_only(monkeypatch, no_real_pc):
    async def name(self, img, x, y):
        return "Close button"
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": "close button", "move_only": True})
    assert out == "The pointer is on Close button." and [m[3:] for m in mouse(no_real_pc)] == [("left", 0)]


async def test_not_found(monkeypatch, no_real_pc):
    async def nothing(self, img, text, max_tokens=120):
        return "[]"
    monkeypatch.setattr(brain.Brain, "_ask_image", nothing)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": "the purple elephant"})
    assert out == "I couldn't find purple elephant on the screen." and not mouse(no_real_pc)


async def test_region_named_and_coordinates_offset(monkeypatch, no_real_pc):
    """'...at the top right' = only that part is searched; the click lands in screen pixels."""
    from PIL import Image
    grabbed = {}

    def grab(region="full"):
        grabbed["region"] = region
        return Image.new("RGB", (1408, 792)), (1152, 0, 2560, 792)
    monkeypatch.setattr(screen, "grab_plain", grab)

    async def name(self, img, x, y):
        return "Close button"
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    b = brain.Brain(FakeHub())
    b._said = "click the X at the top right"
    await b.call_tool("click_on_screen", {"target": "the X at the top right"})
    assert grabbed["region"] == "top_right"
    assert mouse(no_real_pc) == [("mouse", 1152 + 704, 396, "left", 1)]


async def test_second_look_zoomed_in(monkeypatch, no_real_pc):
    """The first spot is something else; the zoomed look finds it and that one is clicked."""
    names = iter(["Edge browser", "Discord"])

    async def name(self, img, x, y):
        return next(names)
    monkeypatch.setattr(brain.Brain, "_name_at", name)
    out = await brain.Brain(FakeHub()).call_tool("click_on_screen", {"target": "the Discord icon"})
    assert out == "Clicked Discord." and mouse(no_real_pc)[-1][4] == 1
