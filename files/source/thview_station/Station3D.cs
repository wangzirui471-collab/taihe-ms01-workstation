using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;

// 3D 骨骼视图：用 ToF 深度当 Z，正交投影画成立体骨架。
// 为什么值得单独做一档：单目 RGB 只能猜 Z，而我们这台是 ToF，Z 是真实测距 ——
// 3D 视图能一眼看出"人站多远、手臂前伸还是侧举"，这是 2D 骨架看不出来的。
// 这里只做可视化（正交投影 + 朝向角），不做 IK 解算，也不做坐标系标定。
public static class Station3D {

    // 骨骼连线，与 StationRenderer.Edges 同一套（33 点 MediaPipe 顺序）。
    static readonly int[,] Edges = {
        {0,1},{1,2},{2,3},{3,7},{0,4},{4,5},{5,6},{6,8},{9,10},
        {11,12},{11,13},{13,15},{15,17},{15,19},{15,21},{17,19},
        {12,14},{14,16},{16,18},{16,20},{16,22},{18,20},
        {11,23},{12,24},{23,24},{23,25},{25,27},{27,29},{29,31},{27,31},
        {24,26},{26,28},{28,30},{30,32},{28,32}
    };

    /// <summary>当前视角（度）。拖动画面可改，右键复位。</summary>
    public static float Yaw = -28f, Pitch = 14f;

    public static void ResetView(){Yaw=-28f;Pitch=14f;}

    /// <summary>
    /// 把关键点画成 3D 骨架。points 是 (x_norm, y_norm, z_mm, vis)，
    /// z_mm 缺失（NaN/0）时该点按 2.0 m 兜底并在角落标注"Z 未标定"。
    /// </summary>
    public static Bitmap Compose(Bitmap canvas, Dictionary<string, object> keypoints, bool chinese) {
        using (var g = Graphics.FromImage(canvas)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.Clear(Color.FromArgb(8, 13, 20));
            DrawGrid(g, canvas.Width, canvas.Height);
            var points = Extract(keypoints);
            bool anyZ = false, missingZ = false;
            var world = new double[points.Length][];
            double cx = canvas.Width * 0.5, cy = canvas.Height * 0.52;
            // 焦距：没有 intrinsics 时按 640x480 的常见值兜底，只影响比例不影响形状。
            double fx = 600.0, fy = 600.0;
            for (int i = 0; i < points.Length; i++) {
                var p = points[i];
                if (p == null) { world[i] = null; continue; }
                double z_mm = p[2];
                double z_m;
                if (double.IsNaN(z_mm) || z_mm <= 0) { z_m = 2.0; missingZ = true; }
                else { z_m = z_mm / 1000.0; anyZ = true; }
                double x = (p[0] * canvas.Width - cx) / fx * z_m;
                double y = (p[1] * canvas.Height - cy) / fy * z_m;
                world[i] = new[] { x, y, z_m };
            }
            // 旋转 + 正交投影
            double yaw = Yaw * Math.PI / 180.0, pitch = Pitch * Math.PI / 180.0;
            double cyaw = Math.Cos(yaw), syaw = Math.Sin(yaw);
            double cp = Math.Cos(pitch), sp = Math.Sin(pitch);
            var proj = new PointF[points.Length];
            var depth = new double[points.Length];
            double scale = Math.Min(canvas.Width, canvas.Height) * 0.55;
            for (int i = 0; i < world.Length; i++) {
                if (world[i] == null) { proj[i] = PointF.Empty; continue; }
                double x = world[i][0], y = world[i][1], z = world[i][2] - 2.0;
                double x1 = x * cyaw + z * syaw;
                double z1 = -x * syaw + z * cyaw;
                double y1 = y * cp - z1 * sp;
                double z2 = y * sp + z1 * cp;
                proj[i] = new PointF((float)(cx + x1 * scale), (float)(cy + y1 * scale));
                depth[i] = z2;
            }
            // 先画远的线再画近的（简单的深度排序）
            for (int pass = 0; pass < 2; pass++) {
                for (int e = 0; e < Edges.GetLength(0); e++) {
                    int a = Edges[e, 0], b = Edges[e, 1];
                    if (points[a] == null || points[b] == null) continue;
                    bool far = (depth[a] + depth[b]) * 0.5 < 0;
                    if ((pass == 0) != far) continue;
                    float conf = (float)Math.Min(points[a][3], points[b][3]);
                    Color color = conf >= 0.6f ? Color.FromArgb(120, 220, 190)
                               : conf >= 0.35f ? Color.FromArgb(220, 190, 110)
                               : Color.FromArgb(200, 110, 110);
                    using (var pen = new Pen(far ? Color.FromArgb(90, color) : color, far ? 2f : 3f))
                        g.DrawLine(pen, proj[a], proj[b]);
                }
            }
            for (int i = 0; i < proj.Length; i++) {
                if (points[i] == null) continue;
                float r = 4.5f;
                bool face = i <= 10;
                Color c = face ? Color.FromArgb(230, 150, 200)
                       : points[i][3] >= 0.6f ? Color.FromArgb(180, 240, 215) : Color.FromArgb(230, 170, 120);
                using (var b = new SolidBrush(c)) g.FillEllipse(b, proj[i].X - r, proj[i].Y - r, r * 2, r * 2);
            }
            DrawAxes(g, canvas.Width, canvas.Height);
            string footer = chinese ? "拖动旋转 · 右键复位 · 正交投影" : "Drag to rotate · right-click resets · orthographic";
            if (missingZ) footer += chinese ? " · Z 未标定(按 2m)" : " · Z uncalibrated (2m assumed)";
            else if (anyZ) footer += chinese ? " · Z=ToF 测距" : " · Z = ToF range";
            using (var font = new Font("Microsoft YaHei UI", 8.5f))
            using (var brush = new SolidBrush(Color.FromArgb(140, 170, 190)))
                g.DrawString(footer, font, brush, 10, canvas.Height - 26);
        }
        return canvas;
    }

    static double[][] Extract(Dictionary<string, object> keypoints) {
        var points = new double[33][];
        if (keypoints == null) return points;
        object value;
        if (!keypoints.TryGetValue("people", out value) || !(value is System.Collections.IEnumerable) || value is string)
            return points;
        foreach (var item in (System.Collections.IEnumerable)value) {
            var person = item as Dictionary<string, object>;
            if (person == null) continue;
            object poseValue;
            if (!person.TryGetValue("pose33", out poseValue) || !(poseValue is System.Collections.IEnumerable) || poseValue is string)
                continue;
            int index = 0;
            foreach (var raw in (System.Collections.IEnumerable)poseValue) {
                if (index >= 33) break;
                var row = raw as System.Collections.IEnumerable;
                if (row != null && !(row is string)) {
                    var list = new List<double>();
                    foreach (var q in row) list.Add(Convert.ToDouble(q));
                    if (list.Count >= 3) {
                        double vis = list.Count >= 4 ? list[3] : 1.0;
                        points[index] = new[] { list[0], list[1], list.Count >= 3 ? list[2] : double.NaN, vis };
                    }
                }
                index++;
            }
            break;
        }
        return points;
    }

    static void DrawGrid(Graphics g, int w, int h) {
        using (var pen = new Pen(Color.FromArgb(30, 48, 62), 1f)) {
            for (int x = 0; x < w; x += 40) g.DrawLine(pen, x, 0, x, h);
            for (int y = 0; y < h; y += 40) g.DrawLine(pen, 0, y, w, y);
        }
    }

    static void DrawAxes(Graphics g, int w, int h) {
        float ox = 46, oy = h - 56, len = 34;
        using (var rx = new Pen(Color.FromArgb(230, 110, 110), 2.5f))
        using (var gy = new Pen(Color.FromArgb(120, 220, 140), 2.5f))
        using (var bz = new Pen(Color.FromArgb(110, 160, 235), 2.5f)) {
            g.DrawLine(rx, ox, oy, ox + len, oy);
            g.DrawLine(gy, ox, oy, ox, oy - len);
            g.DrawLine(bz, ox, oy, ox - len * 0.6f, oy + len * 0.5f);
        }
        using (var font = new Font("Consolas", 8f))
        using (var brush = new SolidBrush(Color.FromArgb(170, 195, 215))) {
            g.DrawString("X", font, brush, ox + len + 3, oy - 6);
            g.DrawString("Y", font, brush, ox - 6, oy - len - 14);
            g.DrawString("Z", font, brush, ox - len * 0.6f - 14, oy + len * 0.5f - 4);
        }
    }
}
