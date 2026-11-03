// 泰合 Taihe · TH-MS01 红外感知台：StationRenderer 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;

/// <summary>Draws IR + skeleton + labels inside our own window (no OpenCV canvas).</summary>
public static class StationRenderer {
    static readonly int[,] Edges = {
        {0,1},{1,2},{2,3},{3,7},{0,4},{4,5},{5,6},{6,8},{9,10},
        {11,12},{11,13},{13,15},{15,17},{15,19},{15,21},{17,19},
        {12,14},{14,16},{16,18},{16,20},{16,22},{18,20},
        {11,23},{12,24},{23,24},{23,25},{25,27},{27,29},{29,31},{27,31},
        {24,26},{26,28},{28,30},{30,32},{28,32}
    };

    public static string LastError;
    public static double MinVisibility = 0.5;
    // MediaPipe's 0-10 face landmarks drift onto the shoulder in IR while still
    // reporting visibility 0.99, so the caller decides per backend whether the
    // face chain may be drawn at all.
    public static bool ShowFacePoints = true;
    // 隐私档位（config/privacy_mode.txt）：只露身体 / 只露手 / 仅骨架。
    // 这两个开关只管"画不画"；数据侧的过滤在后端发布时做（见 ms01_detail_viewer_v4.py）。
    public static bool ShowHandPoints = true;
    public static bool ShowBodyPoints = true;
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
        object facesValue;
        bool hasFaces = ShowFacePoints && keypoints.TryGetValue("faces", out facesValue)
            && facesValue is System.Collections.IEnumerable && !(facesValue is string);
        if (people.Count == 0 && !hasHands && !hasFaces) return frame;
        using (var g = Graphics.FromImage(frame)) {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            int w = frame.Width, h = frame.Height;
            foreach (var person in people) {
                if (!ShowBodyPoints) break;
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
                for (int i = 0; i < 33; i++) if (points[i] != null && points[i][3] >= MinVisibility && (ShowFacePoints || i > 10)) visible++;
                using (var pen = new Pen(color, Math.Max(1.5f, w / 420f)))
                for (int e = 0; e < Edges.GetLength(0); e++) {
                    int a = Edges[e, 0], b = Edges[e, 1];
                    if (!ShowFacePoints && a <= 10 && b <= 10) continue;
                    if (points[a] == null || points[b] == null) continue;
                    if (points[a][3] < MinVisibility || points[b][3] < MinVisibility) continue;
                    g.DrawLine(pen, (float)(points[a][0] * w), (float)(points[a][1] * h),
                                    (float)(points[b][0] * w), (float)(points[b][1] * h));
                }
                using (var brush = new SolidBrush(color))
                for (int i = 0; i < 33; i++) {
                    if (points[i] == null || points[i][3] < .5 || (!ShowFacePoints && i <= 10)) continue;
                    float x = (float)(points[i][0] * w), y = (float)(points[i][1] * h);
                    float radius = Math.Max(2f, w / 320f);
                    g.FillEllipse(brush, x - radius, y - radius, radius * 2, radius * 2);
                    confSum += points[i][3];
                }
                // label + distances
                double minX = 1, minY = 1;
                for (int i = 0; i < 33; i++) {
                    if (points[i] == null || points[i][3] < .5 || (!ShowFacePoints && i <= 10)) continue;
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
                        if (points[i] == null || points[i][3] < .5 || (!ShowFacePoints && i <= 10)) continue;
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
        // 面部是独立图层：DrawTopLevelHands 自己也开了 Graphics，这里单独开一次，
        // 不依赖前面那个 using 作用域。
        using (var faceGraphics = Graphics.FromImage(frame)) {
            faceGraphics.SmoothingMode = SmoothingMode.AntiAlias;
            DrawFaces(faceGraphics, keypoints, frame.Width, frame.Height);
        }
        return frame;
    }

    static readonly int[][] HandChains = {
        new[]{0,1,2,3,4}, new[]{0,5,6,7,8}, new[]{0,9,10,11,12},
        new[]{0,13,14,15,16}, new[]{0,17,18,19,20}
    };

    // 面部：MediaPipe FaceLandmarker 给 478 个归一化点（和人体模型无关，YOLO 也有）。
    // 478 个点全画在 640×480 上像撒芝麻，所以只画脸型轮廓 + 双眼 + 嘴 + 眉。
    static readonly int[] FaceOval={10,338,297,332,284,251,389,356,454,323,361,288,397,365,379,378,400,377,
        152,148,176,149,150,136,172,58,132,93,234,127,162,21,54,103,67,109};
    static readonly int[] FaceLeftEye={33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246};
    static readonly int[] FaceRightEye={263,249,390,373,374,380,381,382,362,398,384,385,386,387,388,466};
    static readonly int[] FaceLips={61,146,91,181,84,17,314,405,321,375,291,409,270,269,267,0,37,39,40,185};
    static readonly int[] FaceLeftBrow={70,63,105,66,107};
    static readonly int[] FaceRightBrow={300,293,334,296,336};
    // 轮廓上要打点的下标（去重后），只算一次，别每帧拼集合。
    static readonly int[] FaceDots=BuildFaceDots();
    static int[] BuildFaceDots(){
        var seen=new HashSet<int>();
        foreach(int[] chain in new int[][]{FaceOval,FaceLeftEye,FaceRightEye,FaceLips,FaceLeftBrow,FaceRightBrow})
            foreach(int index in chain)seen.Add(index);
        var list=new List<int>(seen);
        list.Sort();
        return list.ToArray();
    }
    static void DrawFaces(Graphics g,Dictionary<string,object> keypoints,int w,int h){
        object value;
        if(keypoints==null)return;
        if(!keypoints.TryGetValue("faces",out value)||!(value is System.Collections.IEnumerable)||value is string)return;
        using(var oval=new Pen(Color.FromArgb(210,90,205,255),Math.Max(1.4f,w/420f)))
        using(var eye=new Pen(Color.FromArgb(235,120,255,190),Math.Max(1.2f,w/480f)))
        using(var lip=new Pen(Color.FromArgb(220,255,150,190),Math.Max(1.2f,w/480f)))
        using(var brow=new Pen(Color.FromArgb(190,210,235,120),Math.Max(1.1f,w/520f))){
            foreach(var item in (System.Collections.IEnumerable)value){
                var face=item as Dictionary<string,object>;
                if(face==null)continue;
                object pointsValue;
                if(!face.TryGetValue("points",out pointsValue))continue;
                if(!(pointsValue is System.Collections.IEnumerable)||pointsValue is string)continue;
                var pts=new List<PointF>();
                foreach(var point in (System.Collections.IEnumerable)pointsValue){
                    var numbers=point as System.Collections.IEnumerable;
                    if(numbers==null||numbers is string){pts.Add(PointF.Empty);continue;}
                    var values=new List<double>();
                    foreach(var number in numbers){
                        double parsed;
                        if(double.TryParse(Convert.ToString(number,System.Globalization.CultureInfo.InvariantCulture),
                            System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out parsed))
                            values.Add(parsed);
                    }
                    pts.Add(values.Count>=2?new PointF((float)(values[0]*w),(float)(values[1]*h)):PointF.Empty);
                }
                // 少于 400 点的不是一张完整脸（可能是半张或旧格式），宁可不画。
                if(pts.Count<400)continue;
                DrawContour(g,oval,pts,FaceOval,true);
                DrawContour(g,eye,pts,FaceLeftEye,true);
                DrawContour(g,eye,pts,FaceRightEye,true);
                DrawContour(g,lip,pts,FaceLips,true);
                DrawContour(g,brow,pts,FaceLeftBrow,false);
                DrawContour(g,brow,pts,FaceRightBrow,false);
                // 和参考包一样的观感：轮廓上每个点再打一个小点，眼珠单独点亮。
                float dot=Math.Max(1f,w/640f);
                using(var brush=new SolidBrush(Color.FromArgb(220,150,225,255)))
                foreach(int index in FaceDots){
                    if(index>=pts.Count)continue;
                    var p=pts[index];
                    g.FillEllipse(brush,p.X-dot,p.Y-dot,dot*2,dot*2);
                }
                using(var iris=new SolidBrush(Color.FromArgb(240,255,235,120))){
                    for(int index=468;index<478&&index<pts.Count;index++){
                        var p=pts[index];
                        g.FillEllipse(iris,p.X-dot*1.6f,p.Y-dot*1.6f,dot*3.2f,dot*3.2f);
                    }
                }
            }
        }
    }
    static void DrawContour(Graphics g,Pen pen,List<PointF> pts,int[] indices,bool closed){
        var path=new List<PointF>();
        foreach(int index in indices){
            if(index<0||index>=pts.Count)return;
            path.Add(pts[index]);
        }
        if(path.Count<2)return;
        if(closed)g.DrawPolygon(pen,path.ToArray());else g.DrawLines(pen,path.ToArray());
    }
    static void DrawTopLevelHands(Bitmap frame, Dictionary<string, object> keypoints, bool chinese) {
        if (!ShowHandPoints) return;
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
