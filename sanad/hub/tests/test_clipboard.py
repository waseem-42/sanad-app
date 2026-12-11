"""'Check what I copied and explain it' reads the clipboard, not the screen (2026-11-26: "explain this word" after
copying it took a screenshot). conftest fakes the clipboard and the local model."""
import pytest

from jarvis import assist
from conftest import ask
from test_skills import real_brain  # noqa: F401  (fixture)


@pytest.mark.parametrize("said", [
    "Check what I copied and explain it to me.",
    "Hey Jarvis, explain what I copied.",
    "What does the word I just copied mean?",
    "Explain the text I copied.",
    "Can you pronounce the word I copied?",
    "Translate my clipboard to English.",
    "What's in my clipboard?",
    "Summarize what I copied.",
    "Explain this word, I copied it.",
    "اشرح لي اللي نسخته",
])
async def test_clipboard_questions_read_the_clipboard(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert tools[:1] == ["read_clipboard"], (said, reply, jarvis.tools)
    assert jarvis.tools[0][1]["question"]


@pytest.mark.parametrize("said", [
    "Copy 'see you at five' to my clipboard.", "Paste what I copied.", "Copy that.",
    "What's on my screen?", "Explain this thing at the top right of the screen.",
])
async def test_not_a_clipboard_question(jarvis, said):
    reply, tools, _ = await ask(jarvis, said)
    assert "read_clipboard" not in tools, (said, jarvis.tools)


async def test_explain_answers_about_the_copied_text(real_brain, monkeypatch):  # noqa: F811
    b, _ = real_brain
    seen = {}

    async def local(self, prompt, speak=None):
        seen["prompt"] = prompt
        return "It's pronounced SER-en-dip-ih-tee and means a lucky accident."
    monkeypatch.setattr(type(b), "_text_local", local)
    monkeypatch.setattr(assist, "read_clipboard", lambda limit=4000: "Clipboard text: serendipity")
    out = await b.call_tool("read_clipboard", {"question": "explain what I copied"})
    assert out.startswith("It's pronounced") and "serendipity" in seen["prompt"]
    assert "explain what I copied" in seen["prompt"]


async def test_explain_falls_back_to_claude(real_brain, monkeypatch):  # noqa: F811
    b, _ = real_brain

    async def off(self, prompt, speak=None):
        return None
    monkeypatch.setattr(type(b), "_text_local", off)
    assert "(test) claude haiku" in await b.call_tool("read_clipboard", {"question": "explain it"})


async def test_empty_clipboard_says_so(real_brain, monkeypatch):  # noqa: F811
    b, _ = real_brain
    monkeypatch.setattr(assist, "read_clipboard", lambda limit=4000: "The clipboard has no text (maybe a picture or files).")
    out = await b.call_tool("read_clipboard", {"question": "explain what I copied"})
    assert out.startswith("Your clipboard has no text") and "Copy the text first" in out
