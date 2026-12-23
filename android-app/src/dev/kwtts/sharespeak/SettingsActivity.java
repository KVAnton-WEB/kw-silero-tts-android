package dev.kwtts.sharespeak;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Выбор голоса Silero и скорости воспроизведения (SharedPreferences). */
public class SettingsActivity extends Activity {
    private SharedPreferences prefs;
    private Button voiceButton;
    private Button speedButton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(SpeakService.PREFS, MODE_PRIVATE);
        float density = getResources().getDisplayMetrics().density;
        int pad = Math.round(20 * density);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);

        TextView title = new TextView(this);
        title.setText("Настройки озвучки");
        title.setTextSize(22);
        root.addView(title);

        voiceButton = new Button(this);
        voiceButton.setOnClickListener(v -> showVoiceDialog());
        LinearLayout.LayoutParams voiceLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        voiceLp.topMargin = pad;
        root.addView(voiceButton, voiceLp);

        speedButton = new Button(this);
        speedButton.setOnClickListener(v -> showSpeedDialog());
        LinearLayout.LayoutParams speedLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        speedLp.topMargin = Math.round(12 * density);
        root.addView(speedButton, speedLp);

        setContentView(root);
        updateLabels();
    }

    private void updateLabels() {
        voiceButton.setText("Голос: " + SpeakService.readVoice(prefs));
        float speed = SpeakService.readSpeed(prefs);
        String label = "1.0×";
        for (int i = 0; i < SpeakService.SPEEDS.length; i++) {
            if (Math.abs(SpeakService.SPEEDS[i] - speed) < 0.001f) {
                label = SpeakService.SPEED_LABELS[i];
                break;
            }
        }
        speedButton.setText("Скорость: " + label);
    }

    private void showVoiceDialog() {
        String current = SpeakService.readVoice(prefs);
        int checked = 0;
        for (int i = 0; i < SpeakService.VOICES.length; i++) {
            if (SpeakService.VOICES[i].equals(current)) {
                checked = i;
                break;
            }
        }
        new AlertDialog.Builder(this)
                .setTitle("Голос Silero")
                .setSingleChoiceItems(SpeakService.VOICES, checked, (dialog, which) -> {
                    prefs.edit().putString(SpeakService.PREF_VOICE, SpeakService.VOICES[which]).apply();
                    updateLabels();
                    dialog.dismiss();
                })
                .setNegativeButton("Отмена", null)
                .show();
    }

    private void showSpeedDialog() {
        float current = SpeakService.readSpeed(prefs);
        int checked = 0;
        for (int i = 0; i < SpeakService.SPEEDS.length; i++) {
            if (Math.abs(SpeakService.SPEEDS[i] - current) < 0.001f) {
                checked = i;
                break;
            }
        }
        new AlertDialog.Builder(this)
                .setTitle("Скорость воспроизведения")
                .setSingleChoiceItems(SpeakService.SPEED_LABELS, checked, (dialog, which) -> {
                    prefs.edit().putFloat(SpeakService.PREF_SPEED, SpeakService.SPEEDS[which]).apply();
                    updateLabels();
                    dialog.dismiss();
                })
                .setNegativeButton("Отмена", null)
                .show();
    }
}
