"""UIHub's state for Jarvis (split out of server.py, review step 3.2): webcam_on and brain_context (read by
Brain every turn) and status_report ("how is everything": PC, phone, AI, Drive, timers...).
A mixin of server.UIHub. Server's state is reached as S.<name> at call time (never a copy), so tests that
patch `server.X` still apply; importing this module runs nothing (import server, not this module)."""
import asyncio
import time

from phone import device
from jarvis import gemini_live
from jarvis import groq
from pc import pcstats
from phone import phone
from jarvis import reminders
from jarvis import tasklist
from phone.webcam import cam
import server as S


class StatusMixin:
    # ------------------------------------------------------------ read by Brain (state for the LLMs, quick path)
    @property
    def webcam_on(self) -> bool:
        return bool(cam.on)

    def brain_context(self) -> str:
        parts = ["webcam mode is ON (the phone is the PC's camera)" if cam.on else "webcam mode is off"]
        st = S.now_playing.state
        if st:
            parts.append(f"{st['app']} is {'playing' if st.get('playing') else 'paused on'} \"{st['title']}\"")
        else:
            parts.append("no media is playing")
        working = [s for s in self.agents.snapshot()["sessions"] if s["state"] == "working"] if self.agents else []
        if working:
            parts.append(", ".join(f"{s['kind']} is working on {s['project'] or '?'}" for s in working))
        parts.append(f"your voice plays on the {S.settings.get('speaker', 'pc')}")
        return "; ".join(parts)

    async def status_report(self, topic: str = "all") -> str:
        """jarvis_status tool: his own live state, in short sentences (mic, voice, brain, phone, PC, modes...)."""
        topic = (topic or "all").lower()
        out: list[str] = []
        if topic in ("all", "mic"):
            if S.mic_source() == "pc":
                st = S.pc_mic.status()
                dev = st.get("device") or S.settings.get("pc_mic_device") or "Windows' default recording device"
                out.append(f"I listen with the PC microphone \"{dev}\""
                           + (f" (problem: {st['error']})" if st.get("error") else "") + ".")
            else:
                name = (device.current() or {}).get("name") or "the phone"
                out.append(f"I listen with the phone's microphone ({name})"
                           + ("" if self.clients else ", but the phone panel isn't open") + ".")
            if S.voice.last_audio:
                quiet = time.time() - S.voice.last_audio
                if quiet > 30:
                    out.append(f"No sound has reached me for {int(quiet // 60)} minutes {int(quiet % 60)} seconds.")
        if topic in ("all", "voice"):
            where = S.settings.get("speaker", "pc")
            dev = S.settings.get("audio_device") or "the default speakers"
            t = S.settings.get("tts") or {}
            out.append(f"My voice plays on the {'phone' if where == 'phone' else 'PC (' + dev + ')'}, "
                       f"voice {t.get('voice') or t.get('engine') or 'default'}, loudness "
                       f"{S.settings.get('voice_volume_phone' if where == 'phone' else 'voice_volume')} percent.")
        if topic in ("all", "brain"):
            if S.call.active or S.live.on():
                gm = gemini_live.model_name(S.live.model_used or S.live.cfg().get("model") or gemini_live.MODEL_IDS[0])
                out.append(f"Right now you are talking to Gemini Live ({gm}, voice {S.live.voice()}), "
                           "in Google's cloud." + ("" if S.call.active else " Your questions go to it."))
            if S.brain.engine == "claude":
                out.append(f"I think with Claude {S.brain.claude.model.title()}, in the cloud.")
            elif S.brain.engine == "groq":
                busy = [groq.name(m) for m in groq.MODELS if groq.busy_for(m)]
                out.append(f"I think with {groq.name(S.brain.groq_model)} on Groq, in the cloud." if groq.ready() else
                           "Groq is picked, but its key is missing, so another brain answers.")
                if busy:
                    out.append(f"Groq's free limit is used up for a moment on {', '.join(busy)}.")
            elif await S.brain.lm_up():
                out.append(f"I think with {S.brain.local_name()}, running locally in Bionic.")
            else:
                out.append(f"{S.brain.local_name()} is picked, but Bionic is closed, so Claude answers for now.")
            out.append("When you ask about your screen, " + {"codex": "Codex", "local": "the local model (free)"}.get(
                S.brain.vision, "Claude") + " reads it.")
        if topic in ("all", "modes"):
            modes = []
            if S.night.active:
                modes.append(f"night mode is on ({S.night.style})")
            if cam.on:
                modes.append("webcam mode is on")
            if S.voice.state == "dictating":
                modes.append("typing mode is on")
            if S.pc_audio.on:
                modes.append("the PC's sound plays on the phone")
            if S.onair_state.get("discord"):
                modes.append(f"your Discord mic is {S.onair_state['discord']}")
            if self.timers:
                modes.append(self.timer_left().rstrip("."))
            rem = reminders.upcoming()
            if rem:
                modes.append(f"{len(rem)} reminder{'s' if len(rem) > 1 else ''}, next "
                             f"{reminders.when(rem[0]['at'], rem[0].get('daily'))}"
                             + (f" ({rem[0]['label']})" if rem[0].get("label") else ""))
            n = await asyncio.to_thread(tasklist.count)
            if n:
                modes.append(f"{n} task{'s' if n > 1 else ''} on your list")
            out.append(("Right now: " + "; ".join(modes) + ".") if modes else
                       "No special modes are on, and no timers or reminders.")
        if topic in ("all", "media"):
            st = S.now_playing.state
            out.append(f"{st['app']} is {'playing' if st.get('playing') else 'paused on'} \"{st['title']}\""
                       + (f" by {st['artist']}" if st.get("artist") else "") + "." if st else "Nothing is playing.")
        if topic in ("all", "phone"):
            p = await asyncio.to_thread(phone.info, 30)
            if not p.get("linked"):
                out.append("The phone isn't connected.")
            elif p.get("battery"):
                b = p["battery"]
                charge = ("charging paused to protect the battery" if b.get("paused")
                          else b.get("status") or "")
                out.append(f"The phone ({(p.get('device') or {}).get('name') or 'panel'}) is at {b['level']} "
                           f"percent battery, {charge}, {b.get('temp')} degrees; screen {p.get('screen')}.")
        if topic in ("all", "pc"):
            s = await asyncio.to_thread(pcstats.sample)
            line = f"The PC: CPU {s['cpu']} percent, RAM {s['ram']} percent ({s['ram_used']} of {s['ram_total']} GB)"
            if "gpu" in s:
                line += (f", GPU {s['gpu']} percent at {s['gpu_temp']} degrees, video memory {s['vram_used']} of "
                         f"{s['vram_total']} GB")
            out.append(line + ".")
        if topic in ("all", "disk"):
            import psutil
            disks = []
            for part in psutil.disk_partitions(all=False):
                try:
                    u = psutil.disk_usage(part.mountpoint)
                    disks.append(f"{part.mountpoint[:1]} drive {round(u.free / 2**30)} GB free")
                except OSError:
                    continue
            disks += [f"{d['path'].lower()} {d['free'] / 2**30:.1f} GB free"
                      for d in await asyncio.to_thread(pcstats.phone_disks)]
            up = (time.time() - psutil.boot_time()) / 3600
            out.append("Free space: " + (", ".join(disks) or "unknown") + f". The PC has been on for {up:.0f} hours.")
        if topic in ("all", "claude"):
            snap = self.agents.snapshot()["sessions"] if self.agents else []
            busy = [s for s in snap if s["state"] in ("working", "waiting")]
            out.append(f"{len(busy)} AI session{'s' if len(busy) != 1 else ''} active." if snap else
                       "No AI sessions are active.")
            if S.quota.enabled:
                out.append(S.quota.summary())
            elif topic == "claude":
                out.append("Claude usage tracking is off (admin → Phone).")
        return " ".join(out) or "I have nothing to report on that."
