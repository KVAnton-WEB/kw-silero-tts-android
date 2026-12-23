package dev.kwtts.sharespeak;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.widget.Toast;

public abstract class SpeakBaseActivity extends Activity {
    private static final int REQ = 1;
    private static final int REQ_NOTIF = 2;
    private static final String PERM = "com.termux.permission.RUN_COMMAND";
    private static final String PERM_NOTIF = "android.permission.POST_NOTIFICATIONS";
    private String pendingText;

    protected void speakOrRequest(String text) {
        if (text == null || text.trim().isEmpty()) {
            Toast.makeText(this, "Нет текста для озвучки", Toast.LENGTH_SHORT).show();
            finish();
            return;
        }
        if (checkSelfPermission(PERM) != PackageManager.PERMISSION_GRANTED) {
            pendingText = text;
            requestPermissions(new String[]{PERM}, REQ);
        } else {
            continueSpeak(text);
        }
    }

    private void continueSpeak(String text) {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(PERM_NOTIF) != PackageManager.PERMISSION_GRANTED) {
            pendingText = text;
            requestPermissions(new String[]{PERM_NOTIF}, REQ_NOTIF);
        } else {
            send(text);
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] grants) {
        super.onRequestPermissionsResult(code, perms, grants);
        if (code == REQ) {
            if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED) {
                continueSpeak(pendingText);
            } else {
                Toast.makeText(this, "Нужно разрешение Termux", Toast.LENGTH_LONG).show();
                finish();
            }
        } else if (code == REQ_NOTIF) {
            // без разрешения на уведомления озвучка всё равно работает
            send(pendingText);
        }
    }

    private void send(String text) {
        Intent i = new Intent(this, SpeakService.class)
                .setAction(SpeakService.ACTION_START)
                .putExtra(SpeakService.EXTRA_TEXT, text);
        try {
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(i);
            else startService(i);
            Toast.makeText(this, "Озвучиваю…", Toast.LENGTH_SHORT).show();
        } catch (Exception e) {
            Toast.makeText(this, "Ошибка плеера: " + e.getMessage(), Toast.LENGTH_LONG).show();
        }
        finish();
    }
}