// Sanad-Setup.exe: installs Sanad on any Windows 10/11 PC for the signed-in user (no admin rights).
//
// What it does, in order (each step is written to the window and to %LOCALAPPDATA%\Sanad\setup.log):
//  1. Stops a running Sanad from this install folder (the hub and the window).
//  2. Unpacks the embedded payload.zip (the `sanad/` folder: hub, web pages, Windows app, Pocket APK) into
//     %LOCALAPPDATA%\Programs\Sanad\sanad. The user's own files are never overwritten by an update: everything
//     the hub keeps is in sanad\data (settings, buttons, keys, Drive...; since 2026-12-10; never in the payload, and
//     an entry for it would be skipped) and an older install's sanad\settings.json, buttons.json, commands.json,
//     ports.json are kept (the hub moves them into sanad\data on its next start); everything else is replaced.
//  3. uv (Astral's Python manager): the one on PATH, else downloads uv.exe into ...\Sanad\tools.
//  4. `uv sync --frozen --no-dev` in sanad\hub: Python 3.12 + every package (a few GB with the NVIDIA speech libraries).
//  5. Jarvis's voices (Kokoro, Piper) into sanad\models, and Android platform-tools (adb) into
//     %LOCALAPPDATA%\Android\Sdk\platform-tools when missing.
//  6. Microsoft Edge WebView2 runtime when missing (the Sanad window; built into Windows 11).
//  7. install_autostart.ps1 -Desktop: Start menu + desktop "Sanad", the hub at every login (its Sanad.exe gets the
//     Sanad icon: hub\make_exe.py), and starts the hub now.
//  8. Registers "Sanad" in Settings > Apps (uninstall = this exe with --uninstall, copied into the install folder).
// Arguments: --uninstall, --dir=<folder> (another install folder), --auto (start at once, close when done; exit code
// 1 on failure), --no-shortcuts (testing: skip step 6, the Settings > Apps entry and opening the app).
// Built by build.ps1 (-Setup) with the .NET Framework compiler; payload.zip is made by hub\public_repo.py.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Sanad Setup")]
[assembly: AssemblyProduct("Sanad")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

static class SanadSetup
{
    static readonly string[] KeepFiles = { "settings.json", "buttons.json", "commands.json", "ports.json" };
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Sanad";
    const string UvUrl = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";
    const string AdbUrl = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip";
    // Microsoft's Evergreen WebView2 bootstrapper: the Sanad window needs the runtime (Windows 11 has it built in)
    const string WebView2Url = "https://go.microsoft.com/fwlink/p/?LinkId=2124703";
    const string WebView2Id = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    const string FfmpegUrl = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip";
    static readonly string[][] Voices = {
        new[] { "kokoro-v1.0.onnx", "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx" },
        new[] { "voices-v1.0.bin", "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" },
        new[] { "en_US-lessac-medium.onnx", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx" },
        new[] { "en_US-lessac-medium.onnx.json", "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json" },
    };

    static string root;          // ...\Programs\Sanad
    static bool auto, noShortcuts, failed, downloadVoices, startWithWindows = true;
    // Four model files total 416,952,964 bytes; network transfers may vary slightly.
    const int VoicesMB = 417;
    static string App { get { return Path.Combine(root, "sanad"); } }
    static string Hub { get { return Path.Combine(App, "hub"); } }
    static string LogFile { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Sanad", "setup.log"); } }

    static Form form;
    static TextBox logBox;
    static Button mainButton;
    static Label status;
    static ProgressBar bar;
    static CheckBox voicesChoice, startupChoice;
    static Label downloadSize;

    [STAThread]
    static int Main(string[] args)
    {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | (SecurityProtocolType)12288;   // TLS 1.2 + 1.3
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        root = Path.Combine(local, "Programs", "Sanad");
        bool uninstall = false;
        foreach (string a in args)
        {
            if (a == "--uninstall") uninstall = true;
            else if (a.StartsWith("--dir=")) root = Path.GetFullPath(a.Substring(6));
            else if (a == "--auto") auto = true;
            else if (a == "--no-shortcuts") noShortcuts = true;
        }
        Directory.CreateDirectory(Path.GetDirectoryName(LogFile));
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        BuildForm(uninstall);
        if (auto) form.Shown += delegate { mainButton.PerformClick(); };
        Application.Run(form);
        return failed ? 1 : 0;
    }

    static void BuildForm(bool uninstall)
    {
        form = new Form
        {
            Text = uninstall ? "Uninstall Sanad" : "Sanad Setup",
            Size = new Size(640, 570),
            FormBorderStyle = FormBorderStyle.FixedDialog,
            MaximizeBox = false,
            StartPosition = FormStartPosition.CenterScreen,
            BackColor = Color.FromArgb(14, 15, 18),
            ForeColor = Color.FromArgb(230, 232, 236),
            Font = new Font("Segoe UI", 10f),
        };
        try { form.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        var title = new Label
        {
            Text = uninstall ? "Remove Sanad from this PC" : "Sanad: your old phone + this PC, one desk companion",
            Font = new Font("Segoe UI Semibold", 13f), AutoSize = false, Location = new Point(20, 16), Size = new Size(590, 30),
        };
        status = new Label
        {
            Text = uninstall
                ? "This removes the app, its shortcuts and everything in " + root + " (your settings and files there too)."
                : "Installs into " + root + " for your Windows account (no admin needed). It downloads Python and its "
                  + "packages and Android's adb. Try the phone buttons first; Jarvis is optional.",
            AutoSize = false, Location = new Point(20, 52), Size = new Size(590, 48), ForeColor = Color.FromArgb(160, 166, 176),
        };
        voicesChoice = new CheckBox { Text = "Download Jarvis's voices (about " + VoicesMB + " MB)",
            Checked = false, AutoSize = true, Location = new Point(20, 108), Visible = !uninstall };
        startupChoice = new CheckBox { Text = "Start Sanad when Windows starts",
            Checked = true, AutoSize = true, Location = new Point(20, 138), Visible = !uninstall };
        downloadSize = new Label { AutoSize = false, Location = new Point(20, 168), Size = new Size(590, 44),
            ForeColor = Color.FromArgb(160, 166, 176), Visible = !uninstall };
        voicesChoice.CheckedChanged += delegate { UpdateDownloadSize(); };
        UpdateDownloadSize();
        bar = new ProgressBar { Location = new Point(20, 218), Size = new Size(590, 8), Style = ProgressBarStyle.Continuous };
        logBox = new TextBox
        {
            Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Location = new Point(20, 236), Size = new Size(590, 230),
            BackColor = Color.FromArgb(7, 8, 10), ForeColor = Color.FromArgb(170, 176, 186), BorderStyle = BorderStyle.FixedSingle,
            Font = new Font("Consolas", 9f),
        };
        mainButton = new Button
        {
            Text = uninstall ? "Uninstall" : "Install", Location = new Point(490, 480), Size = new Size(120, 36), FlatStyle = FlatStyle.Flat,
            BackColor = Color.FromArgb(59, 130, 246), ForeColor = Color.White,
        };
        mainButton.FlatAppearance.BorderSize = 0;
        mainButton.Click += delegate
        {
            if (mainButton.Tag as string == "done") { form.Close(); return; }
            mainButton.Enabled = false;
            downloadVoices = voicesChoice.Checked;
            startWithWindows = startupChoice.Checked;
            voicesChoice.Enabled = startupChoice.Enabled = false;
            var t = new Thread(() => Run(uninstall)) { IsBackground = true };
            t.Start();
        };
        form.Controls.AddRange(new Control[] { title, status, voicesChoice, startupChoice, downloadSize, bar, logBox, mainButton });
        form.AcceptButton = mainButton;
    }

    static void UpdateDownloadSize()
    {
        // Current Windows wheels total about 1.55 GB; allow for Python, uv, adb, ffmpeg and WebView2.
        downloadSize.Text = "Estimated total download: about " + (voicesChoice.Checked ? "2.4 GB (includes voices)." : "2 GB (without voices).")
            + " Cached files reduce this; package and Windows component versions can change the total.";
    }

    // ------------------------------------------------------------------ UI from the worker thread
    static void Log(string line)
    {
        try { File.AppendAllText(LogFile, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + line + Environment.NewLine); } catch (IOException) { }
        Ui(() => { logBox.AppendText(line + Environment.NewLine); });
    }

    static void Step(int percent, string text)
    {
        Log("== " + text);
        Ui(() => { status.Text = text; bar.Value = Math.Max(0, Math.Min(100, percent)); });
    }

    static void Ui(Action a)
    {
        if (form.IsDisposed) return;
        try { form.BeginInvoke(a); } catch (InvalidOperationException) { }
    }

    static void Finish(bool ok, string text)
    {
        Log(ok ? "Done." : "Stopped: " + text);
        failed = !ok;
        if (auto) { Ui(() => form.Close()); return; }
        Ui(() =>
        {
            status.Text = text;
            status.ForeColor = ok ? Color.FromArgb(74, 222, 128) : Color.FromArgb(248, 113, 113);
            if (ok) bar.Value = 100;
            mainButton.Text = "Close";
            mainButton.Tag = "done";
            mainButton.Enabled = true;
        });
    }

    // ------------------------------------------------------------------ install / uninstall
    static void Run(bool uninstall)
    {
        try
        {
            if (uninstall) Uninstall(); else Install();
        }
        catch (Exception e)
        {
            Log(e.ToString());
            Finish(false, e.Message + "  (details: " + LogFile + ")");
        }
    }

    static void Install()
    {
        Step(2, "Stopping Sanad if it runs from " + root);
        StopRunning();

        Step(6, "Unpacking Sanad");
        Directory.CreateDirectory(root);
        bool firstInstall = !File.Exists(Path.Combine(App, "data", "settings.json"))
                            && !File.Exists(Path.Combine(App, "settings.json")) && !File.Exists(Path.Combine(App, "VERSION"));
        // Silent updates preserve the installed startup choice.
        if (auto && !firstInstall)
            startWithWindows = File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup), "Sanad.lnk"));
        Unpack();

        Step(14, "Getting uv (Python manager)");
        string uv = FindUv();

        Step(20, "Installing Python 3.12 and Sanad's packages (the longest step: a few GB the first time)");
        // --python 3.12: without it uv takes the newest Python on the PC (a laptop with Python 3.15 failed on
        // pyvirtualcam, which has no cp315 wheel). 3.12 is what Sanad is tested on; uv downloads it if missing.
        int code = Exec(uv, "sync --frozen --no-dev --python 3.12", Hub);
        if (code != 0) throw new Exception("uv sync failed (exit " + code + "). Check your internet connection and run Setup again.");

        if (downloadVoices)
        {
            Step(70, "Downloading Jarvis's voices (about " + VoicesMB + " MB)");
            string models = Path.Combine(App, "models");
            Directory.CreateDirectory(models);
            foreach (string[] v in Voices)
            {
                string target = Path.Combine(models, v[0]);
                if (File.Exists(target) && new FileInfo(target).Length > 0) { Log(v[0] + ": already here"); continue; }
                Download(v[1], target);
            }
        }
        else Log("Jarvis's voices skipped. Download them later in Home -> Setup.");
        string python = Path.Combine(Hub, ".venv", "Scripts", "python.exe");
        Exec(python, "-c \"import openwakeword.utils as u; u.download_models(['hey_jarvis'])\"", Hub);

        Step(82, "Android platform-tools (adb, to talk to the desk phone)");
        string sdk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Android", "Sdk");
        if (File.Exists(Path.Combine(sdk, "platform-tools", "adb.exe"))) Log("adb: already installed");
        else
        {
            string zip = Path.Combine(Path.GetTempPath(), "sanad-platform-tools.zip");
            Download(AdbUrl, zip);
            Directory.CreateDirectory(sdk);
            ZipFile.ExtractToDirectory(zip, sdk);
            File.Delete(zip);
        }

        Step(86, "ffmpeg (sound and video tools for the adhan, webcam and previews)");
        string ffDir = Path.Combine(root, "tools", "ffmpeg");
        if (OnPath("ffmpeg.exe") != null || File.Exists(Path.Combine(ffDir, "ffmpeg.exe"))) Log("ffmpeg: already here");
        else
        {
            try
            {
                string zip = Path.Combine(Path.GetTempPath(), "sanad-ffmpeg.zip");
                Download(FfmpegUrl, zip);
                Directory.CreateDirectory(ffDir);
                using (ZipArchive a = ZipFile.OpenRead(zip))
                    foreach (ZipArchiveEntry e in a.Entries)
                        if (e.FullName.Contains("/bin/") && (e.Name == "ffmpeg.exe" || e.Name == "ffprobe.exe"))
                            e.ExtractToFile(Path.Combine(ffDir, e.Name), true);
                File.Delete(zip);
            }
            catch (Exception e) { Log("ffmpeg skipped (Sanad -> Setup can get it later): " + e.Message); }
        }

        Step(88, "Microsoft Edge WebView2 (draws the Sanad window)");
        if (HasWebView2()) Log("WebView2: already installed");
        else
        {
            try
            {
                string boot = Path.Combine(Path.GetTempPath(), "MicrosoftEdgeWebview2Setup.exe");
                Download(WebView2Url, boot);
                int wv = Exec(boot, "/silent /install", Path.GetTempPath());
                Log(wv == 0 ? "WebView2: installed" : "WebView2 setup exit " + wv);
                try { File.Delete(boot); } catch (IOException) { }
            }
            catch (Exception e) { Log("WebView2 skipped (Sanad opens in your browser until it's installed): " + e.Message); }
        }

        if (noShortcuts) { Finish(true, "Installed (test: no shortcuts)."); return; }
        Step(90, startWithWindows ? "Shortcuts, start at login, starting the hub" : "Shortcuts (start with Windows skipped)");
        string ps = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
        code = Exec(ps, "-NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(App, "install_autostart.ps1")
            + "\" -Desktop" + (startWithWindows ? "" : " -AppOnly"), App);
        if (code != 0) Log("install_autostart.ps1 exit " + code + " (shortcuts may be missing)");
        if (!startWithWindows)
        {
            // Start this session without creating a login shortcut.
            Process.Start(new ProcessStartInfo(Path.Combine(Hub, ".venv", "Scripts", "pythonw.exe"), "\"" + Path.Combine(Hub, "main.py") + "\"")
                { UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden, WorkingDirectory = Hub });
        }

        Step(96, "Adding Sanad to Settings > Apps");
        string self = Path.Combine(root, "Sanad-Uninstall.exe");
        try { File.Copy(Application.ExecutablePath, self, true); } catch (IOException e) { Log("copy uninstaller: " + e.Message); }
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(UninstallKey))
        {
            k.SetValue("DisplayName", "Sanad");
            k.SetValue("DisplayVersion", Assembly.GetExecutingAssembly().GetName().Version.ToString(3));
            k.SetValue("Publisher", "Sanad");
            k.SetValue("InstallLocation", root);
            k.SetValue("DisplayIcon", Path.Combine(App, "web", "brand", "sanad.ico"));
            k.SetValue("UninstallString", "\"" + self + "\" --uninstall --dir=\"" + root + "\"");
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }

        string app = Path.Combine(App, "desktop", "build", "Sanad.exe");
        // a first install opens on Home -> Setup (every step, with a button each); an update just opens Sanad
        if (File.Exists(app) && !auto)
            Process.Start(new ProcessStartInfo(app, firstInstall ? "--page=setup" : "") { UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(app) });
        Finish(true, "Sanad is installed. Sanad opens on its Setup page: it walks you through the rest.");
    }

    static void Uninstall()
    {
        Step(10, "Stopping Sanad");
        StopRunning();
        Step(30, "Removing shortcuts");
        string script = Path.Combine(App, "install_autostart.ps1");
        if (File.Exists(script))
        {
            string ps = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
            Exec(ps, "-NoProfile -ExecutionPolicy Bypass -File \"" + script + "\" -Remove", App);
        }
        Step(50, "Deleting " + root);
        string self = Application.ExecutablePath;
        foreach (string dir in new[] { App, Path.Combine(root, "tools") })
        {
            if (!Directory.Exists(dir)) continue;
            try { Directory.Delete(dir, true); } catch (Exception e) { Log("could not delete " + dir + ": " + e.Message); }
        }
        Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
        // the running uninstaller can't delete itself: a hidden cmd removes it and the folder a moment later
        if (self.StartsWith(root, StringComparison.OrdinalIgnoreCase))
            Process.Start(new ProcessStartInfo("cmd.exe", "/c timeout /t 3 /nobreak >nul & rmdir /s /q \"" + root + "\"")
            { CreateNoWindow = true, UseShellExecute = false });
        Finish(true, "Sanad was removed. Python packages uv cached stay in uv's cache (uv cache clean removes them).");
    }

    // ------------------------------------------------------------------ helpers
    /// <summary>The Evergreen WebView2 runtime is installed for the machine or this user (Microsoft's documented check).</summary>
    static bool HasWebView2()
    {
        string[] keys = { @"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\" + WebView2Id, @"SOFTWARE\Microsoft\EdgeUpdate\Clients\" + WebView2Id };
        foreach (RegistryKey hive in new[] { Registry.LocalMachine, Registry.CurrentUser })
            foreach (string key in keys)
            {
                try
                {
                    using (RegistryKey k = hive.OpenSubKey(key))
                    {
                        string pv = k == null ? null : k.GetValue("pv") as string;
                        if (!string.IsNullOrEmpty(pv) && pv != "0.0.0.0") return true;
                    }
                }
                catch (Exception) { }
            }
        return false;
    }

    static void StopRunning()
    {
        string prefix = App + Path.DirectorySeparatorChar;
        foreach (Process p in Process.GetProcesses())
        {
            string path = null;
            try { path = p.MainModule.FileName; } catch (Exception) { }
            if (path == null || !path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) continue;
            Log("stopping " + Path.GetFileName(path) + " (" + p.Id + ")");
            try { p.Kill(); p.WaitForExit(5000); } catch (Exception e) { Log("  " + e.Message); }
        }
    }

    static void Unpack()
    {
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("Sanad.Payload.zip"))
        {
            if (s == null) throw new Exception("This Setup has no Sanad inside it (payload missing): download it again.");
            using (var zip = new ZipArchive(s, ZipArchiveMode.Read))
            {
                int n = 0;
                foreach (ZipArchiveEntry e in zip.Entries)
                {
                    string rel = e.FullName.Replace('/', Path.DirectorySeparatorChar);
                    string target = Path.GetFullPath(Path.Combine(root, rel));
                    if (!target.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) continue;
                    // sanad\data = the user's own state (config.DATA_DIR): an update never writes there
                    if (target.StartsWith(Path.Combine(App, "data") + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) continue;
                    if (e.FullName.EndsWith("/")) { Directory.CreateDirectory(target); continue; }
                    bool userFile = Path.GetDirectoryName(target).Equals(App, StringComparison.OrdinalIgnoreCase)
                                    && KeepFiles.Contains(Path.GetFileName(target), StringComparer.OrdinalIgnoreCase);
                    if (userFile && File.Exists(target)) { Log("kept your " + Path.GetFileName(target)); continue; }
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    e.ExtractToFile(target, true);
                    n++;
                }
                Log(n + " files unpacked");
            }
        }
    }

    static string OnPath(string exe)
    {
        foreach (string dir in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';'))
        {
            try
            {
                string c = Path.Combine(dir.Trim(), exe);
                if (dir.Trim().Length > 0 && File.Exists(c)) return c;
            }
            catch (ArgumentException) { }
        }
        return null;
    }

    static string FindUv()
    {
        string found = OnPath("uv.exe");
        if (found != null) { Log("uv: " + found); return found; }
        string tools = Path.Combine(root, "tools");
        string uv = Path.Combine(tools, "uv.exe");
        if (File.Exists(uv)) { Log("uv: " + uv); return uv; }
        Directory.CreateDirectory(tools);
        string zip = Path.Combine(tools, "uv.zip");
        Download(UvUrl, zip);
        using (ZipArchive a = ZipFile.OpenRead(zip))
            foreach (ZipArchiveEntry e in a.Entries)
                if (e.Name.Equals("uv.exe", StringComparison.OrdinalIgnoreCase) || e.Name.Equals("uvx.exe", StringComparison.OrdinalIgnoreCase))
                    e.ExtractToFile(Path.Combine(tools, e.Name), true);
        File.Delete(zip);
        if (!File.Exists(uv)) throw new Exception("Could not get uv.exe.");
        return uv;
    }

    static void Download(string url, string target)
    {
        Log("downloading " + url);
        string part = target + ".part";
        using (var wc = new WebClient())
        {
            wc.Headers.Add("User-Agent", "Sanad-Setup");
            int last = -1;
            wc.DownloadProgressChanged += (o, e) =>
            {
                if (e.ProgressPercentage / 10 == last) return;
                last = e.ProgressPercentage / 10;
                Log(string.Format("  {0}%  ({1:0.0} MB)", e.ProgressPercentage, e.BytesReceived / 1048576.0));
            };
            var done = new ManualResetEvent(false);
            Exception error = null;
            wc.DownloadFileCompleted += (o, e) => { error = e.Error; done.Set(); };
            wc.DownloadFileAsync(new Uri(url), part);
            done.WaitOne();
            if (error != null) throw new Exception("Download failed: " + url + " (" + error.Message + ")");
        }
        if (File.Exists(target)) File.Delete(target);
        File.Move(part, target);
    }

    static int Exec(string exe, string args, string cwd)
    {
        Log("> " + Path.GetFileName(exe) + " " + args);
        var psi = new ProcessStartInfo(exe, args)
        {
            WorkingDirectory = cwd, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
        };
        psi.EnvironmentVariables["UV_NO_PROGRESS"] = "1";
        using (Process p = new Process { StartInfo = psi })
        {
            p.OutputDataReceived += (o, e) => { if (e.Data != null) Log("  " + e.Data); };
            p.ErrorDataReceived += (o, e) => { if (e.Data != null) Log("  " + e.Data); };
            p.Start();
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            return p.ExitCode;
        }
    }
}
