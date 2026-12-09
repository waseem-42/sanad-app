# Third-party notices

Sanad's own code, pages, icons and the 3D-printable stand are under the [MIT License](LICENSE). These parts come
from others and keep their own licenses:

| What | Where | License |
|---|---|---|
| Reddit Sans, JetBrains Mono, IBM Plex Sans Arabic, Baloo Bhaijaan 2 (fonts) | `sanad/web/fonts/` | SIL Open Font License 1.1 ([`OFL.txt`](sanad/web/fonts/OFL.txt)) |
| Microsoft WebView2 SDK (`Microsoft.Web.WebView2.*.dll`, `WebView2Loader.dll`) | downloaded by `sanad/desktop/build.ps1`, inside Sanad-Setup.exe | BSD-style license from Microsoft, shipped with the SDK (`LICENSE.txt`) |
| Python packages (FastAPI, faster-whisper, openWakeWord, kokoro-onnx, Piper, NumPy, ...) | installed by uv from `sanad/hub/uv.lock` | each package's own license |
| Kokoro and Piper voice files | downloaded into `sanad/models/` by Setup | Kokoro: Apache 2.0; Piper `en_US-lessac-medium`: see its [model card](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium) |
| Android platform-tools (adb) | downloaded by Setup | Android Software Development Kit License |

No adhan recording ships with Sanad: add your own in Sanad → Prayer.

## Credits
The Brain page (a galaxy of everything about you: constellations around a black hole, search, the info card, the
control bar) and the admin page's true-black layout follow the design of
[Mila](https://github.com/Faris372/Mila) by FatihMakes (Mark LVII, licensed CC BY-NC 4.0). Only the design and
behaviour were followed and rewritten for the web: no Mila code is included.
