package uz.procam;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Simple status screen: asks for permissions and starts CamService. */
public class MainActivity extends Activity {
    private TextView statusView;
    private boolean askedMic;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Runnable tick = new Runnable() {
        @Override public void run() {
            String st = CamService.status;
            statusView.setText(CamService.running ? (st.isEmpty() ? getString(R.string.starting) : st)
                    : getString(R.string.service_stopped));
            ui.postDelayed(this, 500);
        }
    };

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        int pad = (int) (24 * getResources().getDisplayMetrics().density);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(pad, pad, pad, pad);
        root.setBackgroundColor(Color.rgb(11, 18, 38));
        getWindow().setStatusBarColor(Color.rgb(11, 18, 38));
        getWindow().setNavigationBarColor(Color.rgb(11, 18, 38));

        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ic_orb);
        int sz = (int) (96 * getResources().getDisplayMetrics().density);
        root.addView(logo, new LinearLayout.LayoutParams(sz, sz));

        TextView title = new TextView(this);
        title.setText("Orb");
        title.setTextSize(32);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(Color.rgb(230, 236, 248));
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, pad / 2, 0, 0);
        root.addView(title);

        TextView hint = new TextView(this);
        hint.setText(R.string.hint);
        hint.setTextColor(Color.rgb(147, 163, 192));
        hint.setTextSize(15);
        hint.setGravity(Gravity.CENTER);
        hint.setPadding(0, pad / 2, 0, pad / 2);
        root.addView(hint);

        statusView = new TextView(this);
        statusView.setTextColor(Color.WHITE);
        statusView.setTextSize(17);
        statusView.setGravity(Gravity.CENTER);
        statusView.setPadding(0, 0, 0, pad);
        root.addView(statusView);

        Button stop = new Button(this);
        stop.setText(R.string.stop_service);
        stop.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                stopService(new Intent(MainActivity.this, CamService.class));
            }
        });
        root.addView(stop);

        Button start = new Button(this);
        start.setText(R.string.start_service);
        start.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { ensureStarted(); }
        });
        root.addView(start);

        setContentView(root);
        ensureStarted();
    }

    private void ensureStarted() {
        boolean cam = checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
        boolean mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
        if (!cam || (!mic && !askedMic)) {
            askedMic = true;
            if (Build.VERSION.SDK_INT >= 33) {
                requestPermissions(new String[]{Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO,
                        "android.permission.POST_NOTIFICATIONS"}, 1);
            } else {
                requestPermissions(new String[]{Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO}, 1);
            }
            return;
        }
        startForegroundService(new Intent(this, CamService.class));
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startForegroundService(new Intent(this, CamService.class));
        } else {
            statusView.setText(R.string.no_camera_perm);
        }
    }

    @Override protected void onResume() { super.onResume(); ui.post(tick); }
    @Override protected void onPause() { super.onPause(); ui.removeCallbacks(tick); }
}
