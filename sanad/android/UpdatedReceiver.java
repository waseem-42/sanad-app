package app.sanad.pocket;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** After "Update now" Android closes the app to replace it (1.3). MY_PACKAGE_REPLACED reaches only this app: open it
 *  again, and leave a "Sanad updated" notification to tap in case Android doesn't let an app open itself from here. */
public final class UpdatedReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent intent) {
        if (intent == null || !Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) return;
        AlertService.start(c);                              // AI notifications keep going after an update
        Intent open = new Intent(c, PocketActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        try { c.startActivity(open); } catch (RuntimeException ignored) { /* not allowed from the background */ }
        NotificationManager notes = c.getSystemService(NotificationManager.class);
        if (notes == null) return;
        try {
            NotificationChannel channel = new NotificationChannel("updated", "App updated", NotificationManager.IMPORTANCE_DEFAULT);
            channel.enableVibration(false);                 // no vibration (the user's preference)
            notes.createNotificationChannel(channel);
            String version;
            try { version = c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; }
            catch (Exception e) { version = ""; }
            PendingIntent tap = PendingIntent.getActivity(c, 8, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            notes.notify(8, new Notification.Builder(c, "updated").setSmallIcon(R.drawable.ic_stat_cloud).setColor(0xff4c9aff)
                .setContentTitle("Sanad updated").setContentText(version.isEmpty() ? "Tap to open." : "Version " + version + ". Tap to open.")
                .setContentIntent(tap).setAutoCancel(true).setTimeoutAfter(120000).build());
        } catch (RuntimeException ignored) { /* notifications off */ }
    }
}
