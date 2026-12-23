package dev.kwtts.sharespeak;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.speech.tts.TextToSpeech;

/** Отдаёт образец текста для настроек TTS Android/Huawei (GET_SAMPLE_TEXT). */
public class GetSampleTextActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent result = new Intent();
        result.putExtra(TextToSpeech.Engine.EXTRA_SAMPLE_TEXT,
                "Привет! Это пример синтеза речи Silero.");
        setResult(RESULT_OK, result);
        finish();
    }
}
