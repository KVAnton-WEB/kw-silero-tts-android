package dev.kwtts.sharespeak;

/** Линейный ресемплер PCM 16-bit mono для системного speechRate. */
final class PcmResampler {
    private PcmResampler() {}

    static byte[] resample(byte[] pcm, float speed) {
        if (pcm == null || pcm.length < 4) return pcm;
        if (!(speed > 0f) || Math.abs(speed - 1f) < 0.001f) return pcm;
        int inFrames = pcm.length / 2;
        if (inFrames < 2) return pcm;
        int outFrames = Math.max(1, Math.round(inFrames / speed));
        byte[] out = new byte[outFrames * 2];
        for (int i = 0; i < outFrames; i++) {
            double src = i * (double) speed;
            int i0 = (int) src;
            if (i0 >= inFrames - 1) {
                writeShort(out, i * 2, readShort(pcm, (inFrames - 1) * 2));
                continue;
            }
            double frac = src - i0;
            int s0 = readShort(pcm, i0 * 2);
            int s1 = readShort(pcm, (i0 + 1) * 2);
            int v = (int) Math.round(s0 + (s1 - s0) * frac);
            if (v > 32767) v = 32767;
            if (v < -32768) v = -32768;
            writeShort(out, i * 2, v);
        }
        return out;
    }

    private static int readShort(byte[] pcm, int off) {
        return (short) ((pcm[off] & 0xff) | (pcm[off + 1] << 8));
    }

    private static void writeShort(byte[] out, int off, int v) {
        out[off] = (byte) (v & 0xff);
        out[off + 1] = (byte) ((v >> 8) & 0xff);
    }
}
