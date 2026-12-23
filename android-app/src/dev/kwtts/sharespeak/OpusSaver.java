package dev.kwtts.sharespeak;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.media.MediaCodec;
import android.media.MediaFormat;
import android.media.MediaMuxer;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.BufferedInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;

/** Конвертирует WAV из плеера в Opus (Ogg) и кладёт в «Загрузки» через MediaStore. */
class OpusSaver {
    static String save(Context ctx, InputStream wav, String displayName) throws IOException {
        if (Build.VERSION.SDK_INT < 29) {
            throw new IOException("сохранение Opus требует Android 10+");
        }
        File tmp = new File(ctx.getCacheDir(), "save_" + System.nanoTime() + ".opus");
        try {
            encode(wav, tmp);
            ContentResolver cr = ctx.getContentResolver();
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, displayName);
            v.put(MediaStore.MediaColumns.MIME_TYPE, "audio/opus");
            v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
            v.put(MediaStore.MediaColumns.IS_PENDING, 1);
            Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) throw new IOException("MediaStore отказал");
            try {
                try (InputStream in = new FileInputStream(tmp);
                     OutputStream out = cr.openOutputStream(uri)) {
                    if (out == null) throw new IOException("не удалось открыть файл");
                    byte[] buf = new byte[16384];
                    int n;
                    while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                }
                v.clear();
                v.put(MediaStore.MediaColumns.IS_PENDING, 0);
                cr.update(uri, v, null, null);
            } catch (IOException e) {
                cr.delete(uri, null, null);
                throw e;
            }
            return displayName;
        } finally {
            tmp.delete();
        }
    }

    private static void encode(InputStream wavIn, File outFile) throws IOException {
        DataInputStream in = new DataInputStream(new BufferedInputStream(wavIn));
        byte[] riff = new byte[12];
        in.readFully(riff);
        if (riff[0] != 'R' || riff[1] != 'I' || riff[2] != 'F' || riff[3] != 'F'
                || riff[8] != 'W' || riff[9] != 'A' || riff[10] != 'V' || riff[11] != 'E') {
            throw new IOException("файл не WAV");
        }
        int audioFormat = 0, channels = 0, sampleRate = 0, bits = 0;
        long dataSize = -1;
        while (dataSize < 0) {
            byte[] id = new byte[4];
            in.readFully(id);
            long size = readIntLE(in) & 0xffffffffL;
            String chunk = new String(id, StandardCharsets.US_ASCII);
            if ("fmt ".equals(chunk)) {
                if (size < 16 || size > 1024) throw new IOException("битый WAV");
                byte[] fmt = new byte[(int) size];
                in.readFully(fmt);
                if ((size & 1) == 1) skipFully(in, 1);
                audioFormat = (fmt[0] & 0xff) | ((fmt[1] & 0xff) << 8);
                channels = (fmt[2] & 0xff) | ((fmt[3] & 0xff) << 8);
                sampleRate = (fmt[4] & 0xff) | ((fmt[5] & 0xff) << 8)
                        | ((fmt[6] & 0xff) << 16) | ((fmt[7] & 0xff) << 24);
                bits = (fmt[14] & 0xff) | ((fmt[15] & 0xff) << 8);
            } else if ("data".equals(chunk)) {
                if (sampleRate == 0) throw new IOException("WAV без fmt");
                dataSize = size;
            } else {
                skipFully(in, size + (size & 1));
            }
        }
        if (audioFormat != 1 || bits != 16 || sampleRate != 48000
                || (channels != 1 && channels != 2)) {
            throw new IOException("поддерживается только WAV 48 кГц 16 бит");
        }

        MediaCodec codec = null;
        MediaMuxer muxer = null;
        try {
            MediaFormat format = MediaFormat.createAudioFormat("audio/opus", sampleRate, channels);
            format.setInteger(MediaFormat.KEY_BIT_RATE, 48000);
            codec = MediaCodec.createEncoderByType("audio/opus");
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
            muxer = new MediaMuxer(outFile.getAbsolutePath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_OGG);
            codec.start();

            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            byte[] pcm = new byte[8192];
            long remaining = dataSize == 0xffffffffL ? Long.MAX_VALUE : dataSize;
            long samples = 0;
            int track = -1;
            boolean inputDone = false;
            while (true) {
                if (!inputDone) {
                    int inIdx = codec.dequeueInputBuffer(10000);
                    if (inIdx >= 0) {
                        long pts = samples * 1000000L / sampleRate;
                        ByteBuffer buf = codec.getInputBuffer(inIdx);
                        if (buf == null) throw new IOException("нет входного буфера кодека");
                        int want = (int) Math.min(Math.min(pcm.length, buf.remaining()), remaining);
                        int n = want > 0 ? in.read(pcm, 0, want) : -1;
                        if (n <= 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, pts,
                                    MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            buf.put(pcm, 0, n);
                            codec.queueInputBuffer(inIdx, 0, n, pts, 0);
                            samples += n / (2 * channels);
                            remaining -= n;
                        }
                    }
                }
                int outIdx = codec.dequeueOutputBuffer(info, 10000);
                if (outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    track = muxer.addTrack(codec.getOutputFormat());
                    muxer.start();
                } else if (outIdx >= 0) {
                    ByteBuffer out = codec.getOutputBuffer(outIdx);
                    int flags = info.flags;
                    if (out != null && info.size > 0 && track >= 0
                            && (flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                        out.position(info.offset);
                        out.limit(info.offset + info.size);
                        muxer.writeSampleData(track, out, info);
                    }
                    codec.releaseOutputBuffer(outIdx, false);
                    if ((flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) break;
                }
            }
            if (track < 0) throw new IOException("кодировщик Opus не вернул формат");
            codec.stop();
            codec.release();
            codec = null;
            muxer.stop();
            muxer.release();
            muxer = null;
            if (outFile.length() == 0) throw new IOException("пустой Opus-файл");
        } finally {
            if (codec != null) {
                try { codec.stop(); } catch (Exception ignored) {}
                try { codec.release(); } catch (Exception ignored) {}
            }
            if (muxer != null) {
                try { muxer.stop(); } catch (Exception ignored) {}
                try { muxer.release(); } catch (Exception ignored) {}
            }
        }
    }

    private static int readIntLE(InputStream in) throws IOException {
        int a = in.read(), b = in.read(), c = in.read(), d = in.read();
        if ((a | b | c | d) < 0) throw new EOFException();
        return a | (b << 8) | (c << 16) | (d << 24);
    }

    private static void skipFully(InputStream in, long n) throws IOException {
        while (n > 0) {
            long skipped = in.skip(n);
            if (skipped > 0) {
                n -= skipped;
            } else {
                if (in.read() < 0) throw new EOFException();
                n--;
            }
        }
    }
}