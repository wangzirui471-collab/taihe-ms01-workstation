// 泰合 Taihe · TH-MS01 红外感知台：StationRenderer 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;

/// <summary>Draws IR + skeleton + labels inside our own window (no OpenCV canvas).</summary>
public static class StationRenderer {
    static readonly int[,] Edges = {
        {0,1},{1,2},{2,3},{3,7},{0,4},{4,5},{5,6},{6,8},{9,10},
        // Fallback face chain: the segments above all pass through an eye corner
        // (slots 1/3/4/6). A 25-point model leaves those at 0, so the face used to
        // render as loose dots. These skip the corners, giving nose->eye->ear even
        // when only the eye centres exist; with corners present the extra lines
        // just coincide with the detailed chain.
        {0,2},{2,7},{0,5},{5,8},
        {11,12},{11,13},{13,15},{15,17},{15,19},{15,21},{17,19},
        {12,14},{14,16},{16,18},{16,20},{16,22},{18,20},
        {11,23},{12,24},{23,24},{23,25},{25,27},{27,29},{29,31},{27,31},
        {24,26},{26,28},{28,30},{30,32},{28,32}
    };

    public static string LastError;
    public static double MinVisibility = 0.5;
    // Eyes/ears/mouth score lower than the torso by nature (a 25-point model gives
    // ~0.5 for a mouth corner and ~0.3 for a far eye), so a single 0.5 cut-off
    // silently erased the whole face. Face slots get their own lower limit.
    public static double FaceMinVisibility = 0.15;
    static double ThresholdFor(int index) { return index <= 10 ? Math.Min(MinVisibility, FaceMinVisibility) : MinVisibility; }
    // MediaPipe's 0-10 face landmarks drift onto the shoulder in IR while still
    // reporting visibility 0.99, so the caller decides per backend whether the
    // face chain may be drawn at all.
    public static bool ShowFacePoints = true;
    // 脸上只画点、不连线：把鼻-眼-耳串成折线后看着像人脸轮廓，现场反馈"有点恐怖"。
    // 关掉后仍能看到眼睛/耳朵/嘴角落在哪，但不再有勾勒出来的脸形。
    public static bool ShowFaceLines = false;
    public static Bitmap Compose(Bitmap frame, Dictionary<string, object> keypoints, bool chinese) {
        try { return ComposeCore(frame, keypoints, chinese); }
        catch (Exception error) {
            LastError = error.Message;
            return frame;
        }
    }
    static Bitmap ComposeCore(Bitmap frame, Dictionary<string, object> keypoints, bool chinese) {
        if (keypoints == null) return frame;
        var people = new List<Dictionary<string, object>>();
        object peopleValue;
        if (keypoints.TryGetValue("people", out peopleValue) && peopleValue is System.Collections.IEnumerable && !(peopleValue is string)) {
            foreach (var item in (System.Collections.IEnumerable)peopleValue) {
                var person = item as Dictionary<string, object>;
                if (person != null) people.Add(person);
            }
        }
        // Hands can be detected without a body. The old early return skipped
        // DrawTopLevelHands entirely in that case, so hand-only frames showed
        // no skeleton at all.
        object handsValue;
        bool hasHands = keypoints.TryGetValue("hands21", out handsValue)
            && handsValue is System.Collections.IEnumerable && !(handsValue is string);
        if (people.Count == 0 && !hasHands) return frame;
        using (var g = Graphics.FromImage(frame)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            int w = frame.Width, h = frame.Height;
            foreach (var person in people) {
                object poseValue;
                if (!person.TryGetValue("pose33_model", out poseValue) || !(poseValue is System.Collections.IEnumerable) || poseValue is string)
                    continue;
                var points = new List<double[]>();
                foreach (var point in (System.Collections.IEnumerable)poseValue) {
                    var values = point as System.Collections.IEnumerable;
                    if (values == null) { points.Add(null); continue; }
                    var list = new List<double>();
                    foreach (var v in values) list.Add(Convert.ToDouble(v));
                    points.Add(list.Count >= 4 ? new double[] { list[0], list[1], list[2], list[3] } : null);
                }
                if (points.Count != 33) continue;
                int id = 0; object idValue;
                if (person.TryGetValue("id", out idValue)) int.TryParse(Convert.ToString(idValue), out id);
                int visible = 0; double confSum = 0;
                var ranges = new List<Dictionary<string, object>>();
                object rangeValue;
                if (person.TryGetValue("range33", out rangeValue) && rangeValue is System.Collections.IEnumerable && !(rangeValue is string))
                    foreach (var r in (System.Collections.IEnumerable)rangeValue) {
                        var entry = r as Dictionary<string, object>;
                        ranges.Add(entry);
                    }
                Color[] palette = {
                    Color.FromArgb(60, 200, 255), Color.FromArgb(120, 230, 120),
                    Color.FromArgb(255, 190, 80), Color.FromArgb(230, 120, 220)
                };
                var color = palette[Math.Max(0, id - 1) % palette.Length];
                for (int i = 0; i < 33; i++) if (points[i] != null && points[i][3] >= ThresholdFor(i) && (ShowFacePoints || i > 10)) visible++;
                using (var pen = new Pen(color, Math.Max(1.5f, w / 420f)))
                for (int e = 0; e < Edges.GetLength(0); e++) {
                    int a = Edges[e, 0], b = Edges[e, 1];
                    // 头部点不参与连线：只判"两端都是脸"会漏掉鼻子→双肩这两条，
                    // 那两条会在头顶拉出一个"人"字形，现场反馈"头上的点连到身体上"。
                    // 所以只要没完全打开面部，任何一端属于脸的点都不连线。
                    if ((!ShowFacePoints || !ShowFaceLines) && (a <= 10 || b <= 10)) continue;
                    if (points[a] == null || points[b] == null) continue;
                    if (points[a][3] < ThresholdFor(a) || points[b][3] < ThresholdFor(b)) continue;
                    g.DrawLine(pen, (float)(points[a][0] * w), (float)(points[a][1] * h),
                                    (float)(points[b][0] * w), (float)(points[b][1] * h));
                }
                using (var brush = new SolidBrush(color))
                for (int i = 0; i < 33; i++) {
                    // 头部 5 点（槽 0-10）不在这里画：模型给的眼/耳分数只有 0.05，
                    // 画出来是贴在鼻尖上的重叠点。改由下面的 head rig 几何推算。
                    if (i <= 10) continue;
                    if (points[i] == null || points[i][3] < ThresholdFor(i)) continue;
                    float x = (float)(points[i][0] * w), y = (float)(points[i][1] * h);
                    float radius = Math.Max(2f, w / 320f);
                    g.FillEllipse(brush, x - radius, y - radius, radius * 2, radius * 2);
                    confSum += points[i][3];
                }
                // 头部 5 个独立点：鼻尖 + 双眼 + 双耳，只画点、不与身体连线。
                // 以**鼻尖**为锚（红外上唯一可靠的头部点），不以头顶为锚——
                // 旧版把 5 点摆在头顶下方 0.40~0.50 头高处，远景头高只有十几像素时
                // 会全挤在头顶边缘，看起来就是"头顶多了一个点"。
                //   鼻尖 = (nx, ny)；双眼 = 上方 0.18H、左右各 0.22W；
                //   双耳 = 同高 +0.02H、左右各 0.50W。头高 H = 0.58 × 肩宽。
                if (ShowFacePoints && points[0] != null && points[0][3] >= ThresholdFor(0)) {
                    double nx = points[0][0] * w, ny = points[0][1] * h;
                    double span = 0;
                    if (points[11] != null && points[12] != null && points[11][3] > 0.3 && points[12][3] > 0.3) {
                        double dx = (points[11][0] - points[12][0]) * w, dy = (points[11][1] - points[12][1]) * h;
                        span = Math.Sqrt(dx * dx + dy * dy);
                    }
                    double headH = span > 10 ? 0.58 * span : 0.13 * h;
                    double headW = 0.66 * headH;
                    using (var hb = new SolidBrush(Color.FromArgb(120, 220, 255))) {
                        float rBig = Math.Max(3.5f, w / 200f), rSmall = Math.Max(2.2f, w / 320f);
                        g.FillEllipse(hb, (float)nx - rBig, (float)ny - rBig, rBig * 2, rBig * 2);
                        for (int s = -1; s <= 1; s += 2) {
                            g.FillEllipse(hb, (float)(nx + s * 0.22 * headW) - rSmall,
                                          (float)(ny - 0.18 * headH) - rSmall, rSmall * 2, rSmall * 2);
                            g.FillEllipse(hb, (float)(nx + s * 0.50 * headW) - rSmall,
                                          (float)(ny + 0.02 * headH) - rSmall, rSmall * 2, rSmall * 2);
                        }
                    }
                }
                // label + distances
                double minX = 1, minY = 1;
                for (int i = 0; i < 33; i++) {
                    if (points[i] == null || points[i][3] < ThresholdFor(i) || (!ShowFacePoints && i <= 10)) continue;
                    minX = Math.Min(minX, points[i][0]); minY = Math.Min(minY, points[i][1]);
                }
                double conf = visible > 0 ? confSum / visible : 0;
                string label = chinese
                    ? string.Format("编号 {0} · 关节 {1}/33 · 置信度 {2:0.00}", id, visible, conf)
                    : string.Format("ID {0} | {1}/33 | conf {2:0.00}", id, visible, conf);
                using (var font = new Font("Microsoft YaHei UI", Math.Max(9f, w / 110f), FontStyle.Bold))
                using (var back = new SolidBrush(Color.FromArgb(150, 0, 0, 0)))
                using (var text = new SolidBrush(Color.White)) {
                    var size = g.MeasureString(label, font);
                    float x = Math.Max(4, (float)minX * w);
                    float y = Math.Max(4, (float)minY * h - size.Height - 6);
                    g.FillRectangle(back, x - 2, y - 2, size.Width + 6, size.Height + 4);
                    g.DrawString(label, font, text, x, y);
                }
                using (var font = new Font("Consolas", Math.Max(8f, w / 150f)))
                using (var text = new SolidBrush(Color.FromArgb(255, 220, 120)))
                {
                    for (int i = 0; i < 33; i++) {
                        if (points[i] == null || points[i][3] < ThresholdFor(i) || (!ShowFacePoints && i <= 10)) continue;
                        if (i >= ranges.Count || ranges[i] == null) continue;
                        object meters;
                        if (!ranges[i].TryGetValue("meters", out meters) || meters == null) continue;
                        double value; if (!double.TryParse(Convert.ToString(meters), out value)) continue;
                        string tag = chinese ? string.Format("{0:0}cm", value * 100) : string.Format("{0:0}cm", value * 100);
                        g.DrawString(tag, font, text, (float)(points[i][0] * w) + 5, (float)(points[i][1] * h) + 2);
                    }
                }
            }
        }
        DrawTopLevelHands(frame, keypoints, chinese);
        return frame;
    }

    static readonly int[][] HandChains = {
        new[]{0,1,2,3,4}, new[]{0,5,6,7,8}, new[]{0,9,10,11,12},
        new[]{0,13,14,15,16}, new[]{0,17,18,19,20}
    };

    static void DrawTopLevelHands(Bitmap frame, Dictionary<string, object> keypoints, bool chinese) {
        object value;
        if (!keypoints.TryGetValue("hands21", out value) || !(value is System.Collections.IEnumerable) || value is string) return;
        using (var g = Graphics.FromImage(frame)) {
            int w = frame.Width, h = frame.Height;
            foreach (var item in (System.Collections.IEnumerable)value) {
                var hand = item as Dictionary<string, object>;
                if (hand == null) continue;
                object pointsValue;
                if (!hand.TryGetValue("points", out pointsValue) || !(pointsValue is System.Collections.IEnumerable) || pointsValue is string) continue;
                var pts = new List<double[]>();
                foreach (var p in (System.Collections.IEnumerable)pointsValue) {
                    var seq = p as System.Collections.IEnumerable;
                    if (seq == null) continue;
                    var list = new List<double>();
                    foreach (var q in seq) list.Add(Convert.ToDouble(q));
                    if (list.Count >= 2) pts.Add(new double[] { list[0], list[1] });
                }
                if (pts.Count != 21) continue;
                var color = Color.FromArgb(120, 255, 170);
                using (var pen = new Pen(color, Math.Max(1.4f, w / 460f)))
                    foreach (var chain in HandChains)
                        for (int i = 0; i + 1 < chain.Length; i++)
                            g.DrawLine(pen, (float)(pts[chain[i]][0] * w), (float)(pts[chain[i]][1] * h),
                                            (float)(pts[chain[i + 1]][0] * w), (float)(pts[chain[i + 1]][1] * h));
                using (var brush = new SolidBrush(color))
                    foreach (var p in pts) {
                        float x = (float)(p[0] * w), y = (float)(p[1] * h);
                        g.FillEllipse(brush, x - 2.4f, y - 2.4f, 4.8f, 4.8f);
                    }
                object part;
                string label = hand.TryGetValue("part", out part) ? Convert.ToString(part) : "";
                if (chinese) label = label == "left" ? "左手" : label == "right" ? "右手" : label == "unassigned" ? "未分配" : label;
                using (var font = new Font("Microsoft YaHei UI", Math.Max(8.5f, w / 120f), FontStyle.Bold))
                using (var text = new SolidBrush(color))
                    g.DrawString((chinese ? "手 " : "hand ") + label + " · 21", font, text,
                                 (float)(pts[0][0] * w) + 6, (float)(pts[0][1] * h) + 4);
            }
        }
    }
}
