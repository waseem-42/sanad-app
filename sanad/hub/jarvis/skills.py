"""Everything Jarvis can do, in ONE place (2026-11-26 upgrade).

Why: the tools used to be a hand-written list in brain.py, so every new Sanad feature (PC mic, buttons, soundboard,
tasks...) worked from /admin and the phone but Jarvis didn't know it existed. "Which mic are you using?" got
"Sorry, I didn't catch that." and "Where can I find the reminder?" got "I don't have a tool for that."

This file holds:
  SKILLS     the tools the AI brains get (local model and Claude), with help text and voice examples
  KNOWLEDGE  a short manual of Sanad's features (what, where in /admin, what to say), searched by `sanad_help`
and builds from them: the tool schemas (`tools()`), "what can you do" (`help_text()`), help lookups (`lookup()`).

ADDING A FEATURE? Add (or extend) a Skill here so Jarvis can use it, and a KNOWLEDGE entry so he can explain it.
tests/test_skills.py fails when a button action, an /admin page or a settings section is missing from here, or a
tool has no handler in brain.Brain.call_tool. Things the user adds in the UI (buttons, soundboard
sounds) need nothing: their current names go into the prompt (brain.Brain.system) and the tools take any name.
"""
import re
from dataclasses import dataclass, field
from config import PROFILES_TEXT

GROUPS = ["Apps and the PC", "Media and sound", "Answers", "Time", "Me", "Phone panel", "AI agents", "Your own"]


@dataclass
class Skill:
    name: str
    group: str
    desc: str                                   # what the AI reads: when to use it (keep it short: tokens)
    params: dict = field(default_factory=dict)  # JSON-schema properties
    required: list = field(default_factory=list)
    info: bool = False                          # its result IS the answer (the AI phrases it after seeing it)
    info_do: tuple = ()                         # ...only for these values of args["do"] (e.g. "list")
    covers: tuple = ()                          # button / My-command actions this tool also covers (coverage test)
    help: str = ""                              # for people: "open and close apps"
    examples: tuple = ()                        # things to say
    local_only: bool = False                    # only for the local model (Claude doesn't need it)
    top: bool = False                           # in the short spoken "what can you do"

    def schema(self) -> dict:
        return {"name": self.name, "description": ("[answer] " if self.info else "") + self.desc,
                "parameters": {"type": "object", "properties": self.params,
                               **({"required": list(self.required)} if self.required else {})}}

    def lean(self) -> dict:
        """The same tool in ~1/3 of the tokens, for Groq when the request's words don't point at it (the free plan
        has 7-8k input tokens a minute per model; the full tools are ~5k). Still callable: same name, parameters,
        argument names; the description is the short help line + the arguments in one line, the schema a bare
        object (brain.call_tool checks what arrives, as for every tool)."""
        def arg(k, v):
            if v.get("enum"):
                return f"{k}: " + "|".join(map(str, v["enum"]))
            return k + ("" if v.get("type") == "string" else f" ({v.get('type', '')[:4]})")
        args = "; ".join(arg(k, v) + ("*" if k in self.required else "") for k, v in self.params.items())
        return {"name": self.name, "description": ("[answer] " if self.info else "") + self.help[:90]
                + (f". Args: {args}" if args else ""), "parameters": {"type": "object", "properties": {}}}


def S(t: str, d: str = "", enum: list | None = None) -> dict:
    p = {"type": t}
    if d:
        p["description"] = d
    if enum:
        p["enum"] = enum
    return p


ON = {"on": S("boolean")}

SKILLS: list[Skill] = [
    # ---------------------------------------------------------------- apps and the PC
    Skill("open_app", "Apps and the PC", "Open an app by name (exact names from the installed apps list). Websites "
          "(YouTube, WhatsApp, Netflix, Gmail...) open in the browser by themselves.",
          {"name": S("string")}, ["name"], covers=("open_app",), help="open apps and websites",
          top=True, examples=("open Chrome", "open YouTube", "افتح ديسكورد")),
    Skill("close_app", "Apps and the PC", "Close an app's windows (like clicking X).", {"name": S("string")},
          ["name"], covers=("close_app",), help="close apps", examples=("close Discord", "close this window")),
    Skill("open_path", "Apps and the PC", "Open a folder or file on the PC by full path (~ allowed).",
          {"path": S("string")}, ["path"], covers=("open_path",), help="open folders and files",
          examples=("open my downloads", "open the projects folder")),
    Skill("open_url", "Apps and the PC", "Open a web address in the browser.", {"url": S("string")}, ["url"],
          covers=("open_url",), help="open web pages", examples=("search YouTube for cats",)),
    Skill("web_search", "Apps and the PC", "Open a web search in the browser (only when the user wants to SEE "
          "results: 'search for', 'google'). To answer a question yourself use web_lookup.",
          {"query": S("string")}, ["query"], covers=("web_search",), help="search the web in Chrome",
          examples=("search for the best pizza", "google Deadlock patch notes",
                    "open it in the web (right after a web_lookup: opens that search)")),
    Skill("search_files", "Apps and the PC", "Find files on the PC by (part of) their name; shown on the phone.",
          {"query": S("string")}, ["query"], info=True, help="find files on the PC",
          examples=("find files named invoice",)),
    Skill("press_keys", "Apps and the PC", "Press a key or shortcut on the PC: 'ctrl+shift+t', 'enter', 'f5', "
          "'win+d', 'alt+tab'. Address bar = ctrl+l, back = alt+left, find = ctrl+f, close tab = ctrl+w, zoom = "
          "ctrl+plus / ctrl+minus.", {"keys": S("string"), "times": S("integer", "repeat 1-10")}, ["keys"],
          covers=("hotkey",), help="press keys and shortcuts",
          top=True, examples=("press enter", "press control shift T", "take a screenshot", "undo")),
    Skill("type_text", "Apps and the PC", "Type text you wrote (an email, a message, an answer) at the PC's "
          "cursor. Not for the user's own words: that is dictation.", {"text": S("string")}, ["text"],
          covers=("type_text",), help="write text for you where the cursor is",
          top=True, examples=("open Notepad and write a short poem about rain", "write a polite reply saying I'll be late")),
    Skill("look_at_screen", "Apps and the PC", "Look at the PC screen ONLY when the user asks about something on it "
          "('explain this thing at the top right', 'what does this error say', 'what's under my mouse', 'translate "
          "the text in this window'). One screenshot of the part they name. The desk panel and Jarvis conversation show when I'm looking.",
          {"question": S("string", "what they asked, in their words"),
           "region": S("string", "the part they named; mouse = what they point at", enum=[
               "full", "top_left", "top_right", "bottom_left", "bottom_right", "top", "bottom", "left", "right",
               "center", "mouse", "window"]),
           "deliver": S("string", enum=["say", "copy"])}, ["question"], info=True, top=True,
          help="look at your screen when you ask",
          examples=("explain the thing at the top right of my screen", "what's under my mouse",
                    "what does this error on my screen mean")),
    Skill("click_on_screen", "Apps and the PC", "Click something the user names on the PC screen, or put the mouse "
          "on it ('click the Discord icon', 'press the Save button on my screen', 'double click the Downloads "
          "folder', 'move the mouse to the close button'), also a result in a list on the screen ('choose the first "
          "one', 'open the second video', 'play the first result, how to make a game': target = their words). Not "
          "for phone panel buttons (press_button) or keys.",
          {"target": S("string", "what to click, in their words"),
           "button": S("string", enum=["left", "right", "double"]),
           "move_only": S("boolean", "only move the pointer there")}, ["target"], top=True,
          help="click things on your screen",
          examples=("click the Discord icon on the taskbar", "double click the Downloads folder",
                    "move the mouse to the close button", "click it", "choose the first one",
                    "open the second video")),
    Skill("where_is_mouse", "Apps and the PC", "Where the user's mouse pointer is and what it is on.", info=True,
          help="tell you where your mouse is", examples=("where is my mouse", "where's my cursor")),
    Skill("read_clipboard", "Apps and the PC", "Read the text the user copied (to summarize, translate, explain or "
          "answer it). Call it again every time they ask about it: what they copied changes, so never answer from "
          "an earlier read in the chat.", info=True, help="read what you copied, to explain, summarize or translate it",
          examples=("summarize what I copied", "translate my clipboard to English",
                    "check what I copied and explain it", "what does the word I copied mean")),
    Skill("copy_to_clipboard", "Apps and the PC", "Put text on the PC's clipboard.", {"text": S("string")},
          ["text"], help="copy text to the clipboard", examples=("copy that to my clipboard",)),
    Skill("lock_pc", "Apps and the PC", "Lock the PC.", covers=("lock_pc",), help="lock the PC",
          examples=("lock the PC",)),
    Skill("power", "Apps and the PC", "Shut down or restart the PC (the user confirms on the phone or says yes).",
          {"do": S("string", enum=["shutdown", "restart"])}, ["do"], info=True, help="shut down or restart the PC (asks first)",
          examples=("turn off the PC", "restart the computer")),
    # ---------------------------------------------------------------- media and sound
    Skill("media", "Media and sound", "Media keys for whatever plays on the PC (YouTube, Spotify, Stremio...). "
          "play_pause plays, pauses, stops or resumes.",
          {"key": S("string", enum=["play_pause", "next", "previous", "volume_up", "volume_down", "mute"]),
           "times": S("integer", "volume steps 1-20")}, ["key"], covers=("media",),
          help="control music, videos and the volume", top=True, examples=("pause", "next song", "louder")),
    Skill("set_volume", "Media and sound", "Set the PC's master volume to an exact percent (not your own voice).",
          {"percent": S("integer", "0-100")}, ["percent"], covers=("set_volume",), help="set the PC volume",
          examples=("volume to 30",)),
    Skill("soundboard", "Media and sound", "The soundboard (Safi's sounds, also heard in Discord): play one by "
          "name or number, stop, list them, or open it on the phone.",
          {"do": S("string", enum=["play", "stop", "list", "open"]),
           "sound": S("string", "name or number, for play")}, ["do"], info_do=("list",),
          covers=("soundboard", "play_sound", "stop_sounds"), help="play your soundboard into Discord",
          top=True, examples=("play number two", "play has has on the soundboard", "stop the sounds")),
    Skill("pc_sound_on_phone", "Media and sound", "Send all the PC's sound to the phone's speaker (on) or back to "
          "the PC (off).", ON, ["on"], covers=("phone_audio",), help="play the PC's sound on the phone",
          examples=("sound on the phone", "sound back to the PC")),
    # ---------------------------------------------------------------- answers
    Skill("web_lookup", "Answers", "Look something up on the internet and get the answer (news, prices, scores, "
          "people, products, anything recent or that you don't know for sure). Takes ~10 s.",
          {"question": S("string", "the full question, in English")}, ["question"], info=True,
          help="look things up on the internet", top=True, examples=("who won the Real Madrid match", "price of gold today")),
    Skill("calculate", "Answers", "Exact maths: '15% of 240', '1250*12', 'sqrt(81)', '2^10'. Always use it for "
          "numbers; never do arithmetic in your head.", {"expression": S("string")}, ["expression"], info=True,
          help="do maths", top=True, examples=("what's 15 percent of 240", "how much is 1250 times 12")),
    Skill("ask_claude", "Answers", "Ask Claude (a much bigger AI) for anything hard: writing an email or message, "
          "code, detailed explanations, advice, planning, comparing. deliver: say (default), copy (to the "
          "clipboard: the default for written text) or type (at the cursor, only when the user says where).",
          {"question": S("string", "the full request with all details, in English"),
           "deliver": S("string", enum=["say", "copy", "type"])}, ["question"], info=True,
          local_only=True, help="ask Claude for hard questions and writing",
          top=True, examples=("write an email to my teacher asking for an extension", "explain how a VPN works")),
    Skill("weather", "Answers", "Weather now, or today's / tomorrow's forecast, for the user's city.",
          {"when": S("string", enum=["now", "tomorrow"])}, info=True, help="check the weather",
          top=True, examples=("what's the weather", "will it be hot tomorrow")),
    Skill("prayer_times", "Answers", "Time until the next prayer, or a named one (Fajr, Dhuhr, Asr, Maghrib, Isha).",
          {"prayer": S("string")}, info=True, help="tell prayer times", examples=("prayer time", "when is Maghrib")),
    # ---------------------------------------------------------------- time
    Skill("timer", "Time", "Countdown timer ('in 10 minutes'): start, cancel all, or time left.",
          {"do": S("string", enum=["start", "cancel", "left"]), "seconds": S("integer", "for start"),
           "label": S("string", "what it's for (optional)")}, ["do"], info_do=("left",), help="set timers",
          examples=("set a timer for 10 minutes", "how much time is left")),
    Skill("reminder", "Time", "Reminders and alarms at a clock time (kept across restarts): add, list, cancel, or "
          "change one (rename / move: use change, never cancel + add). 'In N minutes' = timer.",
          {"do": S("string", enum=["add", "list", "cancel", "change"]),
           "time": S("string", "24-hour HH:MM, e.g. '17:30'"),
           "day": S("string", "today, tomorrow or a weekday (default today)"),
           "label": S("string", "what to remind about (for change: the new name)"),
           "daily": S("boolean", "every day"),
           "words": S("string", "cancel / change: words from the reminder's label")}, ["do"], info_do=("list",),
          help="set reminders and alarms",
          top=True, examples=("remind me at 5 to call my dad", "wake me up at 6", "what are my reminders")),
    Skill("tasks", "Time", "The user's to-do list: add a task, list them, or mark one done by its number.",
          {"do": S("string", enum=["add", "list", "done"]), "task": S("string", "for add"),
           "number": S("integer", "for done")}, ["do"], info_do=("list",), help="keep a to-do list",
          top=True, examples=("add a task buy milk", "list my tasks", "complete task 2")),
    Skill("share", "Apps and the PC", "The user's own Share shelf between this PC and their phone (Sanad Pocket on "
          "the S22), never for other people: sending a file to a friend or anyone else is a Drive link, so answer "
          "that with sanad_help. Here: list what's on it / what the phone sent, open the newest file on the PC, show it in its folder, "
          "copy the newest note to the clipboard, send the PC clipboard to the phone, link_latest = a link other people can "
          "open for the newest file (copied to the clipboard), or clear it. For a file "
          "or image in the browser clipboard, guide the user to paste it on the Share page.",
          {"do": S("string", enum=["list", "open_latest", "show_latest", "copy_latest_note", "send_clipboard",
                                   "link_latest", "clear"])}, ["do"], info_do=("list",),
          help="pass files and notes between the PC and your phone",
          examples=("did my phone send anything", "open the file my phone sent", "send my clipboard to my phone",
                    "copy the note from my phone", "clear the share shelf",
                    "make a link for the photo my phone sent")),
    Skill("drive_phone_space", "Apps and the PC", "How much of the desk phone's own storage Drive may use for "
          "files with links: gb = \"auto\" (half of the phone), \"all\" (all of it; 1 GB always stays free for the "
          "phone) or a number of GB up to the phone's size. The memory card is always used in full.",
          {"gb": S("string")}, ["gb"],
          help="set how much of the phone's storage Drive may use",
          examples=("let drive use all of the phone's storage", "give drive 10 GB of the phone",
                    "drive can use half the phone storage", "don't keep drive files on the phone itself")),
    Skill("old_chats", "Me", "Delete our chats (the Jarvis chat list on the PC and phone) that nobody used for some "
          "days: days = a number (1 = a day, 7 = a week, 30 = a month, 365 = a year), 0 = keep them forever. No "
          "days = say the current setting.", {"days": S("integer")},
          help="delete old chats after some days",
          examples=("delete chats older than a week", "delete old chats after 30 days", "keep my chats forever",
                    "how long do you keep our chats", "auto delete chats after a day")),
    Skill("phone_alerts", "AI agents", "Notifications on the user's own phone (Sanad Pocket) when Claude Code or "
          "Codex needs an answer (a permission or a question): on = true / false to turn them on or off, nothing = are "
          "they on.", {"on": S("boolean")}, [], info=True,
          help="notify your phone when an AI asks you something",
          examples=("notify my phone when Claude needs me", "stop the AI notifications on my phone",
                    "are AI notifications on my phone on")),
    Skill("github", "Apps and the PC", "Sanad's own code on GitHub (the user's private repo). status: is it in sync, "
          "what is waiting. upload: save the edited files and send everything new to GitHub (it first checks that no "
          "key, password or private backup goes, then runs the tests: a failing test stops it; a minute or two). update: get GitHub's newer version of Sanad (rebuilds the phone "
          "app, restarts the hub if its code changed). account: the user's own GitHub account in the Brain (who they "
          "are, how many repos). disconnect: forget the GitHub account.",
          {"do": S("string", enum=["status", "upload", "update", "account", "disconnect"])},
          ["do"], info_do=("status", "account"), help="upload Sanad to GitHub, get updates, your GitHub account",
          examples=("upload sanad to github", "is sanad on github up to date", "get the updates from github",
                    "push my changes to github", "back up the project to github", "am I connected to github",
                    "what's my github username", "disconnect my github account")),
    Skill("setup_guide", "Apps and the PC", "What is left to set up in Sanad (Home -> Setup checklist: desk phone, "
          "panel, brain, microphone, voices, ffmpeg, start with Windows, optional extras).", {}, [],
          info=True, help="tell you what's left to set up",
          examples=("what's left to set up", "is sanad set up", "what do I still need to set up", "setup checklist")),
    Skill("sanad_update", "Apps and the PC", "A new version (release) of the installed Sanad app. status: is a "
          "newer version out. install: download and install it now (Sanad restarts). Anything said with 'GitHub' is "
          "the github tool.",
          {"do": S("string", enum=["status", "install"])}, ["do"], info_do=("status",),
          help="check for a new version of Sanad and install it",
          examples=("is there a new version of sanad", "update sanad", "check for updates", "install the update")),
    Skill("remote_desktop", "Apps and the PC", "Remote control: the user sees and controls this PC from their "
          "phone (Sanad on the phone -> Remote) or a laptop anywhere. status (is it on, who is connected), on, off, end "
          "(disconnect everyone now).", {"do": S("string", enum=["status", "on", "off", "end"])},
          ["do"], info_do=("status",), help="let you control this PC from your phone or laptop",
          examples=("is remote desktop on", "who is connected to my PC", "kick everyone off remote control",
                    "turn on remote desktop", "turn off remote control")),
    Skill("pc_health", "Apps and the PC", "Fix a slow PC / free disk space. why_slow: what slows it now; busy: "
          "top apps; end: End task (force-quit app `name`; asks first); lower / normal: app `name`'s CPU priority; "
          "junk: how much can be cleaned; clean: delete `what` (temp, recycle, sanad, all; asks first); big_files: "
          "biggest files under `path` (C:\\, ~/Downloads); alerts_on / alerts_off: warn on the phone when the PC is hot, RAM or a disk full.",
          {"do": S("string", enum=["why_slow", "busy", "end", "lower", "normal", "junk", "clean", "big_files",
                                   "alerts_on", "alerts_off"]),
           "name": S("string"), "what": S("string", enum=["all", "temp", "recycle", "sanad"]), "path": S("string")},
          ["do"], info_do=("why_slow", "busy", "junk", "big_files"),
          help="find what slows your PC, end or slow down an app, and free up disk space",
          examples=("why is my PC slow", "end task Chrome", "kill Discord", "lower the priority of OBS",
                    "clean up my PC", "empty the recycle bin", "how much junk can I delete",
                    "what are the biggest files on C", "turn off PC alerts")),
    # ---------------------------------------------------------------- me (Jarvis himself)
    Skill("jarvis_status", "Me", "Your own live state and settings: which microphone you listen with, where your "
          "voice plays, your voice, your brain/model, the phone (battery, link), the PC (CPU, GPU, temps, RAM, "
          "disks), what's playing, modes (night, webcam, typing, PC sound), timers, reminders, Claude usage.",
          {"topic": S("string", enum=["all", "mic", "voice", "brain", "phone", "pc", "disk", "media",
                                      "modes", "claude"])}, info=True, help="tell you my own settings and the PC's state",
          examples=("which mic are you using", "how's the phone battery", "how hot is the GPU")),
    Skill("sanad_help", "Me", "Explain Sanad (the app you are part of) and yourself: what you can do, how to do "
          "something, where a setting or feature is in the admin page. Use it for 'can you...?', 'how do I...?', "
          "'where is...?' questions about you, the phone panel or Sanad.",
          {"question": S("string")}, ["question"], info=True, help="explain Sanad and how to use it",
          examples=("what can you do", "where can I find my reminders", "how do I add a button",
                    "how do I send a file to a friend",
                    "what does the cloud on the phone panel do")),
    Skill("sanad_inspect", "Me", "Report the MCP servers, Jarvis tools or which processes are using the most CPU.",
          {"topic": S("string", enum=["mcp", "skills", "processes"])}, ["topic"], info=True,
          help="report on skills, MCP configuration and PC processes",
          examples=("how many tools do you have", "what MCP servers are configured", "what processes are using the PC")),
    Skill("set_mic", "Me", "Change which microphone YOU listen with: the phone's mic, or a PC mic (optional device "
          "name, e.g. 'fifine').", {"source": S("string", enum=["phone", "pc"]), "device": S("string")},
          ["source"], help="switch my microphone", examples=("listen with the PC mic", "use the phone mic")),
    Skill("set_vision", "Me", "Choose who reads the screenshot when you look at the screen: the local model (free, on this PC), Claude or Codex.",
          {"engine": S("string", enum=["local", "claude", "codex"])}, ["engine"],
          help="pick the local model, Claude or Codex to read your screen", examples=("use Codex for the screen",
                                                                                 "use the local model for the screen",
                                                                   "read my screen with Claude")),
    Skill("set_speaker", "Me", "Where YOUR voice plays: the PC speakers or the phone.",
          {"where": S("string", enum=["pc", "phone"])}, ["where"], help="speak from the PC or the phone",
          examples=("speak on the phone",)),
    Skill("talk_mode", "Me", "Talk or type: talk = you listen for 'Hey Jarvis' and answer out loud; type = no mic, "
          "you answer in text only (the user has no headphones on). Also the tray icon's menu.",
          {"mode": S("string", enum=["talk", "type"])}, ["mode"], help="switch between talking and typing to me",
          examples=("switch to type mode", "I'll type, don't talk out loud", "go back to talk mode",
                    "answer in text only")),
    Skill("voice_volume", "Me", "Make YOUR OWN voice louder or quieter (not the PC volume).",
          {"change": S("string", enum=["up", "down"]), "percent": S("integer", "exact 25-400 (250 = normal)")},
          help="change my own loudness", examples=("speak louder", "you're too loud")),
    Skill("router_address", "Apps and the PC", "Read or set the home router's address (IP or http(s)://host:port) "
          "used for Wi-Fi devices and blocked websites. No address = say the current one.",
          {"address": S("string", "IP or http(s) address; omit to read")}, info=True,
          help="read or change the router address Sanad talks to",
          examples=("what is my router address", "set my router address to 192.168.1.1",
                    "my router is at 10.0.0.1")),
    Skill("saver_motion", "Phone panel", "How the phone screensaver moves: drift (small slow drift) or bounce "
          "(bounces off the edges like the DVD logo, fireworks when it hits a corner).",
          {"motion": S("string", enum=["drift", "bounce"])}, ["motion"],
          help="make the phone screensaver drift or bounce like a DVD logo",
          examples=("make the phone screensaver bounce like a DVD", "make the screensaver drift again",
                    "dvd screensaver on the phone")),
    Skill("agent_connections", "AI agents", "Check for AI: list = which AI tools are on this PC and signed in; "
          "usage / no_usage = add an AI or Claude profile to Usage and AI Sessions (one list for Claude Code and "
          "Codex) or take it off both; hooks = add its sessions to AI Sessions; mcp = add Sanad's MCP server to it.",
          {"agent": S("string", "AI or Claude profile name, e.g. codex, claude, work, antigravity, copilot"),
           "feature": S("string", enum=["list", "usage", "no_usage", "hooks", "mcp"])}, info=True,
          help="check which AI tools you have and add them to Usage or AI Sessions",
          examples=("check for AI", "which AI tools do I have", "add Codex to usage",
                    "stop showing the work profile in usage", "connect Antigravity to Sanad",
                    "add the Sanad MCP to VS Code Copilot")),
    Skill("set_brain", "Me", "Switch what you think with (it becomes #1 of your AI models list): the local model "
          "(in Bionic), Groq (fast, in the cloud) or Claude or a saved custom provider by name.", {"provider": S("string", "custom provider name"), "engine": S("string", enum=["local", "groq", "claude", "custom"]),
                                                 "model": S("string", enum=["sonnet", "haiku", "opus"])}, ["engine"],
          help="switch my brain between the local model, Groq and Claude",
          examples=("switch to Claude", "use Qwen", "switch to Groq")),
    Skill("talk_with", "Me", "How you TALK: gemini = through Google's Gemini Live (speech to speech, its own voice, "
          "needs the Gemini key) | sanad = your own brains and Kokoro voice. voice = a Gemini voice name (Charon, Puck, "
          "Kore, Aoede...). Not for what you think with (set_brain).",
          {"engine": S("string", enum=["gemini", "sanad"]), "voice": S("string", "Gemini voice name")}, ["engine"],
          help="talk through Gemini Live or my own voice",
          examples=("talk with Gemini Live", "use your normal voice again", "use the Puck voice on Gemini")),
    Skill("live_call", "Me", "A live voice call with Google's Gemini Live: on = from now on the user just talks, no "
          "wake word, Gemini answers in its voice (needs the Gemini key); off = hang up. Not talk_with (that's a setting).",
          ON, ["on"], help="start a live call with Gemini (no Hey Jarvis needed) or hang up",
          examples=("live", "start a live call", "go live with Gemini", "hang up the call")),
    Skill("share_screen", "Me", "Let Gemini see the PC screen live (about once a second) in a live call, to help with "
          "what's on it (studying, reading, a form): on = share (starts the live call if none), off = stop sharing. "
          "For one look, use look_at_screen.",
          ON, ["on"], help="share my screen with Gemini in a live call, or stop sharing",
          examples=("share my screen", "watch my screen and help me study", "stop sharing my screen")),
    Skill("ai_models", "Me", "Your AI models list, tried in order when one is down or out of its limit: list = the "
          "order and today's use; add / remove a backup (model = local, groq, claude or a saved provider's name). "
          "To make one answer first: set_brain.",
          {"do": S("string", enum=["list", "add", "remove"]), "model": S("string", "local, groq, claude or a name")},
          ["do"], info_do=("list",), help="tell or change my backup AI models",
          examples=("what are your backup models", "remove Claude from your backups", "add Groq as a backup")),
    Skill("local_model", "Me", "Load a local AI model into the PC's GPU, or unload it to free the GPU / VRAM (\"free "
          "the GPU\" = unload, no model). Call load/unload directly, no list first. model = its name (\"Qwen\"; load "
          "with none = your own, unload with none = all). list = which are loaded. Not for switching what you think with (set_brain).",
          {"do": S("string", enum=["load", "unload", "list"]), "model": S("string", "model name")}, ["do"],
          info_do=("list",), help="load or unload a local AI model on the PC (frees the GPU)",
          examples=("unload the local model", "load Qwen on the PC", "free the GPU memory",
                    "which local models are loaded")),
    Skill('ai_skills', 'AI agents', "The user's AI skill folders (SKILL.md), distinct from personal abilities and "
          "Jarvis tools. list = every skill on the PC by category (video & editing, design, Claude Code & coding, content, "
          "writing...), favorites then the best of each first; favorite / unfavorite = star a skill (name); sort = the "
          "user's LOCAL model (Bionic) sorts every skill into categories, best first (only when asked); show = read one; install = copy one into one AI. "
          "The skills library is the user's one home for all skills: library = what's in it and which AIs use "
          "it; add = put a skill in it (name 'all' = every skill); remove = take one out; connect = an AI uses "
          "the whole library (kept up to date), disconnect = stops; sync = update the AIs now; new = write a new "
          "skill (name + description = when to use it + text = its instructions). target: Codex, Agents, Antigravity, or Claude (profile name).",
          {'do': S('string', enum=['list', 'show', 'install', 'library', 'add', 'remove', 'connect', 'disconnect',
                                   'sync', 'new', 'favorite', 'unfavorite', 'sort']),
           'name': S('string', 'skill name, or all'), 'target': S('string', 'AI or Claude profile label'),
           'text': S('string', 'instructions of a new skill'),
           'description': S('string', 'when to use a new skill')}, ['do'], info_do=('list', 'show', 'library'),
          help='your AI skills and your skills library: list, read, collect, write and share them with any AI',
          examples=('what AI skills do I have', 'what are my best AI skills for design', 'show my hyperframes skill', 'give my design skill to Codex',
                    'copy graphify to my Claude profile', "what's in my skills library",
                    'put all my skills in the library', 'use my skills library in Codex',
                    'add my design skill to the library', 'make hyperframes a favorite skill',
                    'sort my skills with my local AI')),
    Skill("memory", "Me", "Your memory of the user (their Me folder): remember = save one fact (third person: "
          "'The user's car is a Camry.') in a category (kind); a person or a skill (steps the user teaches you) "
          "also gets a title; saving a skill only saves it, it doesn't run the steps. recall = look up a keyword "
          "(a fact, a project, an AI skill) before saying you don't know. projects = their project folders (title = "
          "one project's name for its details). scan = re-read their projects and AI skills. forget, list, "
          "categories = what you know, in short. restore = put back the copy from before the last change; backups = "
          "list the copies. history = what you and the user said in past conversations (fact = a topic, title = "
          "when: today, yesterday, this morning, 2026-12-01, 7 days).",
          {"do": S("string", enum=["remember", "recall", "projects", "scan", "forget", "list", "categories",
                                   "restore", "backups", "history"]),
           "fact": S("string", "the fact, the steps, or the keyword"),
           "kind": S("string", "category: me, rule, work (jobs, studies, abilities), preference, person, "
                               "skill (steps for you), note"),
           "title": S("string", "a person's / skill's name, a project's name, or when (history)")}, ["do"],
          info_do=("list", "recall", "projects", "categories", "backups", "history"),
          help="remember things about you, and know your projects and AI skills",
          top=True, examples=("remember that my favorite game is Deadlock", "what do you remember", "forget my car",
                              "save a skill called morning setup: open Discord, then Spotify",
                              "what do you know about my project Safi", "what projects do I have",
                              "scan my projects again",
                              "put this in your brain: I worked at STC as a network engineer from 2019 to 2022",
                              "restore your brain", "undo forgetting everything",
                              "what did we talk about yesterday", "when did I ask you about the router")),
    Skill("dictation", "Me", "Typing mode: everything the user says next is typed at the cursor until they say "
          "stop. Types lowercase text without periods.", ON, ["on"], covers=("dictation",),
          help="voice typing: type what you say while the Windows tray shows a green keyboard",
          examples=("type", "type in Arabic", "stop typing")),
    # ---------------------------------------------------------------- phone panel
    Skill("webcam_mode", "Phone panel", "The phone's camera as the PC's webcam (on) or back to the panel (off). "
          "Never for videos or music.", ON, ["on"], covers=("webcam_mode",), help="use the phone as a webcam",
          examples=("webcam on", "close the webcam")),
    Skill("panel_buttons", "Phone panel", "Show (on) or hide (off) the button grid on the phone panel; hidden = AI "
          "sessions, Claude usage, now playing and Jarvis get the whole screen.", ON, ["on"],
          help="show or hide the buttons on the phone panel",
          examples=("hide the buttons on the phone", "show the phone buttons again", "turn off the panel buttons")),
    Skill("night_mode", "Phone panel", "Night mode for the phone panel (user going to sleep / waking up).", ON,
          ["on"], help="switch night mode", examples=("good night", "good morning")),
    Skill("press_button", "Your own", "Press one of the user's phone panel buttons by its label (listed in the "
          "instructions).", {"label": S("string")}, ["label"], help="press your phone buttons by name",
          examples=("press the movie time button",)),
    # ---------------------------------------------------------------- AI agents
    Skill("ai_status", "AI agents", "What each AI agent (Claude Code sessions, Codex) is doing right now.",
          info=True, help="say what Claude Code and Codex are doing", examples=("Claude status",)),
    Skill("ask_agent", "AI agents", "Send a task or question to a coding agent about a project (read-only); the "
          "user confirms on the phone first.",
          {"agent": S("string", enum=["claude", "codex"]), "prompt": S("string", "the full task, in English"),
           "project": S("string", "project folder name, if said"),
           "profile": S("string", f"Claude profile: {PROFILES_TEXT}")}, ["agent", "prompt"],
          help="send a question to Claude Code about one of your projects",
          examples=("ask Claude what changed in Sanad today",)),
    Skill("tell_when_ai_done", "AI agents", "Say out loud when the working Claude Code / Codex session finishes or "
          "needs the user.", help="tell you when Claude is done", examples=("tell me when Claude is done",)),
]

BY_NAME = {s.name: s for s in SKILLS}
INFO = [s.name for s in SKILLS if s.info]
# old tool names a kept-open Claude conversation (or an old test) may still use
ALIASES = {"remember": ("memory", {"do": "remember"}), "hotkey": ("press_keys", {}),
           "phone_audio": ("pc_sound_on_phone", {}), "play_sound": ("soundboard", {"do": "play"}),
           "stop_sounds": ("soundboard", {"do": "stop"})}


def tools(local: bool = True) -> list[dict]:
    return [s.schema() for s in SKILLS if local or not s.local_only]


def is_info(name: str, args: dict | None = None) -> bool:
    """The tool's result is information the user asked for (the AI must see it before answering)."""
    s = BY_NAME.get(name)
    if s is None:
        return False
    return s.info or (bool(s.info_do) and str((args or {}).get("do") or "") in s.info_do)


# ===================================================================== the manual (sanad_help)
# One entry per feature, written for the user (plain words, what to say, where it is in /admin). `tab` = the
# /admin page (data-tab in web/admin.html), `settings` = settings.json sections it explains. The coverage test
# wants every page and every settings section here.
ADMIN = "the admin page (localhost:8765/admin on the PC, or the PC's address with :8765 from a phone at home)"
KNOWLEDGE: list[dict] = [
    {'topic': 'AI skills library', 'tab': 'brain',
     'words': 'ai skills library skill.md codex claude profiles agents antigravity copy install share hyperframes graphify '
              'category categories best design video editing coding favorite favourite star sort local ai bionic',
     'text': 'Admin > Brain > Your skills (first card under the galaxy, the skills library is in the same card) lists '
             'every SKILL.md on the PC by category '
             '(Video & editing, Design, Claude Code & coding, Content & channels, Writing & prompts, Audio & music, '
             'Web & browser, Other), the best of each first with a Best tag: the head of a family (hyperframes before '
             'hyperframes-cli), then the one the most AIs have, then one in the library. A SKILL.md line '
             '"category: design" picks its own category. Each tile says In library / Not in library / Project only, '
             'with Add to library or Remove; All / In library / Not in library and a Find box filter the list; '
             'clicking a skill name opens its star in the galaxy (Read it, Copy the whole skill, Give a copy to). '
             'The star button on a tile makes it a favorite: favorites come first in their category (Favorites '
             'filter too). Sort with my local AI asks your local model in Bionic (never a cloud AI) to place and order '
             'every skill; a SKILL.md category: line still wins; Built-in sort undoes it. Favorites and the AI sort '
             'are kept in skills-sort.json in your Me folder. '
             'The galaxy AI skills stars group '
             'copies and show where they live. Open a skill to read its instructions and file list, or copy '
             'it to another installed AI profile. Replacing an existing copy requires overwrite and backs it '
             'up first. Local MCP clients can list and read the skills through sanad_skills and '
             'sanad_skill. Say: what AI skills '
             'do I have, show my hyperframes skill, or give my design skill to Codex.'},
    {'topic': 'skills library', 'tab': 'brain',
     'words': 'skills library one place all my skills any ai collect add all new skill write use connect sync '
              'claude codex agents antigravity chatgpt chat',
     'text': 'Admin > Brain > Your skills card, its Skills library part, is one home for all your AI skills: the folder '
             'skills in your Me folder (sanad/data/me/skills, one folder per skill with its SKILL.md). Add all to library '
             'copies every skill found on the PC into it (project-only skills stay in their project); the skill list '
             '(by category) marks each skill In your library with a Remove button (asks first; the removed folder goes '
             'to Brain backups) or an Add to library button; a skill star has Add to library / Remove from library; New skill makes one from a '
             'name, when to use it (required) and the instructions; a name already taken is refused. Switch on an AI (Claude profiles, Codex, Agents, Antigravity) and it gets a copy of '
             'the whole library in its own skills folder, kept up to date after every change and every Brain scan. '
             'Sanad only updates or removes copies it put there itself; a different skill of the same name in '
             'that AI is left alone. Any other AI: MCP clients read the skills with sanad_skills / sanad_skill, '
             'and for a chat AI click a skill star, Copy the whole skill, and paste it. Say: what is in my skills '
             'library, put all my skills in the library, use my skills library in Codex, stop using the library '
             'in Codex, add my design skill to the library.'},
    {"topic": "setup", "tab": "setup", "settings": ["setup", "updates"],
     "words": "setup set up install first start begin checklist steps get started onboarding new phone brain key "
              "groq voices ffmpeg autostart update updates version new release no phone without phone laptop only "
              "firewall allow",
     "text": "Home → Setup first asks how you use Sanad. With a desk phone it starts with three steps: Connect (plug "
             "in the desk phone with USB debugging on; if it waits, unlock the phone and tap Allow), Open (the panel "
             "on the phone) and Try (press any button on the panel). With 'No phone: control this PC from my laptop' "
             "the three steps are Password (the remote password), Allow (Windows Firewall lets your devices in: one "
             "Yes on the PC) and Laptop (open the /remote link in the laptop's browser and sign in; nothing to "
             "install on the laptop). "
             "Everything else is optional: the Voice assistant group (Jarvis's brain: a local model, a free Groq key, "
             "Claude Code or a custom provider; the microphone; his voice files; ffmpeg) and Extras (start with "
             "Windows, Sanad Pocket on your main phone, prayer city, remote password, Tailscale, AI agents, router, "
             "webcam). The big Next button always shows the one thing to do now. "
             "Updates: the installed app checks GitHub once a day and shows 'Sanad X is out · Update "
             "now'. Say: 'what's left to set up', 'check for updates', 'update Sanad'."},
    {"topic": "github", "tab": "system", "words": "github git upload push backup back up update updates pull sync "
             "repo repository code version", "text": "Sanad's code lives in your private GitHub repo "
             "(github.com/waseem-42/sanad-app). Admin → PC → System → GitHub shows if this PC and GitHub are in sync. "
             "Upload to GitHub saves your edited files and sends every new change; before anything leaves the PC it "
             "checks that no key, password, signing key or phone backup goes, and stops if one would. Get updates "
             "takes GitHub's newer version: a newer phone app is built (then Sanad on the phone offers Update now), "
             "and the hub restarts by itself if its code changed. Say: 'upload Sanad to GitHub', 'is Sanad up to date "
             "on GitHub', 'get the updates from GitHub'. On the PC: sanad/dev.ps1 publish / update."},
    {"topic": "github account", "tab": "brain", "words": "github account connect connected disconnect username login "
             "token personal access token pat my repos repositories profile",
     "text": "Your own GitHub account lives in Admin → Brain → GitHub (not the Sanad upload above). Connect it with a "
             "personal access token (github.com → Settings → Developer settings → Fine-grained tokens, read-only "
             "Metadata, with an expiry): Sanad checks it with GitHub, keeps it encrypted on this PC, shows your "
             "username and writes your repos to github.md in your Me folder so I know them. Check again re-reads "
             "them, Disconnect forgets the token. An expired or deleted token shows 'Not working' with the reason. "
             "Say: 'am I connected to GitHub', 'what's my GitHub username', 'disconnect my GitHub account'."},
    {"topic": "remote desktop", "tab": "remote", "settings": ["remote"],
     "words": "remote desktop control rustdesk pc from phone laptop anywhere away outside teamviewer anydesk "
              "screen mirror see my pc connected sessions id access toolbar bubble trackpad",
     "text": "Remote control is built into Sanad: on your phone open Sanad and tap Remote (it was called PC). If the connection drops, "
             "wait for the retry countdown or tap Retry now. The speaker button in its toolbar turns the PC's "
             "sound on or off on that device (off by default; the PC keeps its own sound). On a laptop open "
             "the PC's address with :8765/remote in a browser (from outside the home, Tailscale on). You see the "
             "PC's screen live and control it: tap = click, hold = right-click, swipe = scroll, pinch = zoom, a "
             "keyboard button and special keys. The mouse works like a laptop trackpad by default (a finger moves the "
             "pointer, tap = click); the ⋮ menu → Mouse switches to Tap to click. The toolbar moves anywhere by its "
             "dotted handle, and tapping that handle makes it a small bubble you can drag anywhere and tap to get "
             "the toolbar back (both remembered on that device). With the phone sideways, drag the toolbar to the left or "
             "right edge (or ⋮ → Stand the toolbar on the left) and it stands up vertically there. To leave, use the "
             "phone's own Back button (the toolbar has no back arrow). Each device signs in once with the remote "
             "password (sanad/data/remote.key on the PC; Admin → PC → Remote can open it or set your own). That page "
             "shows who's connected (End) and signed-in devices (Forget). It can't see the lock screen or Windows "
             "admin prompts. It doesn't open on the PC itself (its screen would show inside itself, again and "
             "again): use it from the phone or another computer. No other app is needed (RustDesk was removed). Say 'is remote desktop on', 'who is connected to my PC', 'kick everyone off remote control', "
             "'turn remote desktop off'. I never say the password out loud."},
    {"topic": "system monitor", "tab": "system", "settings": ["pc_alerts"],
     "words": "system pc cpu gpu ram temperature processes apps disks usage free space storage slow lag end task kill "
              "priority clean cleanup junk temp recycle bin big files alerts warning hot full",
     "text": "Admin → PC → System is the PC's tool page: live load, temperatures, free space on every drive (and the "
             "phone's storage and SD card over USB). 'Why is it slow?' names what's slowing the PC from the live numbers. "
             "Apps (grouped: one row per app) can be ended (End task) or set to low priority so a game gets the CPU first; "
             "Windows and Sanad's own processes are protected. Free up space shows sizes first, then cleans Windows temp "
             "files older than a day, the Recycle Bin and Sanad's own junk (old logs, dumps, caches). Big files lists "
             "the biggest folders and files in a folder or drive (it never deletes; Show opens it in Explorer). "
             "Alerts: the phone panel warns when the CPU/GPU is hot (85°C), RAM is 90% full for 2 min, or a drive has "
             "under 10 GB free; the limits are on the same page (settings pc_alerts). Say 'why is my PC slow', "
             "'end task Chrome', 'lower OBS's priority', 'clean up my PC', 'biggest files on C', 'turn off PC alerts'. "
             "When I end an app or clean, you confirm on the phone or say yes."},
    {"topic": "skills and MCP", "tab": "brain", "words": "skills mcp servers tools claude code project examples",
     "text": "Admin → Brain → AI skills shows every AI skill in your Claude, Codex and Agents profiles and projects. "
             "Ask 'what MCP servers are configured' or 'what can you do'."},
    {"topic": "brain", "tab": "brain", "words": "brain galaxy me folder structure memory projects skills ai "
             "agents know about me profile mcp scan constellations stars conversations reminders tasks",
     "text": "Admin → Brain (its own section in the menu) is you, drawn as a galaxy: Me (About me, Rules for AIs, "
             "Work and abilities, Likes, People, Steps you taught me, Notes), Projects (every folder in your projects "
             "folder), AI skills (every SKILL.md in your Claude, Codex and Agents profiles and in your projects), our "
             "Conversations, and Plans (reminders, tasks). Lines join related stars (a project and its "
             "skills, a talk that names a project). Search, then Enter jumps from match to match. Click a star: Read "
             "its file (a project's Folder structure.md or README, a skill's SKILL.md), Copy for an agent, Open the "
             "folder or open it in VS Code; a Me star can be edited or forgotten there, and Add saves a new one. "
             "All of it is also plain files in sanad/data/me, in your Folder structure format, so any AI can read you "
             "for free: Folder structure.md (who you are, your rules, where everything is), projects.md and "
             "skills.md. A project with its own Folder structure.md shows its idea, stage and next step; one "
             "without shows its README line and languages (no map yet). The scan reads files only (no AI, free) "
             "at start, every 6 hours, on Scan again, or when you say 'scan my projects again'. Other AIs on this "
             "PC can also ask through Sanad's MCP tools sanad_profile and sanad_brain_search."},
    {"topic": "admin page", "tab": "overview", "words": "admin page settings website overview dashboard where home gadgets widgets",
     "text": f"Everything is set up in {ADMIN}. It has seven sections: Home (gadgets: an Ask bar "
             "with Ask, Say and Show-on-the-phone and my last answer under it, a clock with the next prayer, Phone "
             "battery, Upcoming reminders and timers, AI sessions, Quick actions and Health), Buttons (the phone's button grid), Jarvis (Chat: our "
             "chats; Settings: my brain, voice, hearing, word fixes and chat history), Brain (you as a galaxy: facts, projects, AI skills), Phone (one page: phone screen, screen and night mode, battery, and an On the phone panel card with tabs Panel (a clickable preview to show or hide its extras), Screensaver and Prayer; plus Webcam), Files (one page: the shelf with your phone, links, shared folders) and PC "
             "(System, Network, Remote; More: Logs). The top bar shows one connection summary ('All connected' or what needs a "
             "look); clicking it shows hub, phone, panel, Pocket, Tailscale and brain status."},
    {"topic": "outside the home", "tab": "overview", "words": "outside away remote abroad tailscale vpn mobile data "
             "internet anywhere reach open from outside",
     "text": "Sanad only opens on the home network, except through Tailscale: with Tailscale signed in on the PC "
             "and the laptop or phone (same account), open http://<the PC's 100.x Tailscale address>:8765/remote "
             "(remote control) or /admin from anywhere; the PC's Tailscale name (mypc.tailXXXX.ts.net) works too. "
             "Home → Setup shows the exact links. Only the user's own Tailscale devices get in; the port is never "
             "opened on the router. If nothing opens, Home → Setup → Let your devices reach this PC (Windows "
             "Firewall)."},
    {"topic": "phone buttons", "tab": "buttons", "words": "button buttons tile tiles deck panel folder long press "
             "color add edit", "text": "The phone panel's buttons are edited in admin → Buttons: click a tile, pick "
             "an action (open an app, website, keys, type text, media, volume, webcam, soundboard, several steps), "
             "a colour, a voice phrase, folders, long press and on/off buttons. Say the button's label: 'press the "
             "X button'."},
    {"topic": "Gemini Live", "tab": "jsettings", "settings": ["gemini"],
     "words": "gemini live google charon puck kore aoede natural conversation speech-to-speech talks with key arabic",
     "text": "Jarvis → Settings → Brain → Talks with: Gemini Live makes me talk through Google's Gemini Live: it hears "
             "you itself and answers in its own voice (30 voices under Jarvis → Settings → Voice, ▶ to hear one), in English or "
             "Arabic, and it can still use all my tools. Hey Jarvis and quick commands stay instant and local, and "
             "everything else I say (quick answers, 'Yes?', reminders) is in that same Gemini voice too. "
             "What you say goes to Google. It needs a Gemini key (free at aistudio.google.com): Home → Setup → "
             "Gemini Live voice. If Gemini fails, my normal brains and voice answer. Say 'talk with Gemini Live', "
             "'use your normal voice again' or 'use the Puck voice'."},
    {"topic": "live call", "tab": "jsettings", "settings": [],
     "words": "live call gemini live conversation chat freely no wake word without hey jarvis hang up bye go live",
     "text": "Say 'Hey Jarvis, live' (or 'start a live call') and we're on a live call through Gemini Live: you just "
             "talk, no 'Hey Jarvis' before each sentence, and I answer in Gemini's voice (English or Arabic) with all "
             "my tools. Say 'bye' or 'hang up' to end it; a minute of quiet ends it too, and so does the mic button on "
             "the phone or Hang up in Jarvis → Settings → Brain → Talks with. While I talk the mic is paused; say "
             "'Jarvis' to cut me off. It needs the Gemini key (Home → Setup → Gemini Live voice) and listening on. "
             "What you say in the call goes to Google."},
    {"topic": "screen sharing", "tab": "jsettings", "settings": [],
     "words": "share screen sharing watch my screen see my screen study studying tutor homework help me study gemini "
              "video stop sharing",
     "text": "Say 'Hey Jarvis, share my screen' (or 'share my screen' during a live call) and Gemini sees your PC "
             "screen about once a second, so it can help with what's on it: explain a page, help you study, quiz "
             "you, give hints on homework, and open things or act on the PC for you. Say 'stop sharing' to end it; "
             "it ends with the call too. While it's on, the phone and /admin show the 'looking at your screen' sign. "
             "The screen goes to Google with the call, only while shared, and is never saved."},
    {"topic": "AI models", "tab": "jsettings", "settings": ["brain", "tts", "vision"],
     "words": "ai models model list order chain backup backups helpers fallback rate limit limited api add an api key "
              "service openrouter gemini openai deepseek mistral ollama lm studio jan vllm local scan voice voices hear",
     "text": "Admin → Jarvis → Chat: the top shows what I think with now (Switch picks another, Hear him plays "
             "my voice). Jarvis → Settings → Brain shows the simple choices on top: Thinks with (Switch), Talks with "
             "(Sanad voice or Gemini Live) and Sees the screen with. Everything else is under Advanced: my list of models "
             "tried in order (#1 answers; when it's down or out of its limit the next one does; Claude Haiku is the last "
             "resort) with today's use and Ready or Rate limited, All models, Add an API (pick a service, paste the key, "
             "Load models, Test, Add), Local model (the Bionic model, load/unload, and other apps found: Ollama, LM Studio, "
             "llama.cpp, vLLM, Jan; Use = it answers first) and Cloud models (the Groq and Claude model). Settings → Voice → "
             "His voice: my Kokoro voices, or Gemini's voices while I talk with Gemini Live. Say 'switch to Groq', 'what are your backup models' or 'remove Claude from your "
             "backups'."},
    {"topic": "Jarvis settings", "tab": "jsettings", "settings": ["reply_display", "wake_sound"],
     "words": "jarvis settings talk chat conversation listening chime microphone voice output loudness typing "
              "load unload gpu memory gear drawer", "text": "Admin → Jarvis has two pages (pills at the top): Chat (our chats, the same "
             "as on the phone) and Settings: Brain (what I think and talk with), Voice (my voice, where and how loud I "
             "speak, answers on the phone), Hearing (listening for Hey Jarvis, the chime, the microphone, typing mode) "
             "and Words (fixes for words I mishear). The ⚙ on the Chat page opens Settings too. Loading and unloading "
             "a local model (its GPU memory): say 'load Qwen', 'unload the local model' or 'free the GPU', or use the "
             "switch next to each local model in the chat's model picker. A loaded model unloads by itself after the "
             "idle minutes in Jarvis → Settings → Brain → Advanced → Local model."},
    {"topic": "custom AI providers", "tab": "jsettings", "settings": ["brain"], "words": "custom endpoint openrouter ollama together gemini api url provider",
     "text": "In Jarvis → Settings → Brain press Add an API: pick the service, paste the key, Load models, pick one, Test, Add. It joins the end of my list as a backup; press Use on it under Advanced → All models to make it answer first, or say switch to my custom provider followed by its name."},
    {"topic": "AI agent connections", "tab": "setup", "words": "installed coding agents antigravity copilot hooks integration",
     "text": "Home → Setup → AI agents detects Claude Code, Codex, Antigravity and VS Code Copilot. Connect activity or add Sanad MCP. Permissions can be answered on the phone for Claude Code."},
    {"topic": "Check for AI", "tab": "setup", "settings": ["quota"], "words": "check for ai detect find which ai tools "
             "installed signed in not signed in usage limits add remove ai sessions codex claude profile gemini cursor "
             "lm studio ollama chatgpt",
     "text": "Home → Setup → AI on this PC → Check for AI finds the AI tools on this PC (Claude Code profiles, Claude "
             "app, Codex, Gemini CLI, Antigravity, Copilot, Cursor, LM Studio, Ollama...) and whether each is signed "
             "in. Claude Code profiles and Codex are in Usage and AI Sessions together, one list for both: signed-in "
             "ones join both by themselves (switch 'Add new ones automatically' off to choose; what is in stays in), "
             "or with Add / Remove, which changes both at once; if its settings file can't be changed it stays as it "
             "was in both. Other AIs (Antigravity, Copilot) have their own Add to AI Sessions. Say 'check for AI', "
             "'add Codex to usage', 'stop showing the work profile'. A Claude profile 'signed in through the Claude "
             "app' has its usage in that app."},
    {"topic": "Groq", "tab": "voice", "settings": ["brain"], "words": "groq grok cloud fast brain gpt oss qwen "
             "limit rate free api key model",
     "text": "Groq is a fast cloud brain (about 1 second per answer, no GPU use on the PC): admin → Jarvis → Settings → Brain → "
             "Use on Groq (or Switch), and its model (GPT-OSS 120B, Qwen 3.8 27B or GPT-OSS 20B) under Advanced → Cloud models. Or say 'switch to Groq'. "
             "What you say goes to Groq's servers. The free plan allows about one question per minute per model: "
             "when the picked model is out, the other Groq models answer, then the next model in my AI models "
             "list. Ask 'what model are you using' or 'how's your brain' to check. The key is in "
             "sanad/data/groq.key on the PC."},
    {"topic": "microphone", "settings": ["mic", "pc_mic_device"], "words": "mic microphone listen hear fifine "
             "record input", "text": "I listen through the phone's mic or a PC microphone: admin → Jarvis → Settings → Hearing → "
             "Microphone, or say 'listen with the PC mic' / 'use the phone mic'. Ask 'which mic are you using' to "
             "check. A mic plugged in later needs a hub restart."},
    {"topic": "speaker and voice", "settings": ["speaker", "audio_device", "voice_volume", "voice_volume_phone",
                                                 "talk_mode"],
     "words": "speaker voice speak louder quieter phone pc headphones output loud talk type text mode tray", "text":
             "Talk or type: right-click the Sanad cloud in the PC tray → Talk (I listen and answer out loud) or Type "
             "(no mic, I answer in text only, for when you have no headphones on; the icon turns dark), or say / "
             "type 'switch to type mode' / 'talk mode'. My voice plays on "
             "the PC (device picked in admin → Jarvis) or the phone: say 'speak on the phone' / 'speak on the PC'. "
             "End a sentence with 'phone' to hear just that answer on the phone. 'Speak louder' changes my own "
             "loudness, not the PC volume."},
    {"topic": "wake word and stopping", "words": "hey jarvis wake word stop interrupt talking quiet barge",
     "text": "Say 'Hey Jarvis', then the request. Say 'Jarvis' while I'm talking to stop me. 'Repeat that' says the "
             "last answer again."},
    {"topic": "Jarvis Cloud on the phone panel", "words": "cloud logo mascot avatar character animation jarvis panel",
     "text": "Tap the Cloud on the desk panel to toggle listening or stop dictation. The Cloud reacts to listening, "
             "thinking or speaking. The reply shows which brain answered. When you ask me to look at the PC screen, "
             "the panel says 'Looking at the screen' until the look finishes."},
    {"topic": "word fixes", "tab": "jsettings", "settings": ["jarvis"], "words": "apps nickname nicknames words "
             "correction corrections misheard hide app spelling fix", "text": "I find the apps on this PC by myself "
             "(from the Start menu). For a word I keep mishearing: Jarvis → Settings → Words (what I heard → what you "
             "meant), or press Fix on that line in the Jarvis chat."},
    {"topic": "screensaver", "tab": "saver", "settings": ["screensaver"], "words": "screensaver saver gif "
             "picture video clock idle burn dvd bounce drift", "text": "Admin → Phone → Screensaver: GIFs, pictures or videos on the "
             "phone when it's idle. Say make the phone screensaver bounce like a DVD or set it to drift. It has an optional clock, date and next prayer. It stays away while an AI is "
             "working."},
    {"topic": "webcam", "tab": "cam", "settings": ["webcam"], "words": "webcam camera obs virtual video call",
     "text": "The phone's camera can be the PC's webcam through OBS Virtual Camera: say 'webcam on' / 'webcam "
             "off', or use admin → Phone → Webcam (preview, resolution)."},
    {"topic": "phone", "tab": "phone", "settings": ["phone", "phone_ui", "power", "onair_ignore"],
     "words": "phone battery charging brightness screen storage acc stats panel header now playing on air buttons grid layout",
     "text": "Admin → Phone: the phone's battery (charging stays between 60 and 80 percent), storage, brightness, "
             "screen on/off, night mode schedule, what the panel shows (buttons, PC stats, now playing, on air). With the "
             "buttons off the panel reorganizes: AI sessions on one side, Claude usage, now playing, PC stats and "
             "Jarvis on the other. The phone "
             "screen turns off when the PC sleeps or shuts down."},
    {"topic": "night mode", "settings": ["night"], "words": "night sleep good night morning dim schedule bed",
     "text": "Say 'good night' (panel off or dimmed) and 'good morning' (weather and next prayer). A schedule is "
             "in admin → Phone → Night mode; it can end at Fajr or sunrise."},
    {"topic": "prayer times", "tab": "prayer", "settings": ["prayer"], "words": "prayer pray salah adhan azan "
             "fajr dhuhr asr maghrib isha", "text": "Prayer times are calculated for your city (Umm al-Qura). Ask "
             "'prayer time' or 'when is Maghrib'. Admin → Phone → Prayer: city, the alert on the phone, adhan (off by "
             "default)."},
    {"topic": "network", "tab": "network", "settings": ["router"], "words": "network wifi router block device internet blocked "
             "websites sites parental ports port forward game server minecraft", "text": "Admin → PC → Network: block "
             "Wi-Fi devices (router login), blocked websites, and open ports for game servers (Minecraft and others) "
             "through UPnP without a password. Say set my router address to its IP. Device and site controls need compatible Huawei HG8145 firmware. "
             "The same page is on the phone: Sanad Pocket → Network tab (Devices, Websites, Ports), using the PC's router login."},
    {"topic": "sanad pocket", "tab": "share", "words": "shelf my phone pocket s22 note notes clipboard transfer "
             "between mobile tray send pc photo photos picture pictures", "text": "Admin → Files (and the tray cloud → "
             "Share shelf): Share and Drive are one place. Files and notes between this PC and your phone, and every file can "
             "also get a link for other people. On the PC: one box at the top of the Files page: drop, click to choose or "
             "paste files there (or drop them anywhere on the page). Every file is private (only you and Sanad Pocket see it) "
             "until you pick Get link. Failed uploads have a Retry button. To send text, press Note: type a note or link, or "
             "press Send clipboard. On the phone, the Sanad Pocket app (its name on the phone is just "
             "Sanad; install it once from http://<this PC>:8765/pocket.apk, after that it updates itself: when the PC has "
             "a newer build it asks Update now, or ⋮ → Check for update; it finds the PC on the Wi-Fi by itself, remembers the home and "
             "the Tailscale address and switches between them, and shows up in Android's Share menu) or the page "
             "http://<this PC>:8765/pocket sends photos, files and notes the other way (Send files to your PC, Note). "
             "The links to open Pocket and the APK download are in Admin → Home → Setup → Sanad Pocket. The top status shows "
             "LAN or Tailscale. The loaded page can show its last listing offline; files and notes need a connection. Pocket "
             "has a Jarvis tab (a typed chat with me, see 'pocket chat'); the ✦ button at the top opens Claude & Codex (their requests and sessions; a banner shows when one waits for you); a Network tab (the same as Admin → PC → Network: Wi-Fi devices, blocked websites, open ports); its Files tab looks like Admin's Files page (see "
             "drive). Files land in sanad/data/drive. To delete several at once, tick their boxes and press Delete (files go to "
             "the trash). 'Clear the shelf' (by voice) removes the notes and the files sent through the shelf (to the trash), "
             "never the other Drive files. Say: 'did my phone send anything', 'open the file "
             "my phone sent', 'send my clipboard to my phone'. Programs and scripts are only shown in their folder, "
             "never run by a tap. The Sanad cloud in the Windows tray shows Jarvis's mood and pops a notification "
             "when the phone sends something; Start menu → Sanad opens this page as an app."},
    {"topic": "pocket chat", "settings": ["chats"], "words": "type typing chat text message write talk jarvis phone s22 pocket model models "
             "claude opus sonnet haiku groq local qwen bionic provider pick choose switch photo picture image attach file "
             "mic microphone new conversation conversations history old chats rename delete search retry actions load unload "
             "switch gpu pc same both hey jarvis chats auto delete old chats after days week month forever keep clean up rooms",
     "text": "Our chats are the same on the PC (Admin → Jarvis, the list on the left) and on the phone (Sanad "
             "Pocket's Jarvis tab, ☰), laid out like the Claude app: old chats, search, rename, delete. What you say "
             "with Hey Jarvis is kept there too, one 'Hey Jarvis' chat per day. Type to me instead of talking. Pick any model the PC can use with the model button next to send (each "
             "has a line about it): every local model in Bionic (one that isn't loaded "
             "loads on the PC first), Claude Haiku, Sonnet or Opus (your subscription), Groq, or your own providers "
             "(Admin → Jarvis → Settings → Brain → Add an API); each local model there has a switch that loads it on the PC "
             "or unloads it (frees the GPU). That pick is for the phone chat only: by voice I keep "
             "using Admin → Jarvis → Settings → Brain. My answers appear as text on the phone, written in as they come (Stop "
             "ends one), never spoken, with Copy, Retry (writes the last answer again) and the model and how long it "
             "took under each. PC actions (the + button under the message box) is off at first: then I only look things up (weather, the web, maths, this manual); turn it on and I can open apps, "
             "change the volume and everything else I do by voice. You can attach a photo (for Claude or a local model "
             "with vision) or a text file, and the mic button (Pocket 1.9 or newer) records you and the PC's Whisper "
             "writes it down. Every chat is kept on the PC: ☰ at the top left lists your old chats by day, with search; "
             "⋯ or the chat's title renames or deletes one; the pen button starts a new chat. Old chats can delete "
             "themselves: Admin → Jarvis → Settings → Chats → Delete chats not used for (Never, a day, a week, "
             "30 days, 90 days, a year), or tell me 'delete chats older than a week'. An answer keeps going when "
             "the phone sleeps. Claude & Codex (the old Control tab) is the ✦ button at the top of Pocket (not in "
             "the chat list any more); media keys and buttons are on the desk phone and in Admin."},
    {"topic": "drive", "tab": "share", "settings": ["drive"], "words": "drive share file files link upload "
             "download send receive folder card storage friend someone pocket phone", "text": "To give a file to a friend or anyone "
             "else, give it a link: Admin → Files (one simple page since 2026-12-07): one drop box at the top, then the Files "
             "list; every new file is private until Get link. Each file row has Preview (eye), Download, Get link / Copy link "
             "and Delete; ⋯ has the rest (how long the link works, its password, New link, Make private, Move to phone / PC, "
             "Open on PC, Show in Explorer). Tick boxes + Delete remove several at once. Below the list, Shared folders and "
             "Trash are folded (click to open). Shared folders are links people can upload to (and browse if you allow "
             "it); they never expire: delete the folder to stop one. New shared folder asks a name, where it's kept (PC or "
             "phone), how much it can hold, a password (optional) and whether they can browse & delete. Links work outside "
             "the house. The gear (top right, next to the status line) has Drive's settings: links on/off, connection, "
             "port and test, where new uploads are kept (This PC / Phone), and how much of the phone's own storage Drive "
             "may use (setting drive.phone_gb: \"auto\" = half of the phone, \"all\" = all of it, keeping 1 GB free for the phone, "
             "or any number of GB up to the phone's size; the memory card is always used in full). On the phone, Sanad "
             "Pocket's Files tab is the same: Send files to your PC, Note, one list (also the files kept on the desk phone) "
             "with Preview / Save / Get link or Copy link / Delete and ⋯ (Open on the PC), tick boxes + Delete, and "
             "Shared folders folded below with New shared folder (makes the link and copies it) and Open "
             "(opens it inside the Sanad app with Close and Browser at the top, no password asked; downloads go to the "
             "phone's Downloads). On a shared folder's page, whoever has the link can browse, make folders, preview, "
             "download, delete (with undo) and give folders a color (⋮ or the palette button → Folder color). "
             "Download all (next to search) or a folder's download button / ⋮ → Download folder gets the whole "
             "folder as one .zip that starts at once. Videos and music play in the page's player: it carries on "
             "where you stopped, has a speed button (1×), picture in picture, and keys (space, ←/→ 5 s, J/L 10 s, "
             "F full screen, M mute, N/P next/previous file). Files kept on the phone stream at about 30 MB/s over USB. "
             "The PC has to be on."},
    {"topic": "logs", "tab": "logs", "words": "logs log errors debug what happened history", "text": "Admin → PC → "
             "More → Logs: what the hub did, with filters for heard & replies, voice, brain, phone and network."},
    {"topic": "reminders", "words": "reminder reminders alarm alarms wake remind find see list where",
     "text": "Say 'remind me at 5 to ...', 'wake me up at 6', 'every day at 9 ...'. Ask 'what are my reminders' or "
             "say 'cancel the reminder to ...'. The next one shows next to the phone clock, and the list (with ✕ to "
             "delete) is on admin → Home."},
    {"topic": "timers", "words": "timer timers countdown minutes left", "text": "Say 'set a timer for 10 "
             "minutes', 'how much time is left', 'cancel the timer'. The countdown shows next to the phone clock."},
    {"topic": "tasks", "words": "task tasks todo to-do list done complete", "text": "Say 'add a task ...', "
             "'list my tasks', 'complete task 2'. Tasks are kept on the PC and numbered."},
    {"topic": "memory", "settings": ["memory"], "words": "memory remember forget learn learned facts know about "
             "me skill skills teach project projects rule rules restore backup diary history",
     "text": "Say 'remember that ...', 'what do you remember', 'forget ...'. Teach me a skill: 'save a skill "
             "called movie night: dim the lights, open Netflix', then 'do movie night'. Rules ('always answer "
             "short') are kept in every answer. 'What projects do I have', 'tell me about my project Safi' and "
             "'scan my projects again' use the scan of your projects folder. 'Put this in your brain: …' saves "
             "each sentence as its own fact. Everything I know about you is the file sanad/data/me/Folder structure.md "
             "(you can edit it by hand; a heading you add becomes a category). I can also learn facts from our "
             "talks: 'learn on your own', 'ask me first' or 'stop learning' (Keep / Skip on the Brain page). With "
             "every question I look for matching facts, projects and AI skills by their words. A new fact like "
             "'I live in Jeddah' replaces the old city. I keep a copy before every change: 'restore your brain' or "
             "'undo forgetting everything' puts the last one back. I also keep a diary of our conversations for "
             "60 days, only on this PC: 'what did we talk about yesterday', 'when did I ask you about the router', "
             "'clear our conversation history'."},
    {"topic": "typing mode", "settings": ["dictation_timeout_minutes", "dictation_language"], "words": "type "
             "typing dictation dictate write keyboard arabic windows tray taskbar icon", "text": "Say 'type' "
             "(or 'type in Arabic'). Everything you say is typed at the cursor until you say 'stop'. The Windows "
             "tray shows a green keyboard with a 'Voice typing' tooltip while dictation is active. Dictated text "
             "is lowercase with periods and ellipses removed. Saying 'typing' on its own during dictation types "
             "the word. 'New line' and 'scratch that' work while typing. "
             "To have ME write something, say 'write a message saying ...'."},
    {"topic": "soundboard", "settings": ["soundboard"], "words": "soundboard sound sounds discord safi play "
             "number clip effect", "text": "The soundboard plays Safi's sounds into your Discord mic and your "
             "headphones: 'play number 2', 'play has has', 'stop'. The phone's Soundboard button shows them all."},
    {"topic": "PC sound on the phone", "words": "sound audio pc phone speaker output music", "text": "Say 'sound "
             "on the phone' to hear everything from the PC on the phone, and 'sound on the PC' to bring it back."},
    {"topic": "Claude Code on the phone", "settings": ["approvals", "quota"], "words": "claude code codex "
             "permission approve allow deny always usage limit agent session status", "text": "The phone shows "
             "what Claude Code and Codex are doing. Their permission prompts appear there too: say 'allow', 'deny' "
             "or 'always allow'. 'Claude status', 'tell me when Claude is done', 'Claude usage' (switch usage on in "
             "admin → Phone). Your own phone (Sanad Pocket on the S22) gets a notification when Claude Code or Codex "
             "needs an answer from you (a permission, or a question with choices), even with the app closed; it "
             "goes away when you answer on the PC. Say 'stop the AI notifications on my phone' / 'turn them back on' "
             "(settings approvals.phone_alerts). In the app, ⋮ → AI notifications turns them off on the phone only. The "
             "silent 'Sanad is connected' note: Android needs it while the app listens, only you can hide it: tap the note "
             "(or ⋮ → Hide the \"Connected\" note) and switch off Background connection; the alerts keep working."},
    {"topic": "shut down", "words": "shut down turn off restart reboot power pc computer", "text": "Say 'turn off "
             "the PC' or 'restart the PC'; I ask first, and 'cancel' stops it within 10 seconds."},
    {"topic": "media", "words": "media music video play pause next song playing spotify youtube", "text": "Say "
             "'play', 'pause', 'next', 'louder', 'volume to 30', 'what song is this'. The phone shows what's "
             "playing with play/pause buttons."},
    {"topic": "seeing the screen", "settings": ["vision"], "words": "screen see look monitor display read error "
             "window mouse pointer cursor explain what's this top bottom corner codex vision screenshot",
     "text": "I look at your screen only when you ask: 'explain the thing at the top right of my screen', 'what's "
             "under my mouse', 'what does this error mean', 'what am I looking at'. I take one screenshot of that "
             "part, the local model (free, nothing leaves the PC), Claude or Codex reads it, and it's deleted right "
             "after. Admin → Jarvis shows 'Looking at the screen' during the look and keeps a small copy (the last 30, for a week). Pick which one in admin → Jarvis → Settings → Brain → Sees the screen with, or say 'use the local model for the screen' / 'use "
             "Codex for the screen'; if it fails or is out of limit, the next one answers (local, then Claude, then "
             "Codex). Local and Claude take 1 to 3 seconds, Codex about 8; Claude gives the most detail."},
    {"topic": "clicking and the mouse", "words": "click press tap double right mouse pointer cursor move hover "
             "where button icon screen point",
     "text": "Say 'click the Discord icon', 'press the Save button on my screen', 'double click the Downloads "
             "folder', 'right click the desktop' or 'move the mouse to the close button'; naming the part helps "
             "('the X at the top right'). I take one screenshot, the local model finds it and checks what is there, "
             "then I click and say what I clicked; it's deleted right after and a copy with a red ring shows in my "
             "conversation in admin → Jarvis. If I'm not sure it's the right thing, or it's something like delete, "
             "send or buy, I only put the pointer on it: say 'click' (or 'yes') within a minute to click it. 'Click "
             "it' / 'click here' clicks where the pointer is now. 'Where is my mouse?' tells you where it is and "
             "what it's on. It always uses the free local model (Bionic) and takes about 3 to 6 seconds."},
    {"topic": "what I can't do", "words": "can't cannot scroll drag read message messages whatsapp send call "
             "email inbox camera picture photo watch always", "text": "I can't scroll or drag inside apps, read or "
             "send your messages and e-mails, make calls, or watch your screen all the time (I look only when you "
             "ask). I can open apps and websites, click things on your screen you name, press keys, type text I "
             "write, read what you copied, look at your screen when asked, and look things up on the internet."},
    {"topic": "answers", "words": "internet look up search question news price weather math calculate claude "
             "write email explain", "text": "Ask me anything: I look things up on the internet, do exact maths, "
             "check the weather, and ask Claude for hard questions and writing (emails, messages, code). 'Write "
             "...' types the result where your cursor is."},
]


# ===================================================================== help for people
def help_text(full: bool = False) -> str:
    """'What can you do?': a short spoken answer (skills marked top), or the full grouped list (sanad_help)."""
    if not full:
        # all the top skills took 24 s to say (hub.log 2026-11-26 16:40, the user had to say "stop talking")
        tops = [s.help for s in SKILLS if s.top][:5]
        return "I can " + ", ".join(tops) + ", and a lot more. Ask me 'can you' about anything."
    parts = []
    for g in ["Apps and the PC", "Media and sound", "Answers", "Time", "Phone panel", "Me"]:
        items = [s.help for s in SKILLS if s.group == g and s.help][:4]
        parts.append(f"{g if g != 'Me' else 'Myself'}: " + ", ".join(items) + ".")
    return (" ".join(parts) + " Plus your own buttons and commands. Ask 'how do I' or 'can you' about anything.")


_STOP = set("a an the to of in on at for and or is are am be can could you your i my me do does how what where "
            "which who why when it this that with please jarvis hey there about from find use using".split())


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in _STOP or len(w) < 2:
            continue
        out.add(w)
        for suf in ("ing", "ers", "er", "es", "s", "ed"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                out.add(w[:-len(suf)])
                break
    return out


def lookup(question: str, n: int = 3, strict: bool = False) -> str:
    """sanad_help: the manual entries (and tools) that best match a question, as text for the AI.
    strict: "" unless a manual entry really matches (a keyword hit), so 'how do I cook rice' gets nothing."""
    q = _words(question)
    if strict and q and not any(q & _words(k["topic"] + " " + k["words"]) for k in KNOWLEDGE):
        return ""
    if not q or re.search(r"\bwhat (?:else )?can you do\b|\byour (?:features|abilities|skills)\b|^help$", question.lower()):
        return "What I can do: " + help_text(full=True)
    scored = []
    for k in KNOWLEDGE:
        key = _words(k["topic"] + " " + k["words"])
        score = 3 * len(q & key) + len(q & _words(k["text"]))
        if score:
            scored.append((score, k["topic"] + ": " + k["text"]))
    for s in SKILLS:
        key = _words(s.name.replace("_", " ") + " " + s.help + " " + " ".join(s.examples))
        score = 2 * len(q & key)
        if score:
            scored.append((score, f"{s.help} (say e.g. '{s.examples[0]}')" if s.examples else s.help))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return ("Nothing in my manual matches that. What I can do: " + help_text(full=True))
    best = scored[0][0]
    return (" | ".join(t for sc, t in scored[:n] if sc >= max(2, best // 2))
            or "Nothing in my manual matches that. What I can do: " + help_text(full=True))
