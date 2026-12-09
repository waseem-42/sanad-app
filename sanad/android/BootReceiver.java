package app.sanad.pocket;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** After the phone restarts: AI notifications keep working without opening the app (AlertService, 2026-12-05). */
public final class BootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c, Intent intent) {
        // start() checks "on" + a known PC and catches Android refusing a foreground start
        if (intent != null && Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) AlertService.start(c);
    }
}
