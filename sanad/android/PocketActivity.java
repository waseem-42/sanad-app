package app.sanad.pocket;

import android.Manifest;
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
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.Parcelable;
import android.os.SystemClock;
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
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONObject;

/** Sanad Pocket (the S22 app, 2026-12-04 rework). Native screens for everything that isn't the shelf: the first-run
 *  welcome that finds the PC on the Wi-Fi, connecting, and a branded "can't reach your PC" screen that retries by
 *  itself. Once the PC answers, a WebView shows http://PC:8765/pocket (sanad/web/pocket.*). The app remembers the
 *  PC's home (LAN) and Tailscale addresses and falls back between them; a health check every 15 s notices when the
 *  phone leaves home. Android Share goes through UploadService (foreground, progress notification, retries).
 *
 *  Security: the WebView only loads the chosen PC's origin (private LAN / Tailscale IPv4, see Hub.validate), has no
 *  file or content access and no JavaScript bridge; the page reaches the app only through two tapped links:
 *  "sanad-pocket:menu" (this menu), "sanad-pocket:drive?u=" (a Drive /d/ or /u/ page in the in-app Drive screen,
 *  see openDrive) and "sanad-pocket:mic?start|stop" (the Jarvis tab's mic button, see mic(): it records only after
 *  that tap, and the words come back through evaluateJavascript, not a bridge). "sanad-pocket:edge?on|off" needs no
 *  tap: it only moves where Android's Back swipe starts while the Jarvis tab shows (see edge()). Downloads are accepted only from /api/share/file/ on that origin, or from the open Drive page's. */
public final class PocketActivity extends Activity {
    private static final int PICK = 41, ASK_NOTIFY = 42, ASK_NOTIFY_UPDATE = 43, ASK_MIC = 44;
    private static final int BLUE = 0xff4c9aff, INK = 0xff06101f, TEXT = 0xffe9ebf1, MUTED = 0xffa4a9b6,
        CARD = 0xff0e0f12, CARD2 = 0xff17181c, LINE = 0xff1f2126, BAD = 0xffff8a80;
    private static final long CHECK_EVERY_MS = 15000;
    private static final long PAGE_TIMEOUT_MS = 25000;
    private static final int WRONG_PC = -1;
    private static final int[] RETRY_S = {5, 10, 20, 30};
    private static final Pattern UTF8_FILENAME = Pattern.compile("(?i)(?:^|;)\\s*filename\\*\\s*=\\s*UTF-8''([^;]+)");

    private enum State { WELCOME, SCANNING, FOUND, NOT_FOUND, CONNECTING, OFFLINE, WEB }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService net = Executors.newFixedThreadPool(4);
    private FrameLayout root;
    private WebView web;
    private ScrollView screen;
    private View menuAnchor;
    private State state = State.WELCOME;
    private String origin = "";
    private int generation, failures, retries;
    private boolean resumed, pageShown, pageFailed, connecting, checking, wifiAtConnect;
    private String loadingUrl;
    private AtomicBoolean scanCancel;
    // a stale home address (the router gave the PC a new one): a quiet Wi-Fi scan for the same PC, at most every 2 min
    private static final long RESCAN_EVERY_MS = 120000;
    private long rescanAt = -RESCAN_EVERY_MS;
    private final AtomicBoolean rescanCancel = new AtomicBoolean();
    private Hub.Hello foundAgain;                           // the same PC at a new address, waiting for a tap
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

    @SuppressWarnings("deprecation")   // the API 26 forms; the replacements need Android 13+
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
        menuAnchor.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);   // only where the menu pops up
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
        String tab;
        try { tab = intent == null ? null : intent.getStringExtra("tab"); }
        catch (RuntimeException e) { tab = null; }          // another app's Share intent with extras that don't unpack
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
        web.onResume();
        if (driveWeb != null && !driveOrigin.isEmpty()) driveWeb.onResume();
        if (cloudAnim != null && cloudAnim.isPaused()) cloudAnim.resume();
        if (state == State.OFFLINE) connect(false);
        else if (state == State.WEB) { networkReady(); checkUpdate(false); offerHideNote(); }
        else if (state == State.CONNECTING && loadingUrl != null) ui.postDelayed(pageTimeout, PAGE_TIMEOUT_MS);
        if (driveRetryPending) retryDrive.run();
        else if (!driveUrl.isEmpty() && driveStatus.getVisibility() == View.VISIBLE)
            ui.postDelayed(driveTimeout, PAGE_TIMEOUT_MS);
        AlertService.start(this);
        if (waitingAllow != null) {                         // back from "Allow from this source"
            Updater.Latest l = waitingAllow;
            waitingAllow = null;
            if (getPackageManager().canRequestPackageInstalls()) startUpdate(l);
            else toast("Updates need \"Allow from this source\" for Sanad");
        }
    }

    @Override protected void onPause() {
        resumed = false;
        stopMic(false);                                     // never records once the app leaves the screen
        ui.removeCallbacks(checkTick);
        ui.removeCallbacks(retryTick);                      // no retries in the background; onResume tries at once
        ui.removeCallbacks(networkReady);
        ui.removeCallbacks(retryDrive);
        ui.removeCallbacks(driveTimeout);
        ui.removeCallbacks(pageTimeout);
        web.onPause();
        if (driveWeb != null) driveWeb.onPause();
        if (cloudAnim != null && cloudAnim.isRunning()) cloudAnim.pause();
        super.onPause();
    }

    @SuppressWarnings("deprecation")   // the API 26 forms; the replacements need Android 13+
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
        rescanCancel.set(true);
        ui.removeCallbacksAndMessages(null);
        if (netWatch != null) {
            try { getSystemService(ConnectivityManager.class).unregisterNetworkCallback(netWatch); }
            catch (RuntimeException ignored) { /* already gone */ }
        }
        try { unregisterReceiver(updateStatus); } catch (RuntimeException ignored) { /* not registered */ }
        net.shutdownNow();
        stopCloud();
        cancelPicker();
        hideFull();
        root.removeView(web);
        web.destroy();
        if (driveWeb != null) { driveContent.removeView(driveWeb); driveWeb.destroy(); }
        super.onDestroy();
    }

    private static boolean isShare(Intent intent) {
        return intent != null && (Intent.ACTION_SEND.equals(intent.getAction()) || Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction()));
    }

    private int dp(float number) { return Math.round(number * getResources().getDisplayMetrics().density); }

    /** Still on screen (a network answer that comes back after the app closed must not touch dialogs or views). */
    private boolean alive() { return !isFinishing() && !isDestroyed(); }

    /** Network work off the main thread; after onDestroy the pool is shut down, so a late call is dropped, not a crash. */
    private void background(Runnable work) {
        try { net.execute(work); } catch (RejectedExecutionException e) { /* closing */ }
    }

    // ================================================================== connection

    /** Find the PC: the remembered addresses in order (home first on Wi-Fi). quiet = keep the page on screen while
     *  trying (a health check failed), only show the offline screen when nothing answers. */
    private void connect(boolean quiet) {
        if (!alive() || connecting) return;
        int gen = ++generation;
        checking = false;
        ui.removeCallbacks(retryTick);
        ui.removeCallbacks(checkTick);
        ui.removeCallbacks(pageTimeout);
        List<String> candidates = Hub.candidates(this);
        if (candidates.isEmpty()) { showWelcome(); return; }
        connecting = true;
        wifiAtConnect = Hub.onWifi(this);
        boolean onWifi = wifiAtConnect;
        if (quiet && state == State.OFFLINE) { if (retryLine != null) retryLine.setText("Trying now…"); }
        else if (!quiet || state != State.WEB) showConnecting(candidates.get(0));
        // after one round of "can't reach" on Wi-Fi, also look for the PC at a new address (see Hub.findAgain)
        long now = SystemClock.elapsedRealtime();
        boolean mayRescan = onWifi && retries >= 1 && now - rescanAt >= RESCAN_EVERY_MS;
        String expected = Hub.pcName(this);
        background(() -> {
            int httpCode = 0;
            for (String c : candidates) {
                try {
                    Hub.Hello h = Hub.hello(c, Hub.isTailscale(c) ? 4000 : 2500, 5000);
                    if (!Hub.matches(expected, h)) { httpCode = WRONG_PC; continue; }
                    String lan = Hub.validOrNull(h.lan);
                    if (onWifi && Hub.isTailscale(c) && lan != null && !Hub.isTailscale(lan) && !candidates.contains(lan)) {
                        try {
                            Hub.Hello home = Hub.hello(lan, 1500, 2500);
                            if (!h.pc.isEmpty() && h.pc.equalsIgnoreCase(home.pc)) h = home;
                        } catch (IOException | RuntimeException ignored) { /* keep the working Tailscale connection */ }
                    }
                    Hub.Hello found = h;
                    ui.post(() -> { if (gen == generation && alive()) connected(found, true); });
                    return;
                } catch (Hub.HttpError e) {
                    httpCode = e.code;
                } catch (IOException | RuntimeException e) { /* next address */ }
            }
            int code = httpCode;
            if (mayRescan && Hub.onWifi(this)) {
                ui.post(() -> {
                    if (gen == generation) {
                        rescanAt = SystemClock.elapsedRealtime();
                        if (state == State.OFFLINE && retryLine != null) retryLine.setText("Looking for your PC on this Wi-Fi…");
                    }
                });
                Hub.Hello again = null;
                try { again = Hub.findAgain(this, rescanCancel); } catch (RuntimeException ignored) { /* no luck */ }
                    if (again != null && !candidates.contains(again.origin)) {
                    Hub.Hello h = again;
                    boolean sure = Hub.trusted(this, h);
                    ui.post(() -> {
                        if (gen != generation || !alive()) return;
                        if (sure) connected(h, true);       // same PC (same Tailscale address): switch by itself
                        else { foundAgain = h; showOffline(candidates, 0); }    // ask with one tap
                    });
                    return;
                }
            }
            ui.post(() -> { if (gen == generation && alive()) showOffline(candidates, code); });
        });
    }

    private void connected(Hub.Hello h, boolean learn) {
        generation++;                                       // any older connect / check still running is now stale
        connecting = false;
        checking = false;
        wifiAtConnect = Hub.onWifi(this);
        if (learn) Hub.learn(this, h);
        failures = 0;
        foundAgain = null;
        // the retry wait goes back to 5 s only once the page has loaded (onPageFinished): a PC that answers the
        // check but can't serve the page must not be asked again every 5 s forever
        boolean moved = !h.origin.equals(origin);
        origin = h.origin;
        if (moved || !pageShown || pageFailed || state != State.WEB) {
            showConnecting(origin);
            pageShown = false;
            pageFailed = false;
            loadingUrl = origin + "/pocket" + (openTab.isEmpty() ? "" : "#" + openTab);
            web.loadUrl(loadingUrl);
            ui.removeCallbacks(pageTimeout);
            if (resumed) ui.postDelayed(pageTimeout, PAGE_TIMEOUT_MS);
            openTab = "";
        }
        scheduleCheck();
        if (resumed && wifiAtConnect != Hub.onWifi(this)) {
            ui.removeCallbacks(networkReady);
            ui.postDelayed(networkReady, 1000);
        }
        confirmShare();
        checkUpdate(false);
    }

    /** Health check of the address in use. urgent (back from the background): one miss tries the other address. */
    private void check(boolean urgent) {
        if (origin.isEmpty() || state != State.WEB || connecting || checking) return;
        checking = true;
        ui.removeCallbacks(checkTick);
        int gen = generation;
        String now = origin;
        String expected = Hub.pcName(this);
        background(() -> {
            Hub.Hello hello = null;
            try { hello = Hub.hello(now, 3000, 5000); } catch (IOException | RuntimeException ignored) { /* retry below */ }
            Hub.Hello found = hello;
            ui.post(() -> {
                if (gen != generation || state != State.WEB) return;
                checking = false;
                if (!resumed) return;
                if (found != null && Hub.matches(expected, found)) {
                    Hub.learn(this, found);
                    failures = 0;
                    scheduleCheck();
                    return;
                }
                failures++;
                if (urgent || failures >= 2) connect(true); else scheduleCheck();
            });
        });
    }

    private final Runnable checkTick = () -> check(false);
    private final Runnable pageTimeout = () -> {
        if (state == State.CONNECTING && loadingUrl != null) showOffline(Hub.candidates(this), 0);
    };

    private void networkReady() {
        if (!resumed || !alive()) return;
        if (state == State.OFFLINE) connect(true);
        else if (state == State.WEB) {
            if (wifiAtConnect != Hub.onWifi(this)) connect(true);
            else check(true);
        } else if (state == State.NOT_FOUND && waitingForWifi && Hub.onWifi(this)) scan();
        if (driveRetryPending) retryDrive.run();
    }

    private final Runnable networkReady = this::networkReady;

    private void scheduleCheck() {
        ui.removeCallbacks(checkTick);
        if (resumed) ui.postDelayed(checkTick, CHECK_EVERY_MS);
    }

    private void watchNetwork() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        if (cm == null) return;
        netWatch = new ConnectivityManager.NetworkCallback() {
            @Override public void onAvailable(Network network) {
                ui.removeCallbacks(networkReady);
                ui.postDelayed(networkReady, 1000);
            }
        };
        try { cm.registerDefaultNetworkCallback(netWatch); } catch (RuntimeException e) { netWatch = null; }
    }

    // ================================================================== the web page

    // The Jarvis chat list opens with a swipe from the left (1.10, 2026-12-08, user: "when I swipe from left to right I
    // can see my old chats"). With gesture navigation a swipe from the very left edge is Android's Back, which would
    // leave the app; while the Jarvis tab is showing the page sends "sanad-pocket:edge?on" (a hidden frame, no tap
    // needed: it only changes where Back's swipe starts) and the middle 200 dp of the left edge is kept for the page,
    // like Android's own side drawers do. "edge?off" on the other tabs. Back still works from the right edge and the
    // rest of the left edge, and with the buttons.
    private boolean edgeOn;

    private void edge(boolean on) {
        edgeOn = on;
        applyEdge();
    }

    private void applyEdge() {
        if (Build.VERSION.SDK_INT < 29 || web == null) return;
        if (!edgeOn || web.getHeight() == 0) {
            web.setSystemGestureExclusionRects(java.util.Collections.<android.graphics.Rect>emptyList());
            return;
        }
        float dp = getResources().getDisplayMetrics().density;
        int h = web.getHeight(), band = Math.min(h, (int) (200 * dp)), top = (h - band) / 2;
        web.setSystemGestureExclusionRects(java.util.Collections.singletonList(
            new android.graphics.Rect(0, top, (int) (32 * dp), top + band)));
    }

    private void makeWeb() {
        web = new WebView(this);
        web.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> { if (b - t != ob - ot) applyEdge(); });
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
                    else if (request.hasGesture() && view == web && ("mic?start".equals(what) || "mic?stop".equals(what)))
                        mic(what.substring(4));
                    else if (view == web && what != null && what.startsWith("edge?"))   // no gesture needed: harmless
                        edge(what.startsWith("edge?on"));
                    return true;
                }
                if (sameOrigin(uri)) return false;
                if (request.isForMainFrame() && request.hasGesture()) openExternal(uri);
                return true;
            }
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
                if (view == web && url != null && sameOrigin(Uri.parse(url)) && (state == State.CONNECTING || state == State.WEB))
                    loadingUrl = url;
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (view != web || pageFailed || url == null || !sameOrigin(Uri.parse(url))
                    || loadingUrl == null || !Uri.parse(loadingUrl).buildUpon().fragment(null).build()
                        .equals(Uri.parse(url).buildUpon().fragment(null).build())) return;
                pageShown = true;
                loadingUrl = null;
                ui.removeCallbacks(pageTimeout);
                retries = 0;
                if (state == State.CONNECTING || state == State.WEB) {
                    showWeb();
                    if (!openTab.isEmpty()) showTab(openTab);
                    if (resumed) offerHideNote();
                }
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                // the PC's page itself didn't load (/pocket, or /remote from the PC tab): a network error, never
                // Chrome's grey "Webpage not available" page. The native screen asks the PC again (home, then
                // Tailscale) and turns into "Can't reach" with Retry and its own retries when nothing answers.
                if (view != web || !request.isForMainFrame() || !sameOrigin(request.getUrl())
                    || !(state == State.WEB || state == State.CONNECTING)) return;
                showOffline(Hub.candidates(PocketActivity.this), 0);
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (view != web || !request.isForMainFrame() || !sameOrigin(request.getUrl())
                    || !(state == State.WEB || state == State.CONNECTING)) return;
                String path = request.getUrl().getPath();
                if (!"/pocket".equals(path) && (response.getStatusCode() < 500 || !"/remote".equals(path))) return;
                showOffline(Hub.candidates(PocketActivity.this), response.getStatusCode());
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                // the page's renderer crashed or was killed for memory: start a fresh WebView instead of the app dying
                root.removeView(view);
                view.destroy();
                if (view != web || !alive()) return true;
                filePicker = null;
                makeWeb();
                pageShown = false;
                loadingUrl = null;
                if (state == State.WEB || state == State.CONNECTING)
                    showOffline(Hub.candidates(PocketActivity.this), 0);
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                return pickFile(callback, params);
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

    // ================================================================== the mic button (2026-12-08)
    // The Jarvis tab's mic (user's choice: "PC's Whisper"): the page's "sanad-pocket:mic?start" / "mic?stop" links (a
    // real tap only). The page itself can't record: getUserMedia needs https and the hub is plain http on the LAN. This
    // records 16 kHz mono PCM, at most 60 s, only between those taps and only while the app is on screen; then it sends
    // it to the same PC (POST /api/pocket/chat/hear, its Whisper) and hands the words to the page with
    // SanadChat.mic(state, text): recording / working / text / empty / error / idle. Nothing is saved on the phone.
    private static final int MIC_RATE = 16000, MIC_MAX_BYTES = MIC_RATE * 2 * 60;
    private volatile boolean recording, sendHeard;
    private boolean micAsked;

    private void mic(String what) {
        if ("stop".equals(what)) { stopMic(true); return; }
        if (recording) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            micAsked = true;
            requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            return;
        }
        startMic();
    }

    private void startMic() {
        if (recording || !alive()) return;
        final AudioRecord rec;
        try {
            int min = AudioRecord.getMinBufferSize(MIC_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, MIC_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, Math.max(min, MIC_RATE));
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) {
                rec.release();
                micPage("error", "The microphone is busy. Try again.");
                return;
            }
            rec.startRecording();
        } catch (RuntimeException e) {                      // no permission after all, or the mic is taken
            micPage("error", "The microphone couldn't start. Try again.");
            return;
        }
        recording = true;
        sendHeard = false;
        final String to = origin;
        Thread t = new Thread(() -> {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[3200];
            while (recording && out.size() < MIC_MAX_BYTES) {
                int n = rec.read(buf, 0, buf.length);
                if (n > 0) out.write(buf, 0, n);
                else if (n < 0) break;
            }
            if (recording) {                                // 60 s or a mic error: send what was said
                recording = false;
                sendHeard = true;
                ui.post(() -> micPage("working", ""));
            }
            try { rec.stop(); } catch (RuntimeException ignored) { /* already stopped */ }
            rec.release();
            if (sendHeard && !to.isEmpty()) hear(out.toByteArray(), to);
        }, "sanad-mic");
        t.start();
        micPage("recording", "");
    }

    private void stopMic(boolean send) {
        if (!recording) return;
        sendHeard = send;
        recording = false;
        micPage(send ? "working" : "idle", "");
    }

    /** Background thread: the recording to the PC's Whisper, the words to the page. */
    private void hear(byte[] pcm, String to) {
        String state = "error", text = "Couldn't reach the PC. Try again.";
        HttpURLConnection http = null;
        try {
            http = (HttpURLConnection)new URL(to + "/api/pocket/chat/hear").openConnection();
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(8000);
            http.setReadTimeout(60000);
            http.setUseCaches(false);
            http.setDoOutput(true);
            http.setRequestMethod("POST");
            http.setRequestProperty("Content-Type", "application/octet-stream");
            http.setRequestProperty("User-Agent", "SanadPocket/" + version);
            http.setFixedLengthStreamingMode(pcm.length);
            try (OutputStream o = http.getOutputStream()) { o.write(pcm); }
            int code = http.getResponseCode();
            InputStream in = code < 400 ? http.getInputStream() : http.getErrorStream();
            JSONObject j = new JSONObject(in == null ? "{}" : Hub.read(in));
            if (code == 200 && j.optBoolean("ok")) {
                text = j.optString("text", "").trim();
                state = text.isEmpty() ? "empty" : "text";
            } else text = j.optString("text", "The PC couldn't write it down (HTTP " + code + ").");
        } catch (IOException | org.json.JSONException e) {
            /* the text above says so */
        } finally {
            if (http != null) http.disconnect();
        }
        final String s = state, words = text;
        ui.post(() -> micPage(s, words));
    }

    private void micPage(String state, String text) {
        if (web == null || !alive()) return;
        web.evaluateJavascript("window.SanadChat&&window.SanadChat.mic(" + JSONObject.quote(state) + ","
            + JSONObject.quote(text) + ")", null);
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
    private FrameLayout driveContent;
    private ScrollView driveStatusScroll;
    private LinearLayout driveStatus;
    private String driveOrigin = "";
    private String driveUrl = "";
    private int driveRetries;
    private boolean driveRetryPending;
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
        driveRetries = 0;
        loadDrive(link);
    }

    private void loadDrive(String link) {
        if (driveWeb == null) makeDrive();
        ui.removeCallbacks(retryDrive);
        driveRetryPending = false;
        driveUrl = link;
        Uri uri = Uri.parse(link);
        driveOrigin = originOf(uri);
        driveTitle.setText("Drive");
        driveBox.setVisibility(View.VISIBLE);
        driveWeb.onResume();
        driveWeb.clearHistory();
        showDriveStatus("Opening Drive…", null, false);
        driveWeb.loadUrl(link);
        ui.removeCallbacks(driveTimeout);
        if (resumed) ui.postDelayed(driveTimeout, PAGE_TIMEOUT_MS);
    }

    private void closeDrive() {
        ui.removeCallbacks(retryDrive);
        ui.removeCallbacks(driveTimeout);
        driveRetryPending = false;
        driveUrl = "";
        driveOrigin = "";
        hideFull();
        if (driveBox == null || driveBox.getVisibility() != View.VISIBLE) return;
        driveBox.setVisibility(View.GONE);
        driveWeb.stopLoading();
        driveWeb.loadUrl("about:blank");
        driveWeb.onPause();
    }

    private final Runnable retryDrive = () -> {
        if (resumed && driveRetryPending && !driveUrl.isEmpty()) loadDrive(driveUrl);
    };

    private final Runnable driveTimeout = () -> {
        if (!driveUrl.isEmpty() && !driveRetryPending) driveFailed("The link timed out. Check your connection and try again.");
    };

    private void driveFailed(String message) {
        if (driveUrl.isEmpty() || driveRetryPending) return;
        hideFull();
        ui.removeCallbacks(driveTimeout);
        driveRetryPending = true;
        if (driveWeb == null) makeDrive();
        else driveWeb.stopLoading();
        driveBox.setVisibility(View.VISIBLE);
        showDriveStatus("Can't open Drive", message, true);
        int wait = RETRY_S[Math.min(driveRetries, RETRY_S.length - 1)];
        if (driveRetries < RETRY_S.length) driveRetries++;
        if (resumed) ui.postDelayed(retryDrive, wait * 1000L);
    }

    private void showDriveStatus(String heading, String detail, boolean retry) {
        driveWeb.setVisibility(View.INVISIBLE);
        driveStatus.removeAllViews();
        title(driveStatus, heading);
        if (detail != null) body(driveStatus, detail, MUTED, 16, 10);
        if (retry) button(driveStatus, "Try again", 0, retryDrive);
        else spinner(driveStatus).setContentDescription("Opening Drive");
        driveStatusScroll.setVisibility(View.VISIBLE);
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
            String now = driveRetryPending ? driveUrl : driveWeb.getUrl();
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
                if (view != driveWeb || !request.isForMainFrame() || !driveOrigin.equals(originOf(request.getUrl()))) return;
                driveFailed("Check that the PC is on, Sanad is running and this phone is connected.");
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (view != driveWeb || !request.isForMainFrame() || !driveOrigin.equals(originOf(request.getUrl()))) return;
                int code = response.getStatusCode();
                if (code >= 500) driveFailed("Drive returned an error (" + code + "). It will try again.");
                // Drive's own 4xx pages provide link-specific messages and password entry.
            }
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
                if (view == driveWeb && !driveRetryPending && url != null && isDriveLink(Uri.parse(url))) driveUrl = url;
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (view != driveWeb || driveRetryPending || driveUrl.isEmpty()
                    || url == null || !driveOrigin.equals(originOf(Uri.parse(url)))) return;
                ui.removeCallbacks(driveTimeout);
                driveRetries = 0;
                driveStatusScroll.setVisibility(View.GONE);
                driveWeb.setVisibility(View.VISIBLE);
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                if (view != driveWeb || !alive()) return true;
                root.removeView(driveBox);
                driveContent.removeView(view);
                filePicker = null;
                view.destroy();
                driveWeb = null;
                driveBox = null;
                driveRetryPending = false;
                if (!driveUrl.isEmpty()) driveFailed("Drive stopped responding. It will try again.");
                return true;
            }
        });
        driveWeb.setWebChromeClient(new WebChromeClient() {
            @Override public void onReceivedTitle(WebView view, String title) {
                if (view == driveWeb && title != null && !title.isEmpty() && !title.startsWith("http")) driveTitle.setText(title);
            }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                return pickFile(callback, params);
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
        driveContent = new FrameLayout(this);
        driveContent.addView(driveWeb, new FrameLayout.LayoutParams(-1, -1));
        driveStatusScroll = new ScrollView(this);
        driveStatusScroll.setFillViewport(true);
        driveStatus = new LinearLayout(this);
        driveStatus.setGravity(Gravity.CENTER);
        driveStatus.setOrientation(LinearLayout.VERTICAL);
        driveStatus.setPadding(dp(28), dp(24), dp(28), dp(24));
        driveStatusScroll.addView(driveStatus, new ScrollView.LayoutParams(-1, -2));
        driveContent.addView(driveStatusScroll, new FrameLayout.LayoutParams(-1, -1));
        driveStatusScroll.setVisibility(View.GONE);
        driveBox.addView(driveContent, new LinearLayout.LayoutParams(-1, 0, 1f));
        root.addView(driveBox, new FrameLayout.LayoutParams(-1, -1));
    }

    private boolean pickFile(ValueCallback<Uri[]> callback, WebChromeClient.FileChooserParams params) {
        cancelPicker();
        filePicker = callback;
        try { startActivityForResult(params.createIntent(), PICK); }
        catch (RuntimeException e) { cancelPicker(); toast("Couldn't open the file picker"); }
        return true;
    }

    private void cancelPicker() {
        ValueCallback<Uri[]> pending = filePicker;
        filePicker = null;
        if (pending != null) pending.onReceiveValue(null);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK && filePicker != null) {
            ValueCallback<Uri[]> pending = filePicker;
            filePicker = null;
            Uri[] picked = null;
            try { picked = WebChromeClient.FileChooserParams.parseResult(result, data); }
            catch (RuntimeException e) { toast("Couldn't read the selected files"); }
            pending.onReceiveValue(picked);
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
        if (!resumed) cloudAnim.pause();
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
        if (Build.VERSION.SDK_INT >= 28) t.setAccessibilityHeading(true);   // TalkBack: jump between screens' titles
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
        p.setContentDescription("Connecting");
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(30), dp(30));
        lp.topMargin = dp(28);
        col.addView(p, lp);
        return p;
    }

    private void showWelcome() {
        state = State.WELCOME;
        generation++;
        connecting = false;
        checking = false;
        foundAgain = null;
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
    private final Runnable retryTick = () -> { if (state == State.OFFLINE && resumed) connect(true); };

    private void showOffline(List<String> tried, int httpCode) {
        if (scanCancel != null) scanCancel.set(true);
        generation++;
        connecting = false;
        checking = false;
        state = State.OFFLINE;
        ui.removeCallbacks(checkTick);
        ui.removeCallbacks(pageTimeout);
        loadingUrl = null;
        pageFailed = true;
        web.setVisibility(View.INVISIBLE);
        web.stopLoading();
        pageShown = false;
        String pc = Hub.pcName(this);
        LinearLayout col = page(true);
        title(col, "Can't reach " + (pc.isEmpty() ? "your PC" : pc));
        StringBuilder why = new StringBuilder();
        if (httpCode == WRONG_PC) why.append("A saved address now belongs to a different Sanad PC. Search over Wi-Fi or enter the correct address.");
        else if (httpCode == 403) why.append("The PC turned this phone away. Away from home, open Tailscale on this phone and sign in to the same account as the PC.");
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
        Hub.Hello again = foundAgain;
        if (again != null && !tried.contains(again.origin)) {
            // the same PC answered at a new address on this Wi-Fi (Hub.findAgain): one tap to use it
            String name = again.pc.isEmpty() ? "your PC" : again.pc;
            body(col, "Found " + name + " at a new address on this Wi-Fi: " + Hub.hostOf(again.origin) + ".", TEXT, 15, 14);
            button(col, "Use the new address", 0, () -> { Hub.save(this, again.origin, again.pc, again); connected(again, false); });
            button(col, "Try again", 1, () -> connect(false));
        } else button(col, "Try again", 0, () -> connect(false));
        button(col, "Change PC", 1, this::askAddress);
        retryLine = body(col, "", 0xff6f7580, 13, 18);
        int wait = RETRY_S[Math.min(retries, RETRY_S.length - 1)];
        if (retries < RETRY_S.length) retries++;
        ui.removeCallbacks(retryTick);
        retryLine.setText(resumed ? "Trying again in " + wait + " s" : "Tries again when you come back");
        if (resumed) ui.postDelayed(retryTick, wait * 1000L);
    }

    // ================================================================== finding the PC

    private boolean waitingForWifi;

    private void scan() {
        if (scanCancel != null) scanCancel.set(true);
        AtomicBoolean cancel = new AtomicBoolean(false);
        scanCancel = cancel;
        state = State.SCANNING;
        generation++;
        connecting = false;
        checking = false;
        ui.removeCallbacks(retryTick);
        web.setVisibility(View.INVISIBLE);
        LinearLayout col = page(false);
        title(col, "Looking for your PC");
        body(col, "Looking for Sanad on this Wi-Fi…", MUTED, 15, 8);
        ProgressBar bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setContentDescription("Search progress");
        bar.setProgressTintList(ColorStateList.valueOf(BLUE));
        bar.setProgressBackgroundTintList(ColorStateList.valueOf(LINE));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(Math.min(dp(280), getResources().getDisplayMetrics().widthPixels - dp(56)), dp(6));
        lp.topMargin = dp(28);
        col.addView(bar, lp);
        // Cancel goes back to the page when a PC is known (onBackPressed does the same), else to the welcome
        button(col, "Cancel", 2, () -> { cancel.set(true); if (Hub.configured(this)) connect(false); else showWelcome(); });
        background(() -> {
            List<Hub.Hello> result;
            try {
                result = Hub.scan(this, (done, total) -> ui.post(() -> {
                    if (!cancel.get()) bar.setProgress(Math.max(bar.getProgress(), done * 1000 / Math.max(1, total)));
                }), cancel);
            } catch (RuntimeException e) { result = java.util.Collections.emptyList(); }
            List<Hub.Hello> found = result;
            ui.post(() -> {
                if (cancel.get() || state != State.SCANNING || !alive()) return;
                if (found == null) showNotFound(true);
                else if (found.isEmpty()) showNotFound(false);
                else showFound(found);
            });
        });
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
            card.setMinimumHeight(dp(64));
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
        waitingForWifi = noWifi;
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
            background(() -> {
                Hub.Hello h = null;
                int code = 0;
                try { h = Hub.hello(chosen, 4000, 5000); }
                catch (Hub.HttpError e) { code = e.code; }
                catch (IOException | RuntimeException e) { /* nothing answered */ }
                Hub.Hello found = h;
                int http = code;
                ui.post(() -> {
                    if (!alive() || !dialog.isShowing()) return;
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
        if (AlertService.enabled(this) && AlertService.noteShown(this)) menu.getMenu().add(0, 7, 5, "Hide the \"Connected\" note");
        menu.getMenu().add(0, 4, 6, "About Sanad");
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
                case 7: openHideNote(); break;
                default: about();
            }
            return true;
        });
        menu.show();
    }

    /** The "Sanad is connected" note (AlertService): Android only lets the user switch it off, so ask once, with the
     *  switch one tap away (2026-12-07, user: "I don't need any unnecessary notifications on my phone"). */
    private void offerHideNote() {
        android.content.SharedPreferences p = getSharedPreferences("pocket", MODE_PRIVATE);
        if (p.getBoolean("offered_hide_note", false) || !AlertService.enabled(this) || !AlertService.noteShown(this)) return;
        p.edit().putBoolean("offered_hide_note", true).apply();
        new AlertDialog.Builder(this).setTitle("Hide the \"Connected\" note?")
            .setMessage("Android shows a note for anything that keeps running, so Sanad can tell you when Claude or Codex "
                + "asks you something. On the next screen, switch it off and it's gone for good. AI alerts keep working.")
            .setNegativeButton("Not now", null).setPositiveButton("Hide it", (d, w) -> openHideNote()).show();
    }

    private void openHideNote() {
        try { startActivity(AlertService.hideNote(this)); }
        catch (ActivityNotFoundException e) { toast("Long-press the note, then turn off Background connection"); }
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
        background(() -> {
            Updater.Latest found;
            try { found = Updater.latest(from); }
            catch (IOException | RuntimeException e) {
                if (asked) ui.post(() -> { if (alive()) toast("Couldn't ask the PC. Try again."); });
                return;
            }
            ui.post(() -> {
                if (!alive() || !from.equals(origin)) return;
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
        bar.setContentDescription("Update progress");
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
        long[] shownAt = {0};
        Runnable work = () -> {
            String error = null;
            try {
                Updater.install(this, from, l, (done, total) -> {
                    long now = android.os.SystemClock.elapsedRealtime();
                    if (done < total && now - shownAt[0] < 200) return;     // ~5 repaints a second, not one per 64 KB
                    shownAt[0] = now;
                    ui.post(() -> {
                        bar.setProgress((int)(done * 1000 / Math.max(1, total)));
                        line.setText((done * 100 / Math.max(1, total)) + "% of " + Math.max(1, total / 1024) + " KB");
                    });
                }, cancel);
            } catch (IOException e) { error = e.getMessage() == null ? "The connection to the PC dropped. Try again." : e.getMessage(); }
            String why = error;
            ui.post(() -> {
                if (!alive()) { updating.set(false); return; }
                if (why != null) {
                    updating.set(false);
                    progress.dismiss();
                    if (!cancel.get()) new AlertDialog.Builder(this).setTitle("Update didn't finish").setMessage(why)
                        .setNegativeButton("Close", null).setPositiveButton("Try again", (d, w) -> startUpdate(l)).show();
                } else {
                    line.setText("Android is installing it…");
                    bar.setProgress(1000);
                    ui.postDelayed(() -> { if (alive() && progress.isShowing()) progress.dismiss(); }, 1500);
                }
            });
        };
        try { net.execute(work); }
        catch (RejectedExecutionException e) { updating.set(false); progress.dismiss(); }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == ASK_NOTIFY_UPDATE && waitingNotify != null) startUpdate(waitingNotify);   // allowed or not: update
        if (request == ASK_MIC && micAsked) {
            micAsked = false;
            if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) startMic();
            else micPage("error", "Sanad needs the microphone for this. Allow it in Settings → Apps → Sanad → Permissions.");
        }
    }

    /** Android's answer to the install session: ask the user (its own prompt), or the outcome. */
    @SuppressWarnings("deprecation")   // the API 26 forms; the replacements need Android 13+
    private void updateResult(Intent intent) {
        if (intent == null || !alive()) { updating.set(false); return; }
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

    @SuppressWarnings("deprecation")   // the API 26 forms; the replacements need Android 13+
    private void confirmShare() {
        Intent shared = pendingShare;
        if (shared == null || !Hub.configured(this) || !alive()) return;
        pendingShare = null;
        LinkedHashSet<Uri> found = new LinkedHashSet<>();
        String text;
        try {
            if (Intent.ACTION_SEND_MULTIPLE.equals(shared.getAction())) {
                ArrayList<Parcelable> streams = shared.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
                if (streams != null) for (Parcelable value : streams) if (value instanceof Uri) found.add((Uri)value);
            } else {
                Parcelable stream = shared.getParcelableExtra(Intent.EXTRA_STREAM);
                if (stream instanceof Uri) found.add((Uri)stream);
            }
            ClipData clip = shared.getClipData();
            if (clip != null) for (int i = 0; i < clip.getItemCount(); i++) {
                Uri uri = clip.getItemAt(i).getUri();
                if (uri != null) found.add(uri);
            }
            CharSequence note = shared.getCharSequenceExtra(Intent.EXTRA_TEXT);
            text = note == null ? "" : note.toString().trim();
        } catch (RuntimeException e) { toast("Couldn't read what was shared"); return; }
        found.removeIf(uri -> uri.getScheme() == null || !"content".equals(uri.getScheme()));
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
