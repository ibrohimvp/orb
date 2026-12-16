package uz.procam;

import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.params.ColorSpaceTransform;
import android.hardware.camera2.params.RggbChannelVector;
import android.util.Rational;

/**
 * Kelvin -> RGGB gains, computed from the sensor calibration matrices (DNG style):
 * white point XYZ -> camera RGB (ColorMatrix1/2 interpolated by temperature), gain = 1/neutral.
 */
final class WhiteBalance {
    private WhiteBalance() { }

    static final ColorSpaceTransform IDENTITY = new ColorSpaceTransform(new int[]{
            1, 1, 0, 1, 0, 1,
            0, 1, 1, 1, 0, 1,
            0, 1, 0, 1, 1, 1});

    private static double[][] mat(ColorSpaceTransform t) {
        if (t == null) return null;
        Rational[] r = new Rational[9];
        t.copyElements(r, 0);
        double[][] m = new double[3][3];
        for (int i = 0; i < 9; i++) m[i / 3][i % 3] = r[i].doubleValue();
        return m;
    }

    private static double[] mul(double[][] m, double[] v) {
        return new double[]{
                m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
                m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
                m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2]};
    }

    private static double[][] lerp(double[][] a, double[][] b, double g) {
        if (a == null) return b;
        if (b == null) return a;
        double[][] m = new double[3][3];
        for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) m[i][j] = g * a[i][j] + (1 - g) * b[i][j];
        return m;
    }

    /** Approximate temperature for EXIF LightSource codes. */
    private static double illumTemp(int code) {
        switch (code) {
            case 17: case 3: return 2856;   // Standard A, Tungsten
            case 18: return 4874;           // Standard B
            case 19: return 6774;           // Standard C
            case 20: return 5503;           // D55
            case 21: case 1: return 6504;   // D65, Daylight
            case 22: return 7504;           // D75
            case 23: return 5003;           // D50
            case 24: return 3200;           // ISO studio tungsten
            case 2: case 14: return 4150;   // Fluorescent, Cool white
            case 12: return 6430;           // Daylight fluorescent
            case 13: return 5000;           // Day white fluorescent
            case 15: return 3450;           // White fluorescent
            case 4: return 5500;            // Flash
            case 9: return 5500;            // Fine weather
            case 10: return 6500;           // Cloudy
            case 11: return 7500;           // Shade
            default: return 5000;
        }
    }

    /** xy on the Planckian locus (Kim et al. approximation), then XYZ (Y=1). */
    private static double[] xyz(double k) {
        k = Math.max(1667, Math.min(25000, k));
        double t = k, t2 = t * t, t3 = t2 * t;
        double x = k <= 4000
                ? -0.2661239e9 / t3 - 0.2343589e6 / t2 + 0.8776956e3 / t + 0.179910
                : -3.0258469e9 / t3 + 2.1070379e6 / t2 + 0.2226347e3 / t + 0.240390;
        double x2 = x * x, x3 = x2 * x;
        double y = k <= 2222 ? -1.1063814 * x3 - 1.34811020 * x2 + 2.18555832 * x - 0.20219683
                : k <= 4000 ? -0.9549476 * x3 - 1.37418593 * x2 + 2.09137015 * x - 0.16748867
                : 3.0817580 * x3 - 5.87338670 * x2 + 3.75112997 * x - 0.37001483;
        return new double[]{x / y, 1.0, (1 - x - y) / y};
    }

    /** Camera RGB of white at the given temperature (or null). */
    private static double[] neutral(CameraCharacteristics cc, double k) {
        double[][] cm1 = mat(cc.get(CameraCharacteristics.SENSOR_COLOR_TRANSFORM1));
        double[][] cm2 = mat(cc.get(CameraCharacteristics.SENSOR_COLOR_TRANSFORM2));
        if (cm1 == null && cm2 == null) return null;
        Integer il1 = cc.get(CameraCharacteristics.SENSOR_REFERENCE_ILLUMINANT1);
        Byte il2 = cc.get(CameraCharacteristics.SENSOR_REFERENCE_ILLUMINANT2);
        double t1 = illumTemp(il1 == null ? 21 : il1);
        double t2 = illumTemp(il2 == null ? 17 : il2);
        double g = 1.0;
        if (cm1 != null && cm2 != null && Math.abs(t1 - t2) > 1) {
            g = (1.0 / k - 1.0 / t2) / (1.0 / t1 - 1.0 / t2);
            g = Math.max(0, Math.min(1, g));
        }
        double[][] cm = lerp(cm1, cm2, g);
        double[][] cal = lerp(mat(cc.get(CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM1)),
                mat(cc.get(CameraCharacteristics.SENSOR_CALIBRATION_TRANSFORM2)), g);
        double[] n = mul(cm, xyz(k));
        if (cal != null) n = mul(cal, n);
        if (n[0] <= 0 || n[1] <= 0 || n[2] <= 0) return null;
        return n;
    }

    /** Without matrices: simple Kelvin -> sRGB approximation. */
    private static double[] neutralFallback(double k) {
        double t = k / 100.0, r, g, b;
        if (t <= 66) r = 255; else r = 329.698727446 * Math.pow(t - 60, -0.1332047592);
        if (t <= 66) g = 99.4708025861 * Math.log(t) - 161.1195681661; else g = 288.1221695283 * Math.pow(t - 60, -0.0755148492);
        if (t >= 66) b = 255; else if (t <= 19) b = 1; else b = 138.5177312231 * Math.log(t - 10) - 305.0447927307;
        return new double[]{Math.max(1, Math.min(255, r)), Math.max(1, Math.min(255, g)), Math.max(1, Math.min(255, b))};
    }

    static RggbChannelVector gainsFor(CameraCharacteristics cc, double kelvin, double tint) {
        double[] n = neutral(cc, kelvin);
        if (n == null) n = neutralFallback(kelvin);
        double r = n[1] / n[0], g = 1.0, b = n[1] / n[2];
        g *= 1.0 - Math.max(-50, Math.min(50, tint)) / 200.0;   // + = magenta, - = green
        double mn = Math.min(r, Math.min(g, b));
        r /= mn; g /= mn; b /= mn;
        return new RggbChannelVector((float) r, (float) g, (float) g, (float) b);
    }

    /** Approximate temperature from auto white balance gains. */
    static int estimateKelvin(CameraCharacteristics cc, RggbChannelVector gains) {
        double gr = gains.getRed() / gains.getGreenEven(), gb = gains.getBlue() / gains.getGreenEven();
        if (gr <= 0 || gb <= 0) return 0;
        double best = Double.MAX_VALUE;
        int bestK = 5500;
        for (int k = 2000; k <= 12000; k += 50) {
            double[] n = neutral(cc, k);
            if (n == null) n = neutralFallback(k);
            double er = Math.log(n[1] / n[0]) - Math.log(gr), eb = Math.log(n[1] / n[2]) - Math.log(gb);
            double e = er * er + eb * eb;
            if (e < best) { best = e; bestK = k; }
        }
        return bestK;
    }
}
