package app.sanad.pocket;

import android.animation.ObjectAnimator;
import android.animation.ValueAnimator;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.IntentFilter;
import android.content.pm.PackageInstaller;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.Parcelable;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.animation.AccelerateDecelerateInterpolator;
import android.view.inputmethod.EditorInfo;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.PopupMenu;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.io.IOException;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Sanad Pocket (the S22 app, 2026-12-04 rework). Native screens for everything that isn't the shelf: the first-run
 *  welcome that finds the PC on the Wi-Fi, connecting, and a branded "can't reach your PC" screen that retries by
 *  itself. Once the PC answers, a WebView shows http://PC:8765/pocket (sanad/web/pocket.*). The app remembers the
 *  PC's home (LAN) and Tailscale addresses and falls back between them; a health check every 15 s notices when the
 *  phone leaves home. Android Share goes through UploadService (foreground, progress notification, retries).
 *
 *  Security: the WebView only loads the chosen PC's origin (private LAN / Tailscale IPv4, see Hub.validate), has no
 *  file or content access and no JavaScript bridge; the page reaches the app only through two tapped links:
 *  "sanad-pocket:menu" (this menu) and "sanad-pocket:drive?u=" (a Drive /d/ or /u/ page in the in-app Drive screen,
 *  see openDrive). Downloads are accepted only from /api/share/file/ on that origin, or from the open Drive page's. */
public final class PocketActivity extends Activity {
    private static final int PICK = 41, ASK_NOTIFY = 42, ASK_NOTIFY_UPDATE = 43;
    private static final int BLUE = 0xff4c9aff, INK = 0xff06101f, TEXT = 0xffe9ebf1, MUTED = 0xffa4a9b6,
        CARD = 0xff0e0f12, CARD2 = 0xff17181c, LINE = 0xff1f2126, BAD = 0xffff8a80;
    private static final long CHECK_EVERY_MS = 15000;
    private static final int[] RETRY_S = {5, 10, 20, 30};
    private static final Pattern UTF8_FILENAME = Pattern.compile("(?i)(?:^|;)\\s*filename\\*\\s*=\\s*UTF-8''([^;]+)");

    private enum State { WELCOME, SCANNING, FOUND, NOT_FOUND, CONNECTING, OFFLINE, WEB }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService net = Executors.newCachedThreadPool();
    private FrameLayout root;
    private WebView web;
    private ScrollView screen;
    private View menuAnchor;
    private State state = State.WELCOME;
    private String origin = "";
    private int generation, failures, retries;
    private boolean resumed, pageShown, pageFailed;
    private long retryAt;
    private AtomicBoolean scanCancel;
    private ValueCallback<Uri[]> filePicker;
    private Intent pendingShare;
    private ConnectivityManager.NetworkCallback netWatch;
    private String version = "";
    // "Update now" (1.3): the PC's newer build, asked about at most once a minute; "Later" skips that build this run
    private long updateCheckedAt, laterCode;
    private Updater.Latest waitingAllow, waitingNotify;
    private AlertDialog updateDialog;
    private final AtomicBoolean updating = new AtomicBoolean();
    private final BroadcastReceiver updateStatus = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { updateResult(intent); }
    };

    // ================================================================== lifecycle

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        wantsTab(getIntent());
        Hub.migrate(this, getPreferences(MODE_PRIVATE));
        try { version = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; }
        catch (PackageManager.NameNotFoundException e) { version = ""; }
        root = new FrameLayout(this);
        root.setBackgroundColor(0xff000000);
        makeWeb();
        screen = new ScrollView(this);
        screen.setFillViewport(true);
        screen.setBackgroundColor(0xff000000);
        root.addView(screen, new FrameLayout.LayoutParams(-1, -1));
        menuAnchor = new View(this);
        FrameLayout.LayoutParams anchor = new FrameLayout.LayoutParams(1, 1, Gravity.TOP | Gravity.END);
        anchor.topMargin = dp(64);
        anchor.rightMargin = dp(16);
        root.addView(menuAnchor, anchor);
        setContentView(root);

        if (saved != null) pendingShare = saved.getParcelable("share");
        else if (isShare(getIntent())) pendingShare = getIntent();
        watchNetwork();
        registerReceiver(updateStatus, new IntentFilter(Updater.ACTION_STATUS), Build.VERSION.SDK_INT >= 33 ? Context.RECEIVER_NOT_EXPORTED : 0);
        if (Hub.configured(this)) {
            connect(false);
            confirmShare();
            AlertService.start(this);                       // AI notifications (on by default)
        } else showWelcome();
    }

    /** A Claude / Codex notification was tapped (AlertService): open the page on Control → Claude & Codex. */
    private String openTab = "";

    private boolean wantsTab(Intent intent) {
        String tab = intent == null ? null : intent.getStringExtra("tab");
        if (tab == null || !tab.matches("[a-z]{1,16}")) return false;
        openTab = tab;
        return true;
    }

    private void showTab(String tab) {
        web.evaluateJavascript("(function(){var b=document.querySelector('.tabs button[data-tab=\"" + tab
            + "\"]');if(b)b.click();})()", null);
        openTab = "";
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.putParcelable("share", pendingShare);
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (wantsTab(intent) && state == State.WEB && pageShown) showTab(openTab);
        if (!isShare(intent)) return;
        pendingShare = intent;
        if (Hub.configured(this)) confirmShare();
        else if (state != State.SCANNING) showWelcome();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (state == State.OFFLINE) connect(false);
        else if (state == State.WEB) { check(true); checkUpdate(false); }
        if (waitingAllow != null) {                         // back from "Allow from this source"
            Updater.Latest l = waitingAllow;
            waitingAllow = null;
            if (getPackageManager().canRequestPackageInstalls()) startUpdate(l);
            else toast("Updates need \"Allow from this source\" for Sanad");
        }
    }

    @Override protected void onPause() {
        resumed = false;
        ui.removeCallbacks(checkTick);
        ui.removeCallbacks(retryTick);
        super.onPause();
    }

    @Override public void onBackPressed() {
        if (fullView != null) { hideFull(); return; }
        if (driveBox != null && driveBox.getVisibility() == View.VISIBLE && state == State.WEB) {
            if (driveWeb.canGoBack()) driveWeb.goBack(); else closeDrive();
            return;
        }
        if (state == State.SCANNING || ((state == State.FOUND || state == State.NOT_FOUND) && Hub.configured(this))) {
            if (scanCancel != null) scanCancel.set(true);
            if (Hub.configured(this)) connect(false); else showWelcome();
        } else if (state == State.WEB && web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        generation++;
        if (scanCancel != null) scanCancel.set(true);
        ui.removeCallbacksAndMessages(null);
        if (netWatch != null) {
            try { getSystemService(ConnectivityManager.class).unregisterNetworkCallback(netWatch); }
            catch (RuntimeException ignored) { /* already gone */ }
        }
        try { unregisterReceiver(updateStatus); } catch (RuntimeException ignored) { /* not registered */ }
        net.shutdownNow();
        if (filePicker != null) filePicker.onReceiveValue(null);
        web.destroy();
        if (driveWeb != null) driveWeb.destroy();
        super.onDestroy();
    }

    private static boolean isShare(Intent intent) {
        return intent != null && (Intent.ACTION_SEND.equals(intent.getAction()) || Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction()));
    }

    private int dp(float number) { return Math.round(number * getResources().getDisplayMetrics().density); }

    // ================================================================== connection

    /** Find the PC: the remembered addresses in order (home first on Wi-Fi). quiet = keep the page on screen while
     *  trying (a health check failed), only show the offline screen when nothing answers. */
    private void connect(boolean quiet) {
        int gen = ++generation;
        ui.removeCallbacks(retryTick);
        List<String> candidates = Hub.candidates(this);
        if (candidates.isEmpty()) { showWelcome(); return; }
        if (quiet && state == State.OFFLINE) { if (retryLine != null) retryLine.setText("Trying now…"); }
        else if (!quiet || state != State.WEB) showConnecting(candidates.get(0));
        net.execute(() -> {
            int httpCode = 0;
            for (String c : candidates) {
                try {
                    Hub.Hello h = Hub.hello(c, Hub.isTailscale(c) ? 4000 : 2500, 5000);
                    ui.post(() -> { if (gen == generation) connected(h, true); });
                    return;
                } catch (Hub.HttpError e) {
                    httpCode = e.code;
                } catch (IOException | RuntimeException e) { /* next address */ }
            }
            int code = httpCode;
            ui.post(() -> { if (gen == generation) showOffline(candidates, code); });
        });
    }

    private void connected(Hub.Hello h, boolean learn) {
        generation++;                                       // any older connect / check still running is now stale
        if (learn) Hub.learn(this, h);
        failures = 0;
        retries = 0;
        boolean moved = !h.origin.equals(origin);
        origin = h.origin;
        if (moved || !pageShown || pageFailed || state != State.WEB) {
            if (state != State.WEB || pageFailed) showConnecting(origin);
            pageShown = false;
            pageFailed = false;
            web.loadUrl(origin + "/pocket" + (openTab.isEmpty() ? "" : "#" + openTab));
            openTab = "";
        }
        scheduleCheck();
        confirmShare();
        checkUpdate(false);
    }

    /** Health check of the address in use. urgent (back from the background): one miss tries the other address. */
    private void check(boolean urgent) {
        if (origin.isEmpty() || state != State.WEB) return;
        int gen = generation;
        String now = origin;
        net.execute(() -> {
            boolean ok;
            try { Hub.hello(now, 3000, 5000); ok = true; } catch (IOException | RuntimeException e) { ok = false; }
            boolean alive = ok;
            ui.post(() -> {
                if (gen != generation || state != State.WEB) return;
                if (alive) { failures = 0; scheduleCheck(); return; }
                failures++;
                if (urgent || failures >= 2) connect(true); else scheduleCheck();
            });
        });
    }

    private final Runnable checkTick = () -> check(false);

    private void scheduleCheck() {
        ui.removeCallbacks(checkTick);
        if (resumed) ui.postDelayed(checkTick, CHECK_EVERY_MS);
    }

    private void watchNetwork() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        if (cm == null) return;
        netWatch = new ConnectivityManager.NetworkCallback() {
            @Override public void onAvailable(Network network) {
                ui.postDelayed(() -> {
                    if (!resumed) return;
                    if (state == State.OFFLINE) connect(false);
                    else if (state == State.WEB) check(true);
                }, 1500);
            }
        };
        try { cm.registerDefaultNetworkCallback(netWatch); } catch (RuntimeException e) { netWatch = null; }
    }

    // ================================================================== the web page

    private void makeWeb() {
        web = new WebView(this);
        web.setBackgroundColor(0xff000000);
        web.setVisibility(View.INVISIBLE);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportMultipleWindows(true);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setUserAgentString(s.getUserAgentString() + " SanadPocket/" + version);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if ("sanad-pocket".equals(uri.getScheme())) {
                    String what = uri.getEncodedSchemeSpecificPart();
                    if (request.hasGesture() && "menu".equals(what)) showMenu();
                    else if (request.hasGesture() && what != null && what.startsWith("drive?u="))
                        openDrive(Uri.decode(what.substring(8)));
                    return true;
                }
                if (sameOrigin(uri)) return false;
                if (request.isForMainFrame() && request.hasGesture()) openExternal(uri);
                return true;
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (pageFailed || url == null || !url.startsWith(origin)) return;
                pageShown = true;
                if (state == State.CONNECTING || state == State.WEB) showWeb();
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (!isThePage(request)) return;
                pageFailed = true;
                pageShown = false;
                if (state == State.WEB) connect(true);
                else showOffline(Hub.candidates(PocketActivity.this), 0);
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (!isThePage(request)) return;
                pageFailed = true;
                showOffline(Hub.candidates(PocketActivity.this), response.getStatusCode());
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                // the page's renderer crashed or was killed for memory: start a fresh WebView instead of the app dying
                root.removeView(web);
                web.destroy();
                makeWeb();
                pageShown = false;
                if (!origin.isEmpty()) connect(false);
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePicker != null) filePicker.onReceiveValue(null);
                filePicker = callback;
                try { startActivityForResult(params.createIntent(), PICK); }
                catch (ActivityNotFoundException e) { filePicker.onReceiveValue(null); filePicker = null; }
                return true;
            }
            @Override public boolean onCreateWindow(WebView view, boolean dialog, boolean userGesture, android.os.Message result) {
                if (!userGesture) return false;
                WebView.HitTestResult hit = view.getHitTestResult();
                if (hit != null && hit.getExtra() != null) openExternal(Uri.parse(hit.getExtra()));
                return false;
            }
        });
        web.setDownloadListener((url, agent, disposition, mime, length) -> saveDownload(url, disposition, mime));
        root.addView(web, 0, new FrameLayout.LayoutParams(-1, -1));
    }

    /** The main-frame load of /pocket (not an in-page navigation to a file that may be gone). */
    private boolean isThePage(WebResourceRequest request) {
        return request.isForMainFrame() && "/pocket".equals(request.getUrl().getPath());
    }

    private boolean sameOrigin(Uri uri) {
        if (origin.isEmpty() || uri.getUserInfo() != null) return false;
        Uri configured = Uri.parse(origin);
        int port = uri.getPort() < 0 ? ("https".equals(uri.getScheme()) ? 443 : 80) : uri.getPort();
        return configured.getScheme().equals(uri.getScheme()) && configured.getHost().equals(uri.getHost())
            && configured.getPort() == port;
    }

    private void openExternal(Uri uri) {
        if (!("https".equals(uri.getScheme()) || "http".equals(uri.getScheme()))) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
        catch (ActivityNotFoundException e) { toast("No browser on this phone"); }
    }

    // ================================================================== Drive inside the app (2026-12-04)
    // User: "when I open the drive he put me in Chrome, it has to be in the same app". The page's Drive tab asks with
    // "sanad-pocket:drive?u=<link>" (on a tap only). The link must be a Drive page (/d/ or /u/, http or https); it
    // opens in a second WebView above the page, under a slim bar (Close, the page's title, Browser). That WebView stays
    // on the link's own origin (anything else goes to the browser), has no file or content access and no JavaScript
    // bridge, and saves downloads from that origin to Downloads with its cookie (so a password link works).
    private LinearLayout driveBox;
    private WebView driveWeb;
    private TextView driveTitle;
    private String driveOrigin = "";
    private View fullView;
    private WebChromeClient.CustomViewCallback fullDone;

    private static String originOf(Uri u) {
        int port = u.getPort() < 0 ? ("https".equals(u.getScheme()) ? 443 : 80) : u.getPort();
        return u.getScheme() + "://" + u.getHost() + ":" + port;
    }

    private static boolean isDriveLink(Uri u) {
        String path = u.getPath();
        return ("http".equals(u.getScheme()) || "https".equals(u.getScheme())) && u.getHost() != null
            && u.getUserInfo() == null && path != null && (path.startsWith("/d/") || path.startsWith("/u/"));
    }

    private void openDrive(String link) {
        Uri uri = Uri.parse(link);
        if (!isDriveLink(uri)) return;
        if (driveWeb == null) makeDrive();
        driveOrigin = originOf(uri);
        driveTitle.setText("Drive");
        driveWeb.clearHistory();
        driveWeb.loadUrl(link);
        driveBox.setVisibility(View.VISIBLE);
    }

    private void closeDrive() {
        if (driveBox == null || driveBox.getVisibility() != View.VISIBLE) return;
        hideFull();
        driveBox.setVisibility(View.GONE);
        driveWeb.stopLoading();
        driveWeb.loadUrl("about:blank");
        driveOrigin = "";
    }

    private void hideFull() {
        if (fullView == null) return;
        root.removeView(fullView);
        fullView = null;
        if (fullDone != null) { fullDone.onCustomViewHidden(); fullDone = null; }
    }

    private Button barButton(String text, String label, Runnable action) {
        Button b = new Button(this);
        b.setText(text);
        b.setContentDescription(label);
        b.setAllCaps(false);
        b.setTextColor(TEXT);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        b.setMinWidth(dp(48));
        b.setMinHeight(dp(48));
        b.setMinimumWidth(dp(48));
        b.setMinimumHeight(dp(48));
        b.setPadding(dp(14), 0, dp(14), 0);
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(0x22ffffff), null, new GradientDrawable()));
        b.setOnClickListener(v -> action.run());
        return b;
    }

    private void makeDrive() {
        driveBox = new LinearLayout(this);
        driveBox.setOrientation(LinearLayout.VERTICAL);
        driveBox.setBackgroundColor(0xff000000);
        driveBox.setVisibility(View.GONE);

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBackgroundColor(CARD);
        bar.setPadding(dp(4), 0, dp(4), 0);
        bar.addView(barButton("‹ Close", "Close Drive", this::closeDrive), new LinearLayout.LayoutParams(-2, dp(56)));
        driveTitle = new TextView(this);
        driveTitle.setTextColor(TEXT);
        driveTitle.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        driveTitle.setTypeface(Typeface.DEFAULT_BOLD);
        driveTitle.setSingleLine(true);
        driveTitle.setEllipsize(android.text.TextUtils.TruncateAt.END);
        driveTitle.setGravity(Gravity.CENTER);
        bar.addView(driveTitle, new LinearLayout.LayoutParams(0, -2, 1f));
        bar.addView(barButton("Browser", "Open in the browser", () -> {
            String now = driveWeb.getUrl();
            if (now != null && now.startsWith("http")) openExternal(Uri.parse(now));
        }), new LinearLayout.LayoutParams(-2, dp(56)));
        driveBox.addView(bar, new LinearLayout.LayoutParams(-1, dp(56)));
        View line = new View(this);
        line.setBackgroundColor(LINE);
        driveBox.addView(line, new LinearLayout.LayoutParams(-1, Math.max(1, dp(1))));

        driveWeb = new WebView(this);
        driveWeb.setBackgroundColor(0xff000000);
        WebSettings s = driveWeb.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportMultipleWindows(true);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setUserAgentString(s.getUserAgentString() + " SanadPocket/" + version);
        driveWeb.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (driveOrigin.equals(originOf(uri)) && uri.getUserInfo() == null) return false;
                // the share server may send a visitor from outside to its https address: still Drive, stay here
                if (request.isForMainFrame() && request.isRedirect() && isDriveLink(uri)) { driveOrigin = originOf(uri); return false; }
                if (request.isForMainFrame() && request.hasGesture()) openExternal(uri);
                return true;
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (!request.isForMainFrame() || driveBox.getVisibility() != View.VISIBLE) return;
                toast("Drive didn't answer. Check that Sanad is running on the PC.");
                closeDrive();
            }
        });
        driveWeb.setWebChromeClient(new WebChromeClient() {
            @Override public void onReceivedTitle(WebView view, String title) {
                if (title != null && !title.isEmpty() && !title.startsWith("http")) driveTitle.setText(title);
            }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (filePicker != null) filePicker.onReceiveValue(null);
                filePicker = callback;
                try { startActivityForResult(params.createIntent(), PICK); }
                catch (ActivityNotFoundException e) { filePicker.onReceiveValue(null); filePicker = null; }
                return true;
            }
            @Override public boolean onCreateWindow(WebView view, boolean dialog, boolean userGesture, android.os.Message result) {
                if (!userGesture) return false;
                WebView.HitTestResult hit = view.getHitTestResult();
                if (hit != null && hit.getExtra() != null) openExternal(Uri.parse(hit.getExtra()));
                return false;
            }
            // a video's full-screen button
            @Override public void onShowCustomView(View view, CustomViewCallback done) {
                hideFull();
                fullView = view;
                fullDone = done;
                view.setBackgroundColor(0xff000000);
                root.addView(view, new FrameLayout.LayoutParams(-1, -1));
            }
            @Override public void onHideCustomView() { hideFull(); }
        });
        driveWeb.setDownloadListener((url, agent, disposition, mime, length) -> {
            Uri uri = Uri.parse(url);
            if (!driveOrigin.equals(originOf(uri))) return;
            enqueueDownload(uri, disposition, mime, android.webkit.CookieManager.getInstance().getCookie(url), agent);
        });
        driveBox.addView(driveWeb, new LinearLayout.LayoutParams(-1, 0, 1f));
        // above the Pocket page, under the native screens (an offline or update screen still shows over it)
        root.addView(driveBox, 1, new FrameLayout.LayoutParams(-1, -1));
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK && filePicker != null) {
            filePicker.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            filePicker = null;
        }
    }

    private void saveDownload(String url, String disposition, String mime) {
        Uri uri = Uri.parse(url);
        if (!sameOrigin(uri) || uri.getPath() == null || !uri.getPath().startsWith("/api/share/file/")) return;
        enqueueDownload(uri, disposition, mime, null, null);
    }

    /** Saves a file to Downloads with Android's download manager (a notification shows progress and the result). */
    private void enqueueDownload(Uri uri, String disposition, String mime, String cookie, String agent) {
        // The hub serves attachments as octet-stream. Passing that MIME type to URLUtil would replace .png with .bin.
        Matcher encoded = UTF8_FILENAME.matcher(disposition == null ? "" : disposition);
        String filename = (encoded.find() ? Uri.decode(encoded.group(1).trim()) : URLUtil.guessFileName(uri.toString(), disposition, null))
            .replaceAll("[\\\\/\\p{Cntrl}]", "_");
        if (filename.isEmpty() || filename.equals(".") || filename.equals("..")) filename = "Sanad download";
        try {
            DownloadManager.Request request = new DownloadManager.Request(uri).setTitle(filename)
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, filename);
            if (mime != null && !mime.isEmpty()) request.setMimeType(mime);
            if (cookie != null && !cookie.isEmpty()) request.addRequestHeader("Cookie", cookie);
            if (agent != null && !agent.isEmpty()) request.addRequestHeader("User-Agent", agent);
            ((DownloadManager)getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            toast("Saving " + filename + " to Downloads");
        } catch (RuntimeException e) { toast("Couldn't start the download"); }
    }

    // ================================================================== screens

    private void showWeb() {
        state = State.WEB;
        stopCloud();
        web.setVisibility(View.VISIBLE);
        if (screen.getVisibility() == View.VISIBLE) {
            screen.animate().alpha(0f).setDuration(180).withEndAction(() -> {
                if (state == State.WEB) { screen.setVisibility(View.GONE); screen.setAlpha(1f); }
            }).start();
        }
        scheduleCheck();
    }

    private LinearLayout page(boolean dimCloud) {
        stopCloud();
        screen.animate().cancel();
        screen.setAlpha(1f);
        screen.setVisibility(View.VISIBLE);
        screen.removeAllViews();
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.CENTER_VERTICAL);
        col.setPadding(dp(28), dp(32), dp(28), dp(32));
        screen.addView(col, new ScrollView.LayoutParams(-1, -2));
        ImageView cloud = new ImageView(this);
        cloud.setImageResource(R.drawable.app_fg);
        cloud.setContentDescription("Sanad");
        if (dimCloud) {
            ColorMatrix grey = new ColorMatrix();
            grey.setSaturation(0.15f);
            cloud.setColorFilter(new ColorMatrixColorFilter(grey));
            cloud.setAlpha(0.55f);
        }
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(dp(168), dp(168));
        size.bottomMargin = -dp(16);                        // the picture has the adaptive icon's safe-zone padding
        col.addView(cloud, size);
        cloudAnim = ObjectAnimator.ofFloat(cloud, "translationY", 0f, -dp(dimCloud ? 3 : 6));
        cloudAnim.setDuration(dimCloud ? 2400 : 1700);
        cloudAnim.setRepeatCount(7);                        // a few bobs, then still (battery; lets the UI go idle)
        cloudAnim.setRepeatMode(ValueAnimator.REVERSE);
        cloudAnim.setInterpolator(new AccelerateDecelerateInterpolator());
        cloudAnim.start();
        return col;
    }

    private ObjectAnimator cloudAnim;

    private void stopCloud() {
        if (cloudAnim != null) { cloudAnim.cancel(); cloudAnim = null; }
    }

    private TextView title(LinearLayout col, String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(0xffffffff);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 26);
        t.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        t.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        lp.topMargin = dp(4);
        col.addView(t, lp);
        return t;
    }

    private TextView body(LinearLayout col, String text, int color, float sp, int top) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(color);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setGravity(Gravity.CENTER);
        t.setLineSpacing(0, 1.2f);
        t.setMaxWidth(dp(380));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
        lp.topMargin = dp(top);
        col.addView(t, lp);
        return t;
    }

    private Button button(LinearLayout col, String text, int kind, Runnable action) {
        // kind 0 = primary (Sanad Blue, ink text), 1 = secondary (outlined), 2 = quiet (blue text only)
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setStateListAnimator(null);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        b.setMinHeight(dp(52));
        b.setMinimumHeight(dp(52));
        b.setPadding(dp(24), 0, dp(24), 0);
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(dp(26));
        if (kind == 0) { bg.setColor(BLUE); b.setTextColor(INK); }
        else if (kind == 1) { bg.setColor(CARD2); bg.setStroke(dp(1), 0x1fffffff); b.setTextColor(TEXT); }
        else { bg.setColor(0x00000000); b.setTextColor(BLUE); }
        GradientDrawable mask = new GradientDrawable();
        mask.setCornerRadius(dp(26));
        mask.setColor(0xffffffff);
        b.setBackground(new RippleDrawable(ColorStateList.valueOf(kind == 0 ? 0x33000000 : 0x26ffffff), bg, mask));
        b.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(kind == 0 ? 28 : 12);
        LinearLayout holder = new LinearLayout(this);       // keeps buttons phone-width on a wide / landscape screen
        holder.setGravity(Gravity.CENTER_HORIZONTAL);
        holder.addView(b, new LinearLayout.LayoutParams(Math.min(dp(360), getResources().getDisplayMetrics().widthPixels - dp(56)), -2));
        col.addView(holder, lp);
        return b;
    }

    private ProgressBar spinner(LinearLayout col) {
        ProgressBar p = new ProgressBar(this);
        p.setIndeterminateTintList(ColorStateList.valueOf(BLUE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(30), dp(30));
        lp.topMargin = dp(28);
        col.addView(p, lp);
        return p;
    }

    private void showWelcome() {
        state = State.WELCOME;
        generation++;
        ui.removeCallbacks(retryTick);
        web.setVisibility(View.INVISIBLE);
        LinearLayout col = page(false);
        title(col, "Sanad");
        body(col, "Send photos, files and notes between this phone and your PC, and control Sanad from anywhere.", MUTED, 16, 10);
        button(col, "Find my PC", 0, this::scan);
        button(col, "Enter the address", 1, this::askAddress);
        body(col, "Your PC must be on with Sanad running. At home the phone finds it on your Wi-Fi; away from home it uses Tailscale.",
            0xff6f7580, 13, 28);
    }

    private void showConnecting(String target) {
        if (state == State.CONNECTING && screen.getVisibility() == View.VISIBLE) return;
        state = State.CONNECTING;
        web.setVisibility(View.INVISIBLE);
        String pc = Hub.pcName(this);
        LinearLayout col = page(false);
        title(col, pc.isEmpty() ? "Connecting…" : "Connecting to " + pc);
        body(col, Hub.label(target) + " · " + Hub.hostOf(target), MUTED, 15, 8);
        spinner(col);
    }

    private TextView retryLine;
    private final Runnable retryTick = new Runnable() {
        @Override public void run() {
            if (state != State.OFFLINE) return;
            long left = (retryAt - System.currentTimeMillis() + 999) / 1000;
            if (left <= 0) { connect(true); return; }       // stays on this screen while it tries
            if (retryLine != null) retryLine.setText("Trying again in " + left + " s");
            ui.postDelayed(this, 1000);
        }
    };

    private void showOffline(List<String> tried, int httpCode) {
        if (scanCancel != null) scanCancel.set(true);
        state = State.OFFLINE;
        ui.removeCallbacks(checkTick);
        web.setVisibility(View.INVISIBLE);
        web.stopLoading();
        pageShown = false;
        String pc = Hub.pcName(this);
        LinearLayout col = page(true);
        title(col, "Can't reach " + (pc.isEmpty() ? "your PC" : pc));
        StringBuilder why = new StringBuilder();
        if (httpCode == 403) why.append("The PC turned this phone away. Away from home, open Tailscale on this phone and sign in to the same account as the PC.");
        else if (httpCode == 404) why.append("The PC answered, but its Sanad is too old for this app. Update Sanad on the PC.");
        else if (httpCode > 0) why.append("The PC answered with an error (").append(httpCode).append("). Restart Sanad on the PC.");
        else {
            why.append("Make sure the PC is on and Sanad is running.");
            if (!Hub.onWifi(this) && Hub.away(this) == null) why.append(" Away from home you need Tailscale on both devices.");
            else if (!Hub.onWifi(this)) why.append(" Away from home, check that Tailscale is connected on this phone.");
        }
        body(col, why.toString(), MUTED, 15, 10);
        StringBuilder where = new StringBuilder("Tried ");
        for (int i = 0; i < tried.size(); i++) {
            if (i > 0) where.append(i == tried.size() - 1 ? " and " : ", ");
            where.append(Hub.label(tried.get(i))).append(" (").append(Hub.hostOf(tried.get(i))).append(")");
        }
        if (!tried.isEmpty()) body(col, where.toString(), 0xff6f7580, 13, 12);
        button(col, "Try again", 0, () -> connect(false));
        button(col, "Change PC", 1, this::askAddress);
        retryLine = body(col, "", 0xff6f7580, 13, 18);
        int wait = RETRY_S[Math.min(retries, RETRY_S.length - 1)];
        retries++;
        retryAt = System.currentTimeMillis() + wait * 1000L;
        ui.removeCallbacks(retryTick);
        retryTick.run();
    }

    // ================================================================== finding the PC

    private void scan() {
        if (scanCancel != null) scanCancel.set(true);
        AtomicBoolean cancel = new AtomicBoolean(false);
        scanCancel = cancel;
        state = State.SCANNING;
        generation++;
        ui.removeCallbacks(retryTick);
        web.setVisibility(View.INVISIBLE);
        LinearLayout col = page(false);
        title(col, "Looking for your PC");
        TextView line = body(col, "Asking every device on this Wi-Fi for Sanad…", MUTED, 15, 8);
        ProgressBar bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setProgressTintList(ColorStateList.valueOf(BLUE));
        bar.setProgressBackgroundTintList(ColorStateList.valueOf(LINE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(Math.min(dp(280), getResources().getDisplayMetrics().widthPixels - dp(56)), dp(6));
        lp.topMargin = dp(28);
        col.addView(bar, lp);
        button(col, "Cancel", 2, () -> { cancel.set(true); showWelcome(); });
        net.execute(() -> {
            List<Hub.Hello> found = Hub.scan(this, (done, total) -> ui.post(() -> {
                if (!cancel.get()) bar.setProgress(done * 1000 / Math.max(1, total));
            }), cancel);
            ui.post(() -> {
                if (cancel.get() || state != State.SCANNING) return;
                if (found == null) showNotFound(true);
                else if (found.isEmpty()) showNotFound(false);
                else showFound(found);
            });
        });
        if (Hub.wifiAddress(this) == null) line.setText("This phone isn't on Wi-Fi.");
    }

    private void showFound(List<Hub.Hello> found) {
        state = State.FOUND;
        LinearLayout col = page(false);
        title(col, found.size() == 1 ? "Found your PC" : "Found " + found.size() + " PCs");
        body(col, found.size() == 1 ? "Is this the one?" : "Pick yours.", MUTED, 15, 8);
        for (Hub.Hello h : found) {
            LinearLayout card = new LinearLayout(this);
            card.setOrientation(LinearLayout.HORIZONTAL);
            card.setGravity(Gravity.CENTER_VERTICAL);
            card.setPadding(dp(18), dp(14), dp(14), dp(14));
            GradientDrawable bg = new GradientDrawable();
            bg.setCornerRadius(dp(20));
            bg.setColor(CARD);
            bg.setStroke(dp(1), LINE);
            GradientDrawable mask = new GradientDrawable();
            mask.setCornerRadius(dp(20));
            mask.setColor(0xffffffff);
            card.setBackground(new RippleDrawable(ColorStateList.valueOf(0x26ffffff), bg, mask));
            card.setClickable(true);
            card.setFocusable(true);
            LinearLayout words = new LinearLayout(this);
            words.setOrientation(LinearLayout.VERTICAL);
            TextView name = new TextView(this);
            name.setText(h.pc.isEmpty() ? "Sanad" : h.pc);
            name.setTextColor(TEXT);
            name.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
            name.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
            words.addView(name);
            TextView where = new TextView(this);
            where.setText(Hub.hostOf(h.origin) + (h.tailscale != null ? "  ·  Tailscale ready" : ""));
            where.setTextColor(MUTED);
            where.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            words.addView(where);
            card.addView(words, new LinearLayout.LayoutParams(0, -2, 1));
            TextView go = new TextView(this);
            go.setText("Connect");
            go.setTextColor(BLUE);
            go.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
            go.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
            card.addView(go);
            card.setContentDescription("Connect to " + name.getText() + " at " + Hub.hostOf(h.origin));
            card.setOnClickListener(v -> { Hub.save(this, h.origin, h.pc, h); connected(h, false); });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(Math.min(dp(360), getResources().getDisplayMetrics().widthPixels - dp(56)), -2);
            lp.topMargin = dp(14);
            col.addView(card, lp);
        }
        button(col, "Search again", 1, this::scan);
        button(col, "Enter the address", 2, this::askAddress);
    }

    private void showNotFound(boolean noWifi) {
        state = State.NOT_FOUND;
        LinearLayout col = page(true);
        title(col, noWifi ? "Not on Wi-Fi" : "No PC found");
        body(col, noWifi
            ? "Connect this phone to your home Wi-Fi to find the PC, or enter its Tailscale address."
            : "Sanad didn't answer on this Wi-Fi. Check that the PC is on, Sanad is running and both are on the same network.",
            MUTED, 15, 10);
        button(col, "Search again", 0, this::scan);
        button(col, "Enter the address", 1, this::askAddress);
        if (Hub.configured(this)) button(col, "Back", 2, () -> connect(false));
    }

    /** Type the address by hand (shown in /admin → Share on the PC). It's checked before it's saved. */
    private void askAddress() {
        EditText input = new EditText(this);
        input.setSingleLine();
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setImeOptions(EditorInfo.IME_ACTION_GO);
        input.setHint("192.168.1.10 or 100.x.y.z");
        input.setTextColor(TEXT);
        input.setHintTextColor(0xff6f7580);
        input.setBackgroundTintList(ColorStateList.valueOf(BLUE));
        String now = origin.isEmpty() ? Hub.last(this) : origin;
        if (now != null) input.setText(Hub.hostOf(now));
        input.setSelectAllOnFocus(true);
        TextView help = new TextView(this);
        help.setText("On the PC open Sanad → Share and type the Wi-Fi address (at home) or the Tailscale address (100.…). The port is 8765 unless you changed it.");
        help.setTextColor(MUTED);
        help.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        help.setLineSpacing(0, 1.15f);
        TextView error = new TextView(this);
        error.setTextColor(BAD);
        error.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        error.setVisibility(View.GONE);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(8), dp(24), 0);
        box.addView(help);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(12);
        box.addView(input, lp);
        box.addView(error);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("PC address").setView(box)
            .setNegativeButton("Cancel", null).setNeutralButton("Find on Wi-Fi", (d, w) -> scan())
            .setPositiveButton("Connect", null).create();
        boolean[] checked = {false};
        Runnable go = () -> {
            String chosen = Hub.validOrNull(input.getText().toString());
            if (chosen == null) {
                error.setText("Use the PC's home (192.168…, 10…, 172.16–31…) or Tailscale (100.64–127…) address.");
                error.setVisibility(View.VISIBLE);
                return;
            }
            Button ok = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
            if (checked[0]) {                                  // "Save anyway": e.g. Tailscale is off right now
                Hub.save(this, chosen, null, null);
                dialog.dismiss();
                origin = "";
                connect(false);
                return;
            }
            ok.setEnabled(false);
            error.setTextColor(MUTED);
            error.setText("Checking…");
            error.setVisibility(View.VISIBLE);
            net.execute(() -> {
                Hub.Hello h = null;
                int code = 0;
                try { h = Hub.hello(chosen, 4000, 5000); }
                catch (Hub.HttpError e) { code = e.code; }
                catch (IOException | RuntimeException e) { /* nothing answered */ }
                Hub.Hello found = h;
                int http = code;
                ui.post(() -> {
                    if (!dialog.isShowing()) return;
                    ok.setEnabled(true);
                    if (found != null) {
                        Hub.save(this, chosen, found.pc, found);
                        dialog.dismiss();
                        connected(found, false);
                        return;
                    }
                    error.setTextColor(BAD);
                    error.setText(http == 403 ? "The PC turned this phone away (403). On Tailscale, sign this phone in to the same account."
                        : http > 0 ? "Something answered, but not Sanad (" + http + ")."
                        : "Sanad didn't answer there. Check the address, and that the PC is on.");
                    ok.setText("Save anyway");
                    checked[0] = true;
                });
            });
        };
        input.setOnEditorActionListener((v, action, ev) -> { go.run(); return true; });
        input.addTextChangedListener(new android.text.TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int a, int b, int c) {}
            @Override public void onTextChanged(CharSequence s, int a, int b, int c) {}
            @Override public void afterTextChanged(android.text.Editable s) {
                if (!checked[0]) return;
                checked[0] = false;
                Button ok = dialog.getButton(AlertDialog.BUTTON_POSITIVE);
                if (ok != null) ok.setText("Connect");
                error.setVisibility(View.GONE);
            }
        });
        dialog.setOnShowListener(unused -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> go.run()));
        dialog.show();
        input.requestFocus();
        if (dialog.getWindow() != null) dialog.getWindow().setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_VISIBLE);
    }

    // ================================================================== menu

    private void showMenu() {
        PopupMenu menu = new PopupMenu(this, menuAnchor, Gravity.END);
        menu.getMenu().add(0, 1, 0, "Reload");
        menu.getMenu().add(0, 2, 1, "Change PC…");
        menu.getMenu().add(0, 3, 2, "Find PC on Wi-Fi");
        menu.getMenu().add(0, 5, 3, "Check for update");
        menu.getMenu().add(0, 6, 4, "AI notifications").setCheckable(true).setChecked(AlertService.enabled(this));
        menu.getMenu().add(0, 4, 5, "About Sanad");
        menu.setOnMenuItemClickListener(item -> {
            switch (item.getItemId()) {
                case 1: web.reload(); break;
                case 2: askAddress(); break;
                case 3: scan(); break;
                case 5: checkUpdate(true); break;
                case 6: {
                    boolean on = !AlertService.enabled(this);
                    AlertService.setEnabled(this, on);
                    if (on) askNotifications();
                    toast(on ? "You'll get a notification when an AI on the PC asks you something"
                             : "No more AI notifications on this phone");
                    break;
                }
                default: about();
            }
            return true;
        });
        menu.show();
    }

    private void about() {
        String home = Hub.home(this), away = Hub.away(this), pc = Hub.pcName(this);
        StringBuilder text = new StringBuilder("Version ").append(version).append("\n\n");
        text.append("PC: ").append(pc.isEmpty() ? "unknown" : pc).append('\n');
        text.append("Home Wi-Fi: ").append(home == null ? "not known yet" : Hub.hostOf(home)).append('\n');
        text.append("Tailscale: ").append(away == null ? "not set up" : Hub.hostOf(away)).append('\n');
        if (!origin.isEmpty()) text.append("Using: ").append(Hub.label(origin)).append('\n');
        text.append("\nThe app switches between home and Tailscale by itself.");
        new AlertDialog.Builder(this).setTitle("Sanad").setMessage(text.toString())
            .setPositiveButton("Done", null).show();
    }

    // ================================================================== Update now (1.3)

    /** Ask the PC which Pocket build it has. asked = from the menu (always answers); otherwise quiet and at most once a
     *  minute, and only offers a build the user didn't put off with "Later". */
    private void checkUpdate(boolean asked) {
        if (origin.isEmpty()) { if (asked) toast("Not connected to the PC"); return; }
        long now = System.currentTimeMillis();
        if (!asked && (updating.get() || now - updateCheckedAt < 60000)) return;
        updateCheckedAt = now;
        String from = origin;
        net.execute(() -> {
            Updater.Latest found;
            try { found = Updater.latest(from); }
            catch (IOException | RuntimeException e) {
                if (asked) ui.post(() -> toast("Couldn't ask the PC. Try again."));
                return;
            }
            ui.post(() -> {
                if (isFinishing() || !from.equals(origin)) return;
                long mine = Updater.installedCode(this);
                if (found != null && found.code > mine) {
                    if (asked || found.code != laterCode) offerUpdate(found);
                } else if (asked) toast(found == null ? "The PC has no Sanad app build" : "You have the newest version (" + version + ")");
            });
        });
    }

    private void offerUpdate(Updater.Latest l) {
        if (updating.get() || (updateDialog != null && updateDialog.isShowing())) return;
        String pc = Hub.pcName(this);
        updateDialog = new AlertDialog.Builder(this).setTitle("Update Sanad?")
            .setMessage("A newer Sanad app (" + l.name + ", " + Math.max(1, l.size / 1024) + " KB) is ready on "
                + (pc.isEmpty() ? "your PC" : pc) + ". Sanad closes for a moment while it updates; then tap the \"Sanad updated\" notification (or the app) to open it. Your settings stay.")
            .setNegativeButton("Later", (d, w) -> laterCode = l.code)
            .setPositiveButton("Update now", (d, w) -> startUpdate(l)).show();
    }

    private void startUpdate(Updater.Latest l) {
        if (!getPackageManager().canRequestPackageInstalls()) {
            new AlertDialog.Builder(this).setTitle("Allow updates")
                .setMessage("Android asks once: turn on \"Allow from this source\" for Sanad, then come back here.")
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Open settings", (d, w) -> {
                    waitingAllow = l;
                    try { startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName()))); }
                    catch (ActivityNotFoundException e) { waitingAllow = null; toast("Couldn't open the setting"); }
                }).show();
            return;
        }
        if (origin.isEmpty()) { toast("Not connected to the PC"); return; }
        // the app is closed while Android replaces it: the "Sanad updated, tap to open" notification needs this
        if (Build.VERSION.SDK_INT >= 33 && waitingNotify == null
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            waitingNotify = l;
            requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, ASK_NOTIFY_UPDATE);
            return;
        }
        waitingNotify = null;
        if (!updating.compareAndSet(false, true)) return;
        String from = origin;
        AtomicBoolean cancel = new AtomicBoolean();
        ProgressBar bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        TextView line = new TextView(this);
        line.setText("Getting it from the PC…");
        line.setTextColor(0xffc9ced6);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(24), dp(12), dp(24), 0);
        box.addView(line);
        box.addView(bar);
        AlertDialog progress = new AlertDialog.Builder(this).setTitle("Updating Sanad").setView(box).setCancelable(false)
            .setNegativeButton("Cancel", (d, w) -> cancel.set(true)).show();
        net.execute(() -> {
            String error = null;
            try {
                Updater.install(this, from, l, (done, total) -> ui.post(() -> {
                    bar.setProgress((int)(done * 1000 / Math.max(1, total)));
                    line.setText((done * 100 / Math.max(1, total)) + "% of " + Math.max(1, total / 1024) + " KB");
                }), cancel);
            } catch (IOException e) { error = e.getMessage(); }
            String why = error;
            ui.post(() -> {
                if (why != null) {
                    updating.set(false);
                    progress.dismiss();
                    if (!cancel.get()) new AlertDialog.Builder(this).setTitle("Update didn't finish").setMessage(why)
                        .setNegativeButton("Close", null).setPositiveButton("Try again", (d, w) -> startUpdate(l)).show();
                } else {
                    line.setText("Android is installing it…");
                    bar.setProgress(1000);
                    ui.postDelayed(progress::dismiss, 1500);
                }
            });
        });
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == ASK_NOTIFY_UPDATE && waitingNotify != null) startUpdate(waitingNotify);   // allowed or not: update
    }

    /** Android's answer to the install session: ask the user (its own prompt), or the outcome. */
    private void updateResult(Intent intent) {
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm != null) {
                try { startActivity(confirm); return; } catch (ActivityNotFoundException ignored) { /* fall through */ }
            }
        }
        updating.set(false);
        if (status == PackageInstaller.STATUS_SUCCESS) { toast("Sanad is up to date"); return; }
        if (status == PackageInstaller.STATUS_FAILURE_ABORTED) { toast("Update cancelled"); return; }
        String msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        String why = status == PackageInstaller.STATUS_FAILURE_CONFLICT || status == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE
            ? "This build wasn't signed with Pocket's key (or is older), so Android kept the app you have."
            : "Android couldn't install it" + (msg == null || msg.isEmpty() ? "." : ": " + msg);
        new AlertDialog.Builder(this).setTitle("Update didn't finish").setMessage(why).setPositiveButton("Close", null).show();
    }


    // ================================================================== Android Share

    private void confirmShare() {
        Intent shared = pendingShare;
        if (shared == null || !Hub.configured(this)) return;
        pendingShare = null;
        LinkedHashSet<Uri> found = new LinkedHashSet<>();
        try {
            if (Intent.ACTION_SEND_MULTIPLE.equals(shared.getAction())) {
                ArrayList<Parcelable> streams = shared.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if (streams != null) for (Parcelable value : streams) if (value instanceof Uri) found.add((Uri)value);
            } else {
                Parcelable stream = shared.getParcelableExtra(Intent.EXTRA_STREAM);
                if (stream instanceof Uri) found.add((Uri)stream);
            }
        } catch (RuntimeException e) { toast("Couldn't read what was shared"); return; }
        ClipData clip = shared.getClipData();
        if (clip != null) for (int i = 0; i < clip.getItemCount(); i++) {
            Uri uri = clip.getItemAt(i).getUri();
            if (uri != null) found.add(uri);
        }
        found.removeIf(uri -> !"content".equals(uri.getScheme()));
        CharSequence note = shared.getCharSequenceExtra(Intent.EXTRA_TEXT);
        String text = note == null ? "" : note.toString().trim();
        if (found.isEmpty() && text.isEmpty()) { toast("Nothing to send"); return; }
        List<Uri> files = new ArrayList<>(found);
        String pc = Hub.pcName(this);
        String target = pc.isEmpty() ? "your PC" : pc;
        new AlertDialog.Builder(this).setTitle("Send to " + target + "?")
            .setMessage(describeShare(files, text))
            .setNegativeButton("Cancel", null).setPositiveButton("Send", (dialog, which) -> {
                askNotifications();
                List<String> targets = new ArrayList<>();
                if (!origin.isEmpty()) targets.add(origin);
                for (String c : Hub.candidates(this)) if (!targets.contains(c)) targets.add(c);
                try {
                    UploadService.send(this, targets, pc, files, text);
                    toast("Sending to " + target + "…");
                } catch (RuntimeException e) { toast("Couldn't start sending. Try again."); }
            }).show();
    }

    private String describeShare(List<Uri> files, String text) {
        int photos = 0, videos = 0;
        for (Uri u : files) {
            String type;
            try { type = getContentResolver().getType(u); } catch (RuntimeException e) { type = null; }
            if (type != null && type.startsWith("image/")) photos++;
            else if (type != null && type.startsWith("video/")) videos++;
        }
        int other = files.size() - photos - videos;
        List<String> parts = new ArrayList<>();
        if (photos > 0) parts.add(photos + (photos == 1 ? " photo" : " photos"));
        if (videos > 0) parts.add(videos + (videos == 1 ? " video" : " videos"));
        if (other > 0) parts.add(other + (other == 1 ? " file" : " files"));
        if (!text.isEmpty()) parts.add(text.length() > 80 ? "a note: \"" + text.substring(0, 77) + "…\"" : "a note: \"" + text + "\"");
        String what = parts.size() == 1 ? parts.get(0) : android.text.TextUtils.join(", ", parts.subList(0, parts.size() - 1))
            + " and " + parts.get(parts.size() - 1);
        return Character.toUpperCase(what.charAt(0)) + what.substring(1) + ". It lands on the Share shelf, and you'll get a notification when it's there.";
    }

    private void askNotifications() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[] {"android.permission.POST_NOTIFICATIONS"}, ASK_NOTIFY);
    }

    private void toast(String text) { Toast.makeText(this, text, Toast.LENGTH_SHORT).show(); }
}
