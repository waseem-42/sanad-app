"use strict";
/* Sanad admin page: Jarvis → Settings (2026-12-08). Was the chat page's ⚙ drawer; the user asked for "a whole panel
   like Phone | Webcam, so it will be separate": its own page (#jsettings) in the Jarvis section, sections Brain ·
   Voice · Hearing · Words. The cards keep their own code (20-models.js: Brain + voice cards, 04-voice.js /
   12-jarvis.js: voice, mic, typing, 06-apps.js: word fixes). Old links (#models, #apps) open it on the right section
   (01-core.js adminRoute → jvPending). */
const JV_PANES = ["brain", "voice", "hearing", "words", "chats"];
let jvPaneNow = "brain";
try { jvPaneNow = localStorage.getItem("sanad-jv-pane") || "brain"; } catch (e) {}

function jvPane(p) {
  if (JV_PANES.indexOf(p) < 0) p = "brain";
  jvPaneNow = p;
  $("jv-set").dataset.pane = p;
  $("jv-set").scrollTop = 0;
  seg("jv-pane", p, jvPane);
  try { localStorage.setItem("sanad-jv-pane", p); } catch (e) {}
  if (tab !== "jsettings") return;
  if (p === "brain" && !am.scanned) amScan();
  if (p === "words") renderHeard();
}
jvPane(jvPaneNow);
