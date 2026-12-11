package app.sanad.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.IBinder;
import android.os.SystemClock;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** AI notifications (2026-12-05, user: "if the AI working and they ask me for something I get notification on my
 *  phone from Sanad"). While it's on, a small foreground service asks the PC for new alerts with a long poll
 *  (GET /api/pocket/alerts?after=&boot=&wait=50, hub/aitools/aialerts.py): Claude Code or Codex wants a permission, asks a
 *  question, or waits for the user's reply. Each one is a heads-up notification; it goes away by itself when the
 *  user answers on the PC (a "clear" alert for that session). Only the PC's home / Tailscale addresses are ever
 *  asked (Hub.candidates); no push service, nothing leaves the user's own network.
 *  On by default; the app's ⋮ → AI notifications turns it off on this phone. Restarted after a reboot or an update
 *  (BootReceiver / UpdatedReceiver). */
public final class AlertService extends Service {
    static final String CHANNEL_ASK = "ai_asks", CHANNEL_WATCH = "sanad_watch_quiet";
    private static final int NOTE_WATCH = 40;
    private static final String PREFS = "alerts";
    private static final int WAIT_S = 50;
    private static final long MAX_WAIT_MS = 60000;
    private static final long BACKOFF_STEP_MS = 3000;
    private volatile boolean running;
    private Thread loop;
    private NotificationManager notes;

    // ------------------------------------------------------------------ on / off

    static boolean enabled(Context c) { return prefs(c).getBoolean("on", true); }

    static void setEnabled(Context c, boolean on) {
        prefs(c).edit().putBoolean("on", on).apply();
        if (on) start(c); else c.stopService(new Intent(c, AlertService.class));
    }

    /** Starts it when it's on and the app knows where the PC is (safe to call often). */
    static void start(Context c) {
        if (!enabled(c) || !Hub.configured(c)) return;
        try { c.startForegroundService(new Intent(c, AlertService.class)); }
        catch (RuntimeException e) { android.util.Log.w("SanadPocket", "AI alerts didn't start", e); }
    }

    private static SharedPreferences prefs(Context c) { return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE); }

    // ------------------------------------------------------------------ service

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        notes = getSystemService(NotificationManager.class);
        if (notes == null) return;
        NotificationChannel ask = new NotificationChannel(CHANNEL_ASK, "AI asks you", NotificationManager.IMPORTANCE_HIGH);
        ask.setDescription("Claude Code or Codex needs you: a permission, a question, or your reply");
        ask.enableVibration(false);                         // no vibration (the user's preference)
        /* Android needs a note for a service that keeps running, but the user doesn't want to see it (2026-12-06: "I
           don't want to get this notification"). Its own channel is the quietest Android allows: IMPORTANCE_MIN (no
           sound, no pop-up, no status-bar icon, collapsed in the shade), no badge, lights or vibration. A channel's
           importance can't be lowered once created, so this is a NEW id and the older watch channels are deleted.
           If the user turns this channel off in Android settings, the service and the real alerts keep working. */
        NotificationChannel watch = new NotificationChannel(CHANNEL_WATCH, "Background connection", NotificationManager.IMPORTANCE_MIN);
        watch.setDescription("Keeps Sanad connected to the PC so AI requests reach you. Safe to turn off.");
        watch.setShowBadge(false);
        watch.enableLights(false);
        watch.enableVibration(false);
        watch.setSound(null, null);
        notes.deleteNotificationChannel("ai_watch");
        notes.deleteNotificationChannel("ai_watch_off");
        notes.createNotificationChannel(ask);
        notes.createNotificationChannel(watch);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        /* 2026-12-07 (user: "I still have a notification that said connected, I don't need unnecessary notifications"):
           Android raises a foreground service's MIN channel to LOW until the USER turns that channel off, so no app can
           hide it alone. Tapping the note opens that one switch (hideNote); the app also offers it once (PocketActivity
           offerHideNote) and in ⋮ → Hide the "Connected" note. Off = gone for good, the alerts keep coming. */
        Notification.Builder nb = new Notification.Builder(this, CHANNEL_WATCH).setSmallIcon(R.drawable.ic_stat_cloud)
            .setColor(0xff4c9aff).setContentTitle("Sanad is connected").setContentText("Tap to hide this note. AI alerts keep working.")
            .setContentIntent(hideNoteIntent()).setOngoing(true).setShowWhen(false).setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE).setPriority(Notification.PRIORITY_MIN).setVisibility(Notification.VISIBILITY_SECRET);
        if (Build.VERSION.SDK_INT >= 31) nb.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_DEFERRED);
        Notification n = nb.build();
        try {
            if (Build.VERSION.SDK_INT >= 34) startForeground(NOTE_WATCH, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
            else startForeground(NOTE_WATCH, n);
        } catch (RuntimeException e) {
            // Android 12+ can refuse a foreground start from the background (e.g. a sticky restart after the system
            // killed the app). Don't crash-loop: stop; the app, a reboot or an update starts it again.
            android.util.Log.w("SanadPocket", "AI alerts couldn't go to the foreground", e);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (!enabled(this) || !Hub.configured(this)) { stopSelf(); return START_NOT_STICKY; }
        if (loop == null || !loop.isAlive()) {
            running = true;
            Hub.prefs(this).registerOnSharedPreferenceChangeListener(addressChanged);
            watchNetwork();
            loop = new Thread(this::run, "sanad-alerts");
            loop.start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        running = false;
        wake();                                            // cancel outside the service's main thread
        Hub.prefs(this).unregisterOnSharedPreferenceChangeListener(addressChanged);
        if (netWatch != null) {
            try { getSystemService(ConnectivityManager.class).unregisterNetworkCallback(netWatch); }
            catch (RuntimeException ignored) { /* already gone */ }
            netWatch = null;
        }
        if (loop != null) loop.interrupt();
        super.onDestroy();
    }

    // ------------------------------------------------------------------ network changes

    /* Leaving home (Wi-Fi -> mobile data) or coming back: a long poll on the old network can hang on a dead socket
       until its read timeout (~65 s), and the wait between failures can be a minute. When the phone's default network
       changes, the poll in flight is dropped and the next one starts at once, in the new order (Hub.candidates: home
       first on Wi-Fi, Tailscale first on mobile data). */
    private final Object nap = new Object();
    private int revision;                                  // guarded by nap
    private HttpURLConnection current;                     // guarded by nap
    private ConnectivityManager.NetworkCallback netWatch;
    private final SharedPreferences.OnSharedPreferenceChangeListener addressChanged = (prefs, key) -> {
        if ("home".equals(key) || "away".equals(key) || "pc".equals(key)) wake();
    };

    private void watchNetwork() {
        ConnectivityManager cm = getSystemService(ConnectivityManager.class);
        if (cm == null || netWatch != null) return;
        netWatch = new ConnectivityManager.NetworkCallback() {
            private Network active;
            private boolean wifi;

            @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) {
                boolean nowWifi = caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                    || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET);
                if (network.equals(active) && nowWifi == wifi) return;
                active = network;
                wifi = nowWifi;
                wake();
            }

            @Override public void onLost(Network network) {
                if (!network.equals(active)) return;
                active = null;
                wake();
            }
        };
        try { cm.registerDefaultNetworkCallback(netWatch); } catch (RuntimeException e) { netWatch = null; }
    }

    private void wake() {
        HttpURLConnection open;
        synchronized (nap) {
            revision++;
            open = current;
            current = null;
            nap.notifyAll();
        }
        if (open != null) new Thread(open::disconnect, "sanad-alert-cancel").start();
    }

    private int revision() { synchronized (nap) { return revision; } }

    private void nap(int observed, long ms) {
        synchronized (nap) {
            if (observed == revision && running) {
                try { nap.wait(ms); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
            }
        }
    }

    // ------------------------------------------------------------------ the long poll

    private void run() {
        long after = -1;
        String boot = "";
        int fails = 0;
        int previous = -1;
        String working = "";
        while (running) {
            int observed = revision();
            if (observed != previous) {
                working = "";
                fails = 0;
                previous = observed;
            }
            List<String> origins = Hub.candidates(this);
            if (origins.isEmpty()) { stopSelf(); return; }
            if (origins.remove(working)) origins.add(0, working);
            boolean quick = false;
            String expected = Hub.pcName(this);
            for (String origin : origins) {
                if (!running || observed != revision()) break;
                long started = SystemClock.elapsedRealtime();
                try {
                    if (!origin.equals(working)) {
                        Hub.Hello hello = Hub.hello(origin, 2500, 3000);
                        if (!Hub.matches(expected, hello)) continue;
                    }
                    JSONObject j = poll(origin, after, boot, observed);
                    if (!running || observed != revision()) break;
                    String newBoot = j.optString("boot", "");
                    if (!j.optBoolean("ok") || newBoot.isEmpty()) throw new IOException("not an alert response");
                    long last = j.optLong("last", 0);
                    JSONArray alerts = j.optJSONArray("alerts");
                    boolean waited = after >= 0;
                    if (after < 0 || !newBoot.equals(boot)) {
                        // first answer (or the hub restarted): show what's new from here on, not old ones
                        if (after >= 0) {
                            clearAlerts();
                            show(alerts);
                        }
                        after = last;
                        boot = newBoot;
                    } else {
                        show(alerts);
                        after = Math.max(after, last);
                    }
                    // a hub that answers a long poll at once with nothing must not turn this into a busy loop
                    quick = waited && (alerts == null || alerts.length() == 0)
                        && SystemClock.elapsedRealtime() - started < 1000;
                    working = origin;
                    break;
                } catch (IOException | org.json.JSONException | RuntimeException e) {
                    if (origin.equals(working)) working = "";
                }
            }
            if (observed != revision()) continue;
            if (!working.isEmpty()) {
                fails = 0;
                if (quick) nap(observed, 5000);
                continue;
            }
            fails = Math.min(fails + 1, (int)(MAX_WAIT_MS / BACKOFF_STEP_MS));
            nap(observed, BACKOFF_STEP_MS * fails);
        }
    }

    private JSONObject poll(String origin, long after, String boot, int observed) throws IOException, org.json.JSONException {
        String url = origin + "/api/pocket/alerts?after=" + after + "&boot=" + URLEncoder.encode(boot, "UTF-8")
            + "&wait=" + (after < 0 ? 0 : WAIT_S);
        HttpURLConnection http = (HttpURLConnection)new URL(url).openConnection();
        try {
            synchronized (nap) {
                if (!running || revision != observed) throw new IOException("connection changed");
                current = http;
            }
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(4000);
            http.setReadTimeout((WAIT_S + 15) * 1000);
            http.setUseCaches(false);
            http.setRequestProperty("User-Agent", "SanadPocket/alerts");
            int code = http.getResponseCode();
            if (code != 200) throw new Hub.HttpError(code);
            return new JSONObject(Hub.read(http.getInputStream()));
        } finally {
            synchronized (nap) { if (current == http) current = null; }
            http.disconnect();
        }
    }

    private void clearAlerts() {
        if (notes == null) return;
        for (android.service.notification.StatusBarNotification note : notes.getActiveNotifications()) {
            if (CHANNEL_ASK.equals(note.getNotification().getChannelId())) notes.cancel(note.getId());
        }
    }

    private void show(JSONArray list) {
        if (list == null || notes == null) return;
        for (int i = 0; i < list.length(); i++) {
            JSONObject a = list.optJSONObject(i);
            if (a == null) continue;
            String kind = a.optString("kind"), key = a.optString("key");
            int id = 1000 + (key.hashCode() & 0x7fffff);
            if ("clear".equals(kind)) { notes.cancel(id); continue; }
            String title = a.optString("title", "An AI needs you"), text = a.optString("text", "");
            String aid = a.optString("aid", "");
            Notification.Builder b = new Notification.Builder(this, CHANNEL_ASK).setSmallIcon(R.drawable.ic_stat_cloud)
                .setColor(0xff4c9aff).setContentTitle(title).setContentText(text)
                .setCategory("question".equals(kind) ? Notification.CATEGORY_MESSAGE : Notification.CATEGORY_REMINDER)
                .setContentIntent(openApp(id)).setAutoCancel(true).setWhen(System.currentTimeMillis())
                .setShowWhen(true);
            String hint = "\n\nAnswer it on the PC.";
            if (!aid.isEmpty()) {                           // the PC waits for this answer: buttons (AlertActions)
                hint = "";
                if ("permission".equals(kind)) {
                    b.addAction(AlertActions.button(this, id, aid, "allow", "Allow", null, 1));
                    b.addAction(AlertActions.button(this, id, aid, "deny", "Deny", null, 2));
                    String always = a.optString("always", "");
                    if (!always.isEmpty()) {
                        b.addAction(AlertActions.button(this, id, aid, "always", "Always", null, 3));
                        hint = "\n\nAlways = also allow " + always + " from now on.";
                    }
                } else if ("question".equals(kind)) {
                    JSONArray qs = a.optJSONArray("questions");
                    JSONObject q = qs != null && qs.length() == 1 ? qs.optJSONObject(0) : null;
                    if (q != null && !q.optBoolean("multi")) {  // one question: its first answers are buttons
                        JSONArray opts = q.optJSONArray("options");
                        StringBuilder shown = new StringBuilder();
                        for (int k = 0; opts != null && k < opts.length(); k++) {
                            shown.append("\n• ").append(opts.optString(k));
                            if (k < 2) b.addAction(AlertActions.button(this, id, aid, "answer", opts.optString(k),
                                AlertActions.one(q.optString("question"), opts.optString(k)), 1 + k));
                        }
                        hint = shown.toString();
                    }
                    Intent answer = new Intent(this, AnswerActivity.class).putExtra("aid", aid).putExtra("note", id)
                        .putExtra("questions", qs == null ? "[]" : qs.toString()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    PendingIntent open = PendingIntent.getActivity(this, id * 8 + 7, answer,
                        PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
                    b.addAction(new Notification.Action.Builder(null, "Answer…", open).build());
                    b.setContentIntent(open);
                }
            }
            b.setStyle(new Notification.BigTextStyle().bigText(text + hint));
            notes.notify(id, b.build());
        }
    }

    /** True while Android would show the "connected" note: notifications on and its channel not switched off. */
    static boolean noteShown(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null || !nm.areNotificationsEnabled()) return false;
        NotificationChannel ch = nm.getNotificationChannel(CHANNEL_WATCH);
        return ch == null || ch.getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    /** Android's own page for the "Background connection" channel: one switch hides the note for good. */
    static Intent hideNote(Context c) {
        return new Intent(android.provider.Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE, c.getPackageName())
            .putExtra(android.provider.Settings.EXTRA_CHANNEL_ID, CHANNEL_WATCH);
    }

    private PendingIntent hideNoteIntent() {
        Intent i = hideNote(this).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(this, 9, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private PendingIntent openApp(int code) {
        Intent open = new Intent(this, PocketActivity.class).setAction(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra("tab", "control");                   // Control → Claude & Codex: everything waiting, answerable
        return PendingIntent.getActivity(this, code, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
