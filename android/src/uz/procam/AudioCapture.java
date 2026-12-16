package uz.procam;

import android.content.Context;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTimestamp;
import android.media.MediaRecorder;
import android.media.audiofx.AutomaticGainControl;
import android.media.audiofx.NoiseSuppressor;
import android.os.Build;
import android.os.Handler;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Reads the phone microphone and sends 20 ms PCM16 chunks to the PC.
 * Timestamps use the same clock as the camera frames (boottime or monotonic), so sound and picture line up in the MP4.
 */
class AudioCapture {
    interface Sink {
        void onFormat(int rate, int channels);
        void onAudio(long ptsUs, byte[] data, int len);
        void onError(String msg);
        void onDevicesChanged();
    }

    static final int RATE = 48000;

    private final Context ctx;
    private final AudioManager am;
    private final Sink sink;
    private Thread thread;
    private volatile boolean run;
    private volatile boolean bootClock = true;

    AudioCapture(Context ctx, Handler h, Sink sink) {
        this.ctx = ctx;
        this.sink = sink;
        am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        am.registerAudioDeviceCallback(new AudioDeviceCallback() {
            @Override public void onAudioDevicesAdded(AudioDeviceInfo[] d) { sink.onDevicesChanged(); }
            @Override public void onAudioDevicesRemoved(AudioDeviceInfo[] d) { sink.onDevicesChanged(); }
        }, h);
    }

    /** Camera time base: true = elapsedRealtime (boottime), false = nanoTime (monotonic). */
    void setBootClock(boolean b) { bootClock = b; }

    static String typeName(int t) {
        switch (t) {
            case AudioDeviceInfo.TYPE_BUILTIN_MIC: return "builtin";
            case AudioDeviceInfo.TYPE_WIRED_HEADSET: return "wired";
            case AudioDeviceInfo.TYPE_USB_DEVICE: case AudioDeviceInfo.TYPE_USB_HEADSET: case AudioDeviceInfo.TYPE_USB_ACCESSORY: return "usb";
            case AudioDeviceInfo.TYPE_BLUETOOTH_SCO: return "bluetooth";
            case AudioDeviceInfo.TYPE_TELEPHONY: return "telephony";
            default: return "other";
        }
    }

    JSONArray devices() {
        JSONArray a = new JSONArray();
        for (AudioDeviceInfo d : am.getDevices(AudioManager.GET_DEVICES_INPUTS)) {
            String t = typeName(d.getType());
            if ("telephony".equals(t) || "other".equals(t)) continue;
            try {
                JSONObject o = new JSONObject();
                o.put("id", String.valueOf(d.getId()));
                o.put("type", t);
                o.put("name", String.valueOf(d.getProductName()));
                o.put("stereo", maxChannels(d) >= 2);
                a.put(o);
            } catch (Exception ignored) { }
        }
        return a;
    }

    private static int maxChannels(AudioDeviceInfo d) {
        int m = 1;
        int[] cc = d.getChannelCounts();
        if (cc != null) for (int c : cc) m = Math.max(m, c);
        return m;
    }

    private AudioDeviceInfo find(String id) {
        if (id == null || id.isEmpty()) return null;
        for (AudioDeviceInfo d : am.getDevices(AudioManager.GET_DEVICES_INPUTS)) if (String.valueOf(d.getId()).equals(id)) return d;
        return null;
    }

    synchronized void start(JSONObject s) {
        stop();
        run = true;
        JSONObject copy;
        try { copy = new JSONObject(s.toString()); } catch (Exception e) { copy = s; }
        final JSONObject c = copy;
        thread = new Thread(new Runnable() { @Override public void run() { loop(c); } }, "audio");
        thread.setPriority(Thread.MAX_PRIORITY);
        thread.start();
    }

    synchronized void stop() {
        run = false;
        Thread t = thread;
        thread = null;
        if (t != null) {
            try { t.join(1500); } catch (InterruptedException ignored) { }
        }
    }

    private void loop(JSONObject s) {
        AudioDeviceInfo dev = find(s.optString("mic", ""));
        boolean stereo = s.optBoolean("stereo", false) && (dev == null ? true : maxChannels(dev) >= 2);
        int channels = stereo ? 2 : 1;
        String src = s.optString("audio_src", "camcorder");
        int source = "raw".equals(src) && Build.VERSION.SDK_INT >= 24 ? MediaRecorder.AudioSource.UNPROCESSED
                : "voice".equals(src) ? MediaRecorder.AudioSource.VOICE_RECOGNITION
                : "mic".equals(src) ? MediaRecorder.AudioSource.MIC : MediaRecorder.AudioSource.CAMCORDER;
        int chMask = stereo ? AudioFormat.CHANNEL_IN_STEREO : AudioFormat.CHANNEL_IN_MONO;
        int chunk = RATE / 50 * 2 * channels; // 20 ms
        int min = AudioRecord.getMinBufferSize(RATE, chMask, AudioFormat.ENCODING_PCM_16BIT);
        AudioRecord rec;
        try {
            rec = new AudioRecord(source, RATE, chMask, AudioFormat.ENCODING_PCM_16BIT, Math.max(min * 2, chunk * 8));
            if (rec.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException("init");
        } catch (SecurityException e) {
            sink.onError("No microphone permission. Open Orb on the phone and allow it.");
            return;
        } catch (Exception e) {
            sink.onError("Microphone could not be opened: " + e.getMessage());
            return;
        }
        if (dev != null) rec.setPreferredDevice(dev);
        NoiseSuppressor ns = null;
        AutomaticGainControl agc = null;
        try {
            if (s.optBoolean("ns", false) && NoiseSuppressor.isAvailable()) { ns = NoiseSuppressor.create(rec.getAudioSessionId()); if (ns != null) ns.setEnabled(true); }
            if (s.optBoolean("agc", false) && AutomaticGainControl.isAvailable()) { agc = AutomaticGainControl.create(rec.getAudioSessionId()); if (agc != null) agc.setEnabled(true); }
        } catch (Exception ignored) { }
        try {
            rec.startRecording();
        } catch (Exception e) {
            sink.onError("Microphone could not be opened: " + e.getMessage());
            rec.release();
            return;
        }
        sink.onFormat(RATE, channels);
        byte[] buf = new byte[chunk];
        long frames = 0;          // samples read so far
        long baseUs = -1;          // time that corresponds to frames == 0
        boolean lastClock = bootClock;
        AudioTimestamp ts = new AudioTimestamp();
        int bpf = 2 * channels;
        while (run) {
            int off = 0;
            while (off < chunk && run) {
                int n = rec.read(buf, off, chunk - off);
                if (n < 0) { sink.onError("Microphone could not be opened: read " + n); run = false; break; }
                off += n;
            }
            if (off < chunk) break;
            // timestamp: exact from AudioTimestamp when available, otherwise read time minus buffered latency
            boolean clk = bootClock;
            if (baseUs < 0 || clk != lastClock || (frames % (RATE / 2)) < chunk / bpf) {
                if (clk != lastClock) baseUs = -1;
                lastClock = clk;
                long b = -1;
                if (Build.VERSION.SDK_INT >= 24 && rec.getTimestamp(ts, clk ? AudioTimestamp.TIMEBASE_BOOTTIME : AudioTimestamp.TIMEBASE_MONOTONIC) == AudioRecord.SUCCESS) {
                    b = ts.nanoTime / 1000 - ts.framePosition * 1_000_000L / RATE;
                }
                if (b < 0) {
                    long now = clk ? SystemClock.elapsedRealtimeNanos() / 1000 : System.nanoTime() / 1000;
                    b = now - (frames + off / bpf) * 1_000_000L / RATE;
                }
                if (baseUs < 0 || Math.abs(b - baseUs) > 40_000) baseUs = b;   // only correct larger drifts
            }
            long pts = baseUs + frames * 1_000_000L / RATE;
            sink.onAudio(pts, buf, off);
            frames += off / bpf;
        }
        try { rec.stop(); } catch (Exception ignored) { }
        if (ns != null) ns.release();
        if (agc != null) agc.release();
        rec.release();
    }
}
