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
tool has no handler in brain.Brain.call_tool. Things the user adds in the UI (buttons, My commands, soundboard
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
          examples=("search for the best pizza", "google Deadlock patch notes")),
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
          "answer it).", info=True, help="read what you copied, to explain, summarize or translate it",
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
    Skill("phone_alerts", "AI agents", "Notifications on the user's own phone (Sanad Pocket) when Claude Code or "
          "Codex needs an answer (a permission or a question): on = true / false to turn them on or off, nothing = are "
          "they on.", {"on": S("boolean")}, [], info=True,
          help="notify your phone when an AI asks you something",
          examples=("notify my phone when Claude needs me", "stop the AI notifications on my phone",
                    "are AI notifications on my phone on")),
    Skill("github", "Apps and the PC", "Sanad's own code on GitHub (the user's private repo). status: is it in sync, "
          "what is waiting. upload: save the edited files and send everything new to GitHub (it first checks that no "
          "key, password or private backup goes). update: get GitHub's newer version of Sanad (rebuilds the phone "
          "app, restarts the hub if its code changed).", {"do": S("string", enum=["status", "upload", "update"])},
          ["do"], info_do=("status",), help="upload Sanad to GitHub and get updates from it",
          examples=("upload sanad to github", "is sanad on github up to date", "get the updates from github",
                    "push my changes to github", "back up the project to github")),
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
    Skill("agent_connections", "AI agents", "Coding agents on this PC (Claude Code, Codex, Google Antigravity, "
          "VS Code Copilot): feature list = which are installed; hooks = connect its activity to Sanad; mcp = add "
          "Sanad's MCP server to it.",
          {"agent": S("string", enum=["claude", "codex", "antigravity", "copilot"]),
           "feature": S("string", enum=["list", "hooks", "mcp"])}, info=True,
          help="see which AI coding agents are installed and connect them to Sanad",
          examples=("which coding agents are installed", "connect Antigravity to Sanad",
                    "add the Sanad MCP to VS Code Copilot")),
    Skill("set_brain", "Me", "Switch what you think with: the local model (in Bionic), Groq (fast, in the cloud) "
          "or Claude or a saved custom provider by name.", {"provider": S("string", "custom provider name"), "engine": S("string", enum=["local", "groq", "claude", "custom"]),
                                                 "model": S("string", enum=["sonnet", "haiku", "opus"])}, ["engine"],
          help="switch my brain between the local model, Groq and Claude",
          examples=("switch to Claude", "use Qwen", "switch to Groq")),
    Skill("memory", "Me", "Your Brain: what you know about the user, in categories. remember = save one fact "
          "(third person: 'The user's car is a Camry.') in a category (kind); titled ones (project, ability, work, "
          "skill = steps the user teaches you, person) also get a title; saving a skill only saves it, it doesn't "
          "run the steps. organize = the user gives you something "
          "long or mixed to keep (a CV, notes, a list): you file it into categories yourself. recall = look up a "
          "keyword or a category before saying you don't know. tidy = reorganize the Brain. categories = what's in "
          "it. add_category, find_projects (their project folders), connect = read their GitHub (fact 'github') or a "
          "folder (fact = its path) into the Brain, or sync what's connected (no fact), forget, list. restore = put "
          "back an earlier copy of the Brain (after forgetting by mistake); backups = list the copies. history = what "
          "you and the user said in past conversations (fact = a topic, title = when: today, yesterday, this "
          "morning, 2026-12-01, 7 days).",
          {"do": S("string", enum=["remember", "organize", "recall", "forget", "list", "categories", "tidy",
                                   "add_category", "find_projects", "connect", "restore", "backups", "history"]),
           "fact": S("string", "the fact, the steps, the text to organize, or the keyword"),
           "kind": S("string", "category: me, rule, project, ability (their own skills), work (jobs, studies), "
                               "skill (steps for you), person, preference, note, or one the user made"),
           "title": S("string", "name of the project / skill / job / person, or the new category")}, ["do"],
          info_do=("list", "recall", "categories", "backups", "history"),
          help="remember things about you in categories, file what you give me (a CV, notes), learn your projects",
          top=True, examples=("remember that my favorite game is Deadlock", "what do you remember", "forget my car",
                              "save a skill called morning setup: open Discord, then Spotify",
                              "what do you know about my project Safi", "learn my projects",
                              "put this in your brain: I worked at STC as a network engineer from 2019 to 2022",
                              "tidy up your brain", "what categories are in your brain",
                              "make a category called Health", "connect my GitHub to your brain",
                              "restore your brain", "undo forgetting everything",
                              "what did we talk about yesterday", "when did I ask you about the router")),
    Skill("dictation", "Me", "Typing mode: everything the user says next is typed at the cursor until they say "
          "stop (when they want to type their OWN words by voice).", ON, ["on"], covers=("dictation",),
          help="typing mode: type what you say", examples=("type", "type in Arabic", "stop typing")),
    # ---------------------------------------------------------------- phone panel
    Skill("webcam_mode", "Phone panel", "The phone's camera as the PC's webcam (on) or back to the panel (off). "
          "Never for videos or music.", ON, ["on"], covers=("webcam_mode",), help="use the phone as a webcam",
          examples=("webcam on", "close the webcam")),
    Skill("night_mode", "Phone panel", "Night mode for the phone panel (user going to sleep / waking up).", ON,
          ["on"], help="switch night mode", examples=("good night", "good morning")),
    Skill("press_button", "Your own", "Press one of the user's phone panel buttons by its label (listed in the "
          "instructions).", {"label": S("string")}, ["label"], help="press your phone buttons by name",
          examples=("press the movie time button",)),
    Skill("run_command", "Your own", "Run one of the user's own commands (listed in the instructions) by name, "
          "when what they said means one of them but not word for word.",
          {"name": S("string"), "words": S("string", "words for its * part")}, ["name"],
          help="run your own commands from My commands", examples=("(whatever you set up in My commands)",)),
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
    {"topic": "setup", "tab": "setup", "settings": ["setup", "updates"],
     "words": "setup set up install first start begin checklist steps get started onboarding new phone brain key "
              "groq voices ffmpeg autostart update updates version new release",
     "text": "Home → Setup is the checklist for a new Sanad: plug in the desk phone with USB debugging on, open the "
             "panel on it, give Jarvis a brain (paste a free Groq key, a local model in LM Studio, or Claude Code), "
             "pick the microphone, Jarvis's voice files, ffmpeg, and start with Windows; then optional extras (prayer "
             "city, Sanad Pocket on your main phone, remote password, Tailscale, Claude Code on the panel, webcam). "
             "Each step has a button that does it or opens the right page. It opens by itself until the required "
             "steps are done. Updates: the installed app checks GitHub once a day and shows 'Sanad X is out · Update "
             "now'. Say: 'what's left to set up', 'check for updates', 'update Sanad'."},
    {"topic": "github", "tab": "system", "words": "github git upload push backup back up update updates pull sync "
             "repo repository code version", "text": "Sanad's code lives in your private GitHub repo "
             "(github.com/waseem-42/sanad-app). Admin → PC → System → GitHub shows if this PC and GitHub are in sync. "
             "Upload to GitHub saves your edited files and sends every new change; before anything leaves the PC it "
             "checks that no key, password, signing key or phone backup goes, and stops if one would. Get updates "
             "takes GitHub's newer version: a newer phone app is built (then Sanad on the phone offers Update now), "
             "and the hub restarts by itself if its code changed. Say: 'upload Sanad to GitHub', 'is Sanad up to date "
             "on GitHub', 'get the updates from GitHub'. On the PC: sanad/dev.ps1 publish / update."},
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
             "password (sanad/remote.key on the PC; Admin → PC → Remote can open it or set your own). That page "
             "shows who's connected (End) and signed-in devices (Forget). It can't see the lock screen or Windows "
             "admin prompts. It doesn't open on the PC itself (its screen would show inside itself, again and "
             "again): use it from the phone or another computer. No other app is needed (RustDesk was removed). Say 'is remote desktop on', 'who is connected to my PC', 'kick everyone off remote control', "
             "'turn remote desktop off'. I never say the password out loud."},
    {"topic": "system monitor", "tab": "system", "words": "system pc cpu gpu ram temperature processes disks usage free space storage",
     "text": "Admin → PC → System shows live PC load, temperatures where available, free space on every drive (and on the phone's own storage and SD card, read over USB) and busy processes. "
             "Ask 'how hot is the GPU' or 'what processes are using the PC'."},
    {"topic": "skills and MCP", "tab": "skills", "words": "skills mcp servers tools claude code project examples",
     "text": "Admin → Jarvis → More → Skills lists Jarvis tools and example phrases, project Claude Code skills and configured MCP servers. "
             "Ask 'what MCP servers are configured'."},
    {"topic": "brain", "tab": "brain", "words": "brain galaxy memory box categories cv "
             "skills projects rules people know about me",
     "text": "Admin → Brain (its own section in the menu) shows everything I know about you as a galaxy: About me, Rules, Projects, Skills you "
             "taught me, People, Likes and Notes, plus my tools. Click a star to read, edit or forget it; Add saves a "
             "new one; Find my projects adds your project folders with their README. "
             "The Box on that page: drop files (PDF, Word, text) or paste anything (your CV, notes) and "
             "I file every piece into the right category myself, making new categories when nothing fits; each drop "
             "shows what I did, with Undo. Tidy up reorganizes the whole Brain (also undoable). You can make, "
             "rename and delete your own categories. Who sorts the Box: Claude Sonnet, or the local model so "
             "nothing leaves the PC (the Box card's setting). Ask 'what do you know about me' or "
             "'what categories are in your brain'. Connections (the card under the Box): GitHub (I read your profile, "
             "every repo you own (description, README, languages) into Projects and the languages into My skills, "
             "through the gh login already on this PC, no AI, again once a day; each sync is a Box item with Undo) "
             "and folders on this PC (new or changed files go into the Box and I file them, 12 a sync, once a "
             "day). Say 'connect my GitHub', 'add the folder D:\\Docs\\CV to your brain' or 'sync your brain'."},
    {"topic": "admin page", "tab": "overview", "words": "admin page settings website overview dashboard where",
     "text": f"Everything is set up in {ADMIN}. It has seven sections: Home (activity, AI "
             "sessions, health, upcoming prayer and reminders, quick actions), Buttons (the phone's button grid), Jarvis (Talk & settings, Apps & words, "
             "My commands; More: Skills), Brain (everything I know about you, the Box), Phone (Phone, Screensaver, Prayer, Webcam), Files (one page: the shelf with your phone, links, shared folders) and PC "
             "(System, Network, Remote; More: Logs). The top bar shows one connection summary ('All connected' or what needs a "
             "look); clicking it shows hub, phone, panel, Pocket, Tailscale and brain status."},
    {"topic": "outside the home", "tab": "overview", "words": "outside away remote abroad tailscale vpn mobile data "
             "internet anywhere reach open from outside",
     "text": "Sanad only opens on the home network, except through Tailscale: with Tailscale signed in on the PC "
             "and the phone (same account), open http://<the PC's 100.x Tailscale address>:8765/admin from "
             "anywhere. Only the user's own Tailscale devices get in; the port is never opened on the router."},
    {"topic": "phone buttons", "tab": "buttons", "words": "button buttons tile tiles deck panel folder long press "
             "color add edit", "text": "The phone panel's buttons are edited in admin → Buttons: click a tile, pick "
             "an action (open an app, website, keys, type text, media, volume, webcam, soundboard, several steps), "
             "a colour, a voice phrase, folders, long press and on/off buttons. Say the button's label: 'press the "
             "X button'."},
    {"topic": "Jarvis settings", "tab": "voice", "settings": ["brain", "tts", "reply_display", "wake_sound"],
     "words": "jarvis settings brain model voice qwen claude local bionic chat conversation", "text": "Admin → "
             "Jarvis: the conversation, what I think with (the local model in Bionic, Groq in the cloud, or Claude), "
             "my voice (Kokoro voices) and loudness, the microphone, memory and typing settings. Say 'switch to "
             "Claude', 'switch to Groq' or 'use the local model'."},
    {"topic": "custom AI providers", "tab": "voice", "settings": ["brain"], "words": "custom endpoint openrouter ollama together gemini api url provider",
     "text": "In Jarvis → Brain, add a custom provider by name, API base URL, model ID and optional key. Save, test, then pick its name under Thinks with. Say switch to my custom provider followed by its name. Local and Claude are backups."},
    {"topic": "AI agent connections", "tab": "skills", "words": "installed coding agents antigravity copilot hooks integration",
     "text": "Skills & MCP → AI agents detects Claude Code, Codex, Antigravity and VS Code Copilot. Connect activity or add Sanad MCP. Permissions can be answered on the phone for Claude Code."},
    {"topic": "Groq", "tab": "voice", "settings": ["brain"], "words": "groq grok cloud fast brain gpt oss qwen "
             "limit rate free api key model",
     "text": "Groq is a fast cloud brain (about 1 second per answer, no GPU use on the PC): admin → Jarvis → Talk & settings → Brain → "
             "Thinks with → Groq, then pick GPT-OSS 120B, Qwen 3.8 27B or GPT-OSS 20B. Or say 'switch to Groq'. "
             "What you say goes to Groq's servers. The free plan allows about one question per minute per model: "
             "when the picked model is out, the other Groq models answer, then the local model if Bionic is open, "
             "else Claude. Ask 'what model are you using' or 'how's your brain' to check. The key is in "
             "sanad/groq.key on the PC."},
    {"topic": "microphone", "settings": ["mic", "pc_mic_device"], "words": "mic microphone listen hear fifine "
             "record input", "text": "I listen through the phone's mic or a PC microphone: admin → Jarvis → Talk & settings → Voice & typing → "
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
    {"topic": "apps and words", "tab": "apps", "settings": ["jarvis"], "words": "apps nickname nicknames words "
             "correction corrections misheard hide app spelling", "text": "Admin → Jarvis → Apps & words: every app I can "
             "open, hide apps, nicknames ('the editor' = DaVinci Resolve), extra words for speech recognition, and "
             "corrections for words I keep mishearing. In the Jarvis chat, the Fix button on a misheard sentence "
             "starts a correction."},
    {"topic": "my commands", "tab": "cmds", "words": "my commands command own custom phrase steps routine macro "
             "shortcut automation", "text": "Admin → Jarvis → My commands: your own phrases that run steps (open apps, "
             "keys, websites, say something, wait, press a button, another command). A * catches words: 'play * "
             "on youtube'. They run instantly, before the AI."},
    {"topic": "screensaver", "tab": "saver", "settings": ["screensaver"], "words": "screensaver saver gif "
             "picture video clock idle burn dvd bounce drift", "text": "Admin → Phone → Screensaver: GIFs, pictures or videos on the "
             "phone when it's idle. Say make the phone screensaver bounce like a DVD or set it to drift. It has an optional clock, date and next prayer. It stays away while an AI is "
             "working."},
    {"topic": "webcam", "tab": "cam", "settings": ["webcam"], "words": "webcam camera obs virtual video call",
     "text": "The phone's camera can be the PC's webcam through OBS Virtual Camera: say 'webcam on' / 'webcam "
             "off', or use admin → Phone → Webcam (preview, resolution)."},
    {"topic": "phone", "tab": "phone", "settings": ["phone", "phone_ui", "power", "onair_ignore"],
     "words": "phone battery charging brightness screen storage acc stats panel header now playing on air",
     "text": "Admin → Phone: the phone's battery (charging stays between 60 and 80 percent), storage, brightness, "
             "screen on/off, night mode schedule, what the panel shows (PC stats, now playing, on air). The phone "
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
             "through UPnP without a password. Say set my router address to its IP. Device and site controls need compatible Huawei HG8145 firmware."},
    {"topic": "sanad pocket", "tab": "share", "words": "shelf my phone pocket s22 note notes clipboard transfer "
             "between mobile tray send pc photo photos picture pictures", "text": "Admin → Files (and the tray cloud → "
             "Share shelf): Share and Drive are one place. Files and notes between this PC and your phone, and every file can "
             "also get a link for other people: a file sent to your phone is private (only you see it) until you pick Get link. "
             "On the PC drop files in the box at the top of the Files page or paste a file or copied image there. Failed uploads have a Retry button. To send text, "
             "type a note or link, or press Send clipboard. On the phone, the Sanad Pocket app (its name on the phone is just "
             "Sanad; install it once from http://<this PC>:8765/pocket.apk, after that it updates itself: when the PC has "
             "a newer build it asks Update now, or ⋮ → Check for update; it finds the PC on the Wi-Fi by itself, remembers the home and "
             "the Tailscale address and switches between them, and shows up in Android's Share menu) or the page "
             "http://<this PC>:8765/pocket sends photos, files and notes the other way. Use Send files, then Open on PC "
             "after the upload or Retry if it fails. The top status shows LAN or Tailscale. The loaded page can show "
             "its last shelf listing offline; files and notes need a connection. Pocket has a Control tab: Ask Jarvis, media "
             "keys and your buttons; its Files tab is the shelf and Drive together (see drive). Files land in sanad/drive. 'Clear the shelf' removes the notes and the files sent through the shelf (to the trash), never the files uploaded with links. Say: 'did my phone send anything', 'open the file "
             "my phone sent', 'send my clipboard to my phone'. Programs and scripts are only shown in their folder, "
             "never run by a tap. The Sanad cloud in the Windows tray shows Jarvis's mood and pops a notification "
             "when the phone sends something; Start menu → Sanad opens this page as an app."},
    {"topic": "drive", "tab": "share", "settings": ["drive"], "words": "drive share file files link upload "
             "download send receive folder card storage friend someone pocket phone", "text": "To give a file to a friend or anyone "
             "else, give it a link: Admin → Files (Share and Drive are one page): Get link on any file, Upload with links, share "
             "files with download links that work outside the house, make shared folders people can upload to, and keep files on the phone "
             "or its memory card. How much of the phone's own storage Drive may use: Files → Settings → Phone storage "
             "(setting drive.phone_gb: \"auto\" = half of the phone, \"all\" = all of it, keeping 1 GB free for the phone, "
             "or any number of GB up to the phone's size; the memory card is always used in full). On the phone, Sanad Pocket's Files tab: every file with Get link / Copy link, your shared folders, Open "
             "(opens it inside the Sanad app with Close and Browser at the top, no password asked; downloads go to the "
             "phone's Downloads), Copy link (with its password), Upload and get links, "
             "and New shared folder (makes the link and copies it); its Keep on switch (This PC / Phone) picks where new "
             "uploads and shared folders keep their files, like Admin's 'Kept on this PC / Kept on the phone' (Phone is "
             "greyed out while the desk phone isn't connected). On a shared folder's page, whoever has the link can browse, make folders, preview, "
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
             "me skill skills teach project projects rule rules", "text": "Say 'remember that ...', 'what do you "
             "remember', 'forget ...'. Teach me a skill: 'save a skill called movie night: dim the lights, open "
             "Netflix', then 'do movie night'. 'Learn my projects' adds your project folders. Rules ('always answer "
             "short') are kept in every answer. 'Put this in your brain: …' files long things (a CV, notes) into "
             "categories; 'tidy up your brain'; 'what categories are in your brain'; 'make a category called "
             "Health'. I can also learn facts from our talks: 'learn on your own', 'ask me "
             "first' or 'stop learning'. Admin → Brain shows and edits all of it. With every question I look in my "
             "Brain for what matches it by words and by meaning (Bionic's embedding model; words only when it's "
             "closed), so I know your projects, people and jobs without you asking me to look. A new fact like "
             "'I live in Jeddah' replaces the old city instead of keeping both. I back the Brain up every day and "
             "before big changes: 'restore your brain' or 'undo forgetting everything' puts the last copy back; "
             "Admin → Brain → Backups lists them, and Export / Import moves the whole Brain as a file. I also keep a "
             "diary of our conversations for 60 days, only on this PC: 'what did we talk about yesterday', 'what "
             "did I ask you this morning', 'when did I ask you about the router'; 'clear our conversation "
             "history' empties it (also Admin → Brain → Recall & backups → Conversations: search, turn off, clear)."},
    {"topic": "typing mode", "settings": ["dictation_timeout_minutes", "dictation_language"], "words": "type "
             "typing dictation dictate write keyboard arabic", "text": "Say 'type' (or 'type in Arabic'): "
             "everything you say is typed at the cursor until you say 'stop'. 'New line', 'scratch that' work while "
             "typing. To have ME write something, say 'write a message saying ...'."},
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
             "(settings approvals.phone_alerts). In the app, ⋮ → AI notifications turns them off on the phone only."},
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
             "after. Admin → Jarvis shows 'Looking at the screen' during the look and keeps a small copy (the last 30, for a week). Pick which one in admin → Jarvis → Talk & settings → Brain, or say 'use the local model for the screen' / 'use "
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
