import glob, os, re, sys

web = ""
for f in glob.glob("www/**/*", recursive=True):
    if f.endswith((".html", ".js")):
        web += open(f, encoding="utf-8", errors="ignore").read()
perms = []
if "getUserMedia" in web: perms.append("CAMERA")
if "geolocation" in web: perms += ["ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION"]
if re.search(r"audio\s*:\s*(true|\{)", web): perms += ["RECORD_AUDIO", "MODIFY_AUDIO_SETTINGS"]

mf = "android/app/src/main/AndroidManifest.xml"
x = open(mf).read()
add = "".join('    <uses-permission android:name="android.permission.%s" />\n' % p for p in perms)
for p in ["ACCESS_NETWORK_STATE", "VIBRATE", "WAKE_LOCK", "READ_MEDIA_IMAGES", "READ_MEDIA_VIDEO", "READ_MEDIA_AUDIO"]:
    add += '    <uses-permission android:name="android.permission.%s" />\n' % p
for p, v in [("READ_EXTERNAL_STORAGE", 32), ("WRITE_EXTERNAL_STORAGE", 29)]:
    add += '    <uses-permission android:name="android.permission.%s" android:maxSdkVersion="%d" />\n' % (p, v)
if "CAMERA" in perms: add += '    <uses-feature android:name="android.hardware.camera" android:required="false" />\n'
open(mf, "w").write(x.replace("</manifest>", add + "</manifest>"))

main = glob.glob("android/app/src/main/java/**/MainActivity.java", recursive=True)[0]
pkg = re.search(r"package\s+[\w.]+;", open(main).read()).group(0)
java = """
import android.content.*;
import android.net.Uri;
import android.os.*;
import android.provider.MediaStore;
import android.util.Base64;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.content.pm.PackageManager;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import com.getcapacitor.BridgeActivity;
import java.io.OutputStream;

public class MainActivity extends BridgeActivity {
    private static final String[] BASE_PERMS = {PERM_LIST};
    private String[] perms() {
        java.util.List<String> list = new java.util.ArrayList<>(java.util.Arrays.asList(BASE_PERMS));
        if (Build.VERSION.SDK_INT >= 33) {
            list.add("android.permission.READ_MEDIA_IMAGES");
            list.add("android.permission.READ_MEDIA_VIDEO");
            list.add("android.permission.READ_MEDIA_AUDIO");
        } else {
            list.add("android.permission.READ_EXTERNAL_STORAGE");
        }
        return list.toArray(new String[0]);
    }

    @Override public void onCreate(Bundle state) {
        final SharedPreferences log = getSharedPreferences("crash", MODE_PRIVATE);
        final Thread.UncaughtExceptionHandler old = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((t, e) -> {
            log.edit().putString("e", Log.getStackTraceString(e)).commit();
            if (old != null) old.uncaughtException(t, e);
        });
        String last = log.getString("e", null);
        super.onCreate(state);
        bridge.getWebView().addJavascriptInterface(new Files(), "Android");
        if (last != null) {
            log.edit().clear().apply();
            new android.app.AlertDialog.Builder(this).setTitle("Log force close")
                .setMessage(last).setPositiveButton("OK", null).show();
        }
        // Tahan halaman sampai izin wajib diberikan
        if (!missing().isEmpty()) {
            bridge.getWebView().stopLoading();
            blocked = true;
        }
    }

    private boolean blocked = false, asked = false;
    private android.app.AlertDialog gateDialog;

    private java.util.List<String> missing() {
        java.util.List<String> m = new java.util.ArrayList<>();
        for (String p : BASE_PERMS) {
            if (!p.endsWith("RECORD_AUDIO") && !p.endsWith("MODIFY_AUDIO_SETTINGS") && !p.endsWith("COARSE_LOCATION")
                    && checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) m.add(p);
        }
        return m;
    }

    private void gate() {
        if (gateDialog != null) { gateDialog.dismiss(); gateDialog = null; }
        if (!asked) {
            asked = true;
            for (String p : perms()) {
                if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) { requestPermissions(perms(), 77); return; }
            }
        }
        final java.util.List<String> m = missing();
        if (!m.isEmpty()) {
            blocked = true;
            ask("Izin diperlukan", "Izinkan Kamera dan Lokasi (akurat) untuk menggunakan aplikasi.", "Izinkan", () -> {
                boolean canAsk = false;
                for (String p : m) if (shouldShowRequestPermissionRationale(p)) canAsk = true;
                if (canAsk) {
                    java.util.List<String> req = new java.util.ArrayList<>(m);
                    if (req.contains("android.permission.ACCESS_FINE_LOCATION")) req.add("android.permission.ACCESS_COARSE_LOCATION");
                    requestPermissions(req.toArray(new String[0]), 77);
                } else {
                    startActivity(new Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.parse("package:" + getPackageName())));
                }
            });
            return;
        }
        if (blocked) {
            blocked = false;
            bridge.getWebView().loadUrl(bridge.getAppUrl());
        }
        LocationManager lm = (LocationManager) getSystemService(LOCATION_SERVICE);
        if (java.util.Arrays.asList(BASE_PERMS).contains("android.permission.ACCESS_FINE_LOCATION")
                && !lm.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
            ask("GPS belum aktif", "Nyalakan Lokasi/GPS untuk menggunakan aplikasi.", "Nyalakan",
                    () -> startActivity(new Intent(android.provider.Settings.ACTION_LOCATION_SOURCE_SETTINGS)));
        }
    }

    private void ask(String title, String msg, String ok, Runnable action) {
        gateDialog = new android.app.AlertDialog.Builder(this).setTitle(title).setMessage(msg).setCancelable(false)
                .setPositiveButton(ok, (d, w) -> action.run())
                .setNegativeButton("Keluar", (d, w) -> finish())
                .show();
    }

    // Deteksi fake GPS: pantau apakah ada lokasi tiruan dalam 30 detik terakhir
    private volatile long lastMock = 0;
    private boolean watching = false;
    private final LocationListener mockListener = new LocationListener() {
        @Override public void onLocationChanged(Location l) {
            if (l.isFromMockProvider()) lastMock = SystemClock.elapsedRealtime();
        }
        @Override public void onStatusChanged(String p, int s, Bundle b) {}
        @Override public void onProviderEnabled(String p) {}
        @Override public void onProviderDisabled(String p) {}
    };

    private void watchMock() {
        if (watching || checkSelfPermission("android.permission.ACCESS_FINE_LOCATION") != PackageManager.PERMISSION_GRANTED) return;
        LocationManager lm = (LocationManager) getSystemService(LOCATION_SERVICE);
        for (String p : lm.getProviders(true)) lm.requestLocationUpdates(p, 1000, 0, mockListener, Looper.getMainLooper());
        watching = true;
    }

    @Override public void onResume() {
        super.onResume();
        watchMock();
        gate();
    }

    @Override public void onPause() {
        ((LocationManager) getSystemService(LOCATION_SERVICE)).removeUpdates(mockListener);
        watching = false;
        super.onPause();
    }

    @Override public void onRequestPermissionsResult(int code, String[] p, int[] r) {
        super.onRequestPermissionsResult(code, p, r);
        if (code == 77) watchMock();
    }

    private Uri store(String b64, String name) {
        if (Build.VERSION.SDK_INT < 29) return null;
        ContentValues v = new ContentValues();
        v.put(MediaStore.Images.Media.DISPLAY_NAME, name);
        v.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
        v.put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/PhotoStamp");
        Uri uri = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, v);
        if (uri == null) return null;
        try (OutputStream out = getContentResolver().openOutputStream(uri)) {
            out.write(Base64.decode(b64, Base64.DEFAULT));
            getSharedPreferences("files", MODE_PRIVATE).edit().putString("last", uri.toString()).apply();
            return uri;
        } catch (Exception e) {
            getContentResolver().delete(uri, null, null);
            return null;
        }
    }

    private class Files {
        @JavascriptInterface public boolean save(String b64, String name) {
            return store(b64, name) != null;
        }
        // Untuk game: ekspor teks/JSON (mis. save data) ke folder Download
        @JavascriptInterface public boolean saveText(String name, String text) {
            if (Build.VERSION.SDK_INT < 29) return false;
            ContentValues v = new ContentValues();
            v.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
            v.put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream");
            Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
            if (uri == null) return false;
            try (OutputStream out = getContentResolver().openOutputStream(uri)) {
                out.write(text.getBytes("UTF-8"));
                return true;
            } catch (Exception e) {
                getContentResolver().delete(uri, null, null);
                return false;
            }
        }
        // Buka foto terakhir di galeri; jika belum ada, buka aplikasi galeri
        @JavascriptInterface public void openGallery() {
            runOnUiThread(() -> {
                String last = getSharedPreferences("files", MODE_PRIVATE).getString("last", null);
                if (last != null) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW)
                            .setDataAndType(Uri.parse(last), "image/jpeg")
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
                        return;
                    } catch (Exception e) { /* lanjut buka aplikasi galeri */ }
                }
                try {
                    startActivity(Intent.makeMainSelectorActivity(Intent.ACTION_MAIN, Intent.CATEGORY_APP_GALLERY));
                } catch (Exception e) {
                    android.widget.Toast.makeText(MainActivity.this, "Aplikasi galeri tidak ditemukan", android.widget.Toast.LENGTH_SHORT).show();
                }
            });
        }
        @JavascriptInterface public boolean isMockLocation() {
            return lastMock > 0 && SystemClock.elapsedRealtime() - lastMock < 30000;
        }
        @JavascriptInterface public void share(String b64, String name) {
            Uri uri = store(b64, name);
            if (uri == null) return;
            Intent i = new Intent(Intent.ACTION_SEND).setType("image/jpeg")
                .putExtra(Intent.EXTRA_STREAM, uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            runOnUiThread(() -> startActivity(Intent.createChooser(i, "Bagikan foto")));
        }
    }
}
"""
FS_METHODS = """
    private void immersive() {
        android.view.Window w = getWindow();
        if (Build.VERSION.SDK_INT >= 28) {
            android.view.WindowManager.LayoutParams lp = w.getAttributes();
            lp.layoutInDisplayCutoutMode = Build.VERSION.SDK_INT >= 30
                ? android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                : android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            w.setAttributes(lp);
        }
        w.setStatusBarColor(android.graphics.Color.TRANSPARENT);
        w.setNavigationBarColor(android.graphics.Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 30) {
            w.setDecorFitsSystemWindows(false);
            android.view.WindowInsetsController ic = w.getInsetsController();
            if (ic != null) {
                ic.hide(android.view.WindowInsets.Type.systemBars());
                ic.setSystemBarsBehavior(android.view.WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            w.getDecorView().setSystemUiVisibility(
                android.view.View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | android.view.View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | android.view.View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | android.view.View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | android.view.View.SYSTEM_UI_FLAG_FULLSCREEN
                | android.view.View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) immersive();
    }
"""
if "fullscreen" in sys.argv:
    java = java.replace("    private volatile long lastMock", FS_METHODS + "\n    private volatile long lastMock")
    java = java.replace("        bridge.getWebView().addJavascriptInterface(new Files()", "        immersive();\n        bridge.getWebView().addJavascriptInterface(new Files()")
    java = java.replace("        watchMock();\n        gate();", "        immersive();\n        watchMock();\n        gate();")
java = java.replace("PERM_LIST", ", ".join('"android.permission.%s"' % p for p in perms))
open(main, "w").write(pkg + "\n" + java)
print("Izin ditambahkan:", perms)
