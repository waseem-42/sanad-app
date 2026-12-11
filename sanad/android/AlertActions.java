package app.sanad.pocket;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Answering Claude from the phone (2026-12-05, user: "if Claude needs an answer, I can answer it from my phone and
 *  he can keep working"). A notification button (Allow / Deny / Always, or one of a question's answers) lands here;
 *  the choice goes to the PC (POST /api/approval/<aid>/<decision> or /answer, hub/routes/routes_phone.py), which hands it to
 *  Claude Code's waiting PermissionRequest hook. The PC's own prompt is up at the same time: first answer wins. */
public final class AlertActions extends BroadcastReceiver {
    static final String ACTION = "app.sanad.pocket.AI_ANSWER";

    /** A button for the notification `noteId`: op = allow | deny | always | answer (with answers = {question: text}). */
    static Notification.Action button(Context c, int noteId, String aid, String op, String label, JSONObject answers, int code) {
        Intent i = new Intent(c, AlertActions.class).setAction(ACTION).putExtra("aid", aid).putExtra("op", op)
            .putExtra("note", noteId).putExtra("answers", answers == null ? "" : answers.toString());
        PendingIntent p = PendingIntent.getBroadcast(c, noteId * 8 + code, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Action.Builder(null, label, p).build();
    }

    @Override public void onReceive(Context c, Intent intent) {
        if (intent == null || !ACTION.equals(intent.getAction())) return;
        String aid = intent.getStringExtra("aid"), op = intent.getStringExtra("op"), answers = intent.getStringExtra("answers");
        int note = intent.getIntExtra("note", 0);
        Context app = c.getApplicationContext();
        PendingResult async = goAsync();
        new Thread(() -> {
            // a receiver has ~10 s before Android calls the app stuck: both addresses together get at most 8 s
            try { finish(app, note, send(app, aid, op, answers, 8000)); }
            catch (RuntimeException e) { android.util.Log.w("SanadPocket", "Answer failed", e); finish(app, note, false); }
            finally { async.finish(); }
        }, "sanad-answer").start();
    }

    /** Sends the choice to the PC; true = the PC took it. Runs off the main thread. */
    static boolean send(Context c, String aid, String op, String answers) { return send(c, aid, op, answers, 30000); }

    /** The same, trying the home and Tailscale addresses within budgetMs in all. */
    static boolean send(Context c, String aid, String op, String answers, long budgetMs) {
        // the id comes from the PC and goes into the URL path: hex-like ids only (approvals.py: token_hex)
        if (aid == null || !aid.matches("[A-Za-z0-9_-]{1,64}") || op == null || !op.matches("allow|deny|always|answer")) return false;
        boolean answer = "answer".equals(op);
        String path = "/api/approval/" + aid + "/" + (answer ? "answer" : op);
        byte[] body = (answer ? "{\"answers\":" + (answers == null || answers.isEmpty() ? "{}" : answers) + "}" : "{}")
            .getBytes(StandardCharsets.UTF_8);
        long end = android.os.SystemClock.elapsedRealtime() + budgetMs;
        for (String origin : Hub.candidates(c)) {
            long left = end - android.os.SystemClock.elapsedRealtime();
            if (left < 1000) break;
            HttpURLConnection http = null;
            try {
                http = (HttpURLConnection)new URL(origin + path).openConnection();
                http.setInstanceFollowRedirects(false);
                int connect = (int)Math.min(4000, left / 2);
                http.setConnectTimeout(connect);
                http.setReadTimeout((int)Math.max(1000, Math.min(8000, left - connect)));
                http.setDoOutput(true);
                http.setRequestMethod("POST");
                http.setRequestProperty("Content-Type", "application/json");
                http.setRequestProperty("User-Agent", "SanadPocket/alerts");
                try (OutputStream out = http.getOutputStream()) { out.write(body); }
                if (http.getResponseCode() != 200) continue;
                return new JSONObject(Hub.read(http.getInputStream())).optBoolean("ok");
            } catch (IOException | org.json.JSONException | RuntimeException e) {
                // the other address (home Wi-Fi <-> Tailscale)
            } finally { if (http != null) http.disconnect(); }
        }
        return false;
    }

    /** After the answer: drop the notification, or say why it didn't go (answered on the PC already, PC away). */
    static void finish(Context c, int note, boolean ok) {
        NotificationManager notes = c.getSystemService(NotificationManager.class);
        if (notes == null || note == 0) return;
        if (ok) { notes.cancel(note); return; }
        notes.notify(note, new Notification.Builder(c, AlertService.CHANNEL_ASK).setSmallIcon(R.drawable.ic_stat_cloud)
            .setColor(0xff4c9aff).setContentTitle("That answer didn't reach Claude")
            .setContentText("It was already answered on the PC, or the PC can't be reached.")
            .setOnlyAlertOnce(true).setAutoCancel(true).setTimeoutAfter(60000).build());
    }

    /** The answers JSON for one picked option: {question: label}. */
    static JSONObject one(String question, String label) {
        JSONObject o = new JSONObject();
        try { o.put(question, label); } catch (org.json.JSONException ignored) { }
        return o;
    }
}
