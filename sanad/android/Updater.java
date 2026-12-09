package app.sanad.pocket;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.os.Build;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONException;
import org.json.JSONObject;

/** "Update now" (1.3, 2026-12-04, user: "make a thing so I can update it in my phone immediately"). The PC says which
 *  build it serves (GET /api/pocket/latest: versionCode, name, size, sha256; android/build.ps1 gives every build a
 *  higher versionCode). A newer one is streamed from the same PC origin into an Android PackageInstaller session, its
 *  sha256 checked, and committed: Android shows its own install prompt and only accepts an APK of this package signed
 *  with this app's key, so nothing else can be installed this way. The result comes back as ACTION_STATUS. */
final class Updater {
    static final String ACTION_STATUS = "app.sanad.pocket.UPDATE_STATUS";

    static final class Latest {
        final long code;
        final String name, sha256;
        final long size;
        Latest(long code, String name, long size, String sha256) {
            this.code = code; this.name = name; this.size = size; this.sha256 = sha256;
        }
    }

    interface Progress { void update(long done, long total); }

    private Updater() {}

    @SuppressWarnings("deprecation")   // versionCode before Android 9
    static long installedCode(Context c) {
        try {
            PackageInfo info = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            return Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
        } catch (PackageManager.NameNotFoundException e) { return 0; }
    }

    /** The build on the PC, or null when it has none. */
    static Latest latest(String origin) throws IOException {
        HttpURLConnection http = (HttpURLConnection)new URL(origin + "/api/pocket/latest").openConnection();
        try {
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(4000);
            http.setReadTimeout(8000);
            http.setUseCaches(false);
            int code = http.getResponseCode();
            if (code == 404) return null;                       // a hub from before 1.3
            if (code != 200) throw new Hub.HttpError(code);
            JSONObject j = new JSONObject(Hub.read(http.getInputStream()));
            if (!j.optBoolean("ok")) return null;
            String sha = j.optString("sha256", "");
            long size = j.optLong("size", 0);
            if (!sha.matches("[0-9a-f]{64}") || size <= 0 || size > 200L * 1024 * 1024) return null;
            return new Latest(j.getLong("version_code"), j.optString("version_name", ""), size, sha);
        } catch (JSONException e) {
            throw new IOException("bad answer");
        } finally { http.disconnect(); }
    }

    /** Download the PC's build into an install session and hand it to Android. Throws with a sentence to show. */
    static void install(Context c, String origin, Latest l, Progress progress, AtomicBoolean cancel) throws IOException {
        PackageInstaller pi = c.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(c.getPackageName());          // any other package fails to install
        params.setSize(l.size);
        if (Build.VERSION.SDK_INT >= 31)                        // no prompt once Pocket installed itself (Android decides)
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        int id = pi.createSession(params);
        boolean committed = false;
        HttpURLConnection http = null;
        try (PackageInstaller.Session session = pi.openSession(id)) {
            http = (HttpURLConnection)new URL(origin + "/pocket.apk").openConnection();
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(5000);
            http.setReadTimeout(20000);
            http.setUseCaches(false);
            if (http.getResponseCode() != 200) throw new IOException("The PC didn't send the update (HTTP " + http.getResponseCode() + ").");
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            long done = 0;
            try (InputStream in = http.getInputStream(); OutputStream out = session.openWrite("pocket.apk", 0, l.size)) {
                byte[] buf = new byte[64 * 1024];
                for (int n; (n = in.read(buf)) != -1;) {
                    if (cancel.get()) throw new IOException("Update cancelled.");
                    done += n;
                    if (done > l.size) throw new IOException("The download was bigger than expected. Try again.");
                    out.write(buf, 0, n);
                    sha.update(buf, 0, n);
                    progress.update(done, l.size);
                }
                session.fsync(out);
            }
            if (done != l.size || !hex(sha.digest()).equals(l.sha256))
                throw new IOException("The download didn't arrive whole. Try again.");
            Intent result = new Intent(ACTION_STATUS).setPackage(c.getPackageName());
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
            session.commit(PendingIntent.getBroadcast(c, 7, result, flags).getIntentSender());
            committed = true;
        } catch (java.net.SocketException | java.net.SocketTimeoutException e) {
            throw new IOException("The connection to the PC dropped. Try again.");
        } catch (NoSuchAlgorithmException e) {
            throw new IOException("This phone can't check the download.");
        } catch (RuntimeException e) {
            throw new IOException("Android refused the update: " + e.getMessage());
        } finally {
            if (http != null) http.disconnect();
            if (!committed) {
                try { pi.abandonSession(id); } catch (RuntimeException ignored) { /* already gone */ }
            }
        }
    }

    private static String hex(byte[] b) {
        StringBuilder s = new StringBuilder(b.length * 2);
        for (byte x : b) s.append(String.format("%02x", x));
        return s.toString();
    }
}
