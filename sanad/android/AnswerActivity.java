package app.sanad.pocket;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.text.InputType;
import android.widget.EditText;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

/** Answer Claude's question(s) on the phone: one small dialog per question (its options + "Type my own answer"),
 *  then the answers go to the PC (AlertActions.send). Opened by the notification's "Answer…" button or a tap on it. */
public final class AnswerActivity extends Activity {
    private JSONArray questions;
    private final JSONObject answers = new JSONObject();
    private String aid;
    private int note;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        aid = getIntent().getStringExtra("aid");
        note = getIntent().getIntExtra("note", 0);
        try { questions = new JSONArray(getIntent().getStringExtra("questions")); }
        catch (Exception e) { questions = new JSONArray(); }
        if (aid == null || questions.length() == 0) { finish(); return; }
        ask(0);
    }

    @SuppressWarnings("deprecation")   // the dark device theme; the replacement needs a theme resource
    private AlertDialog.Builder dialog() { return new AlertDialog.Builder(this, AlertDialog.THEME_DEVICE_DEFAULT_DARK); }

    private void ask(int i) {
        if (i >= questions.length()) { send(); return; }
        JSONObject q = questions.optJSONObject(i);
        if (q == null) { ask(i + 1); return; }              // not a question (a newer or broken hub): skip it
        String text = q.optString("question");
        JSONArray opts = q.optJSONArray("options");
        List<String> labels = new ArrayList<>();
        for (int k = 0; opts != null && k < opts.length(); k++) labels.add(opts.optString(k));
        String own = "Type my own answer…";
        String title = (questions.length() > 1 ? "Question " + (i + 1) + " of " + questions.length() : "Claude asks you");
        if (q.optBoolean("multi")) {
            boolean[] picked = new boolean[labels.size()];
            dialog().setCancelable(false)
                .setMultiChoiceItems(labels.toArray(new String[0]), picked, (d, w, on) -> picked[w] = on)
                .setNeutralButton("Type", (d, w) -> typeOwn(i, text))
                .setNegativeButton("Cancel", (d, w) -> finish())
                .setPositiveButton("Next", (d, w) -> {
                    StringBuilder sb = new StringBuilder();
                    for (int k = 0; k < picked.length; k++) if (picked[k]) sb.append(sb.length() > 0 ? ", " : "").append(labels.get(k));
                    if (sb.length() == 0) { ask(i); return; }
                    put(text, sb.toString());
                    ask(i + 1);
                }).setCustomTitle(heading(title, text)).show();
            return;
        }
        labels.add(own);
        dialog().setCustomTitle(heading(title, text)).setCancelable(false)
            .setItems(labels.toArray(new String[0]), (d, w) -> {
                if (w == labels.size() - 1) { typeOwn(i, text); return; }
                put(text, labels.get(w));
                ask(i + 1);
            })
            .setNegativeButton("Cancel", (d, w) -> finish()).show();
    }

    /** The dialog's top: small "Claude asks you", then the whole question (a plain title cuts long ones). */
    private android.view.View heading(String small, String question) {
        android.widget.TextView t = new android.widget.TextView(this);
        int pad = Math.round(22 * getResources().getDisplayMetrics().density);
        t.setPadding(pad, pad, pad, pad / 2);
        t.setText(small + "\n\n" + question);
        t.setTextColor(0xffe8eaed);
        t.setTextSize(17);
        return t;
    }

    private void typeOwn(int i, String text) {
        EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        input.setHint("Your answer");
        dialog().setCustomTitle(heading("Your answer", text)).setView(input).setCancelable(false)
            .setNegativeButton("Back", (d, w) -> ask(i))
            .setPositiveButton("Next", (d, w) -> {
                String t = input.getText().toString().trim();
                if (t.isEmpty()) { ask(i); return; }
                put(text, t);
                ask(i + 1);
            }).show();
    }

    private void put(String q, String a) {
        try { answers.put(q, a); } catch (org.json.JSONException ignored) { }
    }

    private void send() {
        if (answers.length() == 0) { finish(); return; }    // every question was skipped: nothing to send
        String body = answers.toString();
        android.content.Context app = getApplicationContext();
        Toast.makeText(app, "Sending to Claude…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            boolean ok;
            try { ok = AlertActions.send(app, aid, "answer", body); }
            catch (RuntimeException e) { ok = false; }
            boolean sent = ok;
            AlertActions.finish(app, note, sent);
            runOnUiThread(() -> {
                Toast.makeText(app, sent ? "Sent to Claude" : "That answer didn't reach Claude", Toast.LENGTH_SHORT).show();
                if (!isFinishing()) finish();
            });
        }, "sanad-answer").start();
    }
}
