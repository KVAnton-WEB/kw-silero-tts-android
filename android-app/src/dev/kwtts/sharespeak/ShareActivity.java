package dev.kwtts.sharespeak;

import android.content.Intent;
import android.os.Bundle;

public class ShareActivity extends SpeakBaseActivity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent in = getIntent();
        CharSequence cs = null;
        if (in != null) {
            cs = in.getCharSequenceExtra(Intent.EXTRA_TEXT);
            if (cs == null) cs = in.getStringExtra(Intent.EXTRA_TEXT);
        }
        speakOrRequest(cs == null ? null : cs.toString());
    }
}