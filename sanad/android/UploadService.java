package app.sanad.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.OpenableColumns;
import android.widget.Toast;
import java.io.ByteArrayInputStream;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/** Sends what came in through Android's Share sheet to the PC (2026-12-04), in a foreground service so it keeps
 *  going when the user goes back to the gallery or the screen turns off. One job at a time, a progress
 *  notification, up to 3 tries per item and a fall back between the home and the Tailscale address, then one
 *  result notification ("Sent 3 photos" / "2 of 3 sent"). The URIs come in the ClipData with a read grant. */
public final class UploadService extends Service {
    static final String EXTRA_TARGETS = "targets", EXTRA_TEXT = "text", EXTRA_PC = "pc";
    private static final String CHANNEL_PROGRESS = "sending", CHANNEL_RESULT = "sent";
    private static final int NOTE_PROGRESS = 1;
    private static final long IDLE_TIMEOUT_MS = 60000;
    private static final long[] BACKOFF_MS = {0, 2000, 6000};
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final ScheduledExecutorService watchdog = Executors.newSingleThreadScheduledExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private NotificationManager notes;
    private int jobs;
    private volatile boolean stopped;                       // Android stopped the service: the job ends quietly
    private volatile HttpURLConnection activeUpload;
    private volatile long lastTransfer;
    // one result notification per share; seeded by the clock so a new process doesn't replace the last results
    private static int resultId = 100 + (int)(System.currentTimeMillis() / 1000 % 100000);

    /** Start from the foreground activity, with a read grant for each shared file. */
    static void send(android.content.Context c, List<String> targets, String pc, List<Uri> files, String text) {
        Intent i = new Intent(c, UploadService.class);
        i.putExtra(EXTRA_TARGETS, targets.toArray(new String[0]));
        i.putExtra(EXTRA_PC, pc);
        i.putExtra(EXTRA_TEXT, text);
        if (!files.isEmpty()) {
            ClipData clip = ClipData.newRawUri("shared", files.get(0));
            for (int n = 1; n < files.size(); n++) clip.addItem(new ClipData.Item(files.get(n)));
            i.setClipData(clip);
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        }
        c.startForegroundService(i);
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onCreate() {
        super.onCreate();
        notes = getSystemService(NotificationManager.class);
        if (notes == null) return;
        NotificationChannel progress = new NotificationChannel(CHANNEL_PROGRESS, "Sending to the PC", NotificationManager.IMPORTANCE_LOW);
        progress.setDescription("Progress while files go to your PC");
        progress.setShowBadge(false);
        NotificationChannel result = new NotificationChannel(CHANNEL_RESULT, "Sent to the PC", NotificationManager.IMPORTANCE_DEFAULT);
        result.setDescription("Whether what you shared reached your PC");
        result.setSound(null, null);
        result.enableVibration(false);                      // no vibration (the user's preference)
        notes.createNotificationChannel(progress);
        notes.createNotificationChannel(result);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        boolean interrupted = intent == null || (flags & (START_FLAG_REDELIVERY | START_FLAG_RETRY)) != 0;
        Notification first = progress("Getting ready…", "", 0, 0).build();
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(NOTE_PROGRESS, first, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            else startForeground(NOTE_PROGRESS, first);
        } catch (RuntimeException e) {
            // Android 12+ may refuse a foreground start from the background (a restart after the app was killed)
            android.util.Log.w("SanadPocket", "Sending couldn't go to the foreground", e);
            showStopped();
            finishAfterQueuedWork(startId);
            return START_NOT_STICKY;
        }
        jobs++;
        // The Share API has no receipt lookup. The PC may already have saved a file when the process was killed.
        // Report the interrupted share on restart so the user can verify the shelf before sending it again.
        worker.execute(() -> {
            if (interrupted) {
                main.post(() -> { if (!stopped) { showStopped(); finishJob(startId); } });
                return;
            }
            String[] result;
            PowerManager.WakeLock cpu = null;
            try {
                PowerManager pm = getSystemService(PowerManager.class);
                if (pm != null) { cpu = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "Sanad:send"); cpu.acquire(60 * 60 * 1000L); }
                result = new Job(intent).run();
            } catch (RuntimeException e) {
                android.util.Log.w("SanadPocket", "Share job failed", e);
                result = new String[] {"Couldn't send to the PC", "Something went wrong. Try sharing again."};
            } finally {
                if (cpu != null && cpu.isHeld()) cpu.release();
            }
            String[] done = result;
            main.post(() -> { if (!stopped) { showResult(done[0], done[1]); finishJob(startId); } });
        });
        return START_REDELIVER_INTENT;
    }

    private void finishAfterQueuedWork(int startId) {
        if (jobs == 0) stopSelf(startId);
        else {
            jobs++;
            worker.execute(() -> main.post(() -> { if (!stopped) finishJob(startId); }));
        }
    }

    /** One job is over. Jobs run in order, so stopSelfResult(startId) also lets Android drop the earlier (finished)
     *  intents; the service only stops when no newer share came in meanwhile. */
    private void finishJob(int startId) {
        if (--jobs <= 0) { jobs = 0; stopForeground(STOP_FOREGROUND_REMOVE); }
        stopSelfResult(startId);
    }

    /** Android 15+: a dataSync service has a daily time limit. Stop cleanly with a clear note instead of being killed. */
    @Override public void onTimeout(int startId, int fgsType) {
        stopped = true;
        showStopped();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    @Override public void onDestroy() {
        stopped = true;
        HttpURLConnection open = activeUpload;
        if (open != null) watchdog.execute(open::disconnect);
        watchdog.shutdown();
        worker.shutdownNow();
        main.removeCallbacksAndMessages(null);
        super.onDestroy();
    }

    private void showStopped() {
        showResult("Sending stopped", "Check the PC's Share shelf, then share any missing files or notes again.");
    }

    // ------------------------------------------------------------------ notifications

    private PendingIntent openApp() {
        Intent open = new Intent(this, PocketActivity.class).setAction(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private Notification.Builder progress(String title, String text, long done, long total) {
        Notification.Builder b = new Notification.Builder(this, CHANNEL_PROGRESS)
            .setSmallIcon(android.R.drawable.stat_sys_upload).setColor(0xff4c9aff)
            .setContentTitle(title).setContentText(text).setOngoing(true).setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_PROGRESS).setContentIntent(openApp());
        if (total > 0) b.setProgress(1000, (int)Math.min(1000, done * 1000 / total), false);
        else b.setProgress(0, 0, true);
        if (Build.VERSION.SDK_INT >= 31) b.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        return b;
    }

    private void showResult(String title, String text) {
        NotificationChannel channel = notes == null ? null : notes.getNotificationChannel(CHANNEL_RESULT);
        if (channel != null && channel.getImportance() != NotificationManager.IMPORTANCE_NONE && notes.areNotificationsEnabled()) {
            Notification n = new Notification.Builder(this, CHANNEL_RESULT).setSmallIcon(R.drawable.ic_stat_cloud)
                .setColor(0xff4c9aff).setContentTitle(title).setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
                .setContentIntent(openApp()).build();
            notes.notify(resultId++, n);
        } else {
            Toast.makeText(this, title + ". " + text, Toast.LENGTH_LONG).show();
        }
    }

    // ------------------------------------------------------------------ one share

    private final class Job {
        final List<String> targets = new ArrayList<>();
        final List<Uri> files = new ArrayList<>();
        final Set<String> verified = new HashSet<>();
        final String text, pc, expected;
        long totalBytes, sentBytes, lastNote;
        int index, count;
        String current = "";

        Job(Intent intent) {
            String name = intent.getStringExtra(EXTRA_PC);
            expected = name == null ? "" : name;
            String[] given = intent.getStringArrayExtra(EXTRA_TARGETS);
            if (given != null) for (String t : given) { String ok = Hub.validOrNull(t); if (ok != null && !targets.contains(ok)) targets.add(ok); }
            ClipData clip = intent.getClipData();
            if (clip != null) for (int n = 0; n < clip.getItemCount(); n++) {
                Uri uri = clip.getItemAt(n).getUri();
                if (uri != null && "content".equals(uri.getScheme())) files.add(uri);
            }
            String note = intent.getStringExtra(EXTRA_TEXT);
            text = note == null ? "" : note.trim();
            pc = expected.isEmpty() ? "the PC" : expected;
        }

        /** {title, text} of the result notification. */
        String[] run() {
            count = files.size() + (text.isEmpty() ? 0 : 1);
            if (count == 0) return new String[] {"Nothing was sent", "There was nothing to send."};
            if (targets.isEmpty()) return new String[] {"Nothing was sent", "Connect to the PC in Sanad, then share again."};
            List<long[]> sizes = new ArrayList<>();
            List<String> names = new ArrayList<>();
            for (Uri uri : files) {
                String[] info = describe(uri);
                names.add(info[0]);
                long size = Long.parseLong(info[1]);
                sizes.add(new long[] {size});
                totalBytes += Math.max(0, size);
            }
            int sent = 0;
            List<String> failed = new ArrayList<>();
            String reason = null;
            for (index = 0; index < files.size(); index++) {
                current = names.get(index);
                long before = sentBytes;
                String why = attempt(files.get(index), current, sizes.get(index)[0], false);
                if (why == null) sent++;
                else { failed.add(current); reason = reason == null ? why : reason; }
                if (sizes.get(index)[0] > 0) sentBytes = before + sizes.get(index)[0];
                if (stopped) return new String[] {"", ""};
            }
            if (!text.isEmpty()) {
                current = "A note";
                String why = attempt(null, current, -1, true);
                if (why == null) sent++;
                else { failed.add("the note"); reason = reason == null ? why : reason; }
            }
            String what = what(files.size(), names, !text.isEmpty());
            if (sent == count) return new String[] {"Sent to " + pc, what + (count == 1 ? " is" : " are") + " on the Share shelf."};
            if (sent == 0) return new String[] {"Couldn't send to " + pc, reason};
            return new String[] {sent + " of " + count + " sent to " + pc,
                "Not sent: " + join(failed) + ". " + reason};
        }

        /** null = sent; else why not, for people. Tries each address, 3 rounds with a pause between. */
        private String attempt(Uri uri, String name, long size, boolean note) {
            String why = "Couldn't reach " + pc + ". Check that it's on and Sanad is running.";
            boolean chunked = false;
            for (long pause : BACKOFF_MS) {
                if (stopped) return "Sending was stopped.";
                try { if (pause > 0) Thread.sleep(pause); }
                catch (InterruptedException e) { Thread.currentThread().interrupt(); return "Sending was stopped."; }
                if (!expected.isEmpty() && expected.equalsIgnoreCase(Hub.pcName(UploadService.this))) {
                    for (String t : Hub.candidates(UploadService.this)) if (!targets.contains(t)) targets.add(t);
                }
                for (int t = 0; t < targets.size(); t++) {
                    if (stopped) return "Sending was stopped.";
                    String target = targets.get(t);
                    update();
                    try {
                        if (!verified.contains(target)) {
                            if (!Hub.matches(expected, Hub.hello(target, 3000, 4500))) continue;
                            verified.add(target);
                        }
                        if (note) postNote(target);
                        else postFile(target, uri, name, chunked ? -1 : size);
                        if (t > 0) { targets.remove(t); targets.add(0, target); }   // keep using the one that works
                        return null;
                    } catch (Refused e) {
                        return e.getMessage();                      // the PC said no (no space, bad name): retrying won't help
                    } catch (FileNotFoundException | SecurityException e) {
                        return "Couldn't read " + name + " on this phone.";
                    } catch (SizeMismatch e) {
                        chunked = true;                             // the app reported a wrong size: send without one
                    } catch (IOException e) {
                        verified.remove(target);
                    }
                }
            }
            return why;
        }

        private void update() {
            if (stopped || notes == null) return;
            long now = SystemClock.elapsedRealtime();
            if (now - lastNote < 500) return;
            lastNote = now;
            int number = Math.min(count, index + 1);
            String line = current + (count > 1 ? "  ·  " + number + " of " + count : "");
            notes.notify(NOTE_PROGRESS, progress("Sending to " + pc, line, sentBytes, totalBytes).build());
        }

        private void postNote(String target) throws IOException {
            byte[] body;
            try { body = new JSONObject().put("side", "phone").put("text", text).toString().getBytes(StandardCharsets.UTF_8); }
            catch (org.json.JSONException e) { throw new IOException(e); }
            post(target + "/api/share/text", "application/json", new ByteArrayInputStream(body), body.length, null);
        }

        private void postFile(String target, Uri uri, String name, long size) throws IOException {
            long start = sentBytes;
            try (InputStream file = getContentResolver().openInputStream(uri)) {
                if (file == null) throw new FileNotFoundException();
                post(target + "/api/share/upload?side=phone&name=" + Uri.encode(name), "application/octet-stream", file, size,
                    n -> {
                        if (stopped) throw new IOException("stopped");
                        sentBytes = start + n;
                        update();
                    });
            } finally { sentBytes = start; }
        }
    }

    // ------------------------------------------------------------------ http

    private interface Sent { void bytes(long n) throws IOException; }

    /** The PC refused the item for a reason retrying won't fix (HTTP 4xx / 507). */
    private static final class Refused extends IOException { Refused(String why) { super(why); } }
    private static final class SizeMismatch extends IOException { SizeMismatch() { super("size"); } }

    private void post(String url, String mime, InputStream source, long size, Sent sent) throws IOException {
        HttpURLConnection http = (HttpURLConnection)new URL(url).openConnection();
        ScheduledFuture<?> stalled = null;
        boolean mayHaveArrived = false;
        try {
            lastTransfer = SystemClock.elapsedRealtime();
            activeUpload = http;
            if (stopped) throw new IOException("stopped");
            stalled = watchdog.scheduleWithFixedDelay(() -> {
                if (activeUpload == http && SystemClock.elapsedRealtime() - lastTransfer >= IDLE_TIMEOUT_MS) http.disconnect();
            }, IDLE_TIMEOUT_MS, IDLE_TIMEOUT_MS, TimeUnit.MILLISECONDS);
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(6000);
            http.setReadTimeout(60000);
            http.setRequestMethod("POST");
            http.setRequestProperty("Content-Type", mime);
            http.setDoOutput(true);
            if (size >= 0) http.setFixedLengthStreamingMode(size);
            else http.setChunkedStreamingMode(64 * 1024);
            long total = 0;
            try (OutputStream out = http.getOutputStream()) {
                byte[] buffer = new byte[64 * 1024];
                for (int read; (read = source.read(buffer)) != -1;) {
                    if (stopped) throw new IOException("stopped");
                    if (size >= 0 && total + read > size) throw new SizeMismatch();
                    mayHaveArrived = size >= 0 && total + read == size;
                    out.write(buffer, 0, read);
                    lastTransfer = SystemClock.elapsedRealtime();
                    total += read;
                    if (sent != null) sent.bytes(total);
                }
                if (size >= 0 && total != size) throw new SizeMismatch();
                mayHaveArrived = true;
            }
            int code = http.getResponseCode();
            if (code >= 200 && code < 300) return;
            String why = "The PC said no (HTTP " + code + ").";
            try {
                String text = new JSONObject(Hub.read(http.getErrorStream())).optString("text", "");
                if (!text.isEmpty()) why = text;
            } catch (Exception ignored) { /* keep the generic text */ }
            if (code >= 400 && code < 500 && code != 403 || code == 507) throw new Refused(why);
            if (code == 403) mayHaveArrived = false;        // LanOnly can refuse one address while the other works
            throw new IOException(why);
        } catch (SizeMismatch e) {
            if (mayHaveArrived) throw new Refused("The file size changed. Check the Share shelf before sending it again.");
            throw e;
        } catch (Refused e) {
            throw e;
        } catch (IOException e) {
            if (mayHaveArrived) throw new Refused("Sanad didn't get a receipt. Check the Share shelf before sharing this item again.");
            throw e;
        } finally {
            activeUpload = null;
            if (stalled != null) stalled.cancel(false);
            http.disconnect();
        }
    }

    private String[] describe(Uri uri) {
        String name = "shared-file";
        long size = -1;
        try (Cursor cursor = getContentResolver().query(uri, new String[] {OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) {
                if (!cursor.isNull(0)) name = cursor.getString(0);
                if (!cursor.isNull(1)) size = cursor.getLong(1);
            }
        } catch (RuntimeException e) { /* some apps share a stream with no details */ }
        name = name.replaceAll("[\\\\/\\p{Cntrl}]", "_").trim();
        if (name.isEmpty() || name.equals(".") || name.equals("..")) name = "shared-file";
        return new String[] {name, Long.toString(size)};
    }

    static String what(int files, List<String> names, boolean note) {
        String f = files == 0 ? "" : files == 1 ? names.get(0) : files + " files";
        if (note) return f.isEmpty() ? "Your note" : f + " and a note";
        return f;
    }

    private static String join(List<String> parts) {
        if (parts.size() <= 2) return android.text.TextUtils.join(" and ", parts);
        return parts.get(0) + ", " + parts.get(1) + " and " + (parts.size() - 2) + " more";
    }
}
