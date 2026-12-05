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
import android.os.Build;
import android.os.IBinder;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import org.json.JSONArray;
import org.json.JSONObject;

/** AI notifications (2026-12-05, user: "if the AI working and they ask me for something I get notification on my
 *  phone from Sanad"). While it's on, a small foreground service asks the PC for new alerts with a long poll
 *  (GET /api/pocket/alerts?after=&boot=&wait=50, hub/aialerts.py): Claude Code or Codex wants a permission, asks a
 *  question, or waits for the user's reply. Each one is a heads-up notification; it goes away by itself when the
 *  user answers on the PC (a "clear" alert for that session). Only the PC's home / Tailscale addresses are ever
 *  asked (Hub.candidates); no push service, nothing leaves the user's own network.
 *  On by default; the app's ⋮ → AI notifications turns it off on this phone. Restarted after a reboot or an update
 *  (BootReceiver / UpdatedReceiver). */
public final class AlertService extends Service {
    static final String CHANNEL_ASK = "ai_asks", CHANNEL_WATCH = "ai_watch_off";
    private static final int NOTE_WATCH = 40;
    private static final String PREFS = "alerts";
    private static final int WAIT_S = 50;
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
        NotificationChannel ask = new NotificationChannel(CHANNEL_ASK, "AI asks you", NotificationManager.IMPORTANCE_HIGH);
        ask.setDescription("Claude Code or Codex needs you: a permission, a question, or your reply");
        ask.enableVibration(false);                         // no vibration (the user's preference)
        /* Android needs a note for a service that keeps running, but the user doesn't want to see it (2026-12-05: "I
           don't need to know"): its channel is created switched off, so Android 13+ runs the service without showing
           it (it's only listed under Active apps). The old visible channel "ai_watch" is removed. */
        NotificationChannel watch = new NotificationChannel(CHANNEL_WATCH, "Watching for AI requests", NotificationManager.IMPORTANCE_NONE);
        watch.setDescription("Off: Sanad listens for the PC's AI requests without a note.");
        watch.setShowBadge(false);
        notes.deleteNotificationChannel("ai_watch");
        notes.createNotificationChannel(ask);
        notes.createNotificationChannel(watch);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = new Notification.Builder(this, CHANNEL_WATCH).setSmallIcon(R.drawable.ic_stat_cloud)
            .setColor(0xff4c9aff).setContentTitle("Sanad is watching for AI requests")
            .setContentText("You'll get a notification when Claude Code or Codex asks you something.")
            .setContentIntent(openApp(0)).setOngoing(true).setShowWhen(false).build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTE_WATCH, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(NOTE_WATCH, n);
        if (!enabled(this) || !Hub.configured(this)) { stopSelf(); return START_NOT_STICKY; }
        if (loop == null || !loop.isAlive()) {
            running = true;
            loop = new Thread(this::run, "sanad-alerts");
            loop.start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        running = false;
        if (loop != null) loop.interrupt();
        super.onDestroy();
    }

    // ------------------------------------------------------------------ the long poll

    private void run() {
        long after = -1;
        String boot = "";
        int fails = 0;
        while (running) {
            boolean ok = false;
            for (String origin : Hub.candidates(this)) {
                if (!running) return;
                try {
                    JSONObject j = poll(origin, after, boot);
                    String newBoot = j.optString("boot", "");
                    long last = j.optLong("last", 0);
                    if (after < 0 || !newBoot.equals(boot)) {
                        // first answer (or the hub restarted): show what's new from here on, not old ones
                        if (after >= 0) show(j.optJSONArray("alerts"));
                        after = last;
                        boot = newBoot;
                    } else {
                        show(j.optJSONArray("alerts"));
                        after = Math.max(after, last);
                    }
                    ok = true;
                    break;
                } catch (IOException | org.json.JSONException e) {
                    // the next address (home Wi-Fi <-> Tailscale), then wait a little
                }
            }
            if (ok) { fails = 0; continue; }
            fails++;
            try { Thread.sleep(Math.min(60000L, 3000L * fails)); } catch (InterruptedException e) { return; }
        }
    }

    private JSONObject poll(String origin, long after, String boot) throws IOException, org.json.JSONException {
        String url = origin + "/api/pocket/alerts?after=" + after + "&boot=" + URLEncoder.encode(boot, "UTF-8")
            + "&wait=" + (after < 0 ? 0 : WAIT_S);
        HttpURLConnection http = (HttpURLConnection)new URL(url).openConnection();
        try {
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(4000);
            http.setReadTimeout((WAIT_S + 15) * 1000);
            http.setUseCaches(false);
            http.setRequestProperty("User-Agent", "SanadPocket/alerts");
            int code = http.getResponseCode();
            if (code != 200) throw new Hub.HttpError(code);
            return new JSONObject(Hub.read(http.getInputStream()));
        } finally { http.disconnect(); }
    }

    private void show(JSONArray list) {
        if (list == null) return;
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

    private PendingIntent openApp(int code) {
        Intent open = new Intent(this, PocketActivity.class).setAction(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra("tab", "control");                   // Control → Claude & Codex: everything waiting, answerable
        return PendingIntent.getActivity(this, code, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
