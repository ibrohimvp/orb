package uz.procam;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CameraMetadata;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.CaptureResult;
import android.hardware.camera2.DngCreator;
import android.hardware.camera2.TotalCaptureResult;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.hardware.camera2.params.MeteringRectangle;
import android.hardware.camera2.params.RggbChannelVector;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.ExifInterface;
import android.media.Image;
import android.media.ImageReader;
import android.media.MediaCodec;
import android.media.MediaCodecInfo;
import android.media.MediaCodecList;
import android.media.MediaFormat;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.net.LocalSocketAddress;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Range;
import android.util.Rational;
import android.util.Size;
import android.view.Surface;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;

/**
 * Camera service. The PC connects through adb forward to two abstract sockets:
 *   procam_video - H.264 stream (packets: [type:1][...])
 *   procam_ctrl  - JSON lines (both ways); files follow a JSON header as raw bytes.
 * Only connections from adb (shell uid 2000) are accepted.
 */
public class CamService extends Service {
    static volatile String status = "";
    static volatile boolean running;

    static final String VIDEO_SOCK = "procam_video";
    static final String CTRL_SOCK = "procam_ctrl";
    static final int PKT_FORMAT = 4, PKT_CONFIG = 1, PKT_FRAME = 2, PKT_KEY = 3, PKT_AUDIO = 5, PKT_AUDIO_FMT = 6;
    private static final List<String> AUDIO_KEYS = Arrays.asList("audio", "mic", "audio_src", "ns", "agc", "stereo");

    private CameraManager mgr;
    private HandlerThread camThread, encThread, ioThread;
    private Handler camH, encH, ioH;
    private PowerManager.WakeLock wake;

    private LocalServerSocket ctrlServer, videoServer;
    private volatile LocalSocket ctrlSock, videoSock;
    private volatile OutputStream ctrlOut;
    private volatile DataOutputStream videoOut;
    private final Object ctrlLock = new Object(), videoLock = new Object();

    // --- camera state (changed only on camH) ---
    private CameraDevice dev;
    private CameraCaptureSession session;
    private volatile MediaCodec enc;
    private Surface encSurface;
    private ImageReader jpegReader, rawReader;
    private CameraCharacteristics chars;
    private String openId;
    private int outputLevel = -1;
    private volatile byte[] csd;
    private volatile int encW, encH2;
    private boolean wantCamera;
    private int generation;
    private ColorSpaceTransform autoCcm;
    private MeteringRectangle[] meterRegions;
    private boolean useZoomRatio;

    // photo
    private boolean capturing;
    private TotalCaptureResult stillResult;
    private Image rawImage;
    private String stillName;
    private boolean stillWantRaw;

    // status
    private long lastStatusMs, lastBatteryMs;
    private int frames;
    private long fpsWindowStart;
    private double measuredFps;
    private int batteryTemp = -1, batteryLevel = -1;

    private final JSONObject s = new JSONObject();
    private AudioCapture audio;
    private volatile int audioRate, audioCh;
    private boolean audioOn;

    // ------------------------------------------------------------------ service

    @Override public void onCreate() {
        super.onCreate();
        running = true;
        mgr = (CameraManager) getSystemService(Context.CAMERA_SERVICE);
        camThread = new HandlerThread("cam"); camThread.start(); camH = new Handler(camThread.getLooper());
        encThread = new HandlerThread("enc"); encThread.start(); encH = new Handler(encThread.getLooper());
        ioThread = new HandlerThread("io"); ioThread.start(); ioH = new Handler(ioThread.getLooper());
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "procam:cam");
        wake.setReferenceCounted(false);
        defaults();
        audio = new AudioCapture(this, ioH, new AudioCapture.Sink() {
            @Override public void onFormat(int rate, int ch) {
                synchronized (videoLock) {
                    audioRate = rate; audioCh = ch;
                    try { writePacketLocked(PKT_AUDIO_FMT, 0, null); if (videoOut != null) videoOut.flush(); }
                    catch (IOException e) { dropVideoLocked(); }
                }
            }
            @Override public void onAudio(long pts, byte[] data, int len) { sendAudio(pts, data, len); }
            @Override public void onError(String msg) { sendMsg("error", msg); }
            @Override public void onDevicesChanged() {
                try { JSONObject o = new JSONObject(); o.put("type", "mics"); o.put("mics", audio.devices()); send(o); }
                catch (Exception ignored) { }
                camH.post(new Runnable() { @Override public void run() { if (!s.optString("mic", "").isEmpty()) restartAudio(); } });
            }
        });
        startForegroundCompat();
        startServers();
        setStatus(getString(R.string.waiting_pc));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        startForegroundCompat();   // update the service type if mic permission was granted later
        camH.post(new Runnable() { @Override public void run() { if (ctrlSock != null) restartAudio(); } });
        return START_STICKY;
    }

    private boolean micAllowed() {
        return checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED;
    }

    /** Restarts the microphone with the current settings (camH only). */
    private void restartAudio() {
        boolean want = ctrlSock != null && s.optBoolean("audio", true);
        if (want && !micAllowed()) {
            if (audioOn) audio.stop();
            audioOn = false;
            sendMsg("error", "No microphone permission. Open Orb on the phone and allow it.");
            return;
        }
        if (want) { audio.start(s); audioOn = true; }
        else if (audioOn) { audio.stop(); audioOn = false; }
        if (!want) { audioRate = 0; }
    }

    private void sendAudio(long pts, byte[] data, int len) {
        synchronized (videoLock) {
            DataOutputStream o = videoOut;
            if (o == null) return;
            try {
                o.writeByte(PKT_AUDIO);
                o.writeLong(pts);
                o.writeInt(len);
                o.write(data, 0, len);
                o.flush();
            } catch (IOException e) { dropVideoLocked(); }
        }
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onDestroy() {
        running = false;
        camH.post(new Runnable() { @Override public void run() { closeCamera(); } });
        audio.stop();
        closeQuietly(ctrlSock); closeQuietly(videoSock);
        stopServer(ctrlServer, CTRL_SOCK); stopServer(videoServer, VIDEO_SOCK);
        camThread.quitSafely(); encThread.quitSafely(); ioThread.quitSafely();
        if (wake.isHeld()) wake.release();
        super.onDestroy();
    }

    private void startForegroundCompat() {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        nm.createNotificationChannel(new NotificationChannel("procam", "Orb", NotificationManager.IMPORTANCE_LOW));
        Notification n = new Notification.Builder(this, "procam")
                .setContentTitle("Orb")
                .setContentText(getString(R.string.notif_text))
                .setSmallIcon(R.drawable.ic_cam)
                .setOngoing(true)
                .build();
        int type = ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA;
        if (Build.VERSION.SDK_INT >= 30 && micAllowed()) type |= ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE;
        if (Build.VERSION.SDK_INT >= 29) startForeground(1, n, type);
        else startForeground(1, n);
    }

    private void setStatus(String st) { status = st; }

    private void defaults() {
        try {
            s.put("camera", "0");
            s.put("width", 1920); s.put("height", 1080);
            s.put("fps", 30);
            s.put("bitrate", 16000000);
            s.put("ae", "auto");
            s.put("iso", 100);
            s.put("exposure", 16666666L);
            s.put("ev", 0);
            s.put("ae_lock", false);
            s.put("af", "continuous");
            s.put("focus", 0.0);
            s.put("awb", "auto");
            s.put("kelvin", 5500);
            s.put("tint", 0);
            s.put("awb_lock", false);
            s.put("zoom", 1.0);
            s.put("torch", false);
            s.put("stab", false);
            s.put("antibanding", "auto");
            s.put("nr", "fast");
            s.put("edge", "fast");
            s.put("jpeg_quality", 95);
            s.put("audio", true);
            s.put("mic", "");
            s.put("audio_src", "camcorder");
            s.put("ns", false);
            s.put("agc", false);
            s.put("stereo", false);
        } catch (Exception ignored) { }
    }

    // ------------------------------------------------------------------ sockets

    private void startServers() {
        new Thread(new Runnable() { @Override public void run() { ctrlLoop(); } }, "ctrl-accept").start();
        new Thread(new Runnable() { @Override public void run() { videoLoop(); } }, "video-accept").start();
    }

    private static boolean trusted(LocalSocket c) {
        try {
            int uid = c.getPeerCredentials().getUid();
            return uid == 2000 || uid == 0 || uid == android.os.Process.myUid();
        } catch (IOException e) { return false; }
    }

    private void ctrlLoop() {
        try {
            ctrlServer = new LocalServerSocket(CTRL_SOCK);
            while (running) {
                final LocalSocket c = ctrlServer.accept();
                if (!running) { closeQuietly(c); break; }
                if (!trusted(c)) { closeQuietly(c); continue; }
                LocalSocket old = ctrlSock;
                synchronized (ctrlLock) { ctrlSock = c; ctrlOut = c.getOutputStream(); }
                closeQuietly(old);
                new Thread(new Runnable() { @Override public void run() { ctrlReader(c); } }, "ctrl-read").start();
            }
        } catch (IOException e) {
            if (running) setStatus(getString(R.string.socket_error, e.getMessage()));
        }
    }

    private void ctrlReader(final LocalSocket c) {
        camH.post(new Runnable() { @Override public void run() {
            wantCamera = true;
            setStatus(getString(R.string.pc_connected));
            sendCaps();
            restartCamera();
            restartAudio();
        } });
        try {
            BufferedReader r = new BufferedReader(new InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8));
            String line;
            while ((line = r.readLine()) != null) {
                final String l = line.trim();
                if (l.isEmpty()) continue;
                camH.post(new Runnable() { @Override public void run() { handleCommand(l); } });
            }
        } catch (IOException ignored) {
        } finally {
            closeQuietly(c);
            if (ctrlSock == c) {
                synchronized (ctrlLock) { ctrlSock = null; ctrlOut = null; }
                camH.post(new Runnable() { @Override public void run() {
                    if (ctrlSock == null) {
                        wantCamera = false;
                        closeCamera();
                        restartAudio();
                        setStatus(getString(R.string.pc_disconnected));
                    }
                } });
            }
        }
    }

    private void videoLoop() {
        try {
            videoServer = new LocalServerSocket(VIDEO_SOCK);
            while (running) {
                LocalSocket c = videoServer.accept();
                if (!running) { closeQuietly(c); break; }
                if (!trusted(c)) { closeQuietly(c); continue; }
                LocalSocket old;
                synchronized (videoLock) {
                    old = videoSock;
                    videoSock = c;
                    videoOut = new DataOutputStream(new java.io.BufferedOutputStream(c.getOutputStream(), 1 << 16));
                    try {
                        if (encW > 0) writePacketLocked(PKT_FORMAT, 0, null);
                        byte[] cfg = csd;
                        if (cfg != null) writePacketLocked(PKT_CONFIG, 0, cfg);
                        if (audioRate > 0) writePacketLocked(PKT_AUDIO_FMT, 0, null);
                        videoOut.flush();
                    } catch (IOException e) { dropVideoLocked(); }
                }
                closeQuietly(old);
                requestKeyFrame();
            }
        } catch (IOException e) {
            if (running) setStatus(getString(R.string.socket_error, e.getMessage()));
        }
    }

    private void stopServer(LocalServerSocket srv, String name) {
        if (srv == null) return;
        // connect to ourselves to wake up accept()
        try {
            LocalSocket k = new LocalSocket();
            k.connect(new LocalSocketAddress(name));
            k.close();
        } catch (IOException ignored) { }
        try { srv.close(); } catch (IOException ignored) { }
    }

    private static void closeQuietly(LocalSocket c) {
        if (c == null) return;
        try { c.shutdownInput(); } catch (Exception ignored) { }
        try { c.close(); } catch (Exception ignored) { }
    }

    private void writePacketLocked(int type, long pts, byte[] data) throws IOException {
        DataOutputStream o = videoOut;
        if (o == null) return;
        o.writeByte(type);
        if (type == PKT_FORMAT) { o.writeInt(encW); o.writeInt(encH2); return; }
        if (type == PKT_AUDIO_FMT) { o.writeInt(audioRate); o.writeInt(audioCh); return; }
        o.writeLong(pts);
        o.writeInt(data.length);
        o.write(data);
    }

    private void dropVideoLocked() {
        LocalSocket c = videoSock;
        videoSock = null; videoOut = null;
        closeQuietly(c);
    }

    private void sendVideo(int type, long pts, byte[] data) {
        synchronized (videoLock) {
            if (videoOut == null) return;
            try {
                writePacketLocked(type, pts, data);
                videoOut.flush();
            } catch (IOException e) { dropVideoLocked(); }
        }
    }

    private void send(JSONObject o) { sendRaw(o, null); }

    private void sendRaw(JSONObject o, byte[] payload) {
        synchronized (ctrlLock) {
            OutputStream out = ctrlOut;
            if (out == null) return;
            try {
                out.write((o.toString() + "\n").getBytes(StandardCharsets.UTF_8));
                if (payload != null) out.write(payload);
                out.flush();
            } catch (IOException e) {
                closeQuietly(ctrlSock);
            }
        }
    }

    private void sendMsg(String type, String msg) {
        try { JSONObject o = new JSONObject(); o.put("type", type); o.put("msg", msg); send(o); } catch (Exception ignored) { }
    }

    // ------------------------------------------------------------------ commands

    private static final List<String> RESTART_KEYS = Arrays.asList("camera", "width", "height", "fps");

    private void handleCommand(String line) {
        try {
            JSONObject c = new JSONObject(line);
            String cmd = c.optString("cmd");
            if ("hello".equals(cmd)) {
                sendCaps(); sendState();
            } else if ("set".equals(cmd)) {
                boolean restart = false;
                boolean bitrate = false;
                boolean audioChanged = false;
                Iterator<String> it = c.keys();
                while (it.hasNext()) {
                    String k = it.next();
                    if ("cmd".equals(k)) continue;
                    Object v = c.get(k);
                    Object old = s.opt(k);
                    if (old != null && String.valueOf(old).equals(String.valueOf(v))) continue;
                    s.put(k, v);
                    if (RESTART_KEYS.contains(k)) restart = true;
                    if (AUDIO_KEYS.contains(k)) audioChanged = true;
                    if ("bitrate".equals(k)) bitrate = true;
                    if ("camera".equals(k)) { meterRegions = null; }
                    if ("af".equals(k) && !"auto".equals(String.valueOf(v))) { meterRegions = null; }
                }
                if (audioChanged) restartAudio();
                if (restart) restartCamera();
                else {
                    if (bitrate) setBitrate();
                    updateRepeating();
                    sendState();
                }
            } else if ("tap".equals(cmd)) {
                tap(c.getDouble("x"), c.getDouble("y"));
            } else if ("capture".equals(cmd)) {
                if (c.optBoolean("hires", false)) captureHires();
                else capture(c.optBoolean("raw", false));
            } else if ("keyframe".equals(cmd)) {
                requestKeyFrame();
            } else if ("probe".equals(cmd)) {
                probe(c);
            } else if ("reset_metering".equals(cmd)) {
                meterRegions = null;
                updateRepeating();
            }
        } catch (Exception e) {
            sendMsg("error", "Command error: " + e);
        }
    }

    // ------------------------------------------------------------------ capabilities

    private static boolean has(int[] arr, int v) {
        if (arr == null) return false;
        for (int x : arr) if (x == v) return true;
        return false;
    }

    private List<String> cameraIds() {
        List<String> ids = new ArrayList<String>();
        try { ids.addAll(Arrays.asList(mgr.getCameraIdList())); } catch (Exception ignored) { }
        // MIUI hides some cameras from the list but may still allow opening them by id
        for (int i = 0; i < 64; i++) {
            String id = String.valueOf(i);
            if (ids.contains(id)) continue;
            try { mgr.getCameraCharacteristics(id); ids.add(id); } catch (Exception ignored) { }
        }
        return ids;
    }

    private Size[] videoSizes(CameraCharacteristics cc) {
        StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size[] all = map.getOutputSizes(MediaCodec.class);
        if (all == null) all = new Size[0];
        MediaCodecInfo.VideoCapabilities vc = avcCaps();
        List<Size> out = new ArrayList<Size>();
        for (Size z : all) {
            if (z.getWidth() > 3840 || z.getHeight() > 2160) continue;
            if (z.getWidth() < 320) continue;
            if ((z.getWidth() & 1) != 0 || (z.getHeight() & 1) != 0) continue;
            // the MTK encoder reports block counts for a low level, so only check the width/height limits
            if (vc != null && !(vc.getSupportedWidths().contains(z.getWidth()) && vc.getSupportedHeights().contains(z.getHeight()))) continue;
            out.add(z);
        }
        return out.toArray(new Size[0]);
    }

    /** Hardware H.264 encoder; the software encoder is only a fallback. */
    private static MediaCodecInfo avcEncoder() {
        MediaCodecInfo soft = null;
        try {
            MediaCodecList l = new MediaCodecList(MediaCodecList.REGULAR_CODECS);
            for (MediaCodecInfo ci : l.getCodecInfos()) {
                if (!ci.isEncoder()) continue;
                boolean avc = false;
                for (String t : ci.getSupportedTypes()) if (t.equalsIgnoreCase("video/avc")) avc = true;
                if (!avc) continue;
                String n = ci.getName().toLowerCase(Locale.US);
                boolean sw = n.startsWith("c2.android") || n.startsWith("omx.google") || n.contains(".sw.");
                if (Build.VERSION.SDK_INT >= 29) sw = sw || ci.isSoftwareOnly();
                if (!sw) return ci;
                if (soft == null) soft = ci;
            }
        } catch (Exception ignored) { }
        return soft;
    }

    private static MediaCodecInfo.VideoCapabilities avcCaps() {
        MediaCodecInfo ci = avcEncoder();
        try { return ci == null ? null : ci.getCapabilitiesForType("video/avc").getVideoCapabilities(); }
        catch (Exception e) { return null; }
    }

    private static JSONArray pair(Object a, Object b) {
        JSONArray j = new JSONArray(); j.put(a); j.put(b); return j;
    }

    private void sendCaps() {
        try {
            JSONArray cams = new JSONArray();
            for (String id : cameraIds()) {
                try {
                    CameraCharacteristics cc = mgr.getCameraCharacteristics(id);
                    JSONObject o = new JSONObject();
                    o.put("id", id);
                    Integer facing = cc.get(CameraCharacteristics.LENS_FACING);
                    o.put("facing", facing == null ? "?" : facing == CameraMetadata.LENS_FACING_FRONT ? "front" : facing == CameraMetadata.LENS_FACING_BACK ? "back" : "external");
                    float[] fl = cc.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS);
                    o.put("focal", fl != null && fl.length > 0 ? fl[0] : 0);
                    float[] ap = cc.get(CameraCharacteristics.LENS_INFO_AVAILABLE_APERTURES);
                    o.put("aperture", ap != null && ap.length > 0 ? ap[0] : 0);
                    Size pa = cc.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE);
                    if (pa != null) o.put("pixels", pair(pa.getWidth(), pa.getHeight()));
                    Integer orient = cc.get(CameraCharacteristics.SENSOR_ORIENTATION);
                    o.put("orientation", orient == null ? 0 : orient);
                    Integer lvl = cc.get(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL);
                    o.put("level", lvl == null ? -1 : lvl);
                    int[] capsArr = cc.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
                    o.put("manual_sensor", has(capsArr, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR));
                    o.put("manual_post", has(capsArr, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_POST_PROCESSING));
                    o.put("raw", has(capsArr, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_RAW));
                    o.put("logical", Build.VERSION.SDK_INT >= 28 && has(capsArr, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_LOGICAL_MULTI_CAMERA));
                    Range<Integer> iso = cc.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE);
                    if (iso != null) o.put("iso", pair(iso.getLower(), iso.getUpper()));
                    Range<Long> ex = cc.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
                    if (ex != null) o.put("exposure", pair(ex.getLower(), ex.getUpper()));
                    Float mf = cc.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
                    o.put("min_focus", mf == null ? 0 : mf);
                    Integer fcal = cc.get(CameraCharacteristics.LENS_INFO_FOCUS_DISTANCE_CALIBRATION);
                    o.put("focus_calibrated", fcal != null && fcal != CameraMetadata.LENS_INFO_FOCUS_DISTANCE_CALIBRATION_UNCALIBRATED);
                    o.put("af_modes", new JSONArray(toList(cc.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES))));
                    o.put("awb_modes", new JSONArray(toList(cc.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES))));
                    o.put("nr_modes", new JSONArray(toList(cc.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES))));
                    o.put("edge_modes", new JSONArray(toList(cc.get(CameraCharacteristics.EDGE_AVAILABLE_EDGE_MODES))));
                    o.put("stab_modes", new JSONArray(toList(cc.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES))));
                    Range<Integer> evr = cc.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
                    if (evr != null) o.put("ev", pair(evr.getLower(), evr.getUpper()));
                    Rational evs = cc.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_STEP);
                    o.put("ev_step", evs == null ? 0 : evs.doubleValue());
                    o.put("zoom", zoomRange(cc));
                    Boolean fla = cc.get(CameraCharacteristics.FLASH_INFO_AVAILABLE);
                    o.put("flash", fla != null && fla);
                    JSONArray vs = new JSONArray();
                    for (Size z : videoSizes(cc)) vs.put(pair(z.getWidth(), z.getHeight()));
                    o.put("video_sizes", vs);
                    StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                    Size j = largest(map.getOutputSizes(ImageFormat.JPEG));
                    if (j != null) o.put("jpeg_max", pair(j.getWidth(), j.getHeight()));
                    JSONArray fr = new JSONArray();
                    Range<Integer>[] frs = cc.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
                    if (frs != null) for (Range<Integer> r : frs) fr.put(pair(r.getLower(), r.getUpper()));
                    o.put("fps_ranges", fr);
                    Size hr = hiresSize(cc);
                    if (hr != null) o.put("hires", pair(hr.getWidth(), hr.getHeight()));
                    cams.put(o);
                } catch (Exception e) {
                    // camera can't be opened - skip it
                }
            }
            JSONObject msg = new JSONObject();
            msg.put("type", "caps");
            msg.put("cameras", cams);
            msg.put("model", Build.MANUFACTURER + " " + Build.MODEL);
            msg.put("android", Build.VERSION.RELEASE);
            msg.put("mics", audio.devices());
            msg.put("mic_allowed", micAllowed());
            send(msg);
        } catch (Exception e) {
            sendMsg("error", "caps: " + e);
        }
    }

    private static List<Integer> toList(int[] a) {
        List<Integer> l = new ArrayList<Integer>();
        if (a != null) for (int x : a) l.add(x);
        return l;
    }

    private static JSONArray zoomRange(CameraCharacteristics cc) {
        if (Build.VERSION.SDK_INT >= 30) {
            Range<Float> zr = cc.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE);
            if (zr != null) return pair((double) zr.getLower(), (double) zr.getUpper());
        }
        Float mz = cc.get(CameraCharacteristics.SCALER_AVAILABLE_MAX_DIGITAL_ZOOM);
        return pair(1.0, mz == null ? 1.0 : (double) mz);
    }

    private static Size largest(Size[] arr) {
        Size best = null;
        if (arr == null) return null;
        for (Size z : arr) if (best == null || (long) z.getWidth() * z.getHeight() > (long) best.getWidth() * best.getHeight()) best = z;
        return best;
    }

    private void sendState() {
        try {
            JSONObject o = new JSONObject(s.toString());
            o.put("type", "state");
            o.put("open", dev != null && session != null);
            o.put("jpeg_ok", outputLevel >= 1);
            o.put("raw_ok", outputLevel >= 2);
            o.put("enc_w", encW); o.put("enc_h", encH2);
            send(o);
        } catch (Exception ignored) { }
    }

    // ------------------------------------------------------------------ camera

    private void restartCamera() {
        closeCamera();
        if (wantCamera) openCamera();
    }

    private void closeCamera() {
        generation++;
        if (capturing && rawImage != null) { rawImage.close(); rawImage = null; }
        capturing = false;
        if (session != null) { try { session.close(); } catch (Exception ignored) { } session = null; }
        if (dev != null) { try { dev.close(); } catch (Exception ignored) { } dev = null; }
        MediaCodec e = enc;
        enc = null;
        if (e != null) {
            try { e.stop(); } catch (Exception ignored) { }
            try { e.release(); } catch (Exception ignored) { }
        }
        if (encSurface != null) { encSurface.release(); encSurface = null; }
        if (jpegReader != null) { jpegReader.close(); jpegReader = null; }
        if (rawReader != null) { rawReader.close(); rawReader = null; }
        if (probeReader != null) { probeReader.close(); probeReader = null; }
        if (hiresReader != null) { hiresReader.close(); hiresReader = null; }
        hiresId++;
        csd = null;
        outputLevel = -1;
        openId = null;
        if (wake.isHeld()) wake.release();
    }

    private Size chooseSize(CameraCharacteristics cc, int w, int h) {
        Size[] sizes = videoSizes(cc);
        for (Size z : sizes) if (z.getWidth() == w && z.getHeight() == h) return z;
        // same aspect ratio, closest area
        double want = (double) w / h;
        long area = (long) w * h;
        Size best = null; double bestScore = Double.MAX_VALUE;
        for (Size z : sizes) {
            double a = (double) z.getWidth() / z.getHeight();
            double score = Math.abs(Math.log((double) z.getWidth() * z.getHeight() / area)) + 4 * Math.abs(a - want);
            if (score < bestScore) { bestScore = score; best = z; }
        }
        return best != null ? best : new Size(1280, 720);
    }

    private void openCamera() {
        final String id = s.optString("camera", "0");
        try {
            chars = mgr.getCameraCharacteristics(id);
        } catch (Exception e) {
            sendMsg("error", "Camera could not be opened: " + id + ", " + e.getMessage());
            return;
        }
        useZoomRatio = Build.VERSION.SDK_INT >= 30 && chars.get(CameraCharacteristics.CONTROL_ZOOM_RATIO_RANGE) != null;
        Integer tsrc = chars.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE);
        audio.setBootClock(tsrc != null && tsrc == CameraMetadata.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME);
        Size vs = chooseSize(chars, s.optInt("width", 1920), s.optInt("height", 1080));
        try { s.put("width", vs.getWidth()); s.put("height", vs.getHeight()); } catch (Exception ignored) { }
        try {
            setupEncoder(vs.getWidth(), vs.getHeight());
        } catch (Exception e) {
            sendMsg("error", "Encoder rejected this size, switched to 1920x1080");
            try {
                setupEncoder(1920, 1080);
                s.put("width", 1920); s.put("height", 1080);
            } catch (Exception e2) {
                sendMsg("error", "Encoder error: " + e2);
                return;
            }
        }
        StreamConfigurationMap map = chars.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size js = largest(map.getOutputSizes(ImageFormat.JPEG));
        if (js != null) {
            jpegReader = ImageReader.newInstance(js.getWidth(), js.getHeight(), ImageFormat.JPEG, 2);
            jpegReader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                @Override public void onImageAvailable(ImageReader r) { onJpeg(r); }
            }, camH);
        }
        int[] capsArr = chars.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
        if (has(capsArr, CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_RAW)) {
            Size rs = largest(map.getOutputSizes(ImageFormat.RAW_SENSOR));
            if (rs != null) {
                rawReader = ImageReader.newInstance(rs.getWidth(), rs.getHeight(), ImageFormat.RAW_SENSOR, 2);
                rawReader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                    @Override public void onImageAvailable(ImageReader r) { onRaw(r); }
                }, camH);
            }
        }
        final int gen = generation;
        try {
            mgr.openCamera(id, new CameraDevice.StateCallback() {
                @Override public void onOpened(CameraDevice d) {
                    if (gen != generation) { d.close(); return; }
                    dev = d; openId = id;
                    createSession(rawReader != null ? 2 : jpegReader != null ? 1 : 0, gen);
                }
                @Override public void onDisconnected(CameraDevice d) {
                    d.close();
                    if (dev == d) { dev = null; session = null; }
                    sendMsg("error", "Camera disconnected (another app may be using it)");
                    setStatus(getString(R.string.camera_busy));
                }
                @Override public void onError(CameraDevice d, int err) {
                    d.close();
                    if (dev == d) { dev = null; session = null; }
                    sendMsg("error", "Camera error: " + err);
                }
            }, camH);
        } catch (SecurityException e) {
            sendMsg("error", "No camera permission. Open Orb on the phone and allow it.");
        } catch (Exception e) {
            sendMsg("error", "Camera could not be opened: " + e);
        }
    }

    private void createSession(final int level, final int gen) {
        if (dev == null || gen != generation) return;
        List<Surface> outs = new ArrayList<Surface>();
        outs.add(encSurface);
        if (level >= 1 && jpegReader != null) outs.add(jpegReader.getSurface());
        if (level >= 2 && rawReader != null) outs.add(rawReader.getSurface());
        try {
            dev.createCaptureSession(outs, new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(CameraCaptureSession sess) {
                    if (gen != generation) { sess.close(); return; }
                    session = sess;
                    outputLevel = level;
                    if (!wake.isHeld()) wake.acquire();
                    updateRepeating();
                    triggerAf();
                    sendState();
                    setStatus(getString(R.string.streaming, String.valueOf(openId), encW, encH2));
                }
                @Override public void onConfigureFailed(CameraCaptureSession sess) {
                    if (gen != generation) return;
                    if (level > 0) createSession(level - 1, gen);
                    else sendMsg("error", "Camera session failed (lower the size/fps)");
                }
            }, camH);
        } catch (Exception e) {
            if (level > 0) createSession(level - 1, gen);
            else sendMsg("error", "Session error: " + e);
        }
    }

    private void setupEncoder(int w, int h) throws IOException {
        MediaCodecInfo ci = avcEncoder();
        final MediaCodec codec = ci != null ? MediaCodec.createByCodecName(ci.getName()) : MediaCodec.createEncoderByType("video/avc");
        MediaFormat f = MediaFormat.createVideoFormat("video/avc", w, h);
        f.setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
        f.setInteger(MediaFormat.KEY_BIT_RATE, s.optInt("bitrate", 16000000));
        f.setInteger(MediaFormat.KEY_FRAME_RATE, Math.max(1, s.optInt("fps", 30)));
        f.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
        f.setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 200000);
        f.setInteger(MediaFormat.KEY_PRIORITY, 0);
        if (Build.VERSION.SDK_INT >= 30) f.setInteger(MediaFormat.KEY_LATENCY, 1);
        codec.setCallback(new MediaCodec.Callback() {
            @Override public void onInputBufferAvailable(MediaCodec c, int i) { }
            @Override public void onOutputBufferAvailable(MediaCodec c, int i, MediaCodec.BufferInfo info) {
                if (c != enc) { try { c.releaseOutputBuffer(i, false); } catch (Exception ignored) { } return; }
                byte[] data;
                try {
                    ByteBuffer bb = c.getOutputBuffer(i);
                    data = new byte[info.size];
                    if (bb != null && info.size > 0) {
                        bb.position(info.offset);
                        bb.get(data, 0, info.size);
                    }
                    c.releaseOutputBuffer(i, false);
                } catch (Exception e) { return; }
                if (info.size == 0) return;
                if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0) {
                    csd = data;
                    sendVideo(PKT_CONFIG, info.presentationTimeUs, data);
                } else {
                    boolean key = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
                    sendVideo(key ? PKT_KEY : PKT_FRAME, info.presentationTimeUs, data);
                    // detect which clock the camera timestamps use (audio is sent on the same clock)
                    long boot = android.os.SystemClock.elapsedRealtimeNanos() / 1000, mono = System.nanoTime() / 1000;
                    audio.setBootClock(Math.abs(info.presentationTimeUs - boot) < Math.abs(info.presentationTimeUs - mono));
                }
            }
            @Override public void onError(MediaCodec c, MediaCodec.CodecException e) {
                if (c == enc) sendMsg("error", "Encoder error: " + e.getDiagnosticInfo());
            }
            @Override public void onOutputFormatChanged(MediaCodec c, MediaFormat fmt) { }
        }, encH);
        try {
            codec.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
        } catch (RuntimeException e) {
            codec.release();
            throw e;
        }
        encSurface = codec.createInputSurface();
        encW = w; encH2 = h;
        enc = codec;
        synchronized (videoLock) {
            try { writePacketLocked(PKT_FORMAT, 0, null); if (videoOut != null) videoOut.flush(); }
            catch (IOException e) { dropVideoLocked(); }
        }
        codec.start();
    }

    private void setBitrate() {
        MediaCodec e = enc;
        if (e == null) return;
        try {
            Bundle b = new Bundle();
            b.putInt(MediaCodec.PARAMETER_KEY_VIDEO_BITRATE, s.optInt("bitrate", 16000000));
            e.setParameters(b);
        } catch (Exception ignored) { }
    }

    private void requestKeyFrame() {
        MediaCodec e = enc;
        if (e == null) return;
        try {
            Bundle b = new Bundle();
            b.putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0);
            e.setParameters(b);
        } catch (Exception ignored) { }
    }

    // ------------------------------------------------------------------ request settings

    private Range<Integer> pickFps(int fps) {
        Range<Integer>[] rs = chars.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES);
        if (rs == null || rs.length == 0) return null;
        Range<Integer> best = null;
        for (Range<Integer> r : rs) if (r.getLower() == fps && r.getUpper() == fps) return r;
        for (Range<Integer> r : rs) {
            if (r.getUpper() == fps && (best == null || r.getLower() > best.getLower())) best = r;
        }
        if (best != null) return best;
        for (Range<Integer> r : rs) {
            if (best == null || Math.abs(r.getUpper() - fps) < Math.abs(best.getUpper() - fps)) best = r;
        }
        return best;
    }

    private static int mapMode(String v, String[] names, int[] vals, int def) {
        for (int i = 0; i < names.length; i++) if (names[i].equals(v)) return vals[i];
        return def;
    }

    static final String[] AWB_NAMES = {"off", "auto", "incandescent", "fluorescent", "warm_fluorescent", "daylight", "cloudy", "twilight", "shade"};

    private void applySettings(CaptureRequest.Builder b, boolean still) {
        CameraCharacteristics cc = chars;
        int fps = s.optInt("fps", 30);
        b.set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO);
        Range<Integer> fr = pickFps(fps);
        if (fr != null) b.set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, fr);

        // --- exposure
        boolean manualAe = "manual".equals(s.optString("ae")) && has(cc.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES), CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR);
        if (manualAe) {
            Range<Integer> isoR = cc.get(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE);
            Range<Long> exR = cc.get(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
            int iso = s.optInt("iso", 100);
            long ex = s.optLong("exposure", 16666666L);
            if (isoR != null) iso = isoR.clamp(iso);
            if (exR != null) ex = exR.clamp(ex);
            b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_OFF);
            b.set(CaptureRequest.SENSOR_SENSITIVITY, iso);
            b.set(CaptureRequest.SENSOR_EXPOSURE_TIME, ex);
            b.set(CaptureRequest.SENSOR_FRAME_DURATION, Math.max(ex, 1000000000L / Math.max(1, fps)));
        } else {
            b.set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON);
            Range<Integer> evr = cc.get(CameraCharacteristics.CONTROL_AE_COMPENSATION_RANGE);
            int ev = s.optInt("ev", 0);
            if (evr != null) ev = evr.clamp(ev);
            b.set(CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION, ev);
            b.set(CaptureRequest.CONTROL_AE_LOCK, s.optBoolean("ae_lock", false));
            Integer maxAe = cc.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AE);
            if (meterRegions != null && maxAe != null && maxAe > 0) b.set(CaptureRequest.CONTROL_AE_REGIONS, meterRegions);
        }
        b.set(CaptureRequest.CONTROL_AE_ANTIBANDING_MODE, mapMode(s.optString("antibanding", "auto"),
                new String[]{"off", "50", "60", "auto"}, new int[]{0, 1, 2, 3}, 3));
        b.set(CaptureRequest.FLASH_MODE, s.optBoolean("torch", false) ? CameraMetadata.FLASH_MODE_TORCH : CameraMetadata.FLASH_MODE_OFF);

        // --- focus
        int[] afModes = cc.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES);
        Float minF = cc.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
        boolean canFocus = minF != null && minF > 0;
        String af = s.optString("af", "continuous");
        if (!canFocus) {
            b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_OFF);
        } else if ("manual".equals(af)) {
            b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_OFF);
            float fd = (float) s.optDouble("focus", 0);
            b.set(CaptureRequest.LENS_FOCUS_DISTANCE, Math.max(0f, Math.min(minF, fd)));
        } else if ("auto".equals(af) && has(afModes, CameraMetadata.CONTROL_AF_MODE_AUTO)) {
            b.set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_AUTO);
        } else {
            int m = still && has(afModes, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE) ? CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE
                    : has(afModes, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_VIDEO) ? CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_VIDEO
                    : has(afModes, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE) ? CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE
                    : CameraMetadata.CONTROL_AF_MODE_AUTO;
            b.set(CaptureRequest.CONTROL_AF_MODE, m);
        }
        Integer maxAf = cc.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF);
        if (canFocus && meterRegions != null && maxAf != null && maxAf > 0 && !"manual".equals(af)) b.set(CaptureRequest.CONTROL_AF_REGIONS, meterRegions);

        // --- white balance
        String awb = s.optString("awb", "auto");
        boolean manualPost = has(cc.get(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES), CameraMetadata.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_POST_PROCESSING);
        if ("manual".equals(awb) && manualPost) {
            b.set(CaptureRequest.CONTROL_AWB_MODE, CameraMetadata.CONTROL_AWB_MODE_OFF);
            b.set(CaptureRequest.COLOR_CORRECTION_MODE, CameraMetadata.COLOR_CORRECTION_MODE_TRANSFORM_MATRIX);
            b.set(CaptureRequest.COLOR_CORRECTION_GAINS, WhiteBalance.gainsFor(cc, s.optDouble("kelvin", 5500), s.optDouble("tint", 0)));
            b.set(CaptureRequest.COLOR_CORRECTION_TRANSFORM, autoCcm != null ? autoCcm : WhiteBalance.IDENTITY);
        } else {
            int[] awbModes = cc.get(CameraCharacteristics.CONTROL_AWB_AVAILABLE_MODES);
            int m = mapMode(awb, AWB_NAMES, new int[]{0, 1, 2, 3, 4, 5, 6, 7, 8}, 1);
            if (m == 0 || !has(awbModes, m)) m = CameraMetadata.CONTROL_AWB_MODE_AUTO;
            b.set(CaptureRequest.CONTROL_AWB_MODE, m);
            b.set(CaptureRequest.CONTROL_AWB_LOCK, s.optBoolean("awb_lock", false));
        }

        // --- zoom
        JSONArray zr = zoomRange(cc);
        double zoom = Math.max(zr.optDouble(0, 1), Math.min(zr.optDouble(1, 1), s.optDouble("zoom", 1)));
        if (useZoomRatio) {
            b.set(CaptureRequest.CONTROL_ZOOM_RATIO, (float) zoom);
        } else if (zoom > 1.001) {
            Rect a = cc.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
            int cw = (int) (a.width() / zoom), ch = (int) (a.height() / zoom);
            int l = a.left + (a.width() - cw) / 2, t = a.top + (a.height() - ch) / 2;
            b.set(CaptureRequest.SCALER_CROP_REGION, new Rect(l, t, l + cw, t + ch));
        }

        // --- everything else
        int[] stab = cc.get(CameraCharacteristics.CONTROL_AVAILABLE_VIDEO_STABILIZATION_MODES);
        if (has(stab, CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_ON) && !still) {
            b.set(CaptureRequest.CONTROL_VIDEO_STABILIZATION_MODE, s.optBoolean("stab", false)
                    ? CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_ON : CameraMetadata.CONTROL_VIDEO_STABILIZATION_MODE_OFF);
        }
        int[] nrModes = cc.get(CameraCharacteristics.NOISE_REDUCTION_AVAILABLE_NOISE_REDUCTION_MODES);
        int nr = mapMode(s.optString("nr", "fast"), new String[]{"off", "fast", "hq", "minimal"}, new int[]{0, 1, 2, 3}, 1);
        if (still && nr == 1) nr = 2;
        if (has(nrModes, nr)) b.set(CaptureRequest.NOISE_REDUCTION_MODE, nr);
        int[] edgeModes = cc.get(CameraCharacteristics.EDGE_AVAILABLE_EDGE_MODES);
        int edge = mapMode(s.optString("edge", "fast"), new String[]{"off", "fast", "hq"}, new int[]{0, 1, 2}, 1);
        if (still && edge == 1) edge = 2;
        if (has(edgeModes, edge)) b.set(CaptureRequest.EDGE_MODE, edge);
    }

    private void updateRepeating() {
        if (dev == null || session == null) return;
        try {
            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
            b.addTarget(encSurface);
            applySettings(b, false);
            session.setRepeatingRequest(b.build(), previewCb, camH);
        } catch (Exception e) {
            sendMsg("error", "Request error: " + e);
        }
    }

    private final CameraCaptureSession.CaptureCallback previewCb = new CameraCaptureSession.CaptureCallback() {
        @Override public void onCaptureCompleted(CameraCaptureSession sess, CaptureRequest req, TotalCaptureResult r) {
            onResult(r);
        }
    };

    private void onResult(TotalCaptureResult r) {
        Integer awbMode = r.get(CaptureResult.CONTROL_AWB_MODE);
        if (awbMode != null && awbMode != CameraMetadata.CONTROL_AWB_MODE_OFF) {
            ColorSpaceTransform t = r.get(CaptureResult.COLOR_CORRECTION_TRANSFORM);
            if (t != null) autoCcm = t;
        }
        frames++;
        long now = System.currentTimeMillis();
        if (fpsWindowStart == 0) fpsWindowStart = now;
        if (now - fpsWindowStart >= 1000) {
            measuredFps = frames * 1000.0 / (now - fpsWindowStart);
            frames = 0; fpsWindowStart = now;
        }
        if (now - lastStatusMs < 250) return;
        lastStatusMs = now;
        if (now - lastBatteryMs > 5000) {
            lastBatteryMs = now;
            Intent bi = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (bi != null) {
                batteryTemp = bi.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -1);
                int lv = bi.getIntExtra(BatteryManager.EXTRA_LEVEL, -1), sc = bi.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                batteryLevel = lv >= 0 ? lv * 100 / Math.max(1, sc) : -1;
            }
        }
        try {
            JSONObject o = new JSONObject();
            o.put("type", "status");
            Integer iso = r.get(CaptureResult.SENSOR_SENSITIVITY);
            Long ex = r.get(CaptureResult.SENSOR_EXPOSURE_TIME);
            Float fd = r.get(CaptureResult.LENS_FOCUS_DISTANCE);
            Integer afs = r.get(CaptureResult.CONTROL_AF_STATE);
            Integer aes = r.get(CaptureResult.CONTROL_AE_STATE);
            RggbChannelVector g = r.get(CaptureResult.COLOR_CORRECTION_GAINS);
            if (iso != null) o.put("iso", iso);
            if (ex != null) o.put("exposure", ex);
            if (fd != null) o.put("focus", fd);
            if (afs != null) o.put("af_state", afs);
            if (aes != null) o.put("ae_state", aes);
            if (g != null) {
                JSONArray ga = new JSONArray();
                ga.put(g.getRed()); ga.put(g.getGreenEven()); ga.put(g.getBlue());
                o.put("gains", ga);
                if (chars != null) o.put("cct", WhiteBalance.estimateKelvin(chars, g));
            }
            if (useZoomRatio && Build.VERSION.SDK_INT >= 30) {
                Float z = r.get(CaptureResult.CONTROL_ZOOM_RATIO);
                if (z != null) o.put("zoom", z);
            }
            o.put("fps", Math.round(measuredFps * 10) / 10.0);
            o.put("battery_temp", batteryTemp / 10.0);
            o.put("battery", batteryLevel);
            send(o);
        } catch (Exception ignored) { }
    }

    // ------------------------------------------------------------------ focus point

    /** In tap-to-focus mode, focus once when the session is reopened. */
    private void triggerAf() {
        if (dev == null || session == null || !"auto".equals(s.optString("af"))) return;
        Float minF = chars.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
        if (minF == null || minF <= 0) return;
        try {
            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
            b.addTarget(encSurface);
            applySettings(b, false);
            b.set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_START);
            session.capture(b.build(), null, camH);
        } catch (Exception ignored) { }
    }

    private void tap(double x, double y) {
        if (dev == null || session == null) return;
        Rect act = chars.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        double aw = act.width(), ah = act.height();
        // without zoom ratio, regions are relative to the crop region
        double zx0 = 0, zy0 = 0, zw = aw, zh = ah;
        double zoom = s.optDouble("zoom", 1);
        if (!useZoomRatio && zoom > 1.001) {
            zw = aw / zoom; zh = ah / zoom; zx0 = (aw - zw) / 2; zy0 = (ah - zh) / 2;
        }
        double outA = (double) encW / encH2, arrA = zw / zh;
        double vx0 = zx0, vy0 = zy0, vw = zw, vh = zh;
        if (outA > arrA) { vh = zw / outA; vy0 = zy0 + (zh - vh) / 2; }
        else { vw = zh * outA; vx0 = zx0 + (zw - vw) / 2; }
        int cx = (int) (act.left + vx0 + Math.max(0, Math.min(1, x)) * vw);
        int cy = (int) (act.top + vy0 + Math.max(0, Math.min(1, y)) * vh);
        int half = (int) (Math.min(aw, ah) * 0.07);
        int l = Math.max(act.left, cx - half), t = Math.max(act.top, cy - half);
        int r = Math.min(act.right - 1, cx + half), btm = Math.min(act.bottom - 1, cy + half);
        meterRegions = new MeteringRectangle[]{new MeteringRectangle(l, t, r - l, btm - t, MeteringRectangle.METERING_WEIGHT_MAX - 1)};
        try {
            Float minF = chars.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE);
            boolean canFocus = minF != null && minF > 0;
            if (canFocus && !"manual".equals(s.optString("af"))) s.put("af", "auto");
            updateRepeating();
            if (canFocus && "auto".equals(s.optString("af"))) {
                CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
                b.addTarget(encSurface);
                applySettings(b, false);
                b.set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_CANCEL);
                session.capture(b.build(), null, camH);
                b.set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_START);
                session.capture(b.build(), null, camH);
            }
            sendState();
        } catch (Exception e) {
            sendMsg("error", "Focus error: " + e);
        }
    }

    // ------------------------------------------------------------------ 64MP (Xiaomi "super resolution" / remosaic)

    /** Largest JPEG size from Xiaomi's hidden stream list (if bigger than the standard list). */
    private static Size hiresSize(CameraCharacteristics cc) {
        try {
            int[] a = cc.get(new CameraCharacteristics.Key<int[]>("com.xiaomi.scaler.availableSuperResolutionStreamConfigurations", int[].class));
            if (a == null) return null;
            Size best = null;
            for (int i = 0; i + 3 < a.length; i += 4) {
                if (a[i] != 33) continue;   // BLOB = JPEG
                if (best == null || (long) a[i + 1] * a[i + 2] > (long) best.getWidth() * best.getHeight()) best = new Size(a[i + 1], a[i + 2]);
            }
            StreamConfigurationMap map = cc.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            Size std = largest(map.getOutputSizes(ImageFormat.JPEG));
            if (best != null && std != null && (long) best.getWidth() * best.getHeight() <= (long) std.getWidth() * std.getHeight()) return null;
            return best;
        } catch (Exception e) {
            return null;
        }
    }

    private static void setHiresTags(CaptureRequest.Builder b) {
        try { b.set(new CaptureRequest.Key<Byte>("xiaomi.superResolution.enabled", Byte.class), (byte) 1); } catch (Exception ignored) { }
        try { b.set(new CaptureRequest.Key<Byte>("xiaomi.remosaic.enabled", Byte.class), (byte) 1); } catch (Exception ignored) { }
        try { b.set(new CaptureRequest.Key<Integer>("com.mediatek.control.capture.remosaicenable", Integer.class), 1); } catch (Exception ignored) { }
    }

    private ImageReader hiresReader;
    private int hiresId;

    private void captureHires() {
        if (dev == null || chars == null) { sendMsg("error", "Camera is not open"); return; }
        Size hs = hiresSize(chars);
        if (hs == null) { sendMsg("error", "This lens has no high-resolution mode (main camera only)"); return; }
        if (capturing) { sendMsg("error", "Previous photo is not finished yet"); return; }
        capturing = true;
        stillName = "IMG_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date()) + "_" + (hs.getWidth() * hs.getHeight() / 1000000) + "MP";
        final int id = ++hiresId;
        final int gen = generation;
        if (session != null) { try { session.close(); } catch (Exception ignored) { } session = null; }
        outputLevel = -1;
        if (hiresReader != null) hiresReader.close();
        hiresReader = ImageReader.newInstance(hs.getWidth(), hs.getHeight(), ImageFormat.JPEG, 1);
        hiresReader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
            @Override public void onImageAvailable(ImageReader r) {
                Image img = r.acquireNextImage();
                if (img == null) return;
                try {
                    ByteBuffer bb = img.getPlanes()[0].getBuffer();
                    byte[] d = new byte[bb.remaining()];
                    bb.get(d);
                    sendFile(stillName + ".jpg", d);
                } finally {
                    img.close();
                }
                if (id == hiresId) finishHires(gen);
            }
        }, camH);
        sendMsg("info", "Taking high-resolution photo (a few seconds): " + hs.getWidth() + "x" + hs.getHeight());
        List<Surface> outs = new ArrayList<Surface>();
        outs.add(encSurface);
        outs.add(hiresReader.getSurface());
        try {
            dev.createCaptureSession(outs, new CameraCaptureSession.StateCallback() {
                @Override public void onConfigured(final CameraCaptureSession sess) {
                    if (id != hiresId || gen != generation) { sess.close(); return; }
                    session = sess;
                    try {
                        CaptureRequest.Builder p = dev.createCaptureRequest(CameraDevice.TEMPLATE_RECORD);
                        p.addTarget(encSurface);
                        applySettings(p, false);
                        setHiresTags(p);
                        sess.setRepeatingRequest(p.build(), previewCb, camH);
                    } catch (Exception e) {
                        sendMsg("error", "High-resolution preview error: " + e);
                    }
                    // give 3A a moment to settle
                    camH.postDelayed(new Runnable() { @Override public void run() {
                        if (id != hiresId || session != sess) return;
                        try {
                            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                            b.addTarget(hiresReader.getSurface());
                            b.addTarget(encSurface);
                            applySettings(b, true);
                            setHiresTags(b);
                            b.set(CaptureRequest.JPEG_QUALITY, (byte) Math.max(50, Math.min(100, s.optInt("jpeg_quality", 95))));
                            b.set(CaptureRequest.JPEG_ORIENTATION, 0);
                            sess.capture(b.build(), new CameraCaptureSession.CaptureCallback() {
                                @Override public void onCaptureFailed(CameraCaptureSession s2, CaptureRequest rq, android.hardware.camera2.CaptureFailure f) {
                                    sendMsg("error", "High-resolution photo failed: " + f.getReason());
                                    if (id == hiresId) finishHires(gen);
                                }
                            }, camH);
                        } catch (Exception e) {
                            sendMsg("error", "High-resolution photo error: " + e);
                            finishHires(gen);
                        }
                    } }, 1200);
                    camH.postDelayed(new Runnable() { @Override public void run() {
                        if (id == hiresId && capturing) { sendMsg("error", "High-resolution photo timed out"); finishHires(gen); }
                    } }, 20000);
                }
                @Override public void onConfigureFailed(CameraCaptureSession sess) {
                    sendMsg("error", "High-resolution session failed");
                    if (id == hiresId) finishHires(gen);
                }
            }, camH);
        } catch (Exception e) {
            sendMsg("error", "High-resolution error: " + e);
            finishHires(gen);
        }
    }

    /** Back to the normal video session. */
    private void finishHires(int gen) {
        hiresId++;
        capturing = false;
        if (gen != generation || dev == null) return;
        if (session != null) { try { session.close(); } catch (Exception ignored) { } session = null; }
        final ImageReader old = hiresReader;
        hiresReader = null;
        createSession(rawReader != null ? 2 : jpegReader != null ? 1 : 0, gen);
        camH.postDelayed(new Runnable() { @Override public void run() { if (old != null) old.close(); } }, 3000);
    }

    // ------------------------------------------------------------------ experimental: non-standard size/mode

    private ImageReader probeReader;
    private int probeId;

    @SuppressWarnings({"unchecked", "rawtypes"})
    private static void setVendor(CaptureRequest.Builder b, JSONObject tags) throws Exception {
        if (tags == null) return;
        Iterator<String> it = tags.keys();
        while (it.hasNext()) {
            String name = it.next();
            JSONArray tv = tags.getJSONArray(name);
            String type = tv.getString(0);
            if ("byte".equals(type)) b.set(new CaptureRequest.Key<Byte>(name, Byte.class), (byte) tv.getInt(1));
            else if ("int".equals(type)) b.set(new CaptureRequest.Key<Integer>(name, Integer.class), tv.getInt(1));
            else if ("ints".equals(type)) {
                JSONArray a = tv.getJSONArray(1);
                int[] v = new int[a.length()];
                for (int i = 0; i < v.length; i++) v[i] = a.getInt(i);
                b.set(new CaptureRequest.Key<int[]>(name, int[].class), v);
            }
        }
    }

    private void probe(final JSONObject c) {
        if (dev == null) { sendMsg("error", "probe: camera is not open"); return; }
        final int w = c.optInt("w", 9248), h = c.optInt("h", 6936), fmt = c.optInt("fmt", ImageFormat.JPEG), mode = c.optInt("mode", 0);
        final JSONObject tags = c.optJSONObject("tags");
        final boolean withEnc = c.optBoolean("enc", false);
        final int id = ++probeId;
        if (session != null) { try { session.close(); } catch (Exception ignored) { } session = null; }
        outputLevel = -1;
        if (probeReader != null) probeReader.close();
        probeReader = ImageReader.newInstance(w, h, fmt, 2);
        probeReader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
            @Override public void onImageAvailable(ImageReader r) {
                Image img = r.acquireNextImage();
                if (img == null) return;
                String info = "probe OK mode=" + mode + " image " + img.getWidth() + "x" + img.getHeight() + " fmt=" + img.getFormat();
                if (img.getFormat() == ImageFormat.JPEG) {
                    ByteBuffer bb = img.getPlanes()[0].getBuffer();
                    byte[] d = new byte[bb.remaining()];
                    bb.get(d);
                    sendFile("PROBE_" + w + "x" + h + "_m" + mode + ".jpg", d);
                    info += " bytes=" + d.length;
                }
                img.close();
                sendMsg("info", info);
                if (id == probeId) { probeId++; restartCamera(); }
            }
        }, camH);
        List<android.hardware.camera2.params.OutputConfiguration> outs = new ArrayList<android.hardware.camera2.params.OutputConfiguration>();
        outs.add(new android.hardware.camera2.params.OutputConfiguration(probeReader.getSurface()));
        if (withEnc) outs.add(new android.hardware.camera2.params.OutputConfiguration(encSurface));
        java.util.concurrent.Executor ex = new java.util.concurrent.Executor() {
            @Override public void execute(Runnable r) { camH.post(r); }
        };
        android.hardware.camera2.params.SessionConfiguration sc = new android.hardware.camera2.params.SessionConfiguration(mode, outs, ex,
                new CameraCaptureSession.StateCallback() {
                    @Override public void onConfigured(CameraCaptureSession sess) {
                        if (id != probeId) { sess.close(); return; }
                        session = sess;
                        sendMsg("info", "probe configured mode=" + mode);
                        try {
                            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
                            b.addTarget(probeReader.getSurface());
                            setVendor(b, tags);
                            if (withEnc) {
                                CaptureRequest.Builder p = dev.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                                p.addTarget(encSurface);
                                setVendor(p, tags);
                                sess.setRepeatingRequest(p.build(), null, camH);
                            }
                            sess.capture(b.build(), new CameraCaptureSession.CaptureCallback() {
                                @Override public void onCaptureFailed(CameraCaptureSession s2, CaptureRequest rq, android.hardware.camera2.CaptureFailure f) {
                                    sendMsg("error", "probe capture failed reason=" + f.getReason());
                                }
                            }, camH);
                        } catch (Exception e) {
                            sendMsg("error", "probe capture exception: " + e);
                        }
                        camH.postDelayed(new Runnable() { @Override public void run() {
                            if (id == probeId) { sendMsg("error", "probe timeout mode=" + mode); probeId++; restartCamera(); }
                        } }, 10000);
                    }
                    @Override public void onConfigureFailed(CameraCaptureSession sess) {
                        if (id != probeId) return;
                        sendMsg("error", "probe configure FAILED mode=" + mode);
                        probeId++;
                        restartCamera();
                    }
                });
        try {
            dev.createCaptureSession(sc);
        } catch (Exception e) {
            sendMsg("error", "probe exception mode=" + mode + ": " + e);
            probeId++;
            restartCamera();
        }
    }

    // ------------------------------------------------------------------ photo

    private void capture(boolean wantRaw) {
        if (dev == null || session == null) { sendMsg("error", "Camera is not open"); return; }
        if (outputLevel < 1) { sendMsg("error", "Full photo is not possible at this size. Try a smaller video size."); return; }
        if (capturing) { sendMsg("error", "Previous photo is not finished yet"); return; }
        stillWantRaw = wantRaw && outputLevel >= 2;
        if (wantRaw && !stillWantRaw) sendMsg("info", "RAW is not available with these settings, JPEG only");
        stillName = "IMG_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date());
        stillResult = null;
        if (rawImage != null) { rawImage.close(); rawImage = null; }
        try {
            CaptureRequest.Builder b = dev.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE);
            b.addTarget(jpegReader.getSurface());
            if (stillWantRaw) b.addTarget(rawReader.getSurface());
            b.addTarget(encSurface);
            applySettings(b, true);
            b.set(CaptureRequest.JPEG_QUALITY, (byte) Math.max(50, Math.min(100, s.optInt("jpeg_quality", 95))));
            b.set(CaptureRequest.JPEG_ORIENTATION, 0);
            if (stillWantRaw) b.set(CaptureRequest.STATISTICS_LENS_SHADING_MAP_MODE, CameraMetadata.STATISTICS_LENS_SHADING_MAP_MODE_ON);
            capturing = true;
            final int gen = generation;
            session.capture(b.build(), new CameraCaptureSession.CaptureCallback() {
                @Override public void onCaptureCompleted(CameraCaptureSession sess, CaptureRequest req, TotalCaptureResult r) {
                    if (gen != generation) return;
                    stillResult = r;
                    tryWriteDng();
                }
                @Override public void onCaptureFailed(CameraCaptureSession sess, CaptureRequest req, android.hardware.camera2.CaptureFailure f) {
                    if (gen != generation) return;
                    capturing = false;
                    sendMsg("error", "Photo failed: " + f.getReason());
                }
            }, camH);
            sendMsg("info", "Taking photo...");
        } catch (Exception e) {
            capturing = false;
            sendMsg("error", "Photo error: " + e);
        }
    }

    private void onJpeg(ImageReader r) {
        Image img = r.acquireNextImage();
        if (img == null) return;
        try {
            ByteBuffer bb = img.getPlanes()[0].getBuffer();
            final byte[] data = new byte[bb.remaining()];
            bb.get(data);
            final String name = (stillName != null ? stillName : "IMG") + ".jpg";
            sendFile(name, data);
        } finally {
            img.close();
        }
        if (!stillWantRaw) capturing = false;
    }

    private void onRaw(ImageReader r) {
        Image img = r.acquireNextImage();
        if (img == null) return;
        if (!capturing || !stillWantRaw) { img.close(); return; }
        if (rawImage != null) rawImage.close();
        rawImage = img;
        tryWriteDng();
    }

    private void tryWriteDng() {
        if (!stillWantRaw || rawImage == null || stillResult == null) return;
        final Image img = rawImage;
        final TotalCaptureResult res = stillResult;
        final CameraCharacteristics cc = chars;
        final String name = stillName + ".dng";
        rawImage = null; stillResult = null;
        try {
            DngCreator dc = new DngCreator(cc, res);
            dc.setOrientation(ExifInterface.ORIENTATION_NORMAL);
            ByteArrayOutputStream bos = new ByteArrayOutputStream(40 << 20);
            dc.writeImage(bos, img);
            dc.close();
            sendFile(name, bos.toByteArray());
        } catch (Exception e) {
            sendMsg("error", "DNG error: " + e);
        } finally {
            img.close();
            capturing = false;
        }
    }

    private void sendFile(final String name, final byte[] data) {
        ioH.post(new Runnable() { @Override public void run() {
            try {
                JSONObject o = new JSONObject();
                o.put("type", "file");
                o.put("name", name);
                o.put("size", data.length);
                sendRaw(o, data);
            } catch (Exception ignored) { }
        } });
    }
}
