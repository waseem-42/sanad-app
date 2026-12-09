// Sanad for Windows: the PC app's native window (WinForms + WebView2, C# 5, built by build.ps1 with .NET Framework csc).
// It shows the hub's /admin page (http://localhost:8765/admin) and nothing else:
// - one window per user session (a named mutex); a second start brings it to the front and opens the page it was asked for
//   (--page=<section>, --share), so the tray, the Start menu and the taskbar jump list can open any section
// - a branded connecting / offline screen (drawn natively, so it works even without WebView2): checks the hub, starts it
//   once if it isn't running, retries with backoff, and takes over again if the hub stops answering while the page is open
// - only http://localhost:8765 inside the window; http/https links open in the default browser; no host objects, no web
//   messages; DevTools only with --dev
// - remembers size, position, maximized and zoom per monitor layout (%LOCALAPPDATA%\Sanad), never off screen
// - dark title bar, F5/Ctrl+R reload, F11 full screen, Ctrl+0/+/- zoom, Alt+Left/Right back/forward
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Sanad")]
[assembly: AssemblyDescription("Sanad for Windows")]
[assembly: AssemblyProduct("Sanad")]
[assembly: AssemblyCompany("Sanad")]
[assembly: AssemblyCopyright("Sanad")]
[assembly: AssemblyVersion("1.1.0.0")]
[assembly: AssemblyFileVersion("1.1.0.0")]
[assembly: AssemblyInformationalVersion("1.1.0")]
[assembly: ComVisible(false)]

static class SanadDesktop
{
    public const string AppId = "Sanad.Desktop";

    [STAThread]
    public static void Main(string[] args)
    {
        Options options = Options.Parse(args);
        Native.UsePerMonitorDpi();
        string suffix = options.Instance.Length > 0 ? "." + options.Instance : "";
        bool first;
        using (var instance = new Mutex(true, @"Local\Sanad.Desktop.Window" + suffix, out first))
        using (var open = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Sanad.Desktop.Open" + suffix))
        using (var openShare = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\Sanad.Desktop.Share" + suffix))
        using (var request = PageRequest.Open(@"Local\Sanad.Desktop.Request" + suffix))
        {
            if (!first)
            {
                // the running window may raise itself; "share" keeps its own event so an older running build understands it
                Native.AllowSetForegroundWindow(-1);
                if (options.Page == "share") openShare.Set();
                else
                {
                    if (request != null) request.Write(options.Page);
                    open.Set();
                }
                return;
            }
            Native.SetCurrentProcessExplicitAppUserModelID(AppId);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += delegate(object sender, ThreadExceptionEventArgs e) { Log.Write("error: " + e.Exception); };
            AppDomain.CurrentDomain.UnhandledException += delegate(object sender, UnhandledExceptionEventArgs e) { Log.Write("fatal: " + e.ExceptionObject); };
            Log.Write("start " + Application.ProductVersion + (options.Dev ? " --dev" : "") + (options.Page.Length > 0 ? " --page=" + options.Page : ""));
            using (var window = new SanadWindow(options, open, openShare, request))
                Application.Run(window);
            GC.KeepAlive(instance);
        }
    }
}

/// <summary>Command line: --page=&lt;section&gt; (an /admin #hash), --share (= --page=share), --dev (DevTools),
/// --instance=&lt;name&gt; (a separate window, mutex and profile: for testing next to the real one), and with it
/// --port=&lt;n&gt; (talk to a hub on another port, e.g. one that isn't there, to see the offline screen).</summary>
sealed class Options
{
    public string Page = "";
    public bool Dev;
    public string Instance = "";
    public int Port;                                    // test only (with --instance): another hub port
    static readonly Regex PageName = new Regex("^[a-z][a-z0-9-]{0,31}$");
    static readonly Regex InstanceName = new Regex("^[A-Za-z0-9]{1,16}$");

    public static string CleanPage(string value)
    {
        if (value == null) return "";
        value = value.Trim().TrimStart('#').ToLowerInvariant();
        return PageName.IsMatch(value) ? value : "";
    }

    public static Options Parse(string[] args)
    {
        var o = new Options();
        int port = 0;
        foreach (string raw in args)
        {
            string a = raw.Trim();
            if (a == "--share") o.Page = "share";
            else if (a == "--dev") o.Dev = true;
            else if (a.StartsWith("--page=", StringComparison.OrdinalIgnoreCase)) o.Page = CleanPage(a.Substring(7));
            else if (a.StartsWith("--instance=", StringComparison.OrdinalIgnoreCase) && InstanceName.IsMatch(a.Substring(11))) o.Instance = a.Substring(11);
            else if (a.StartsWith("--port=", StringComparison.OrdinalIgnoreCase)) int.TryParse(a.Substring(7), out port);
        }
        if (o.Instance.Length > 0 && port >= 1024 && port <= 65535) o.Port = port;
        return o;
    }
}

/// <summary>A tiny shared memory slot: a second start writes the page it wants, then signals the Open event.</summary>
sealed class PageRequest : IDisposable
{
    const int Size = 128;
    readonly MemoryMappedFile file;
    PageRequest(MemoryMappedFile file) { this.file = file; }

    public static PageRequest Open(string name)
    {
        try { return new PageRequest(MemoryMappedFile.CreateOrOpen(name, Size)); }
        catch (Exception e) { Log.Write("page request slot: " + e.Message); return null; }
    }

    public void Write(string page)
    {
        byte[] bytes = Encoding.ASCII.GetBytes(Options.CleanPage(page));
        using (var view = file.CreateViewAccessor(0, Size))
        {
            view.WriteArray(1, bytes, 0, Math.Min(bytes.Length, Size - 1));
            view.Write(0, (byte)Math.Min(bytes.Length, Size - 1));
        }
    }

    public string Take()
    {
        using (var view = file.CreateViewAccessor(0, Size))
        {
            int n = view.ReadByte(0);
            if (n <= 0 || n >= Size) return "";
            var bytes = new byte[n];
            view.ReadArray(1, bytes, 0, n);
            view.Write(0, (byte)0);
            return Options.CleanPage(Encoding.ASCII.GetString(bytes));
        }
    }

    public void Dispose() { file.Dispose(); }
}

enum ScreenAction { Retry, StartHub, OpenLogs, GetRuntime, OpenBrowser }

sealed class Choice
{
    public readonly ScreenAction Action;
    public readonly string Label;
    public readonly bool Enabled;
    public Choice(ScreenAction action, string label, bool enabled) { Action = action; Label = label; Enabled = enabled; }
    public Choice(ScreenAction action, string label) : this(action, label, true) { }
}

sealed class SanadWindow : Form
{
    static string Origin = "http://localhost:8765";
    static string PingUrl = "http://127.0.0.1:8765/api/ping";    // 127.0.0.1: "localhost" may try ::1 first and stall
    const int LostAfter = 5;                                       // health checks (5 s apart) that fail before the offline screen
    static readonly int[] Backoff = { 1, 2, 3, 5, 8, 10 };
    static readonly double[] Zooms = { 0.5, 0.67, 0.75, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5 };

    readonly Options options;
    readonly EventWaitHandle openEvent, shareEvent;
    readonly PageRequest request;
    readonly StatusScreen screen = new StatusScreen();
    readonly WindowStore store;
    readonly System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
    readonly List<RegisteredWaitHandle> waits = new List<RegisteredWaitHandle>();
    readonly Queue<DateTime> crashes = new Queue<DateTime>();
    WebView2 web;
    CoreWebView2Environment environment;
    string destination;
    bool pageShown, checking, closing, runtimeMissing, lostWhileOpen, autoStarted, initializing;
    int failures, nextCheckIn, ticks, initFailures, initRetryIn;
    DateTime loadingSince = DateTime.MinValue;       // a page load that never finishes is treated as a hub that isn't answering
    DateTime hubCheckedAt = DateTime.MinValue;
    bool hubCheckResult;
    const int LoadTimeout = 25;
    DateTime offlineSince = DateTime.MinValue;
    Process hubProcess;
    DateTime hubStartedAt = DateTime.MinValue;
    string note = "";
    bool fullScreen;
    FormWindowState preFullState;
    Rectangle preFullBounds;

    public SanadWindow(Options options, EventWaitHandle openEvent, EventWaitHandle shareEvent, PageRequest request)
    {
        this.options = options;
        this.openEvent = openEvent;
        this.shareEvent = shareEvent;
        this.request = request;
        if (options.Port > 0)
        {
            Origin = "http://localhost:" + options.Port;
            PingUrl = "http://127.0.0.1:" + options.Port + "/api/ping";
        }
        destination = PathFor(options.Page);
        store = new WindowStore(options.Instance);
        Text = "Sanad";
        AutoScaleMode = AutoScaleMode.None;
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        BackColor = Color.Black;
        KeyPreview = true;
        PlaceWindow();
        screen.Dock = DockStyle.Fill;
        screen.Act += OnScreenAction;
        Controls.Add(screen);
        clock.Interval = 1000;
        clock.Tick += delegate { OnClock(); };
        Shown += delegate { OnFirstShown(); };
    }

    static string PathFor(string page) { return "/admin" + (page.Length > 0 ? "#" + page : ""); }

    // ------------------------------------------------------------------ window placement
    void PlaceWindow()
    {
        float scale = Native.SystemScale();
        Rectangle work = Screen.PrimaryScreen.WorkingArea;
        MinimumSize = new Size((int)(420 * scale), (int)(360 * scale));
        Rectangle saved;
        bool maximized;
        if (store.TryGetPlacement(out saved, out maximized))
        {
            StartPosition = FormStartPosition.Manual;
            Bounds = saved;
            if (maximized) WindowState = FormWindowState.Maximized;
        }
        else
        {
            StartPosition = FormStartPosition.CenterScreen;
            Size = new Size(Math.Min((int)(1360 * scale), work.Width * 9 / 10), Math.Min((int)(880 * scale), work.Height * 9 / 10));
        }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        Native.DarkTitleBar(Handle);
        screen.Rescale(Native.WindowScale(Handle));
    }

    protected override void WndProc(ref Message m)
    {
        base.WndProc(ref m);
        if (m.Msg == Native.WM_DPICHANGED)
        {
            var r = (Native.RECT)Marshal.PtrToStructure(m.LParam, typeof(Native.RECT));
            if (!fullScreen) Native.SetWindowPos(Handle, IntPtr.Zero, r.Left, r.Top, r.Right - r.Left, r.Bottom - r.Top, Native.SWP_NOZORDER | Native.SWP_NOACTIVATE);
            screen.Rescale(Native.WindowScale(Handle));
        }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        closing = true;
        clock.Stop();
        foreach (var w in waits) w.Unregister(null);
        waits.Clear();
        try
        {
            bool max = fullScreen ? preFullState == FormWindowState.Maximized : WindowState == FormWindowState.Maximized;
            Rectangle normal = fullScreen ? preFullBounds : (WindowState == FormWindowState.Normal ? Bounds : RestoreBounds);
            double zoom = web != null && web.CoreWebView2 != null ? web.ZoomFactor : store.Zoom;
            store.Save(normal, max, zoom);
        }
        catch (Exception error) { Log.Write("save window: " + error.Message); }
        base.OnFormClosing(e);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) { clock.Dispose(); screen.Dispose(); }
        base.Dispose(disposing);
    }

    // ------------------------------------------------------------------ start-up
    void OnFirstShown()
    {
        waits.Add(ThreadPool.RegisterWaitForSingleObject(openEvent, delegate { UiPost(delegate { BringUp(request != null ? request.Take() : ""); }); }, null, -1, false));
        waits.Add(ThreadPool.RegisterWaitForSingleObject(shareEvent, delegate { UiPost(delegate { BringUp("share"); }); }, null, -1, false));
        clock.Start();
        try { JumpList.Apply(Application.ExecutablePath); }
        catch (Exception error) { Log.Write("jump list: " + error.Message); }
        InitWebView();
    }

    void UiPost(MethodInvoker action)
    {
        if (closing || IsDisposed) return;
        try { BeginInvoke(action); } catch (InvalidOperationException) { }
    }

    async void InitWebView()
    {
        if (initializing || closing) return;
        string version = null;
        try { version = CoreWebView2Environment.GetAvailableBrowserVersionString(); }
        catch (WebView2RuntimeNotFoundException) { }
        catch (Exception error) { Log.Write("webview2 version: " + error.Message); }
        if (string.IsNullOrEmpty(version))
        {
            runtimeMissing = true;
            initRetryIn = 10;                                   // checks again every 10 s: installing it needs no restart of Sanad
            Log.Write("WebView2 runtime missing");
            screen.Show("One more piece is needed",
                "Sanad's window uses the Microsoft Edge WebView2 Runtime, which isn't installed on this PC. Install it and this window opens by itself (no need to restart Sanad). Until then, Sanad works in your browser.",
                false, new Choice(ScreenAction.GetRuntime, "Get WebView2"), new Choice(ScreenAction.OpenBrowser, "Open in browser"), null, ScreenMood.Warn);
            return;
        }
        runtimeMissing = false;
        initializing = true;
        screen.Show("Opening Sanad", "Connecting to the hub on this PC…", true, null, null, null, ScreenMood.Normal);
        try
        {
            if (environment == null)
            {
                string profile = Path.Combine(Paths.Data, options.Instance.Length > 0 ? "WebView2-" + options.Instance : "WebView2");
                environment = await CoreWebView2Environment.CreateAsync(null, profile);
            }
            if (closing) return;
            var view = new WebView2();
            view.Dock = DockStyle.Fill;
            view.DefaultBackgroundColor = Color.Black;
            view.Visible = false;
            Controls.Add(view);
            web = view;
            await view.EnsureCoreWebView2Async(environment);
            if (closing || view != web) return;
            Configure(view);
            await view.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(AppFeelScript);
            if (closing || view != web) return;
            initializing = false;
            initFailures = 0;
            initRetryIn = 0;
            Connect();
        }
        catch (Exception error)
        {
            initializing = false;
            Log.Write("webview2 init: " + error);
            environment = null;
            if (closing) return;
            initFailures++;
            initRetryIn = Math.Min(60, 5 * initFailures);       // tries again by itself: 5 s, 10 s ... capped at a minute
            screen.Show("Sanad couldn't open its window", "Windows' web view didn't start (" + Short(error.Message) + "). Trying again in a moment, or use Sanad in your browser.",
                false, new Choice(ScreenAction.Retry, "Try again"), new Choice(ScreenAction.OpenBrowser, "Open in browser"), null, ScreenMood.Bad);
        }
    }

    void Configure(WebView2 view)
    {
        CoreWebView2 core = view.CoreWebView2;
        CoreWebView2Settings s = core.Settings;
        s.AreHostObjectsAllowed = false;
        s.IsWebMessageEnabled = false;
        s.AreDevToolsEnabled = options.Dev;
        s.IsStatusBarEnabled = false;
        s.IsBuiltInErrorPageEnabled = false;      // no Chromium error page flashing before our own screen
        s.IsGeneralAutofillEnabled = false;
        s.IsPasswordAutosaveEnabled = false;
        s.IsSwipeNavigationEnabled = false;
        s.IsZoomControlEnabled = true;
        s.AreBrowserAcceleratorKeysEnabled = false;   // no Ctrl+P print, Ctrl+F find, Ctrl+S save...: F5, F11, zoom, Alt+arrows are ours (ProcessCmdKey)
        TrimContextMenu(core, options.Dev);
        core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e)
        {
            if (IsLocal(e.Uri)) return;
            e.Cancel = true;
            if (e.IsUserInitiated) OpenExternal(e.Uri);
        };
        core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            // no pop-up windows: links that ask for a new window open in the default browser (local ones too, so the app
            // never leaves /admin for a picture or a file). A Drive page (Files -> Drive links -> Open) opens in its own
            // Sanad window instead (2026-12-04, user: "it has to be in the same app").
            e.Handled = true;
            if (!e.IsUserInitiated) return;
            if (DriveWindow.IsDriveLink(e.Uri))
            {
                try { new DriveWindow(core.Environment, e.Uri, Icon).Show(); return; }
                catch (Exception error) { Log.Write("drive window: " + error.Message); }
            }
            OpenExternal(e.Uri);
        };
        core.NavigationCompleted += delegate(object sender, CoreWebView2NavigationCompletedEventArgs e) { OnNavigated(e); };
        core.SourceChanged += delegate
        {
            Uri uri;
            if (Uri.TryCreate(core.Source, UriKind.Absolute, out uri) && IsLocal(core.Source) && uri.AbsolutePath == "/admin")
                destination = uri.PathAndQuery + uri.Fragment;
        };
        core.DocumentTitleChanged += delegate
        {
            string title = core.DocumentTitle;
            Text = string.IsNullOrWhiteSpace(title) || title.StartsWith("http", StringComparison.OrdinalIgnoreCase) || title.StartsWith("localhost", StringComparison.OrdinalIgnoreCase) ? "Sanad" : title;
        };
        core.ContainsFullScreenElementChanged += delegate { SetFullScreen(core.ContainsFullScreenElement); };
        core.ProcessFailed += delegate(object sender, CoreWebView2ProcessFailedEventArgs e) { UiPost(delegate { OnProcessFailed(e.ProcessFailedKind); }); };
        view.ZoomFactor = store.Zoom;
        view.ZoomFactorChanged += delegate { store.Zoom = view.ZoomFactor; };
    }

    // ------------------------------------------------------------------ the hub: connect, watch, start
    async void Connect()
    {
        if (checking || closing || web == null || web.CoreWebView2 == null) return;
        checking = true;
        bool ok;
        try { ok = await Ping(); }
        catch (Exception) { ok = false; }
        finally { checking = false; }
        if (closing || web == null || web.CoreWebView2 == null || pageShown) return;
        if (ok)
        {
            loadingSince = DateTime.Now;
            screen.Show(lostWhileOpen ? "The hub is back" : "Opening Sanad", "Loading the app…", true, null, null, null, ScreenMood.Normal);
            // the same URL with a #hash would be a same-page jump with no load (and no NavigationCompleted): reload it
            try
            {
                string target = Origin + destination;
                if (string.Equals(web.CoreWebView2.Source, target, StringComparison.Ordinal)) web.CoreWebView2.Reload();
                else web.CoreWebView2.Navigate(target);
            }
            catch (Exception error) { Log.Write("navigate: " + error.Message); loadingSince = DateTime.MinValue; Offline(); }
            return;
        }
        Offline();
    }

    void Offline()
    {
        loadingSince = DateTime.MinValue;
        failures++;
        if (offlineSince == DateTime.MinValue) { offlineSince = DateTime.Now; Log.Write("hub not answering"); }
        if (!autoStarted && !lostWhileOpen && HubExe() != null && !HubStarting())
        {
            autoStarted = true;     // once per window: a hub that crashes over and over shouldn't be restarted forever
            StartHub(false);
        }
        nextCheckIn = HubStarting() ? 2 : Backoff[Math.Min(failures - 1, Backoff.Length - 1)];
        ShowOffline();
    }

    void ShowOffline()
    {
        if (pageShown || runtimeMissing) return;
        bool starting = HubStarting();
        bool stuck = starting && (DateTime.Now - offlineSince).TotalSeconds > 90 && (DateTime.Now - hubStartedAt).TotalSeconds > 90;
        string exe = HubExe();
        string again = checking ? "Checking now…" : "Trying again in " + nextCheckIn + " s.";
        string title, detail;
        ScreenMood mood = ScreenMood.Normal;
        if (stuck)
        {
            title = "The hub isn't answering";
            detail = "It's running but hasn't answered for a while. Restart it from the Sanad icon in the taskbar tray, or look at the logs. " + again;
            mood = ScreenMood.Warn;
        }
        else if (starting)
        {
            title = lostWhileOpen ? "The hub is restarting" : "Starting the Sanad hub";
            detail = "This can take up to a minute after Windows starts. Sanad opens by itself when it's ready.";
        }
        else
        {
            title = lostWhileOpen ? "Lost connection to the hub" : "Can't reach the Sanad hub";
            detail = (lostWhileOpen ? "The hub stopped answering. " : "The hub isn't running on this PC. ") + again
                + (exe == null ? " Start it from its Startup shortcut and Sanad reconnects by itself." : "");
            mood = ScreenMood.Warn;
        }
        if (note.Length > 0) detail = note + " " + detail;
        screen.Show(title, detail, true, new Choice(ScreenAction.Retry, "Try again"),
            new Choice(ScreenAction.StartHub, starting ? "Hub is starting…" : "Start the hub", exe != null && !starting),
            new Choice(ScreenAction.OpenLogs, "Open the logs folder", Directory.Exists(Paths.Logs)), mood);
    }

    void OnClock()
    {
        if (closing || initializing) return;
        ticks++;
        if (runtimeMissing || web == null || web.CoreWebView2 == null)
        {
            // no window yet (WebView2 missing, or it failed to start): look again by itself, never in a tight loop
            if (initRetryIn > 0 && --initRetryIn == 0) OnScreenAction(ScreenAction.Retry);
            return;
        }
        if (!pageShown && loadingSince != DateTime.MinValue && (DateTime.Now - loadingSince).TotalSeconds > LoadTimeout)
        {
            Log.Write("page load timed out");
            try { web.CoreWebView2.Stop(); } catch (Exception) { }
            Offline();                                      // shows the offline screen and retries with backoff
            return;
        }
        if (pageShown)
        {
            if (ticks % 5 == 0) HealthCheck();
            return;
        }
        if (checking || nextCheckIn <= 0) return;
        nextCheckIn--;
        if (nextCheckIn == 0) Connect();
        else ShowOffline();
    }

    async void HealthCheck()
    {
        if (checking) return;
        checking = true;
        bool ok;
        try { ok = await Ping(); }
        catch (Exception) { ok = false; }
        finally { checking = false; }
        if (closing || !pageShown) return;
        if (ok) { failures = 0; return; }
        if (++failures < LostAfter) return;
        Log.Write("hub lost while the page was open");
        pageShown = false;
        lostWhileOpen = true;
        failures = 0;
        offlineSince = DateTime.Now;
        ShowScreen();
        nextCheckIn = 1;
        ShowOffline();
    }

    static Task<bool> Ping()
    {
        return Task.Run(delegate
        {
            try
            {
                var r = (HttpWebRequest)WebRequest.Create(PingUrl);
                r.Proxy = null;
                r.Timeout = 2500;
                r.ReadWriteTimeout = 2500;
                r.KeepAlive = false;
                using (var response = (HttpWebResponse)r.GetResponse())
                    return response.StatusCode == HttpStatusCode.OK;
            }
            catch (Exception) { return false; }
        });
    }

    static string HubDir() { return Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "..", "hub")); }

    static string HubExe()
    {
        string scripts = Path.Combine(HubDir(), ".venv", "Scripts");
        string exe = Path.Combine(scripts, "Sanad.exe");
        if (File.Exists(exe)) return exe;
        exe = Path.Combine(scripts, "pythonw.exe");
        return File.Exists(exe) && File.Exists(Path.Combine(HubDir(), "main.py")) ? exe : null;
    }

    /// <summary>A hub process exists (starting, or running without answering): never start a second one.</summary>
    bool HubStarting()
    {
        // OnClock asks once a second: the process scan below is cached for 2 s
        if ((DateTime.Now - hubCheckedAt).TotalSeconds < 2) return hubCheckResult;
        hubCheckResult = HubStartingNow();
        hubCheckedAt = DateTime.Now;
        return hubCheckResult;
    }

    bool HubStartingNow()
    {
        try
        {
            if (hubProcess != null && !hubProcess.HasExited && (DateTime.Now - hubStartedAt).TotalSeconds < 180) return true;
        }
        catch (Exception) { }
        try
        {
            Mutex hub;                                  // held by every hub from main.py (2026-12-04)
            if (Mutex.TryOpenExisting(@"Local\Sanad.Hub", out hub)) { hub.Dispose(); return true; }
        }
        catch (UnauthorizedAccessException) { return true; }
        catch (Exception) { }
        string exe = HubExe();
        if (exe == null) return false;
        foreach (Process p in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(exe)))
        {
            try { if (string.Equals(p.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase)) return true; }
            catch (Exception) { }
            finally { p.Dispose(); }
        }
        return false;
    }

    void StartHub(bool manual)
    {
        note = "";
        if (HubStarting()) { if (manual) note = "The hub is already starting."; return; }
        string exe = HubExe();
        if (exe == null) { note = "The hub isn't installed next to this app."; return; }
        try
        {
            string hub = HubDir();
            hubProcess = Process.Start(new ProcessStartInfo(exe, "\"" + Path.Combine(hub, "main.py") + "\" --wait-port")
            { WorkingDirectory = hub, UseShellExecute = false, CreateNoWindow = true });
            hubStartedAt = DateTime.Now;
            hubCheckedAt = DateTime.MinValue;
            Log.Write("started the hub (" + (manual ? "button" : "automatic") + ")");
        }
        catch (Exception error)
        {
            Log.Write("start hub: " + error.Message);
            note = "Couldn't start the hub (" + Short(error.Message) + ").";
        }
    }

    // ------------------------------------------------------------------ the page
    void OnNavigated(CoreWebView2NavigationCompletedEventArgs e)
    {
        loadingSince = DateTime.MinValue;
        if (e.IsSuccess)
        {
            if (lostWhileOpen || offlineSince != DateTime.MinValue) Log.Write("hub connected");
            pageShown = true;
            failures = 0;
            lostWhileOpen = false;
            offlineSince = DateTime.MinValue;
            note = "";
            web.Visible = true;
            web.BringToFront();
            // focus the page "programmatically" BEFORE hiding the screen: hiding a focused button makes WinForms tab
            // to the next control, and WebView2 then focuses the page's first link (a focus ring on Home)
            if (ContainsFocus || Form.ActiveForm == this) web.Focus();
            screen.Hide();
            return;
        }
        if (e.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
        Log.Write("page failed: " + e.WebErrorStatus + (e.HttpStatusCode > 0 ? " HTTP " + e.HttpStatusCode : ""));
        if (pageShown) lostWhileOpen = true;
        pageShown = false;
        ShowScreen();
        if (e.HttpStatusCode >= 400)
            note = "The hub answered with an error (HTTP " + e.HttpStatusCode + ").";
        Offline();
    }

    void ShowScreen()
    {
        if (web != null) web.Visible = false;
        screen.Visible = true;
        screen.BringToFront();
    }

    void OnProcessFailed(CoreWebView2ProcessFailedKind kind)
    {
        if (closing) return;
        Log.Write("webview2 process failed: " + kind);
        if (kind == CoreWebView2ProcessFailedKind.BrowserProcessExited)
        {
            RecreateWebView("The window's browser stopped", "Starting it again…");
            return;
        }
        if (kind != CoreWebView2ProcessFailedKind.RenderProcessExited && kind != CoreWebView2ProcessFailedKind.RenderProcessUnresponsive) return;
        crashes.Enqueue(DateTime.Now);
        while (crashes.Count > 0 && (DateTime.Now - crashes.Peek()).TotalMinutes > 2) crashes.Dequeue();
        pageShown = false;
        ShowScreen();
        if (crashes.Count >= 3)
        {
            screen.Show("The page keeps stopping", "Sanad's page stopped working " + crashes.Count + " times in two minutes. Try again, or look at the logs.",
                false, new Choice(ScreenAction.Retry, "Try again"), new Choice(ScreenAction.OpenBrowser, "Open in browser"),
                new Choice(ScreenAction.OpenLogs, "Open the logs folder", Directory.Exists(Paths.Logs)), ScreenMood.Bad);
            return;
        }
        screen.Show("The page stopped working", "Reloading it…", true, null, null, null, ScreenMood.Normal);
        Connect();
    }

    void RecreateWebView(string title, string detail)
    {
        pageShown = false;
        ShowScreen();
        screen.Show(title, detail, true, null, null, null, ScreenMood.Normal);
        WebView2 old = web;
        web = null;
        environment = null;
        initializing = false;
        if (old != null)
        {
            Controls.Remove(old);
            try { old.Dispose(); } catch (Exception) { }
        }
        InitWebView();
    }

    void OnScreenAction(ScreenAction action)
    {
        switch (action)
        {
            case ScreenAction.Retry:
                note = "";
                initRetryIn = 0;
                if (runtimeMissing || web == null || web.CoreWebView2 == null) { if (web != null) RecreateWebView("Opening Sanad", "Starting the window…"); else InitWebView(); return; }
                crashes.Clear();
                nextCheckIn = 0;
                screen.Show("Opening Sanad", "Checking the hub…", true, null, null, null, ScreenMood.Normal);
                Connect();
                break;
            case ScreenAction.StartHub:
                StartHub(true);
                nextCheckIn = 2;
                ShowOffline();
                break;
            case ScreenAction.OpenLogs:
                if (Directory.Exists(Paths.Logs))
                    try { Process.Start(new ProcessStartInfo(Paths.Logs) { UseShellExecute = true }); } catch (Exception) { }
                break;
            case ScreenAction.GetRuntime:
                OpenExternal("https://developer.microsoft.com/microsoft-edge/webview2/");
                break;
            case ScreenAction.OpenBrowser:
                OpenExternal(Origin + destination);
                break;
        }
    }

    void BringUp(string page)
    {
        page = Options.CleanPage(page);
        if (page.Length > 0)
        {
            destination = PathFor(page);
            if (pageShown && web != null && web.CoreWebView2 != null)
            {
                // a same-page hash change: /admin's hashchange handler opens the section (page is [a-z0-9-] only)
                try { web.CoreWebView2.ExecuteScriptAsync("location.hash = '#" + page + "';"); }
                catch (Exception error) { Log.Write("open page: " + error.Message); }
            }
        }
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        if (!Visible) Show();
        Activate();
        Native.SetForegroundWindow(Handle);
    }

    // ------------------------------------------------------------------ keys, zoom, full screen
    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        Keys key = keyData & Keys.KeyCode;
        bool ctrl = (keyData & Keys.Control) != 0, alt = (keyData & Keys.Alt) != 0, shift = (keyData & Keys.Shift) != 0;
        bool ready = web != null && web.CoreWebView2 != null;
        if (key == Keys.F11 && !ctrl && !alt) { SetFullScreen(!fullScreen); return true; }
        if ((key == Keys.F5 && !alt) || (ctrl && !alt && key == Keys.R))
        {
            if (pageShown && ready) web.Reload();
            else OnScreenAction(ScreenAction.Retry);
            return true;
        }
        if (ready && ctrl && !alt && !shift)
        {
            if (key == Keys.D0 || key == Keys.NumPad0) { web.ZoomFactor = 1.0; return true; }
            if (key == Keys.Oemplus || key == Keys.Add) { web.ZoomFactor = StepZoom(web.ZoomFactor, 1); return true; }
            if (key == Keys.OemMinus || key == Keys.Subtract) { web.ZoomFactor = StepZoom(web.ZoomFactor, -1); return true; }
        }
        if (ready && alt && !ctrl && key == Keys.Left) { if (web.CanGoBack) web.GoBack(); return true; }
        if (ready && alt && !ctrl && key == Keys.Right) { if (web.CanGoForward) web.GoForward(); return true; }
        if (key == Keys.F12 || (ctrl && shift && (key == Keys.I || key == Keys.J)))
        {
            if (options.Dev && ready) web.CoreWebView2.OpenDevToolsWindow();
            return true;                                // swallowed without --dev
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }

    static double StepZoom(double current, int direction)
    {
        if (direction > 0) { foreach (double z in Zooms) if (z > current + 0.01) return z; return Zooms[Zooms.Length - 1]; }
        for (int i = Zooms.Length - 1; i >= 0; i--) if (Zooms[i] < current - 0.01) return Zooms[i];
        return Zooms[0];
    }

    void SetFullScreen(bool on)
    {
        if (on == fullScreen) return;
        if (on)
        {
            preFullState = WindowState;
            preFullBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            fullScreen = true;
            FormBorderStyle = FormBorderStyle.None;
            WindowState = FormWindowState.Normal;
            Bounds = Screen.FromHandle(Handle).Bounds;
        }
        else
        {
            fullScreen = false;
            FormBorderStyle = FormBorderStyle.Sizable;
            Bounds = preFullBounds;
            WindowState = preFullState == FormWindowState.Minimized ? FormWindowState.Normal : preFullState;
            Native.DarkTitleBar(Handle);
        }
    }

    // ------------------------------------------------------------------ links
    static bool IsLocal(string value)
    {
        Uri uri;
        return Uri.TryCreate(value, UriKind.Absolute, out uri) && uri.GetLeftPart(UriPartial.Authority) == Origin;
    }

    internal static void OpenExternal(string value)
    {
        Uri uri;
        if (Uri.TryCreate(value, UriKind.Absolute, out uri) && (uri.Scheme == Uri.UriSchemeHttps || uri.Scheme == Uri.UriSchemeHttp))
            try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
            catch (Exception error) { Log.Write("open link: " + error.Message); }
    }

    // Edge's browser items, never shown in Sanad's windows (2026-12-09, user: "why this here in the app" and "i want it a
    // real app not an webpage"). The menu only appears in a text box or on selected text, like a desktop app: Cut / Copy /
    // Paste / Select all, undo, emoji, spelling. A block list, not an allow list, so spelling suggestions (named per word)
    // keep working.
    static readonly HashSet<string> BrowserMenuItems = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "back", "forward", "reload", "stop", "saveAs", "print", "moreTools", "share", "webCapture", "screenshot",
        "createQrCode", "sendTabToDevices", "addToCollections", "readAloud", "translate", "openLinkInNewWindow",
        "openLinkInNewTab", "saveLinkAs", "saveImageAs", "openImageInNewWindow", "openImageInNewTab", "saveMediaAs",
        "searchWeb", "visualSearch", "copyLinkToHighlight", "copyLinkLocation", "copyImage", "copyImageLocation",
        "copyVideoLocation", "copyAudioLocation", "loop", "showAllControls", "pictureInPicture", "inspectElement" };

    // App feel, not a web page (2026-12-09, user: "i want it a real app not an webpage"), injected into every page of both
    // windows: labels, buttons and headings can't be highlighted by dragging the mouse, and links and pictures can't be
    // dragged out of the window. Text you'd copy stays selectable: text boxes, Jarvis's chat bubbles, logs, code, and
    // anything a page marks user-select: all / .selectable. :where() keeps it at zero specificity, so a page's own rule wins.
    internal const string AppFeelScript = @"(function () {
  var css = 'html, :where(body, body *) { user-select: none; -webkit-user-select: none; }'
    + ':where(input, textarea, select, [contenteditable], [contenteditable] *, pre, pre *, code, .bubble, .bubble *,'
    + ' #tab-logs .ll, #tab-logs .ll *, .selectable, .selectable *) { user-select: text; -webkit-user-select: text; }'
    + ':where(a, img):not([draggable=true]) { -webkit-user-drag: none; }';
  function add() {
    if (document.getElementById('sanad-app-feel')) return;
    var style = document.createElement('style');
    style.id = 'sanad-app-feel';
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }
  if (document.documentElement) add(); else document.addEventListener('DOMContentLoaded', add);
})();";

    /// <summary>Right-click like a desktop app (both windows): a menu only in a text box or on selected text, with editing
    /// items only; nothing anywhere else (links, pictures, buttons, the page). --dev keeps "Inspect" everywhere.</summary>
    internal static void TrimContextMenu(CoreWebView2 core, bool dev)
    {
        core.ContextMenuRequested += delegate(object sender, CoreWebView2ContextMenuRequestedEventArgs e)
        {
            CoreWebView2ContextMenuTarget target = e.ContextMenuTarget;
            if (!dev && !target.IsEditable && !target.HasSelection) { e.Handled = true; return; }
            IList<CoreWebView2ContextMenuItem> items = e.MenuItems;
            for (int i = items.Count - 1; i >= 0; i--)
            {
                string name = items[i].Name ?? "";
                if (dev && name == "inspectElement") continue;
                if (BrowserMenuItems.Contains(name)) items.RemoveAt(i);
                else if (dev && items[i].Kind != CoreWebView2ContextMenuItemKind.Separator) Log.Write("menu item kept: " + name);
            }
            // no separator at the top, the bottom or twice in a row
            for (int i = items.Count - 1; i >= 0; i--)
            {
                bool separator = items[i].Kind == CoreWebView2ContextMenuItemKind.Separator;
                if (separator && (i == 0 || i == items.Count - 1 || items[i - 1].Kind == CoreWebView2ContextMenuItemKind.Separator))
                    items.RemoveAt(i);
            }
            if (items.Count == 0) e.Handled = true;   // nothing useful here (a right-click on plain page): no menu at all
        };
    }

    static string Short(string text)
    {
        text = (text ?? "").Replace("\r", " ").Replace("\n", " ").Trim().TrimEnd('.');
        return text.Length > 120 ? text.Substring(0, 117) + "…" : text;
    }
}

/// <summary>A Drive page (a /d/ or /u/ link) in its own Sanad window (2026-12-04, user: "it has to be in the same app";
/// /admin -> Files -> Drive links -> Open used to go to the default browser). Same WebView2 profile and hardening as the
/// main window. It stays on that link's origin: other sites go to the default browser. Uploads (file dialogs),
/// downloads (WebView2's own download bar, to Downloads) and video full screen work as in a browser.</summary>
sealed class DriveWindow : Form
{
    readonly WebView2 view = new WebView2();
    readonly CoreWebView2Environment env;
    readonly string start;
    string origin;
    bool full;
    FormWindowState preState;
    Rectangle preBounds;

    public static bool IsDriveLink(string value)
    {
        Uri u;
        if (!Uri.TryCreate(value, UriKind.Absolute, out u)) return false;
        return (u.Scheme == Uri.UriSchemeHttp || u.Scheme == Uri.UriSchemeHttps) && u.UserInfo.Length == 0
            && (u.AbsolutePath.StartsWith("/d/", StringComparison.Ordinal) || u.AbsolutePath.StartsWith("/u/", StringComparison.Ordinal));
    }

    static string OriginOf(string value)
    {
        Uri u;
        return Uri.TryCreate(value, UriKind.Absolute, out u) ? u.GetLeftPart(UriPartial.Authority) : "";
    }

    public DriveWindow(CoreWebView2Environment environment, string url, Icon icon)
    {
        env = environment;
        start = url;
        origin = OriginOf(url);
        Text = "Drive · Sanad";
        if (icon != null) Icon = icon;
        BackColor = Color.Black;
        StartPosition = FormStartPosition.Manual;
        Rectangle area = Screen.FromPoint(Cursor.Position).WorkingArea;
        Size size = new Size(Math.Min(area.Width, Math.Max(900, area.Width * 3 / 4)), Math.Min(area.Height, Math.Max(640, area.Height * 17 / 20)));
        Bounds = new Rectangle(area.Left + (area.Width - size.Width) / 2, area.Top + (area.Height - size.Height) / 2, size.Width, size.Height);
        view.Dock = DockStyle.Fill;
        view.DefaultBackgroundColor = Color.Black;
        Controls.Add(view);
        HandleCreated += delegate { Native.DarkTitleBar(Handle); };
        Shown += delegate { Open(); };
        FormClosed += delegate { view.Dispose(); };
    }

    // browser keys are off in this window too (2026-12-09): F5 / Ctrl+R reload and Alt+arrows stay, handled here
    protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
    {
        Keys key = keyData & Keys.KeyCode;
        bool ctrl = (keyData & Keys.Control) != 0, alt = (keyData & Keys.Alt) != 0;
        if (view.CoreWebView2 != null)
        {
            if ((key == Keys.F5 && !alt) || (ctrl && !alt && key == Keys.R)) { view.Reload(); return true; }
            if (alt && !ctrl && key == Keys.Left) { if (view.CanGoBack) view.GoBack(); return true; }
            if (alt && !ctrl && key == Keys.Right) { if (view.CanGoForward) view.GoForward(); return true; }
        }
        return base.ProcessCmdKey(ref msg, keyData);
    }

    async void Open()
    {
        try
        {
            await view.EnsureCoreWebView2Async(env);
            if (IsDisposed) return;
            CoreWebView2 core = view.CoreWebView2;
            CoreWebView2Settings s = core.Settings;
            s.AreHostObjectsAllowed = false;
            s.IsWebMessageEnabled = false;
            s.AreDevToolsEnabled = false;
            s.IsStatusBarEnabled = false;
            s.IsGeneralAutofillEnabled = false;
            s.IsPasswordAutosaveEnabled = false;
            s.IsSwipeNavigationEnabled = false;
            s.AreBrowserAcceleratorKeysEnabled = false;
            SanadWindow.TrimContextMenu(core, false);
            await core.AddScriptToExecuteOnDocumentCreatedAsync(SanadWindow.AppFeelScript);
            if (IsDisposed) return;
            core.NavigationStarting += delegate(object sender, CoreWebView2NavigationStartingEventArgs e)
            {
                if (OriginOf(e.Uri) == origin) return;
                // the share server may send a visitor from outside to its https address: still Drive, stay here
                if (e.IsRedirected && IsDriveLink(e.Uri)) { origin = OriginOf(e.Uri); return; }
                e.Cancel = true;
                if (e.IsUserInitiated) SanadWindow.OpenExternal(e.Uri);
            };
            core.NewWindowRequested += delegate(object sender, CoreWebView2NewWindowRequestedEventArgs e)
            {
                e.Handled = true;
                if (!e.IsUserInitiated) return;
                if (OriginOf(e.Uri) == origin) core.Navigate(e.Uri); else SanadWindow.OpenExternal(e.Uri);
            };
            core.DocumentTitleChanged += delegate
            {
                string title = core.DocumentTitle;
                Text = string.IsNullOrWhiteSpace(title) || title.StartsWith("http", StringComparison.OrdinalIgnoreCase) ? "Drive · Sanad" : title + " · Sanad";
            };
            core.ContainsFullScreenElementChanged += delegate { FullScreen(core.ContainsFullScreenElement); };
            core.Navigate(start);
        }
        catch (Exception error)
        {
            Log.Write("drive window: " + error.Message);
            SanadWindow.OpenExternal(start);
            Close();
        }
    }

    void FullScreen(bool on)
    {
        if (on == full) return;
        full = on;
        if (on)
        {
            preState = WindowState;
            preBounds = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
            FormBorderStyle = FormBorderStyle.None;
            WindowState = FormWindowState.Normal;
            Bounds = Screen.FromHandle(Handle).Bounds;
        }
        else
        {
            FormBorderStyle = FormBorderStyle.Sizable;
            Bounds = preBounds;
            WindowState = preState == FormWindowState.Minimized ? FormWindowState.Normal : preState;
            Native.DarkTitleBar(Handle);
        }
    }
}

enum ScreenMood { Normal, Warn, Bad }

/// <summary>The connecting / offline screen: Sanad's cloud on true black, a title, a plain-English line and up to
/// three actions. Drawn natively (works without WebView2), double buffered, scaled for the monitor's DPI.</summary>
sealed class StatusScreen : Control
{
    public event Action<ScreenAction> Act;
    static readonly Color Text1 = Color.FromArgb(233, 235, 241), Muted = Color.FromArgb(164, 169, 182), Dim = Color.FromArgb(133, 139, 155);
    static readonly Color Accent = Color.FromArgb(76, 154, 255);
    readonly PillButton primary = new PillButton(PillStyle.Primary), secondary = new PillButton(PillStyle.Secondary), link = new PillButton(PillStyle.Link);
    readonly System.Windows.Forms.Timer anim = new System.Windows.Forms.Timer();
    readonly Bitmap cloud;
    Choice cPrimary, cSecondary, cLink;
    string title = "", detail = "";
    bool busy;
    ScreenMood mood;
    float scale = 1, phase;
    Font titleFont, detailFont, smallFont, buttonFont;
    Rectangle cloudRect, titleRect, detailRect;

    public StatusScreen()
    {
        SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint | ControlStyles.ResizeRedraw, true);
        SetStyle(ControlStyles.Selectable, false);      // its buttons take focus, the screen itself never does
        TabStop = false;
        BackColor = Color.Black;
        AccessibleRole = AccessibleRole.Pane;
        cloud = LoadCloud();
        foreach (PillButton b in new[] { primary, secondary, link })
        {
            PillButton button = b;
            button.Visible = false;
            button.Click += delegate
            {
                Choice c = button == primary ? cPrimary : button == secondary ? cSecondary : cLink;
                if (c != null && c.Enabled && Act != null) Act(c.Action);
            };
            Controls.Add(button);
        }
        anim.Interval = 33;
        anim.Tick += delegate
        {
            phase += 0.11f;
            if (phase > Math.PI * 2) phase -= (float)(Math.PI * 2);
            Invalidate(Rectangle.Inflate(cloudRect, 0, (int)(8 * scale)));    // the halo is still: only the cloud moves
        };
        Rescale(1);
    }

    static Bitmap LoadCloud()
    {
        try
        {
            using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("Sanad.Cloud.png"))
            {
                if (s == null) return null;
                using (var image = Image.FromStream(s))
                {
                    var crop = new Bitmap(236, 236);
                    using (Graphics g = Graphics.FromImage(crop))
                    {
                        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                        g.DrawImage(image, new Rectangle(0, 0, 236, 236), new Rectangle(105, 104, 236, 236), GraphicsUnit.Pixel);
                    }
                    return crop;
                }
            }
        }
        catch (Exception) { return null; }
    }

    public void Rescale(float s)
    {
        if (s <= 0) s = 1;
        scale = s;
        string family = Installed("Segoe UI Variable Display") ? "Segoe UI Variable Display" : "Segoe UI";
        string textFamily = Installed("Segoe UI Variable Text") ? "Segoe UI Variable Text" : "Segoe UI";
        Replace(ref titleFont, new Font(family, 26 * s, FontStyle.Bold, GraphicsUnit.Pixel));
        Replace(ref detailFont, new Font(textFamily, 15 * s, FontStyle.Regular, GraphicsUnit.Pixel));
        Replace(ref smallFont, new Font(textFamily, 12 * s, FontStyle.Regular, GraphicsUnit.Pixel));
        Replace(ref buttonFont, new Font(textFamily, 14 * s, FontStyle.Bold, GraphicsUnit.Pixel));
        foreach (PillButton b in new[] { primary, secondary, link }) { b.Scale1 = s; b.Font = buttonFont; }
        DoLayout();
        Invalidate();
    }

    static void Replace(ref Font field, Font value) { Font old = field; field = value; if (old != null) old.Dispose(); }

    static HashSet<string> fonts;
    static bool Installed(string family)
    {
        if (fonts == null)
        {
            fonts = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            using (var collection = new System.Drawing.Text.InstalledFontCollection())
                foreach (FontFamily f in collection.Families) fonts.Add(f.Name);
        }
        return fonts.Contains(family);
    }

    public void Show(string title, string detail, bool busy, Choice primaryChoice, Choice secondaryChoice, Choice linkChoice, ScreenMood mood)
    {
        bool focused = ContainsFocus;
        this.title = title ?? "";
        this.detail = detail ?? "";
        this.busy = busy;
        this.mood = mood;
        cPrimary = primaryChoice; cSecondary = secondaryChoice; cLink = linkChoice;
        Apply(primary, primaryChoice);
        Apply(secondary, secondaryChoice);
        Apply(link, linkChoice);
        Text = this.title;
        AccessibleName = this.title;
        AccessibleDescription = this.detail;
        Visible = true;
        anim.Enabled = busy && Visible;
        DoLayout();
        Invalidate();
        Form form = FindForm();
        if ((focused || (form != null && form.ContainsFocus)) && cPrimary != null && cPrimary.Enabled && !secondary.Focused && !link.Focused) primary.Focus();
    }

    static void Apply(PillButton button, Choice choice)
    {
        button.Visible = choice != null;
        if (choice == null) return;
        if (button.Text != choice.Label) button.Text = choice.Label;
        button.Enabled = choice.Enabled;
        button.AccessibleName = choice.Label;
    }

    protected override void OnVisibleChanged(EventArgs e)
    {
        base.OnVisibleChanged(e);
        anim.Enabled = busy && Visible;
    }

    protected override void OnResize(EventArgs e) { base.OnResize(e); DoLayout(); }


    void DoLayout()
    {
        if (titleFont == null || Width <= 0 || Height <= 0) return;
        int maxText = Math.Min(S(540), Width - S(48));
        if (maxText < S(140)) maxText = Math.Max(60, Width - S(16));
        int cloudSize = Height < S(560) ? S(84) : S(116);
        const TextFormatFlags wrap = TextFormatFlags.WordBreak | TextFormatFlags.HorizontalCenter | TextFormatFlags.NoPadding;
        Size titleSize = TextRenderer.MeasureText(title.Length > 0 ? title : " ", titleFont, new Size(maxText, int.MaxValue), wrap);
        Size detailSize = TextRenderer.MeasureText(detail.Length > 0 ? detail : " ", detailFont, new Size(maxText, int.MaxValue), wrap);
        var row = new List<PillButton>();
        if (cPrimary != null) row.Add(primary);
        if (cSecondary != null) row.Add(secondary);
        int gap = S(10), rowWidth = 0, rowHeight = 0;
        foreach (PillButton b in row) { b.Size = b.PreferredPillSize(); rowWidth += b.Width + gap; rowHeight = Math.Max(rowHeight, b.Height); }
        rowWidth -= gap;
        bool stack = row.Count > 1 && rowWidth > Width - S(32);
        if (stack) rowHeight = row.Sum(b => b.Height) + gap * (row.Count - 1);
        if (cLink != null) link.Size = link.PreferredPillSize();
        int total = cloudSize + S(22) + titleSize.Height + S(10) + detailSize.Height
            + (row.Count > 0 ? S(28) + rowHeight : 0) + (cLink != null ? S(10) + link.Height : 0);
        int top = Math.Max(S(16), (Height - total) / 2 - S(12));
        cloudRect = new Rectangle((Width - cloudSize) / 2, top, cloudSize, cloudSize);
        int y = cloudRect.Bottom + S(22);
        titleRect = new Rectangle((Width - maxText) / 2, y, maxText, titleSize.Height);
        y += titleSize.Height + S(10);
        detailRect = new Rectangle((Width - maxText) / 2, y, maxText, detailSize.Height);
        y += detailSize.Height;
        if (row.Count > 0)
        {
            y += S(28);
            if (stack)
                foreach (PillButton b in row) { b.Location = new Point((Width - b.Width) / 2, y); y += b.Height + gap; }
            else
            {
                int x = (Width - rowWidth) / 2;
                foreach (PillButton b in row) { b.Location = new Point(x, y); x += b.Width + gap; }
                y += rowHeight;
            }
        }
        if (cLink != null) link.Location = new Point((Width - link.Width) / 2, y + S(10));
    }

    int S(float v) { return (int)Math.Round(v * scale); }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(Color.Black);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        if (cloudRect.Width > 0)
        {
            // a soft halo of Sanad Blue behind the cloud: one radial gradient of OPAQUE colours from a dim blue to pure
            // black, ending above the title. (Stacked low-alpha ellipses drifted brown, and GDI text drawn on top of
            // them wiped its own box, leaving a hard edge under the cloud.)
            float cx = cloudRect.X + cloudRect.Width / 2f, cy = cloudRect.Y + cloudRect.Height / 2f;
            float rad = Math.Min(cloudRect.Width * 1.25f, titleRect.Top - cy - S(4));
            if (rad > cloudRect.Width / 2f)
            {
                float k = mood == ScreenMood.Normal ? 0.16f : 0.09f;
                Color glow = Color.FromArgb((int)(Accent.R * k), (int)(Accent.G * k), (int)(Accent.B * k));
                using (var path = new GraphicsPath())
                {
                    path.AddEllipse(cx - rad, cy - rad, rad * 2, rad * 2);
                    using (var b = new PathGradientBrush(path))
                    {
                        b.CenterColor = glow;
                        b.SurroundColors = new[] { Color.Black };
                        var blend = new Blend(4);
                        blend.Factors = new[] { 0f, 0.35f, 0.8f, 1f };       // eased: no visible rim
                        blend.Positions = new[] { 0f, 0.4f, 0.75f, 1f };
                        b.Blend = blend;
                        g.FillEllipse(b, cx - rad, cy - rad, rad * 2, rad * 2);
                    }
                }
            }
            float bob = busy ? (float)Math.Sin(phase) * 4 * scale : 0;
            var at = new RectangleF(cloudRect.X, cloudRect.Y + bob, cloudRect.Width, cloudRect.Height);
            if (cloud != null) g.DrawImage(cloud, at);
            else using (var b = new SolidBrush(Accent)) g.FillEllipse(b, at);
        }
        const TextFormatFlags wrap = TextFormatFlags.WordBreak | TextFormatFlags.HorizontalCenter | TextFormatFlags.NoPadding;
        TextRenderer.DrawText(g, title, titleFont, titleRect, Text1, wrap);
        TextRenderer.DrawText(g, detail, detailFont, detailRect, Muted, wrap);
        if (Height > S(420))
        {
            string foot = "Sanad for Windows " + Application.ProductVersion + "  ·  F5 retries";
            var footRect = new Rectangle(0, Height - S(40), Width, S(24));
            TextRenderer.DrawText(g, foot, smallFont, footRect, Dim, TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            anim.Dispose();
            if (cloud != null) cloud.Dispose();
            if (titleFont != null) titleFont.Dispose();
            if (detailFont != null) detailFont.Dispose();
            if (smallFont != null) smallFont.Dispose();
            if (buttonFont != null) buttonFont.Dispose();
        }
        base.Dispose(disposing);
    }
}

enum PillStyle { Primary, Secondary, Link }

/// <summary>A pill button in Sanad's look (the /admin .b buttons): a real Button underneath, so Tab, Enter, Space and
/// screen readers work; a focus ring when the keyboard is used.</summary>
sealed class PillButton : Button
{
    static readonly Color Accent = Color.FromArgb(76, 154, 255), AccentHi = Color.FromArgb(110, 173, 255), AccentDown = Color.FromArgb(63, 134, 230);
    static readonly Color Ink = Color.FromArgb(6, 16, 31), Text1 = Color.FromArgb(233, 235, 241), Muted = Color.FromArgb(164, 169, 182), Dim = Color.FromArgb(133, 139, 155);
    static readonly Color Card = Color.FromArgb(23, 24, 28), Card2 = Color.FromArgb(31, 33, 38), Line = Color.FromArgb(46, 49, 56), Line2 = Color.FromArgb(62, 66, 74);
    readonly PillStyle style;
    bool hover, down;
    public float Scale1 = 1;

    public PillButton(PillStyle style)
    {
        this.style = style;
        SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw, true);
        FlatStyle = FlatStyle.Flat;
        FlatAppearance.BorderSize = 0;
        UseVisualStyleBackColor = false;
        BackColor = Color.Black;
        Cursor = Cursors.Hand;
    }

    public Size PreferredPillSize()
    {
        Size text = TextRenderer.MeasureText(Text.Length > 0 ? Text : " ", Font, Size.Empty, TextFormatFlags.SingleLine | TextFormatFlags.NoPadding);
        int pad = (int)((style == PillStyle.Link ? 12 : 22) * Scale1), ring = (int)(4 * Scale1);
        return new Size(text.Width + pad * 2 + ring * 2, (int)((style == PillStyle.Link ? 40 : 44) * Scale1) + ring * 2);
    }

    protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { hover = down = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseDown(MouseEventArgs e) { if (e.Button == MouseButtons.Left) { down = true; Invalidate(); } base.OnMouseDown(e); }
    protected override void OnMouseUp(MouseEventArgs e) { down = false; Invalidate(); base.OnMouseUp(e); }
    protected override void OnEnabledChanged(EventArgs e) { Cursor = Enabled ? Cursors.Hand : Cursors.Default; Invalidate(); base.OnEnabledChanged(e); }
    protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
    protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.Clear(Parent != null ? Parent.BackColor : Color.Black);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        float ring = 4 * Scale1;
        var r = new RectangleF(ring, ring, Width - ring * 2 - 1, Height - ring * 2 - 1);
        Color fill, border, text;
        if (!Enabled) { fill = style == PillStyle.Link ? Color.Transparent : Card; border = style == PillStyle.Link ? Color.Transparent : Card2; text = Dim; }
        else if (style == PillStyle.Primary) { fill = down ? AccentDown : hover ? AccentHi : Accent; border = fill; text = Ink; }
        else if (style == PillStyle.Secondary) { fill = hover || down ? Card2 : Card; border = hover ? Line2 : Line; text = Text1; }
        else { fill = hover || down ? Card : Color.Transparent; border = Color.Transparent; text = hover ? Text1 : Muted; }
        using (GraphicsPath path = Pill(r))
        {
            if (fill.A > 0) using (var b = new SolidBrush(fill)) g.FillPath(b, path);
            if (border.A > 0) using (var p = new Pen(border, 1)) g.DrawPath(p, path);
        }
        if (Focused && ShowFocusCues)
            using (GraphicsPath path = Pill(RectangleF.Inflate(r, 2.5f * Scale1, 2.5f * Scale1)))
            using (var p = new Pen(Accent, 2 * Scale1)) g.DrawPath(p, path);
        TextRenderer.DrawText(g, Text, Font, Rectangle.Round(r), text,
            TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine | TextFormatFlags.NoPadding | TextFormatFlags.EndEllipsis);
    }

    static GraphicsPath Pill(RectangleF r)
    {
        var path = new GraphicsPath();
        float d = Math.Min(r.Height, r.Width);
        path.AddArc(r.X, r.Y, d, d, 90, 180);
        path.AddArc(r.Right - d, r.Y, d, d, 270, 180);
        path.CloseFigure();
        return path;
    }
}

/// <summary>Where the window was: per monitor layout (the set of screens), with the last one as the fallback.
/// A saved spot whose title bar isn't on any screen now is ignored (a monitor was unplugged).</summary>
sealed class WindowStore
{
    readonly string path, layout;
    readonly Dictionary<string, string> values = new Dictionary<string, string>(StringComparer.Ordinal);

    public WindowStore(string instance)
    {
        path = Path.Combine(Paths.Data, instance.Length > 0 ? "window-" + instance + ".txt" : "window.txt");
        layout = string.Join(";", Screen.AllScreens.Select(s => Format(s.Bounds)).OrderBy(x => x, StringComparer.Ordinal).ToArray());
        try
        {
            if (File.Exists(path))
                foreach (string line in File.ReadAllLines(path))
                {
                    int eq = line.IndexOf('=');
                    if (eq > 0) values[line.Substring(0, eq)] = line.Substring(eq + 1);
                }
        }
        catch (Exception e) { Log.Write("read window state: " + e.Message); }
    }

    public double Zoom
    {
        get
        {
            string v;
            double z;
            if (values.TryGetValue("zoom", out v) && double.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out z) && z >= 0.25 && z <= 5) return z;
            return 1.0;
        }
        set { if (value >= 0.25 && value <= 5) values["zoom"] = value.ToString("0.###", CultureInfo.InvariantCulture); }
    }

    public bool TryGetPlacement(out Rectangle bounds, out bool maximized)
    {
        bounds = Rectangle.Empty;
        maximized = false;
        string prefix = values.ContainsKey(layout + "|bounds") ? layout + "|" : "last|";
        string text, max;
        if (!values.TryGetValue(prefix + "bounds", out text) || !TryParse(text, out bounds)) return false;
        maximized = values.TryGetValue(prefix + "max", out max) && max == "1";
        return Guard(ref bounds);
    }

    static bool Guard(ref Rectangle r)
    {
        if (r.Width < 200 || r.Height < 150) return false;
        foreach (Screen s in Screen.AllScreens)
        {
            Rectangle work = s.WorkingArea;
            Rectangle hit = Rectangle.Intersect(work, new Rectangle(r.X, r.Y, r.Width, 40));
            if (hit.Width < 160 || hit.Height < 20) continue;
            r.Width = Math.Min(r.Width, work.Width);
            r.Height = Math.Min(r.Height, work.Height);
            if (r.Y < work.Top) r.Y = work.Top;
            return true;
        }
        return false;
    }

    public void Save(Rectangle normal, bool maximized, double zoom)
    {
        if (normal.Width >= 200 && normal.Height >= 150)
        {
            values[layout + "|bounds"] = values["last|bounds"] = Format(normal);
            values[layout + "|max"] = values["last|max"] = maximized ? "1" : "0";
        }
        Zoom = zoom;
        Directory.CreateDirectory(Paths.Data);
        string tmp = path + ".tmp";
        File.WriteAllLines(tmp, values.Select(kv => kv.Key + "=" + kv.Value).ToArray());
        if (File.Exists(path)) File.Replace(tmp, path, null);
        else File.Move(tmp, path);
    }

    static string Format(Rectangle r) { return r.X + "," + r.Y + "," + r.Width + "," + r.Height; }

    static bool TryParse(string text, out Rectangle r)
    {
        r = Rectangle.Empty;
        string[] p = text.Split(',');
        int x, y, w, h;
        if (p.Length != 4 || !int.TryParse(p[0], out x) || !int.TryParse(p[1], out y) || !int.TryParse(p[2], out w) || !int.TryParse(p[3], out h)) return false;
        r = new Rectangle(x, y, w, h);
        return true;
    }
}

static class Paths
{
    public static string Data
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Sanad"); }
    }

    public static string Logs
    {
        get { return Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "..", "..", "logs")); }
    }
}

/// <summary>%LOCALAPPDATA%\Sanad\desktop.log: start, hub lost / back, crashes (kept under ~512 KB).</summary>
static class Log
{
    static readonly object Gate = new object();

    public static void Write(string text)
    {
        lock (Gate)
        {
            try
            {
                Directory.CreateDirectory(Paths.Data);
                string file = Path.Combine(Paths.Data, "desktop.log");
                var info = new FileInfo(file);
                if (info.Exists && info.Length > 512 * 1024)
                {
                    string old = file + ".old";
                    if (File.Exists(old)) File.Delete(old);
                    File.Move(file, old);
                }
                File.AppendAllText(file, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + "  " + text + Environment.NewLine);
            }
            catch (Exception) { }
        }
    }
}

/// <summary>The taskbar jump list: right-click Sanad in the taskbar to open a section directly (--page=...).</summary>
static class JumpList
{
    static readonly string[][] Tasks =
    {
        new[] { "overview", "Home", "Everything at a glance" },
        new[] { "voice", "Jarvis", "Talk to Jarvis and change how he works" },
        new[] { "buttons", "Buttons", "Edit the phone's buttons" },
        new[] { "phone", "Phone", "Battery, screen and the phone panel" },
        new[] { "share", "Share files", "Files and notes between this PC and your phone" },
        new[] { "system", "PC", "PC performance, network and logs" },
    };

    public static void Apply(string exe)
    {
        var list = (ICustomDestinationList)new CDestinationList();
        list.SetAppID(SanadDesktop.AppId);
        uint slots;
        object removed;
        Guid arrayId = typeof(IObjectArray).GUID;
        int hr = list.BeginList(out slots, ref arrayId, out removed);
        if (hr < 0) Marshal.ThrowExceptionForHR(hr);
        try
        {
            var tasks = (IObjectCollection)new CEnumerableObjectCollection();
            foreach (string[] t in Tasks) tasks.AddObject(Link(exe, t[0], t[1], t[2]));
            list.AddUserTasks((IObjectArray)tasks);
            list.CommitList();
        }
        catch (Exception)
        {
            list.AbortList();
            throw;
        }
    }

    static IShellLinkW Link(string exe, string page, string title, string tip)
    {
        var link = (IShellLinkW)new CShellLink();
        link.SetPath(exe);
        link.SetArguments("--page=" + page);
        link.SetWorkingDirectory(Path.GetDirectoryName(exe));
        link.SetIconLocation(exe, 0);
        link.SetDescription(tip);
        var store = (IPropertyStore)link;
        var key = new PropertyKey { fmtid = new Guid("F29F85E0-4FF9-1068-AB91-08002B27B3D9"), pid = 2 };    // PKEY_Title
        var value = PropVariant.FromString(title);
        try { store.SetValue(ref key, ref value); store.Commit(); }
        finally { value.Clear(); }
        return link;
    }

    [ComImport, Guid("77F10CF0-3DB5-4966-B520-B7C54FD35ED6"), ClassInterface(ClassInterfaceType.None)] class CDestinationList { }
    [ComImport, Guid("2D3468C1-36A7-43B6-AC24-D3F02FD9607A"), ClassInterface(ClassInterfaceType.None)] class CEnumerableObjectCollection { }
    [ComImport, Guid("00021401-0000-0000-C000-000000000046"), ClassInterface(ClassInterfaceType.None)] class CShellLink { }

    [ComImport, Guid("6332DEBF-87B5-4670-90C0-5E57B408A49E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ICustomDestinationList
    {
        void SetAppID([MarshalAs(UnmanagedType.LPWStr)] string appId);
        [PreserveSig] int BeginList(out uint maxSlots, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out object removed);
        void AppendCategory([MarshalAs(UnmanagedType.LPWStr)] string category, [MarshalAs(UnmanagedType.Interface)] IObjectArray items);
        void AppendKnownCategory(int category);
        void AddUserTasks([MarshalAs(UnmanagedType.Interface)] IObjectArray tasks);
        void CommitList();
        void GetRemovedDestinations(ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out object removed);
        void DeleteList([MarshalAs(UnmanagedType.LPWStr)] string appId);
        void AbortList();
    }

    [ComImport, Guid("92CA9DCD-5622-4BBA-A805-5E9F541BD8C9"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IObjectArray
    {
        void GetCount(out uint count);
        void GetAt(uint index, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out object item);
    }

    [ComImport, Guid("5632B1A4-E38A-400A-928A-D4CD63230295"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IObjectCollection
    {
        void GetCount(out uint count);
        void GetAt(uint index, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out object item);
        void AddObject([MarshalAs(UnmanagedType.Interface)] object item);
        void AddFromArray([MarshalAs(UnmanagedType.Interface)] IObjectArray source);
        void RemoveObjectAt(uint index);
        void Clear();
    }

    [ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int max, IntPtr findData, uint flags);
        void GetIDList(out IntPtr idList);
        void SetIDList(IntPtr idList);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int max);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int max);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int max);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short hotkey);
        void SetHotkey(short hotkey);
        void GetShowCmd(out int showCmd);
        void SetShowCmd(int showCmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int max, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }

    [StructLayout(LayoutKind.Sequential)]
    struct PropertyKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Sequential)]
    struct PropVariant
    {
        public ushort vt;
        ushort reserved1, reserved2, reserved3;
        public IntPtr pointer;
        IntPtr pointer2;

        public static PropVariant FromString(string text)
        {
            var v = new PropVariant();
            v.vt = 31;                                  // VT_LPWSTR
            v.pointer = Marshal.StringToCoTaskMemUni(text);
            return v;
        }

        public void Clear() { PropVariantClear(ref this); }

        [DllImport("ole32.dll")]
        static extern int PropVariantClear(ref PropVariant value);
    }
}

static class Native
{
    public const int WM_DPICHANGED = 0x02E0;
    public const uint SWP_NOZORDER = 0x0004, SWP_NOACTIVATE = 0x0010;

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] public static extern int SetCurrentProcessExplicitAppUserModelID(string appId);
    [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int processId);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern uint GetDpiForSystem();
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    /// <summary>Per-monitor v2: sharp text and a sharp WebView2 on every monitor (before any window exists).</summary>
    public static void UsePerMonitorDpi()
    {
        try { if (SetProcessDpiAwarenessContext(new IntPtr(-4))) return; }
        catch (EntryPointNotFoundException) { }
        try { SetProcessDPIAware(); } catch (EntryPointNotFoundException) { }
    }

    public static float SystemScale()
    {
        try { return Math.Max(1, GetDpiForSystem()) / 96f; }
        catch (EntryPointNotFoundException) { return 1; }
    }

    public static float WindowScale(IntPtr hwnd)
    {
        try { uint dpi = GetDpiForWindow(hwnd); return dpi > 0 ? dpi / 96f : SystemScale(); }
        catch (EntryPointNotFoundException) { return SystemScale(); }
    }

    /// <summary>Dark title bar (Windows 10 2004+), and on Windows 11 a true-black caption that runs into the page.</summary>
    public static void DarkTitleBar(IntPtr hwnd)
    {
        try
        {
            int on = 1;
            if (DwmSetWindowAttribute(hwnd, 20, ref on, 4) != 0) DwmSetWindowAttribute(hwnd, 19, ref on, 4);
            int caption = 0x00000000, text = 0x00F1EBE9, border = 0x0026211F;        // COLORREF = 0x00BBGGRR
            DwmSetWindowAttribute(hwnd, 35, ref caption, 4);
            DwmSetWindowAttribute(hwnd, 36, ref text, 4);
            DwmSetWindowAttribute(hwnd, 34, ref border, 4);
        }
        catch (DllNotFoundException) { }
        catch (EntryPointNotFoundException) { }
    }
}
