package app.sanad.pocket;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.URI;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;

/** Where the PC is (2026-12-04): the two addresses Sanad Pocket remembers (home = LAN, away = Tailscale), the
 *  /api/share/hello check and the first-run LAN scan. Only private LAN and Tailscale (100.64/10) IPv4 addresses
 *  are ever accepted, the same rule the hub's LanOnly applies from its side. No UI here. */
final class Hub {
    static final int PORT = 8765;
    private static final String PREFS = "pocket";

    private Hub() {}

    /** What /api/share/hello said, plus the origin that answered. */
    static final class Hello {
        final String origin, pc, lan, tailscale;
        Hello(String origin, String pc, String lan, String tailscale) {
            this.origin = origin; this.pc = pc; this.lan = lan; this.tailscale = tailscale;
        }
    }

    // ------------------------------------------------------------------ addresses

    /** "192.168.1.10", "http://100.1.2.3:8765/pocket" ... -> "http://host:port". IllegalArgumentException otherwise. */
    static String validate(String address) {
        String text = address == null ? "" : address.trim();
        if (text.isEmpty()) throw new IllegalArgumentException("empty");
        URI uri;
        try { uri = new URI(text.contains("://") ? text : "http://" + text); }
        catch (Exception e) { throw new IllegalArgumentException("syntax"); }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        String host = uri.getHost();
        if (!("http".equals(scheme) || "https".equals(scheme)) || host == null || uri.getUserInfo() != null
            || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")) throw new IllegalArgumentException("host");
        int[] ip = octets(host);
        if (ip == null || !(isLan(ip) || isTailnet(ip))) throw new IllegalArgumentException("range");
        int port = uri.getPort() == -1 ? PORT : uri.getPort();
        if (port < 1 || port > 65535) throw new IllegalArgumentException("port");
        return scheme + "://" + host + ":" + port;
    }

    /** null when the text isn't a valid address (for values that came from the network or old settings). */
    static String validOrNull(String address) {
        try { return validate(address); } catch (IllegalArgumentException e) { return null; }
    }

    private static int[] octets(String host) {
        String[] parts = host.split("\\.");
        if (parts.length != 4) return null;
        int[] out = new int[4];
        for (int i = 0; i < 4; i++) {
            if (parts[i].isEmpty() || parts[i].length() > 3 || (parts[i].length() > 1 && parts[i].charAt(0) == '0')) return null;
            out[i] = Integer.parseInt(parts[i]);
            if (out[i] > 255) return null;
        }
        return out;
    }

    private static boolean isLan(int[] ip) {
        return ip[0] == 10 || (ip[0] == 192 && ip[1] == 168) || (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31);
    }

    private static boolean isTailnet(int[] ip) { return ip[0] == 100 && ip[1] >= 64 && ip[1] <= 127; }

    /** A Tailscale origin (100.64.0.0/10) = "away"; anything else valid = "home". */
    static boolean isTailscale(String origin) {
        if (origin == null) return false;
        try {
            int[] ip = octets(new URI(origin).getHost());
            return ip != null && isTailnet(ip);
        } catch (Exception e) { return false; }
    }

    static String hostOf(String origin) {
        try {
            URI uri = new URI(origin);
            return uri.getPort() == PORT ? uri.getHost() : uri.getHost() + ":" + uri.getPort();
        } catch (Exception e) { return origin; }
    }

    static String label(String origin) { return isTailscale(origin) ? "Tailscale" : "Home Wi-Fi"; }

    // ------------------------------------------------------------------ remembered settings

    static SharedPreferences prefs(Context c) { return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE); }

    /** Version 1.1 kept one address in the activity's own preferences: move it over once. */
    static void migrate(Context c, SharedPreferences old) {
        String origin = validOrNull(old.getString("origin", ""));
        if (origin != null && home(c) == null && away(c) == null) save(c, origin, null, null);
        if (old.contains("origin")) old.edit().remove("origin").apply();
    }

    static String home(Context c) { return validOrNull(prefs(c).getString("home", "")); }
    static String away(Context c) { return validOrNull(prefs(c).getString("away", "")); }
    static String pcName(Context c) { return prefs(c).getString("pc", ""); }
    static String last(Context c) { return validOrNull(prefs(c).getString("last", "")); }
    static boolean configured(Context c) { return home(c) != null || away(c) != null; }

    /** Remember an address the user typed (it goes in the home or away slot by its range). */
    static void save(Context c, String origin, String pc, Hello hello) {
        if (hello != null) {
            learn(c, hello);
            AlertService.start(c);
            return;
        }
        SharedPreferences.Editor e = prefs(c).edit();
        e.putString(isTailscale(origin) ? "away" : "home", origin).putString("last", origin);
        if (pc != null && !pc.isEmpty()) e.putString("pc", pc);
        e.apply();
        AlertService.start(c);                              // the PC is known now: AI notifications can start
    }

    /** The PC said where else it can be reached: fill the other slot so the phone can fall back to it. A different
     *  PC than the one remembered replaces both slots (a home address must not keep pointing at the old PC). */
    static void learn(Context c, Hello hello) {
        SharedPreferences p = prefs(c);
        SharedPreferences.Editor e = p.edit();
        String oldPc = p.getString("pc", "");
        boolean otherPc = !oldPc.isEmpty() && !hello.pc.isEmpty() && !oldPc.equalsIgnoreCase(hello.pc);
        if (otherPc) e.remove("home").remove("away");
        String lan = validOrNull(hello.lan), ts = validOrNull(hello.tailscale);
        if (lan != null && !isTailscale(lan)) e.putString("home", lan);
        if (ts != null && isTailscale(ts)) e.putString("away", ts);
        e.putString(isTailscale(hello.origin) ? "away" : "home", hello.origin).putString("last", hello.origin);
        if (!hello.pc.isEmpty()) e.putString("pc", hello.pc);
        e.apply();
    }

    static void forget(Context c) { prefs(c).edit().remove("home").remove("away").remove("last").remove("pc").apply(); }

    static boolean matches(String expected, Hello hello) {
        return expected.isEmpty() || hello.pc.isEmpty() || expected.equalsIgnoreCase(hello.pc);
    }

    /** The order to try: on Wi-Fi the home address first (fails fast on the LAN), on mobile data Tailscale first. */
    static List<String> candidates(Context c) {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        String home = home(c), away = away(c);
        if (onWifi(c)) { add(out, home); add(out, away); }
        else { add(out, away); add(out, home); }
        return new ArrayList<>(out);
    }

    private static void add(LinkedHashSet<String> set, String value) { if (value != null) set.add(value); }

    // ------------------------------------------------------------------ network

    static boolean onWifi(Context c) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        if (cm == null) return false;
        Network active = cm.getActiveNetwork();
        if (active == null) return false;                   // no network at all (airplane mode, between networks)
        NetworkCapabilities caps = cm.getNetworkCapabilities(active);
        return caps != null && (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
            || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET));
    }

    /** The phone's own IPv4 on Wi-Fi / Ethernet and its prefix length, or null. */
    @SuppressWarnings("deprecation")
    static LinkAddress wifiAddress(Context c) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        if (cm == null) return null;
        List<Network> nets = new ArrayList<>();
        Network active = cm.getActiveNetwork();
        if (active != null) nets.add(active);
        Collections.addAll(nets, cm.getAllNetworks());
        for (Network n : nets) {
            if (n == null) continue;
            NetworkCapabilities caps = cm.getNetworkCapabilities(n);
            if (caps == null || !(caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))) continue;
            LinkProperties lp = cm.getLinkProperties(n);
            if (lp == null) continue;
            for (LinkAddress la : lp.getLinkAddresses()) {
                InetAddress a = la.getAddress();
                if (a instanceof Inet4Address && a.isSiteLocalAddress()) return la;
            }
        }
        return null;
    }

    // ------------------------------------------------------------------ hello

    /** Ask origin whether Sanad is there. IOException when not (or it's something else). */
    static Hello hello(String origin, int connectMs, int readMs) throws IOException {
        return hello(origin, connectMs, readMs, true);
    }

    private static Hello hello(String origin, int connectMs, int readMs, boolean allowLegacy) throws IOException {
        HttpURLConnection http = (HttpURLConnection)new URL(origin + "/api/share/hello").openConnection();
        try {
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(connectMs);
            http.setReadTimeout(readMs);
            http.setUseCaches(false);
            int code = http.getResponseCode();
            if (code == 404 && allowLegacy) return helloFromShelf(origin, connectMs, readMs);
            if (code != 200) throw new HttpError(code);
            JSONObject j = new JSONObject(read(http.getInputStream()));
            if (!j.optBoolean("ok") || !"sanad".equals(j.optString("app"))) throw new IOException("not Sanad");
            return new Hello(origin, j.optString("pc", "").trim(), j.isNull("lan") ? null : j.optString("lan", null),
                j.isNull("tailscale") ? null : j.optString("tailscale", null));
        } catch (org.json.JSONException e) {
            throw new IOException("not Sanad");
        } finally { http.disconnect(); }
    }

    private static Hello helloFromShelf(String origin, int connectMs, int readMs) throws IOException {
        HttpURLConnection http = (HttpURLConnection)new URL(origin + "/api/share").openConnection();
        try {
            http.setInstanceFollowRedirects(false);
            http.setConnectTimeout(connectMs);
            http.setReadTimeout(readMs);
            int code = http.getResponseCode();
            if (code != 200) throw new HttpError(code);
            if (!new JSONObject(read(http.getInputStream())).has("items")) throw new IOException("not Sanad");
            return new Hello(origin, "", null, null);
        } catch (org.json.JSONException e) {
            throw new IOException("not Sanad");
        } finally { http.disconnect(); }
    }

    /** The PC answered, but with an error (e.g. 403 from LanOnly when Tailscale doesn't know this phone). */
    static final class HttpError extends IOException {
        final int code;
        HttpError(int code) { super("HTTP " + code); this.code = code; }
    }

    static String read(InputStream in) throws IOException {
        try (InputStream body = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            for (int n; (n = body.read(buf)) != -1;) {
                out.write(buf, 0, n);
                if (out.size() > 64 * 1024) throw new IOException("too big");
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    // ------------------------------------------------------------------ scan

    interface Progress { void update(int done, int total); }

    /** Ask every address of the phone's Wi-Fi /24 (and the ports of remembered addresses) for /api/share/hello.
     *  About 3 s on a home network. Returns the Sanad PCs found (empty = none, null = not on Wi-Fi). */
    static List<Hello> scan(Context c, Progress progress, AtomicBoolean cancel) {
        LinkAddress me = wifiAddress(c);
        if (me == null) return null;
        byte[] mine = me.getAddress().getAddress();
        int self = mine[3] & 0xff;
        int prefix = Math.max(24, me.getPrefixLength());
        int span = 1 << (32 - prefix), base = (self / span) * span;
        LinkedHashSet<Integer> ports = new LinkedHashSet<>();
        ports.add(PORT);
        for (String known : new String[] {home(c), away(c)}) if (known != null) ports.add(URI.create(known).getPort());
        List<String> targets = new ArrayList<>();
        String net = (mine[0] & 0xff) + "." + (mine[1] & 0xff) + "." + (mine[2] & 0xff) + ".";
        int reserved = prefix < 31 ? 1 : 0;
        for (int host = base + reserved; host < base + span - reserved; host++) {
            if (host == self) continue;
            for (int port : ports) targets.add("http://" + net + host + ":" + port);
        }
        Map<String, Hello> found = Collections.synchronizedMap(new LinkedHashMap<>());
        AtomicInteger done = new AtomicInteger();
        ExecutorService pool = Executors.newFixedThreadPool(48);
        for (String target : targets) pool.execute(() -> {
            if (cancel.get()) return;
            try {
                Hello h = hello(target, 700, 2000, false);
                if (!cancel.get()) found.put(target, h);
            } catch (IOException | RuntimeException ignored) { /* nothing there */ }
            int checked = done.incrementAndGet();
            if (!cancel.get() && (checked % 8 == 0 || checked == targets.size())) progress.update(checked, targets.size());
        });
        pool.shutdown();
        try { pool.awaitTermination(30, TimeUnit.SECONDS); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        pool.shutdownNow();
        synchronized (found) { return new ArrayList<>(found.values()); }
    }

    /** The remembered addresses don't answer but the phone is on Wi-Fi: the PC may have a new address (its router gave
     *  it another one). Scans this Wi-Fi quietly for the same PC: by its name, or the only Sanad there when no name is
     *  known yet. null = not found. The caller decides whether to switch by itself (trusted()) or to ask first. */
    static Hello findAgain(Context c, AtomicBoolean cancel) {
        List<Hello> found = scan(c, (done, total) -> { }, cancel);
        if (found == null || found.isEmpty() || cancel.get()) return null;
        String pc = pcName(c);
        Hello onlyMatch = null;
        int matches = 0;
        for (Hello h : found) {
            if (trusted(c, h)) return h;
            if (pc.isEmpty() || pc.equalsIgnoreCase(h.pc)) { onlyMatch = h; matches++; }
        }
        return matches == 1 ? onlyMatch : null;
    }

    /** A PC found at a new address is the same one when it reports the Tailscale address already remembered (a
     *  stranger's PC on a café Wi-Fi with the same name doesn't): then the phone may switch to it without asking. */
    static boolean trusted(Context c, Hello h) {
        String away = away(c), ts = validOrNull(h.tailscale);
        return away != null && away.equals(ts) && !pcName(c).isEmpty() && pcName(c).equalsIgnoreCase(h.pc);
    }
}
