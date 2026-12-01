// 泰合 Taihe · 三栏人工标注工作台（多实例、拖点、缩放平移、SQLite、多格式导出）
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public class AnnotationStore {
    readonly string folder, python, script;
    public string Database { get { return Path.Combine(folder, "annotations.sqlite"); } }
    /// <summary>上一次调用 annotation_db.py 失败的原因（stderr 或异常）。界面显示它，别再只说"不可用"。</summary>
    public static string LastChildError;

    public AnnotationStore(string project, string filesRoot) {
        folder = project;
        python = Path.Combine(filesRoot, "runtime", "python.exe");
        script = Path.Combine(filesRoot, "app", "thview_station", "annotation_db.py");
    }

    static string Quote(string value) { return "\"" + value.Replace("\"", "\\\"") + "\""; }

    string Run(params string[] arguments) {
        LastChildError = null;
        if (!File.Exists(python) || !File.Exists(script)) {
            LastChildError = "找不到 " + python + " 或 " + script;
            return null;
        }
        try {
            var start = new ProcessStartInfo(python, "-u " + Quote(script) + " " + string.Join(" ", arguments)) {
                UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                WorkingDirectory = folder
            };
            // Windows 的环境块里同时存在 HTTPS_PROXY 与 https_proxy 时，
            // ProcessStartInfo.EnvironmentVariables（大小写不敏感）会抛
            // ArgumentException "已添加项"，子进程根本起不来。这一项只是让
            // 中文路径更稳，失败也不该拦住数据库操作。
            try { start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8"; } catch (ArgumentException) { }

            using (var process = Process.Start(start)) {
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(20000)) { try { process.Kill(); } catch (Exception) { } }
                string text = stdout.Result;
                string errors = stderr.Result;
                foreach (var line in text.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)) {
                    string trimmed = line.Trim();
                    if (trimmed.StartsWith("{") && trimmed.EndsWith("}")) return trimmed;
                }
                errors = errors == null ? "" : errors.Trim();
                LastChildError = "annotation_db.py 退出码 " + process.ExitCode + "，没有输出 JSON"
                    + (errors.Length > 0 ? "：" + (errors.Length > 400 ? errors.Substring(0, 400) : errors) : "");
            }
        } catch (Exception error) {
            // 静默吞掉过一次，结果只看到"数据库工具不可用"，查了很久。至少留下原因。
            LastChildError = error.GetType().Name + ": " + error.Message;
        }
        return null;
    }

    static Dictionary<string, object> Parse(string payload, out string error) {
        error = null;
        if (payload == null) {
            error = "数据库工具不可用" + (AnnotationStore.LastChildError == null ? "" : "（" + AnnotationStore.LastChildError + "）");
            return null;
        }
        try {
            var data = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(payload);
            object ok;
            if (data.TryGetValue("ok", out ok) && Convert.ToBoolean(ok)) return data;
            object message;
            error = data.TryGetValue("error", out message) ? Convert.ToString(message) : "数据库操作失败";
            return null;
        } catch (Exception exception) {
            error = exception.Message;
            return null;
        }
    }

    public int Init(out string error) { return Total(Run("init", Quote(Database)), out error); }

    static int Total(string payload, out string error) {
        var data = Parse(payload, out error);
        if (data == null) return -1;
        object value;
        int count = 0;
        if (data.TryGetValue("count", out value)) int.TryParse(Convert.ToString(value), out count);
        return count;
    }

    public int Save(string image, int kpt, List<object[]> points, string source, out string error) {
        return Save(image, kpt, 0, points, source, out error);
    }

    public int Save(string image, int kpt, int instance, List<object[]> points, string source, out string error) {
        string temporary = Path.GetTempFileName();
        try {
            File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(points), new UTF8Encoding(false));
            return Total(Run("save", Quote(Database), Quote(image), kpt.ToString(), instance.ToString(),
                             Quote(source ?? "manual"), Quote(temporary)), out error);
        } finally {
            try { File.Delete(temporary); } catch (Exception) { }
        }
    }

    public int ReplaceImage(string image, List<Dictionary<string, object>> rows, out string error) {
        string temporary = Path.GetTempFileName();
        try {
            File.WriteAllText(temporary, new JavaScriptSerializer().Serialize(rows), new UTF8Encoding(false));
            return Total(Run("replace-image", Quote(Database), Quote(image), "--rows", Quote(temporary)), out error);
        } finally {
            try { File.Delete(temporary); } catch (Exception) { }
        }
    }

    public List<Dictionary<string, object>> LoadImage(string image, out string error) {
        return Read(Run("image", Quote(Database), Quote(image), "--out", Quote(TempName())), out error);
    }

    static string tempFile;
    static string TempName() { return tempFile = Path.GetTempFileName(); }

    public List<Dictionary<string, object>> LoadAll(out string error) {
        return Read(Run("dump", Quote(Database), "--out", Quote(TempName())), out error);
    }

    public List<Dictionary<string, object>> Load(out string error) { return LoadAll(out error); }

    List<Dictionary<string, object>> Read(string payload, out string error) {
        var data = Parse(payload, out error);
        if (data == null) return null;
        try {
            string text = File.ReadAllText(tempFile, Encoding.UTF8);
            return new JavaScriptSerializer().Deserialize<List<Dictionary<string, object>>>(text);
        } catch (Exception exception) {
            error = exception.Message;
            return null;
        } finally {
            try { File.Delete(tempFile); } catch (Exception) { }
        }
    }

    public Dictionary<string, object> Stats(out string error) {
        return Parse(Run("stats", Quote(Database)), out error);
    }
}

public class PoseInstance {
    public int Kpt;
    public List<PointF> Points = new List<PointF>();
    public string Source = "manual";
    public PoseInstance(int kpt) { Kpt = kpt; }
    public bool IsBody { get { return Kpt == 33; } }
    public PoseInstance Clone() {
        var copy = new PoseInstance(Kpt);
        copy.Points.AddRange(Points);
        copy.Source = Source;
        return copy;
    }
}

public class AnnotationForm : Form {
    static readonly int[,] BodyEdges = {
        {0,1},{1,2},{2,3},{3,7},{0,4},{4,5},{5,6},{6,8},{9,10},
        {11,12},{11,13},{13,15},{15,17},{15,19},{15,21},{17,19},
        {12,14},{14,16},{16,18},{16,20},{16,22},{18,20},
        {11,23},{12,24},{23,24},{23,25},{25,27},{27,29},{29,31},{27,31},
        {24,26},{26,28},{28,30},{30,32},{28,32}
    };
    static readonly int[][] HandChains = {
        new[]{0,1,2,3,4}, new[]{0,5,6,7,8}, new[]{0,9,10,11,12},
        new[]{0,13,14,15,16}, new[]{0,17,18,19,20}
    };
    static readonly Color[] Palette = {
        Color.FromArgb(80,210,255), Color.FromArgb(120,235,120), Color.FromArgb(255,190,80),
        Color.FromArgb(235,120,220), Color.FromArgb(255,120,120), Color.FromArgb(150,160,255),
        Color.FromArgb(90,230,200), Color.FromArgb(255,150,200)
    };

    readonly string root;
    readonly ListBox images = new ListBox(), instanceList = new ListBox();
    readonly Panel canvas = new Panel();
    readonly Label status = new Label(), info = new Label(), help = new Label();
    readonly ComboBox format = new ComboBox();
    readonly NumericUpDown split = new NumericUpDown();
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    Bitmap picture;
    string folder;
    AnnotationStore store;
    List<PoseInstance> instances = new List<PoseInstance>();
    int selectedInstance = -1, selectedPoint = -1;
    float zoom = 1, offsetX = 0, offsetY = 0;
    bool dragging, panning, spaceDown, updatingList;
    Point lastMouse;
    readonly Stack<string> undoStack = new Stack<string>(), redoStack = new Stack<string>();

    public AnnotationForm(string basePath) {
        root = basePath;
        Text = "标注与训练 · 泰合 Taihe";
        ClientSize = new Size(1280, 800);
        MinimumSize = new Size(1000, 640);
        StartPosition = FormStartPosition.CenterParent;
        BackColor = Color.FromArgb(10, 16, 24);
        ForeColor = Color.Gainsboro;
        Font = new Font("Microsoft YaHei UI", 9);
        KeyPreview = true;

        var left = new Panel { Dock = DockStyle.Left, Width = 250, BackColor = Color.FromArgb(14, 22, 31) };
        var choose = new Button { Text = "选择项目文件夹", Dock = DockStyle.Top, Height = 34, BackColor = Color.FromArgb(45, 140, 255), ForeColor = Color.White, FlatStyle = FlatStyle.Flat };
        choose.FlatAppearance.BorderSize = 0;
        choose.Click += (s, e) => ChooseFolder();
        var insert = new Button { Text = "插入图片…", Dock = DockStyle.Top, Height = 32, FlatStyle = FlatStyle.Flat };
        insert.Click += (s, e) => ImportImages();
        var openProject = new Button { Text = "打开项目文件夹", Dock = DockStyle.Top, Height = 30, FlatStyle = FlatStyle.Flat };
        openProject.Click += (s, e) => OpenProjectFolder();
        images.Dock = DockStyle.Fill;
        images.BackColor = Color.FromArgb(10, 16, 24);
        images.ForeColor = Color.Gainsboro;
        images.SelectedIndexChanged += (s, e) => LoadImage();
        left.Controls.Add(images); left.Controls.Add(openProject); left.Controls.Add(insert); left.Controls.Add(choose);

        var right = new Panel { Dock = DockStyle.Right, Width = 280, BackColor = Color.FromArgb(14, 22, 31), Padding = new Padding(8) };
        var instanceTitle = new Label { Text = "实例（人体 / 手部）", Dock = DockStyle.Top, Height = 24, ForeColor = Color.FromArgb(180, 210, 230) };
        var addBody = new Button { Text = "新建人体 33 点", Dock = DockStyle.Top, Height = 30, FlatStyle = FlatStyle.Flat };
        var addHand = new Button { Text = "新建手部 21 点", Dock = DockStyle.Top, Height = 30, FlatStyle = FlatStyle.Flat };
        var removeInstance = new Button { Text = "删除选中实例", Dock = DockStyle.Top, Height = 30, FlatStyle = FlatStyle.Flat };
        addBody.Click += (s, e) => AddInstance(33);
        addHand.Click += (s, e) => AddInstance(21);
        removeInstance.Click += (s, e) => RemoveInstance();
        instanceList.Dock = DockStyle.Top; instanceList.Height = 210;
        instanceList.BackColor = Color.FromArgb(10, 16, 24); instanceList.ForeColor = Color.Gainsboro;
        instanceList.SelectedIndexChanged += (s, e) => {
            if (updatingList) return;
            selectedInstance = instanceList.SelectedIndex; selectedPoint = -1; canvas.Invalidate(); UpdateInfo();
        };
        info.Dock = DockStyle.Top; info.Height = 70; info.ForeColor = Color.FromArgb(200, 225, 240);
        help.Dock = DockStyle.Fill; help.ForeColor = Color.FromArgb(120, 150, 170);
        help.Text = "左键加点 / 拖动已有点\r\n右键点：设为不可见\r\n删除键：清除选中点\r\n滚轮缩放，空格或中键平移\r\n方向键微调，Shift 加速\r\nCtrl+Z / Ctrl+Y 撤销重做\r\nF 适应窗口\r\n\r\n保存要求每个实例完整 33/21 点，缺失点自动不可见。";
        right.Controls.Add(help); right.Controls.Add(info); right.Controls.Add(instanceList);
        right.Controls.Add(removeInstance); right.Controls.Add(addHand); right.Controls.Add(addBody); right.Controls.Add(instanceTitle);

        var toolbar = new FlowLayoutPanel { Dock = DockStyle.Top, Height = 74, Padding = new Padding(6, 6, 6, 4), BackColor = Color.FromArgb(14, 22, 31), WrapContents = true };
        var undo = new Button { Text = "撤销", Width = 64, Height = 28 };
        var redo = new Button { Text = "重做", Width = 64, Height = 28 };
        var fit = new Button { Text = "适应窗口", Width = 84, Height = 28 };
        var prefill = new Button { Text = "AI 预标注", Width = 88, Height = 28 };
        var save = new Button { Text = "保存本张", Width = 88, Height = 28, BackColor = Color.FromArgb(45, 140, 255), ForeColor = Color.White, FlatStyle = FlatStyle.Flat };
        var db = new Button { Text = "数据库统计", Width = 92, Height = 28 };
        format.Items.AddRange(new object[] { "YOLO-pose", "COCO", "Label Studio", "VOC" });
        format.SelectedIndex = 0; format.Width = 110; format.DropDownStyle = ComboBoxStyle.DropDownList;
        split.Minimum = 50; split.Maximum = 100; split.Value = 80; split.Width = 55; split.Increment = 5;
        var export = new Button { Text = "导出", Width = 64, Height = 28 };
        undo.Click += (s, e) => Undo();
        redo.Click += (s, e) => Redo();
        fit.Click += (s, e) => FitToWindow();
        prefill.Click += (s, e) => Prefill();
        save.Click += (s, e) => SaveImage();
        db.Click += (s, e) => ShowDatabaseSummary();
        export.Click += (s, e) => DoExport();
        toolbar.Controls.Add(undo); toolbar.Controls.Add(redo); toolbar.Controls.Add(fit);
        toolbar.Controls.Add(prefill); toolbar.Controls.Add(save); toolbar.Controls.Add(db);
        toolbar.Controls.Add(new Label { Text = "训练比例", Width = 64, Height = 24, ForeColor = Color.FromArgb(150, 180, 200) });
        toolbar.Controls.Add(split);
        toolbar.Controls.Add(format); toolbar.Controls.Add(export);

        canvas.Dock = DockStyle.Fill;
        canvas.BackColor = Color.Black;
        canvas.TabStop = true;
        canvas.Paint += (s, e) => PaintCanvas(e.Graphics);
        canvas.MouseDown += (s, e) => CanvasMouseDown(e);
        canvas.MouseMove += (s, e) => CanvasMouseMove(e);
        canvas.MouseUp += (s, e) => { dragging = false; panning = false; Cursor = spaceDown ? Cursors.Hand : Cursors.Cross; };
        canvas.MouseWheel += (s, e) => CanvasWheel(e);
        canvas.Resize += (s, e) => canvas.Invalidate();

        status.Dock = DockStyle.Bottom; status.Height = 28;
        status.Text = "选择项目文件夹开始标注";
        status.ForeColor = Color.FromArgb(150, 180, 200);

        Controls.Add(canvas); Controls.Add(status); Controls.Add(toolbar); Controls.Add(right); Controls.Add(left);

        KeyDown += (s, e) => {
            if (e.Control && e.KeyCode == Keys.Z) { Undo(); e.Handled = true; }
            else if (e.Control && e.KeyCode == Keys.Y) { Redo(); e.Handled = true; }
            else if (e.KeyCode == Keys.Delete) { ClearSelectedPoint(); e.Handled = true; }
            else if (e.KeyCode == Keys.Space) { spaceDown = true; Cursor = Cursors.Hand; e.Handled = true; }
            else if (e.KeyCode == Keys.F) { FitToWindow(); e.Handled = true; }
            else if (e.KeyCode == Keys.Left || e.KeyCode == Keys.Right || e.KeyCode == Keys.Up || e.KeyCode == Keys.Down) {
                Nudge(e.KeyCode, e.Shift ? 10 : 1);
                e.Handled = true;
            }
        };
        KeyUp += (s, e) => { if (e.KeyCode == Keys.Space) { spaceDown = false; Cursor = Cursors.Cross; } };
    }

    static bool IsImage(string path) {
        string ext = Path.GetExtension(path).ToLowerInvariant();
        return ext == ".png" || ext == ".jpg" || ext == ".jpeg" || ext == ".bmp" || ext == ".tif" || ext == ".tiff";
    }

    string ResolveImage(string relative) {
        string direct = Path.Combine(folder, relative);
        if (File.Exists(direct)) return direct;
        return Path.Combine(folder, "images", relative);
    }

    void OpenProjectFolder() {
        if (folder == null) { status.Text = "先选择项目文件夹"; return; }
        try { Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true }); }
        catch (Exception error) { status.Text = error.Message; }
    }

    void ChooseFolder() {
        using (var dialog = new FolderBrowserDialog()) {
            if (dialog.ShowDialog(this) != DialogResult.OK) return;
            OpenProject(dialog.SelectedPath);
        }
    }

    public void OpenProject(string project) {
        folder = project;
        store = new AnnotationStore(folder, root);
        string error;
        int count = store.Init(out error);
        undoStack.Clear(); redoStack.Clear();
        RefreshImages();
        status.Text = count >= 0
            ? "项目：" + folder + "  图片 " + images.Items.Count + " 张  数据库 " + count + " 条"
            : "图片 " + images.Items.Count + " 张；数据库不可用：" + error;
    }

    void RefreshImages() {
        images.Items.Clear();
        if (folder == null) return;
        var found = new List<string>();
        foreach (var file in Directory.GetFiles(folder)) if (IsImage(file)) found.Add(Path.GetFileName(file));
        string imagesDir = Path.Combine(folder, "images");
        if (Directory.Exists(imagesDir))
            foreach (var file in Directory.GetFiles(imagesDir)) if (IsImage(file)) found.Add("images/" + Path.GetFileName(file));
        found.Sort(StringComparer.OrdinalIgnoreCase);
        foreach (var name in found) images.Items.Add(name);
        if (images.Items.Count > 0) images.SelectedIndex = 0;
    }

    public static int ImportImages(string project, IEnumerable<string> files) {
        string imagesDir = Path.Combine(project, "images");
        Directory.CreateDirectory(imagesDir);
        int copied = 0;
        foreach (var source in files) {
            if (!File.Exists(source) || !IsImage(source)) continue;
            string name = Path.GetFileName(source);
            string target = Path.Combine(imagesDir, name);
            if (String.Equals(Path.GetFullPath(source), Path.GetFullPath(target), StringComparison.OrdinalIgnoreCase)) continue;
            int suffix = 1;
            while (File.Exists(target)) {
                target = Path.Combine(imagesDir, Path.GetFileNameWithoutExtension(name) + "_" + suffix + Path.GetExtension(name));
                suffix++;
            }
            try { File.Copy(source, target); copied++; } catch (Exception) { }
        }
        return copied;
    }

    public bool RunEditorSelfTest(string project, out string detail) {
        detail = "";
        try {
            OpenProject(project);
            if (images.Items.Count == 0) { detail = "no images"; return false; }
            if (picture == null) LoadImage();
            if (picture == null) { detail = "no picture"; return false; }
            instances.Clear(); selectedInstance = -1; selectedPoint = -1;
            AddInstance(33);
            var instance = instances[0];
            instance.Points.Add(new PointF(0.25f, 0.30f));
            instance.Points.Add(new PointF(0.30f, 0.35f));
            SaveImage();
            LoadImage();
            if (instances.Count != 1) { detail = "reload instances=" + instances.Count; return false; }
            var loaded = instances[0];
            if (loaded.Points.Count != 33) { detail = "reload points=" + loaded.Points.Count; return false; }
            if (Math.Abs(loaded.Points[0].X - 0.25f) > 0.01f || Math.Abs(loaded.Points[1].Y - 0.35f) > 0.01f) {
                detail = "reload point=" + loaded.Points[0].X + "," + loaded.Points[1].Y;
                return false;
            }
            int before = instances.Count;
            AddInstance(21);
            bool add = instances.Count == before + 1;
            Undo();
            bool undo = instances.Count == before;
            Redo();
            bool redo = instances.Count == before + 1;
            detail = "add=" + add + " undo=" + undo + " redo=" + redo + " points=" + loaded.Points.Count;
            return add && undo && redo;
        } catch (Exception error) {
            detail = error.Message;
            return false;
        }
    }

    void ImportImages() {
        if (folder == null) { status.Text = "先选择项目文件夹"; return; }
        using (var dialog = new OpenFileDialog { Multiselect = true, Filter = "图片|*.png;*.jpg;*.jpeg;*.bmp;*.tif;*.tiff" }) {
            if (dialog.ShowDialog(this) != DialogResult.OK) return;
            int copied = ImportImages(folder, dialog.FileNames);
            RefreshImages();
            status.Text = "已插入 " + copied + " 张到 images/；共 " + images.Items.Count + " 张";
        }
    }

    void LoadImage() {
        if (folder == null || images.SelectedItem == null) return;
        try {
            if (picture != null) picture.Dispose();
            picture = new Bitmap(ResolveImage(images.SelectedItem.ToString()));
            instances.Clear(); selectedInstance = -1; selectedPoint = -1;
            undoStack.Clear(); redoStack.Clear();
            if (store == null) store = new AnnotationStore(folder, root);
            string error;
            var rows = store.LoadImage(images.SelectedItem.ToString(), out error);
            if (rows != null && rows.Count > 0) {
                foreach (var row in rows) instances.Add(InstanceFromRow(row));
            } else {
                LoadLegacyJson();
            }
            if (instances.Count > 0) selectedInstance = 0;
            FitToWindow();
            UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
            status.Text = images.SelectedItem + " · 实例 " + instances.Count + " 个 · 滚轮缩放 / 左键加点";
        } catch (Exception error) { status.Text = "无法读取图片：" + error.Message; }
    }

    void LoadLegacyJson() {
        string stem = Path.GetFileNameWithoutExtension(images.SelectedItem.ToString());
        string directory = Path.Combine(folder, "annotations");
        if (!Directory.Exists(directory)) return;
        foreach (var kpt in new int[] { 33, 21 }) {
            string path = Path.Combine(directory, stem + "_" + kpt + ".json");
            if (!File.Exists(path)) continue;
            try {
                var data = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(path, Encoding.UTF8));
                object pointsValue;
                if (!data.TryGetValue("points", out pointsValue) || !(pointsValue is System.Collections.IEnumerable) || pointsValue is string) continue;
                var instance = new PoseInstance(kpt);
                foreach (var item in (System.Collections.IEnumerable)pointsValue) {
                    var values = item as System.Collections.IEnumerable;
                    if (values == null) continue;
                    var list = new List<double>(); foreach (var v in values) list.Add(Convert.ToDouble(v));
                    if (list.Count < 3 || list[2] <= 0) instance.Points.Add(new PointF(-1, -1));
                    else instance.Points.Add(new PointF((float)list[0], (float)list[1]));
                }
                instance.Source = "legacy";
                instances.Add(instance);
                return;
            } catch (Exception) { }
        }
    }

    PoseInstance InstanceFromRow(Dictionary<string, object> row) {
        int kpt = 33;
        object value;
        if (row.TryGetValue("kpt", out value)) int.TryParse(Convert.ToString(value), out kpt);
        var instance = new PoseInstance(kpt);
        if (row.TryGetValue("source", out value)) instance.Source = Convert.ToString(value);
        object pointsValue;
        if (row.TryGetValue("points", out pointsValue) && pointsValue is System.Collections.IEnumerable && !(pointsValue is string)) {
            foreach (var item in (System.Collections.IEnumerable)pointsValue) {
                var values = item as System.Collections.IEnumerable;
                if (values == null) continue;
                var list = new List<double>(); foreach (var v in values) list.Add(Convert.ToDouble(v));
                if (list.Count < 3 || list[2] <= 0) instance.Points.Add(new PointF(-1, -1));
                else instance.Points.Add(new PointF((float)list[0], (float)list[1]));
            }
        }
        return instance;
    }

    void AddInstance(int kpt) {
        PushUndo();
        instances.Add(new PoseInstance(kpt));
        selectedInstance = instances.Count - 1;
        selectedPoint = -1;
        UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
        status.Text = "已新建" + (kpt == 33 ? "人体 33 点" : "手部 21 点") + "实例；左键按顺序点选";
    }

    void RemoveInstance() {
        if (selectedInstance < 0 || selectedInstance >= instances.Count) { status.Text = "先选中实例"; return; }
        PushUndo();
        instances.RemoveAt(selectedInstance);
        selectedInstance = Math.Min(instances.Count - 1, selectedInstance);
        selectedPoint = -1;
        UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
    }

    void UpdateInstanceList() {
        updatingList = true;
        instanceList.Items.Clear();
        for (int i = 0; i < instances.Count; i++) {
            var instance = instances[i];
            int visible = 0; foreach (var p in instance.Points) if (p.X >= 0 && p.Y >= 0) visible++;
            instanceList.Items.Add((instance.IsBody ? "人体 " : "手部 ") + (i + 1) + " · " + visible + "/" + instance.Kpt);
        }
        if (selectedInstance >= 0 && selectedInstance < instanceList.Items.Count) instanceList.SelectedIndex = selectedInstance;
        updatingList = false;
    }

    void UpdateInfo() {
        if (selectedInstance < 0 || selectedInstance >= instances.Count) {
            info.Text = "未选中实例";
            return;
        }
        var instance = instances[selectedInstance];
        string point = selectedPoint >= 0 && selectedPoint < instance.Points.Count
            ? "选中点 " + selectedPoint + " (" + instance.Points[selectedPoint].X.ToString("0.000") + ", " + instance.Points[selectedPoint].Y.ToString("0.000") + ")"
            : "未选中点";
        info.Text = "实例 " + (selectedInstance + 1) + " · " + (instance.IsBody ? "人体 33" : "手部 21")
            + "\n点数 " + instance.Points.Count + "/" + instance.Kpt + " · " + point
            + "\n缩放 " + (zoom * 100).ToString("0") + "%";
    }

    string Snapshot() {
        var list = new List<object>();
        for (int i = 0; i < instances.Count; i++) {
            var points = new List<object>();
            foreach (var p in instances[i].Points) points.Add(new object[] { p.X, p.Y });
            list.Add(new Dictionary<string, object> { { "kpt", instances[i].Kpt }, { "source", instances[i].Source }, { "points", points } });
        }
        return json.Serialize(new Dictionary<string, object> { { "selected", selectedInstance }, { "items", list } });
    }

    void PushUndo() {
        undoStack.Push(Snapshot());
        redoStack.Clear();
        if (undoStack.Count > 50) {
            var kept = undoStack.ToArray();
            undoStack.Clear();
            for (int i = 49; i >= 0; i--) undoStack.Push(kept[i]);
        }
    }

    void Undo() {
        if (undoStack.Count == 0) { status.Text = "没有可撤销的操作"; return; }
        redoStack.Push(Snapshot());
        Restore(undoStack.Pop());
    }

    void Redo() {
        if (redoStack.Count == 0) { status.Text = "没有可重做的操作"; return; }
        undoStack.Push(Snapshot());
        Restore(redoStack.Pop());
    }

    void Restore(string state) {
        try {
            var data = json.Deserialize<Dictionary<string, object>>(state);
            var items = data["items"] as System.Collections.IEnumerable;
            instances = new List<PoseInstance>();
            if (items != null) {
                foreach (var item in items) {
                    var row = item as Dictionary<string, object>;
                    if (row == null) continue;
                    int kpt = Convert.ToInt32(row["kpt"]);
                    var instance = new PoseInstance(kpt);
                    instance.Source = Convert.ToString(row["source"]);
                    var points = row["points"] as System.Collections.IEnumerable;
                    if (points != null) {
                        foreach (var point in points) {
                            var values = point as System.Collections.IEnumerable;
                            if (values == null) continue;
                            var list = new List<double>(); foreach (var v in values) list.Add(Convert.ToDouble(v));
                            if (list.Count >= 2) instance.Points.Add(new PointF((float)list[0], (float)list[1]));
                        }
                    }
                    instances.Add(instance);
                }
            }
            selectedInstance = Convert.ToInt32(data["selected"]);
            if (selectedInstance >= instances.Count) selectedInstance = instances.Count - 1;
            selectedPoint = -1;
            UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
        } catch (Exception error) { status.Text = "撤销失败：" + error.Message; }
    }

    void ClearSelectedPoint() {
        if (selectedInstance < 0 || selectedInstance >= instances.Count) return;
        var instance = instances[selectedInstance];
        if (selectedPoint < 0 || selectedPoint >= instance.Points.Count) return;
        PushUndo();
        instance.Points[selectedPoint] = new PointF(-1, -1);
        canvas.Invalidate(); UpdateInstanceList(); UpdateInfo();
        status.Text = "点 " + selectedPoint + " 已设为不可见（Ctrl+Z 可撤销）";
    }

    void Nudge(Keys key, int pixels) {
        if (selectedInstance < 0 || selectedInstance >= instances.Count || picture == null) return;
        var instance = instances[selectedInstance];
        if (selectedPoint < 0 || selectedPoint >= instance.Points.Count) return;
        var point = instance.Points[selectedPoint];
        if (point.X < 0 || point.Y < 0) return;
        PushUndo();
        float dx = 0, dy = 0;
        if (key == Keys.Left) dx = -pixels; else if (key == Keys.Right) dx = pixels;
        else if (key == Keys.Up) dy = -pixels; else if (key == Keys.Down) dy = pixels;
        instance.Points[selectedPoint] = new PointF(
            Math.Max(0, Math.Min(1, point.X + dx / Math.Max(1f, picture.Width * zoom))),
            Math.Max(0, Math.Min(1, point.Y + dy / Math.Max(1f, picture.Height * zoom))));
        canvas.Invalidate(); UpdateInfo();
    }

    void FitToWindow() {
        if (picture == null || canvas.Width < 10 || canvas.Height < 10) return;
        zoom = Math.Min((float)canvas.Width / picture.Width, (float)canvas.Height / picture.Height) * 0.98f;
        zoom = Math.Max(0.1f, Math.Min(8f, zoom));
        offsetX = (canvas.Width - picture.Width * zoom) / 2f;
        offsetY = (canvas.Height - picture.Height * zoom) / 2f;
        canvas.Invalidate(); UpdateInfo();
    }

    PointF ToImage(Point screen) {
        return new PointF((screen.X - offsetX) / zoom, (screen.Y - offsetY) / zoom);
    }

    PointF ToScreen(PointF point) {
        return new PointF(offsetX + point.X * picture.Width * zoom, offsetY + point.Y * picture.Height * zoom);
    }

    int HitTest(Point screen, out int instanceIndex) {
        instanceIndex = -1;
        int best = -1; double bestDistance = 10;
        for (int i = 0; i < instances.Count; i++) {
            var instance = instances[i];
            for (int p = 0; p < instance.Points.Count; p++) {
                var point = instance.Points[p];
                if (point.X < 0 || point.Y < 0) continue;
                var screenPoint = ToScreen(point);
                double distance = Math.Sqrt((screenPoint.X - screen.X) * (screenPoint.X - screen.X)
                    + (screenPoint.Y - screen.Y) * (screenPoint.Y - screen.Y));
                if (distance <= bestDistance) { bestDistance = distance; best = p; instanceIndex = i; }
            }
        }
        return best;
    }

    void CanvasMouseDown(MouseEventArgs e) {
        canvas.Focus();
        if (picture == null) return;
        if (e.Button == MouseButtons.Middle || (spaceDown && e.Button == MouseButtons.Left)) {
            panning = true; lastMouse = e.Location; Cursor = Cursors.SizeAll; return;
        }
        int hitInstance;
        int hit = HitTest(e.Location, out hitInstance);
        if (e.Button == MouseButtons.Right) {
            if (hit >= 0) {
                PushUndo();
                instances[hitInstance].Points[hit] = new PointF(-1, -1);
                selectedInstance = hitInstance; selectedPoint = hit;
                UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
                status.Text = "点 " + hit + " 已设为不可见";
            }
            return;
        }
        if (e.Button != MouseButtons.Left) return;
        if (hit >= 0) {
            selectedInstance = hitInstance; selectedPoint = hit;
            PushUndo(); dragging = true; lastMouse = e.Location;
            UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
            return;
        }
        if (selectedInstance < 0 || selectedInstance >= instances.Count) { status.Text = "先新建或选中一个实例"; return; }
        var instance = instances[selectedInstance];
        if (instance.Points.Count >= instance.Kpt) { status.Text = "该实例已满 " + instance.Kpt + " 点；可拖动或右键设为不可见"; return; }
        var imagePoint = ToImage(e.Location);
        if (imagePoint.X < 0 || imagePoint.Y < 0 || imagePoint.X > picture.Width || imagePoint.Y > picture.Height) return;
        PushUndo();
        instance.Points.Add(new PointF(imagePoint.X / picture.Width, imagePoint.Y / picture.Height));
        selectedPoint = instance.Points.Count - 1;
        dragging = true; lastMouse = e.Location;
        UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
        status.Text = "已加点 " + selectedPoint + "；继续点选，或保存";
    }

    void CanvasMouseMove(MouseEventArgs e) {
        if (panning) {
            offsetX += e.X - lastMouse.X; offsetY += e.Y - lastMouse.Y;
            lastMouse = e.Location; canvas.Invalidate(); return;
        }
        if (!dragging || picture == null || selectedInstance < 0 || selectedInstance >= instances.Count) return;
        var instance = instances[selectedInstance];
        if (selectedPoint < 0 || selectedPoint >= instance.Points.Count) return;
        var imagePoint = ToImage(e.Location);
        instance.Points[selectedPoint] = new PointF(
            Math.Max(0, Math.Min(1, imagePoint.X / picture.Width)),
            Math.Max(0, Math.Min(1, imagePoint.Y / picture.Height)));
        canvas.Invalidate(); UpdateInfo();
    }

    void CanvasWheel(MouseEventArgs e) {
        if (picture == null) return;
        float oldZoom = zoom;
        float factor = e.Delta > 0 ? 1.15f : 1 / 1.15f;
        zoom = Math.Max(0.1f, Math.Min(8f, zoom * factor));
        var imagePoint = ToImage(e.Location);
        offsetX = e.X - imagePoint.X * zoom;
        offsetY = e.Y - imagePoint.Y * zoom;
        canvas.Invalidate(); UpdateInfo();
    }

    void PaintCanvas(Graphics g) {
        g.Clear(Color.Black);
        if (picture == null) {
            using (var font = new Font("Microsoft YaHei UI", 12))
            using (var brush = new SolidBrush(Color.FromArgb(120, 150, 170)))
                g.DrawString("选择项目文件夹，插入图片后开始标注", font, brush, 24, 24);
            return;
        }
        g.InterpolationMode = InterpolationMode.HighQualityBilinear;
        g.DrawImage(picture, new RectangleF(offsetX, offsetY, picture.Width * zoom, picture.Height * zoom));
        for (int i = 0; i < instances.Count; i++) {
            var instance = instances[i];
            var color = Palette[i % Palette.Length];
            bool current = i == selectedInstance;
            using (var pen = new Pen(color, current ? 2.4f : 1.4f)) {
                if (instance.IsBody) {
                    for (int e = 0; e < BodyEdges.GetLength(0); e++) {
                        int a = BodyEdges[e, 0], b = BodyEdges[e, 1];
                        if (a >= instance.Points.Count || b >= instance.Points.Count) continue;
                        if (!IsVisiblePoint(instance.Points[a]) || !IsVisiblePoint(instance.Points[b])) continue;
                        var pa = ToScreen(instance.Points[a]); var pb = ToScreen(instance.Points[b]);
                        g.DrawLine(pen, pa, pb);
                    }
                } else {
                    foreach (var chain in HandChains)
                        for (int c = 0; c + 1 < chain.Length; c++) {
                            int a = chain[c], b = chain[c + 1];
                            if (a >= instance.Points.Count || b >= instance.Points.Count) continue;
                            if (!IsVisiblePoint(instance.Points[a]) || !IsVisiblePoint(instance.Points[b])) continue;
                            g.DrawLine(pen, ToScreen(instance.Points[a]), ToScreen(instance.Points[b]));
                        }
                }
            }
            using (var brush = new SolidBrush(color))
            using (var font = new Font("Consolas", 8f))
            for (int p = 0; p < instance.Points.Count; p++) {
                if (!IsVisiblePoint(instance.Points[p])) continue;
                var screen = ToScreen(instance.Points[p]);
                float radius = current ? 4f : 3f;
                g.FillEllipse(brush, screen.X - radius, screen.Y - radius, radius * 2, radius * 2);
                if (current) g.DrawString(p.ToString(), font, brush, screen.X + 5, screen.Y - 7);
            }
            if (current && selectedPoint >= 0 && selectedPoint < instance.Points.Count && IsVisiblePoint(instance.Points[selectedPoint])) {
                var screen = ToScreen(instance.Points[selectedPoint]);
                using (var ring = new Pen(Color.FromArgb(255, 230, 90), 2f))
                    g.DrawEllipse(ring, screen.X - 8, screen.Y - 8, 16, 16);
            }
        }
    }

    static bool IsVisiblePoint(PointF point) { return point.X >= 0 && point.Y >= 0; }

    void Prefill() {
        if (picture == null || folder == null) { status.Text = "先选择图片"; return; }
        string image = ResolveImage(images.SelectedItem.ToString());
        // MediaPipe's body detector is video-mode only: on a still IR frame it
        // found nobody in 12 of 12 measured frames, which is why the button
        // looked dead. RTMW whole-body detected all six head-visible frames and
        // placed the face on the face, so it runs first and MediaPipe is kept
        // as the fallback for people RTMW misses.
        string[] backends = { "rtmw", "mediapipe" };
        var found = new List<PoseInstance>();
        string lastError = "";
        foreach (string backend in backends) {
            status.Text = "AI 预标注中（" + backend + "）…";
            Application.DoEvents();
            Dictionary<string, object> data;
            string error;
            if (!RunPrelabel(image, backend, out data, out error)) { lastError = error; continue; }
            found = PrelabelInstances(data);
            if (found.Count > 0) { lastError = ""; break; }
        }
        if (found.Count == 0) {
            status.Text = "AI 未检测到人体或手部，可手工新建实例" + (lastError.Length > 0 ? "（" + lastError + "）" : "");
            return;
        }
        if (instances.Count > 0 && MessageBox.Show(this, "将用 AI 结果替换当前 " + instances.Count + " 个实例，继续？", "AI 预标注",
                MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
        PushUndo();
        instances = found; selectedInstance = 0; selectedPoint = -1;
        UpdateInstanceList(); UpdateInfo(); canvas.Invalidate();
        status.Text = "AI 预标注完成：" + found.Count + " 个实例，请人工核对后保存";
    }
    bool RunPrelabel(string image, string backend, out Dictionary<string, object> data, out string error) {
        data = null; error = "";
        string tmp = Path.Combine(Path.GetTempPath(), "taihe_prefill_" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(tmp);
        string viewer = Path.Combine(root, "app", "ms01_detail_viewer_v4.py");
        string python = Path.Combine(root, "runtime", "python.exe");
        if (!File.Exists(viewer) || !File.Exists(python)) { error = "找不到后端程序（files/app）"; return false; }
        try {
            var start = new ProcessStartInfo(python, "-u \"" + viewer + "\" --image \"" + image + "\" --headless --rotate 0 --hand-backend rtmpose --hand-budget 2 --pose-backend " + backend + " --pose-conf 0.4 --pose-tracking 0.3 --hand-hits 1 --raw-preview --output-dir \"" + tmp + "\"") {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true, WorkingDirectory = root
            };
            try { start.EnvironmentVariables["PYTHONPATH"] = String.Join(";", new string[] {
                Path.Combine(root, "app"), Path.Combine(root, "app", "pose-win-deps"),
                Path.Combine(root, "app", "hand21-deps"), Path.Combine(root, "app", "thview_station") }); } catch (ArgumentException) { }
            try { start.EnvironmentVariables["MS01_EXECUTION_PROVIDER"] = "cpu-test"; } catch (ArgumentException) { }
            using (var process = Process.Start(start)) {
                var stdout = process.StandardOutput.ReadToEndAsync();
                var stderr = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(180000)) { try { process.Kill(); } catch (Exception) { } error = backend + " 超时（180 秒）"; return false; }
                string drained = stdout.Result + stderr.Result;
            }
            string keypoints = Path.Combine(tmp, "latest_keypoints.json");
            if (!File.Exists(keypoints)) { error = backend + " 无结果"; return false; }
            data = json.Deserialize<Dictionary<string, object>>(File.ReadAllText(keypoints, Encoding.UTF8));
            return data != null;
        } catch (Exception failure) { error = backend + " 失败：" + failure.Message; return false; }
        finally { try { Directory.Delete(tmp, true); } catch (Exception) { } }
    }
    static List<PoseInstance> PrelabelInstances(Dictionary<string, object> data) {
        var found = new List<PoseInstance>();
        if (data == null) return found;
        try {
            var people = data.ContainsKey("people") ? data["people"] as System.Collections.IEnumerable : null;
            foreach (var item in people ?? new object[0]) {
                var person = item as Dictionary<string, object>; if (person == null) continue;
                var pose = person.ContainsKey("pose33_model") ? person["pose33_model"] as System.Collections.IEnumerable : null;
                if (pose == null) continue;
                var instance = new PoseInstance(33) { Source = "ai" };
                foreach (var point in pose) {
                    var values = point as System.Collections.IEnumerable;
                    var array = new List<double>(); if (values != null) foreach (var v in values) array.Add(Convert.ToDouble(v));
                    // RTMW clips its own scores to 1.0, so visibility alone keeps
                    // points that lie outside the frame (a head at the edge).
                    bool inside = array.Count > 1 && array[0] >= 0 && array[0] <= 1 && array[1] >= 0 && array[1] <= 1;
                    if (array.Count > 3 && array[3] >= .5 && inside) instance.Points.Add(new PointF((float)array[0], (float)array[1]));
                    else instance.Points.Add(new PointF(-1, -1));
                }
                if (instance.Points.Count == 33) found.Add(instance);
            }
            var hands = data.ContainsKey("hands21") ? data["hands21"] as System.Collections.IEnumerable : null;
            foreach (var item in hands ?? new object[0]) {
                var hand = item as Dictionary<string, object>; if (hand == null) continue;
                var points = hand.ContainsKey("points") ? hand["points"] as System.Collections.IEnumerable : null;
                if (points == null) continue;
                var instance = new PoseInstance(21) { Source = "ai" };
                foreach (var point in points) {
                    var values = point as System.Collections.IEnumerable;
                    var array = new List<double>(); if (values != null) foreach (var v in values) array.Add(Convert.ToDouble(v));
                    if (array.Count >= 2) instance.Points.Add(new PointF((float)array[0], (float)array[1]));
                }
                if (instance.Points.Count == 21) found.Add(instance);
            }
        } catch (Exception) { return new List<PoseInstance>(); }
        return found;
    }
    public List<PoseInstance> PrelabelFromText(string keypointsJson) {
        try { return PrelabelInstances(json.Deserialize<Dictionary<string, object>>(keypointsJson)); }
        catch (Exception) { return new List<PoseInstance>(); }
    }

    List<object[]> SavePoints(PoseInstance instance, out int visible) {
        var points = new List<object[]>();
        visible = 0;
        for (int i = 0; i < instance.Kpt; i++) {
            if (i < instance.Points.Count && IsVisiblePoint(instance.Points[i])) {
                var point = instance.Points[i];
                points.Add(new object[] { Math.Round(point.X, 5), Math.Round(point.Y, 5), 2 });
                visible++;
            } else points.Add(new object[] { 0, 0, 0 });
        }
        return points;
    }

    void SaveImage() {
        if (folder == null || images.SelectedItem == null || picture == null) { status.Text = "先选择图片"; return; }
        if (instances.Count == 0) { status.Text = "还没有实例；先新建人体/手部或 AI 预标注"; return; }
        var rows = new List<Dictionary<string, object>>();
        int totalVisible = 0;
        for (int i = 0; i < instances.Count; i++) {
            int visible;
            var points = SavePoints(instances[i], out visible);
            totalVisible += visible;
            rows.Add(new Dictionary<string, object> { { "kpt", instances[i].Kpt }, { "instance", i },
                { "points", points }, { "source", instances[i].Source } });
        }
        if (totalVisible == 0) { status.Text = "没有可见关键点，未保存"; return; }
        string imageName = images.SelectedItem.ToString();
        string error;
        if (store == null) store = new AnnotationStore(folder, root);
        int count = store.ReplaceImage(imageName, rows, out error);
        Directory.CreateDirectory(Path.Combine(folder, "annotations"));
        string stem = Path.GetFileNameWithoutExtension(imageName);
        var export = new Dictionary<string, object> { { "image", imageName }, { "instances", rows } };
        File.WriteAllText(Path.Combine(folder, "annotations", stem + ".json"),
            json.Serialize(export), new UTF8Encoding(false));
        status.Text = count >= 0
            ? "已保存 " + rows.Count + " 个实例（可见点 " + totalVisible + "）到数据库 " + count + " 条"
            : "JSON 已保存；数据库失败：" + error;
    }

    void ShowDatabaseSummary() {
        if (folder == null) { status.Text = "先选择项目文件夹"; return; }
        if (store == null) store = new AnnotationStore(folder, root);
        string error;
        var stats = store.Stats(out error);
        if (stats == null) { MessageBox.Show("数据库不可用：" + error, "标注数据库"); return; }
        MessageBox.Show("项目：" + folder + "\n数据库：" + store.Database
            + "\n\n标注实例：" + Convert.ToString(stats["total"]) + "（图片 " + Convert.ToString(stats["images"]) + " 张）"
            + "\n人体 33 点：" + Convert.ToString(stats["body"])
            + "\n手部 21 点：" + Convert.ToString(stats["hand"])
            + "\n\n图片目录：images\\\nJSON 副本：annotations\\", "标注数据库");
    }

    void DoExport() {
        if (folder == null) { status.Text = "先选择项目文件夹"; return; }
        string[] codes = { "yolo", "coco", "labelstudio", "voc" };
        string code = codes[Math.Max(0, Math.Min(codes.Length - 1, format.SelectedIndex))];
        double ratio = (double)split.Value / 100.0;
        List<Dictionary<string, object>> records = null;
        if (store == null) store = new AnnotationStore(folder, root);
        string error;
        var all = store.LoadAll(out error);
        if (all != null && all.Count > 0) records = all;
        var result = ExportCore(folder, records, code, ratio);
        if (Convert.ToInt32(result["count"]) == 0) { status.Text = Convert.ToString(result["error"]); return; }
        string output = Convert.ToString(result["output"]);
        status.Text = "已导出 " + Convert.ToString(result["count"]) + " 个实例到 " + output;
        MessageBox.Show("已导出 " + Convert.ToString(result["count"]) + " 个实例（图片 " + Convert.ToString(result["images"])
            + " 张，格式 " + code + "）：\n" + output
            + (result.ContainsKey("datasets") ? "\n\n" + Convert.ToString(result["datasets"]) : "")
            + "\n\n训练示例：yolo pose train data=data.yaml model=yolo26n-pose.pt epochs=150 imgsz=640", "导出");
    }

    public static List<PointF> PointsFromKeypoints(Dictionary<string, object> data, int kindIndex) {
        var result = new List<PointF>();
        if (kindIndex == 0) {
            var people = data.ContainsKey("people") ? data["people"] as System.Collections.IEnumerable : null;
            foreach (var item in people ?? new object[0]) {
                var person = item as Dictionary<string, object>; if (person == null) continue;
                var pose = person.ContainsKey("pose33_model") ? person["pose33_model"] as System.Collections.IEnumerable : null;
                if (pose == null) continue;
                foreach (var point in pose) {
                    var values = point as System.Collections.IEnumerable;
                    if (values == null) { result.Add(new PointF(-1, -1)); continue; }
                    var array = new List<double>(); foreach (var v in values) array.Add(Convert.ToDouble(v));
                    if (array.Count > 3 && array[3] >= .5) result.Add(new PointF((float)array[0], (float)array[1]));
                    else result.Add(new PointF(-1, -1));
                }
                break;
            }
        } else {
            var hands = data.ContainsKey("hands21") ? data["hands21"] as System.Collections.IEnumerable : null;
            foreach (var item in hands ?? new object[0]) {
                var hand = item as Dictionary<string, object>; if (hand == null) continue;
                var points = hand.ContainsKey("points") ? hand["points"] as System.Collections.IEnumerable : null;
                if (points == null) continue;
                foreach (var point in points) {
                    var values = point as System.Collections.IEnumerable; if (values == null) continue;
                    var array = new List<double>(); foreach (var v in values) array.Add(Convert.ToDouble(v));
                    if (array.Count >= 2) result.Add(new PointF((float)array[0], (float)array[1]));
                }
                break;
            }
        }
        return result;
    }

    // --- export ---------------------------------------------------------
    public static Dictionary<string, object> ExportCore(string folder, List<Dictionary<string, object>> records = null,
                                                        string format = "yolo", double trainRatio = 0.8) {
        var result = new Dictionary<string, object> { { "count", 0 }, { "skipped", 0 }, { "output", null },
            { "error", null }, { "images", 0 }, { "datasets", "" } };
        var items = new List<Dictionary<string, object>>();
        int preSkipped = 0;
        if (records == null) {
            string annotationDir = Path.Combine(folder, "annotations");
            var files = Directory.Exists(annotationDir) ? Directory.GetFiles(annotationDir, "*.json") : new string[0];
            if (files.Length == 0) { result["error"] = "还没有已保存的标注"; return result; }
            var reader = new JavaScriptSerializer();
            foreach (var file in files) {
                try {
                    var data = reader.Deserialize<Dictionary<string, object>>(File.ReadAllText(file, Encoding.UTF8));
                    var instances = data.ContainsKey("instances") ? data["instances"] as System.Collections.IEnumerable : null;
                    if (instances != null) {
                        int index = 0;
                        foreach (var item in instances) {
                            var row = item as Dictionary<string, object>; if (row == null) continue;
                            row["image"] = data.ContainsKey("image") ? data["image"] : Path.GetFileName(file);
                            if (!row.ContainsKey("instance")) row["instance"] = index;
                            index++;
                            items.Add(row);
                        }
                    } else if (data.ContainsKey("points")) {
                        data["image"] = data.ContainsKey("image") ? data["image"] : Path.GetFileName(file);
                        if (!data.ContainsKey("instance")) data["instance"] = 0;
                        items.Add(data);
                    }
                } catch (Exception) { preSkipped++; }
            }
        } else items.AddRange(records);
        if (items.Count == 0) { result["error"] = "数据库与 JSON 都没有可导出的标注"; return result; }

        var byImage = new List<string>();
        var imageRows = new Dictionary<string, List<Dictionary<string, object>>>();
        foreach (var row in items) {
            string image = row.ContainsKey("image") ? Convert.ToString(row["image"]) : null;
            if (String.IsNullOrEmpty(image)) continue;
            if (!imageRows.ContainsKey(image)) { imageRows[image] = new List<Dictionary<string, object>>(); byImage.Add(image); }
            imageRows[image].Add(row);
        }
        byImage.Sort(StringComparer.OrdinalIgnoreCase);
        string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss");
        string output = Path.Combine(folder, "dataset_" + stamp + "_" + format);
        Directory.CreateDirectory(output);
        int trainCount = (int)Math.Round(byImage.Count * Math.Max(0.5, Math.Min(1.0, trainRatio)));
        if (trainCount < 1) trainCount = 1;
        if (trainCount > byImage.Count) trainCount = byImage.Count;
        if (trainCount == byImage.Count && byImage.Count > 1 && trainRatio < 0.999) trainCount = byImage.Count - 1;

        int exported = 0, skipped = preSkipped, imageCount = 0;
        var datasets = new List<string>();
        try {
            if (format == "yolo") {
                var kpts = new List<int>();
                foreach (var row in items) { int k = RowKpt(row); if (k > 0 && !kpts.Contains(k)) kpts.Add(k); }
                kpts.Sort();
                foreach (int kpt in kpts) {
                    string root = kpts.Count == 1 ? output : Path.Combine(output, kpt == 33 ? "body33" : "hand21");
                    Directory.CreateDirectory(Path.Combine(root, "images", "train"));
                    Directory.CreateDirectory(Path.Combine(root, "images", "val"));
                    Directory.CreateDirectory(Path.Combine(root, "labels", "train"));
                    Directory.CreateDirectory(Path.Combine(root, "labels", "val"));
                    for (int index = 0; index < byImage.Count; index++) {
                        string image = byImage[index];
                        string split = index < trainCount ? "train" : "val";
                        var lines = new List<string>();
                        foreach (var row in imageRows[image]) {
                            if (RowKpt(row) != kpt) continue;
                            bool valid;
                            string line = YoloLine(row, kpt, out valid);
                            if (valid) lines.Add(line);
                        }
                        if (lines.Count == 0) continue;
                        string source = ResolveImagePath(folder, image);
                        if (source == null) { skipped++; continue; }
                        string stem = SafeStem(image, folder, "images");
                        try {
                            File.Copy(source, Path.Combine(root, "images", split, stem + Path.GetExtension(source)), true);
                            File.WriteAllText(Path.Combine(root, "labels", split, stem + ".txt"), string.Join("\n", lines.ToArray()),
                                new UTF8Encoding(false));
                            exported += lines.Count; imageCount++;
                        } catch (Exception) { skipped++; }
                    }
                    string yaml = "path: " + root.Replace("\\", "/") + "\ntrain: images/train\nval: images/val\n"
                        + "kpt_shape: [" + kpt + ", 3]\nflip_idx: []\nnames:\n  0: " + (kpt == 33 ? "person" : "hand") + "\n";
                    File.WriteAllText(Path.Combine(root, "data.yaml"), yaml, new UTF8Encoding(false));
                    datasets.Add(root);
                }
                result["datasets"] = string.Join("\n", datasets.ToArray());
            } else if (format == "coco") {
                var imagesJson = new List<object>();
                var annotationsJson = new List<object>();
                Directory.CreateDirectory(Path.Combine(output, "images"));
                int imageId = 0, annotationId = 0;
                for (int index = 0; index < byImage.Count; index++) {
                    string image = byImage[index];
                    string source = ResolveImagePath(folder, image);
                    if (source == null) continue;
                    int width, height;
                    using (var bitmap = new Bitmap(source)) { width = bitmap.Width; height = bitmap.Height; }
                    imageId++;
                    string stem = SafeStem(image, folder, "images");
                    File.Copy(source, Path.Combine(output, "images", stem + Path.GetExtension(source)), true);
                    imagesJson.Add(new Dictionary<string, object> { { "id", imageId }, { "file_name", "images/" + stem + Path.GetExtension(source) },
                        { "width", width }, { "height", height } });
                    foreach (var row in imageRows[image]) {
                        int kpt = RowKpt(row); if (kpt == 0) continue;
                        var keypoints = new List<object>(); float minX = 1, minY = 1, maxX = 0, maxY = 0; int validPoints = 0;
                        foreach (var point in PointsOf(row)) {
                            if (point.Count < 3) continue;
                            keypoints.Add(Math.Round(point[0] * width, 2)); keypoints.Add(Math.Round(point[1] * height, 2)); keypoints.Add((int)point[2]);
                            if (point[2] > 0) { minX = Math.Min(minX, (float)point[0]); minY = Math.Min(minY, (float)point[1]); maxX = Math.Max(maxX, (float)point[0]); maxY = Math.Max(maxY, (float)point[1]); validPoints++; }
                        }
                        if (keypoints.Count != kpt * 3 || validPoints == 0) { skipped++; continue; }
                        annotationId++;
                        annotationsJson.Add(new Dictionary<string, object> {
                            { "id", annotationId }, { "image_id", imageId }, { "category_id", kpt == 33 ? 1 : 2 },
                            { "keypoints", keypoints }, { "num_keypoints", validPoints },
                            { "bbox", new object[] { Math.Round(minX * width, 2), Math.Round(minY * height, 2),
                                Math.Round((maxX - minX) * width, 2), Math.Round((maxY - minY) * height, 2) } },
                            { "iscrowd", 0 } });
                        exported++;
                    }
                    imageCount++;
                }
                var coco = new Dictionary<string, object> {
                    { "images", imagesJson }, { "annotations", annotationsJson },
                    { "categories", new object[] {
                        new Dictionary<string, object> { { "id", 1 }, { "name", "person" }, { "keypoints", KeypointNames(33) }, { "skeleton", new object[0] } },
                        new Dictionary<string, object> { { "id", 2 }, { "name", "hand" }, { "keypoints", KeypointNames(21) }, { "skeleton", new object[0] } } } } };
                File.WriteAllText(Path.Combine(output, "annotations.json"), jsonSerialize(coco), new UTF8Encoding(false));
            } else if (format == "labelstudio") {
                var tasks = new List<object>();
                Directory.CreateDirectory(Path.Combine(output, "images"));
                int taskId = 0;
                for (int index = 0; index < byImage.Count; index++) {
                    string image = byImage[index];
                    string source = ResolveImagePath(folder, image);
                    if (source == null) { skipped++; continue; }
                    string stem = SafeStem(image, folder, "images");
                    File.Copy(source, Path.Combine(output, "images", stem + Path.GetExtension(source)), true);
                    var results = new List<object>();
                    foreach (var row in imageRows[image]) {
                        int kpt = RowKpt(row); if (kpt == 0) continue;
                        var points = PointsOf(row);
                        if (points.Count != kpt) { skipped++; continue; }
                        for (int p = 0; p < points.Count; p++) {
                            if (points[p].Count < 3 || points[p][2] <= 0) continue;
                            results.Add(new Dictionary<string, object> {
                                { "from_name", "keypoint" }, { "to_name", "image" }, { "type", "keypoint" },
                                { "value", new Dictionary<string, object> {
                                    { "x", Math.Round(points[p][0] * 100, 3) }, { "y", Math.Round(points[p][1] * 100, 3) },
                                    { "width", 0.5 }, { "height", 0.5 },
                                    { "keypointlabels", new object[] { kpt == 33 ? "person" : "hand" } } } } });
                        }
                        exported++;
                    }
                    taskId++;
                    tasks.Add(new Dictionary<string, object> {
                        { "id", taskId }, { "data", new Dictionary<string, object> { { "image", "images/" + stem + Path.GetExtension(source) } } },
                        { "annotations", new object[] { new Dictionary<string, object> { { "result", results } } } } });
                    imageCount++;
                }
                File.WriteAllText(Path.Combine(output, "tasks.json"), jsonSerialize(tasks), new UTF8Encoding(false));
            } else if (format == "voc") {
                string annotationsDir = Path.Combine(output, "Annotations");
                string imagesDir = Path.Combine(output, "JPEGImages");
                Directory.CreateDirectory(annotationsDir); Directory.CreateDirectory(imagesDir);
                for (int index = 0; index < byImage.Count; index++) {
                    string image = byImage[index];
                    string source = ResolveImagePath(folder, image);
                    if (source == null) { skipped++; continue; }
                    string stem = SafeStem(image, folder, "images");
                    File.Copy(source, Path.Combine(imagesDir, stem + Path.GetExtension(source)), true);
                    int width, height;
                    using (var bitmap = new Bitmap(source)) { width = bitmap.Width; height = bitmap.Height; }
                    var xml = new StringBuilder();
                    xml.Append("<annotation><filename>").Append(stem).Append(Path.GetExtension(source)).Append("</filename>");
                    xml.Append("<size><width>").Append(width).Append("</width><height>").Append(height).Append("</height><depth>3</depth></size>");
                    foreach (var row in imageRows[image]) {
                        int kpt = RowKpt(row); if (kpt == 0) continue;
                        float minX = 1, minY = 1, maxX = 0, maxY = 0; bool valid = false;
                        foreach (var point in PointsOf(row)) {
                            if (point.Count < 3 || point[2] <= 0) continue;
                            minX = Math.Min(minX, (float)point[0]); minY = Math.Min(minY, (float)point[1]);
                            maxX = Math.Max(maxX, (float)point[0]); maxY = Math.Max(maxY, (float)point[1]); valid = true;
                        }
                        if (!valid) continue;
                        xml.Append("<object><name>").Append(kpt == 33 ? "person" : "hand").Append("</name>");
                        xml.Append("<bndbox><xmin>").Append((int)(minX * width)).Append("</xmin><ymin>").Append((int)(minY * height)).Append("</ymin>");
                        xml.Append("<xmax>").Append((int)(maxX * width)).Append("</xmax><ymax>").Append((int)(maxY * height)).Append("</ymax></bndbox></object>");
                        exported++;
                    }
                    xml.Append("</annotation>");
                    File.WriteAllText(Path.Combine(annotationsDir, stem + ".xml"), xml.ToString(), new UTF8Encoding(false));
                    imageCount++;
                }
            } else { result["error"] = "不支持的导出格式：" + format; return result; }
        } catch (Exception error) {
            result["error"] = "导出失败：" + error.Message;
            return result;
        }
        result["count"] = exported; result["skipped"] = skipped; result["output"] = output;
        result["images"] = imageCount; result["format"] = format;
        if (exported == 0) result["error"] = "没有可导出的完整实例：每个实例需完整 33/21 点（不可见点写 0）";
        return result;
    }

    static string jsonSerialize(object value) { return new JavaScriptSerializer().Serialize(value); }

    static string SafeStem(string image, string folder, string imagesFolder) {
        string name = Path.GetFileNameWithoutExtension(image);
        string folderName = Path.GetFileName(Path.GetDirectoryName(image));
        if (!String.IsNullOrEmpty(folderName) && !folderName.Equals(imagesFolder, StringComparison.OrdinalIgnoreCase)) name = folderName + "_" + name;
        foreach (char c in Path.GetInvalidFileNameChars()) name = name.Replace(c, '_');
        return name.Replace('/', '_').Replace('\\', '_');
    }

    static string ResolveImagePath(string folder, string image) {
        string direct = Path.Combine(folder, image);
        if (File.Exists(direct)) return direct;
        string nested = Path.Combine(folder, "images", image);
        return File.Exists(nested) ? nested : null;
    }

    static int RowKpt(Dictionary<string, object> row) {
        object value;
        if (row.TryGetValue("kpt", out value)) { int k; if (int.TryParse(Convert.ToString(value), out k)) return k; }
        if (row.TryGetValue("kpt_shape", out value) && value is System.Collections.IEnumerable && !(value is string))
            foreach (var item in (System.Collections.IEnumerable)value) return Convert.ToInt32(item);
        return 0;
    }

    static List<List<double>> PointsOf(Dictionary<string, object> row) {
        var points = new List<List<double>>();
        object value;
        if (!row.TryGetValue("points", out value) || !(value is System.Collections.IEnumerable) || value is string) return points;
        foreach (var item in (System.Collections.IEnumerable)value) {
            var values = item as System.Collections.IEnumerable;
            if (values == null) continue;
            var array = new List<double>(); foreach (var v in values) array.Add(Convert.ToDouble(v));
            points.Add(array);
        }
        return points;
    }

    static string YoloLine(Dictionary<string, object> row, int kpt, out bool valid) {
        valid = false;
        var points = PointsOf(row);
        if (points.Count != kpt) return "";
        float minX = 1, minY = 1, maxX = 0, maxY = 0;
        var coords = new List<string>();
        int visible = 0;
        foreach (var point in points) {
            if (point.Count < 3) return "";
            if (point[2] > 0) {
                minX = Math.Min(minX, (float)point[0]); minY = Math.Min(minY, (float)point[1]);
                maxX = Math.Max(maxX, (float)point[0]); maxY = Math.Max(maxY, (float)point[1]); visible++;
            }
            coords.Add(point[0].ToString("0.00000")); coords.Add(point[1].ToString("0.00000")); coords.Add(((int)point[2]).ToString());
        }
        if (visible == 0 || maxX <= minX || maxY <= minY) return "";
        valid = true;
        return string.Format("{0} {1:0.00000} {2:0.00000} {3:0.00000} {4:0.00000} {5}",
            0, (minX + maxX) / 2, (minY + maxY) / 2, maxX - minX, maxY - minY, string.Join(" ", coords.ToArray()));
    }

    static object[] KeypointNames(int count) {
        var names = new object[count];
        for (int i = 0; i < count; i++) names[i] = "kp" + i;
        return names;
    }
}
