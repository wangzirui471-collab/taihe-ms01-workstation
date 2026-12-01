using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

// A normal, inspectable self-extracting application launcher. No driver install,
// network connection, administrative elevation, or system configuration changes.
internal static class MS01SingleFile
{
    private static void Trace(string message)
    {
        try
        {
            string destination = Environment.GetEnvironmentVariable("MS01_LAUNCHER_LOG");
            if (String.IsNullOrEmpty(destination)) destination = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MS01PosePreview", "launcher_startup.log");
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(destination)));
            File.AppendAllText(destination, DateTime.Now.ToString("s") + " " + message + Environment.NewLine, new UTF8Encoding(false));
        }
        catch { }
    }
    private static string Hex(byte[] bytes) { return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant(); }
    private static Stream Payload() { return Assembly.GetExecutingAssembly().GetManifestResourceStream("MS01.Payload.zip"); }
    private static string SelectCache(string digest)
    {
        string[] roots = new string[] {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MS01PosePreview"),
            Path.Combine(Path.GetTempPath(), "MS01PosePreview"),
            Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), "MS01_Runtime") };
        foreach (string root in roots)
        {
            string candidate = Path.Combine(root, digest.Substring(0,16));
            try
            {
                Directory.CreateDirectory(candidate);
                string probe = Path.Combine(candidate, "write-test-" + Guid.NewGuid().ToString("N"));
                using (FileStream stream = File.Create(probe)) { stream.WriteByte(1); }
                File.Delete(probe); return candidate;
            }
            catch (Exception error) { Trace("CACHE_UNAVAILABLE " + candidate + " " + error.Message); }
        }
        throw new IOException("找不到可写运行目录。请把 EXE 放到可写文件夹后重试。");
    }
    private static string Quote(string argument) { return "\"" + argument.Replace("\"", "\\\"") + "\""; }
    [STAThread]
    private static int Main(string[] args)
    {
        string logPath = null;
        try
        {
            AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
            Trace("START localAppData=" + Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));
            string digest;
            using (Stream payload = Payload())
            using (SHA256 sha = SHA256.Create()) { digest = Hex(sha.ComputeHash(payload)); }
            string cache = SelectCache(digest);
            string app = Path.Combine(cache, "MS01_Windows_Portable");
            string marker = Path.Combine(cache, "payload.sha256");
            Trace("CACHE " + cache);
            using (Mutex gate = new Mutex(false, "Local\\MS01.Extract." + digest.Substring(0, 16)))
            {
                bool acquired = false;
                try
                {
                    try { acquired = gate.WaitOne(120000); } catch (AbandonedMutexException) { acquired = true; }
                    if (!acquired) throw new IOException("另一份 MS01 正在释放文件，请稍后重试。");
                    if (!File.Exists(marker) || File.ReadAllText(marker).Trim() != digest || !File.Exists(Path.Combine(app, "launch.py")))
                    {
                        Directory.CreateDirectory(cache);
                        string prefix = Path.GetFullPath(cache).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                        using (Stream payload = Payload())
                        using (ZipArchive zip = new ZipArchive(payload, ZipArchiveMode.Read))
                        {
                            foreach (ZipArchiveEntry entry in zip.Entries)
                            {
                                string destination = Path.GetFullPath(Path.Combine(cache, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
                                if (!destination.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("无效的包内路径。");
                                if (entry.FullName.EndsWith("/")) { Directory.CreateDirectory(destination); continue; }
                                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                                using (Stream input = entry.Open())
                                using (FileStream output = File.Create(destination)) { input.CopyTo(output); }
                            }
                        }
                        // Validate all extracted files before running any bundled code.
                        foreach (string line in File.ReadAllLines(Path.Combine(app, "SHA256SUMS.txt")))
                        {
                            int split = line.IndexOf("  ", StringComparison.Ordinal);
                            if (split < 0) throw new InvalidDataException("无效的文件校验清单。");
                            string target = Path.GetFullPath(Path.Combine(app, line.Substring(split + 2).Replace('/', Path.DirectorySeparatorChar)));
                            if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("无效的校验路径。");
                            using (FileStream file = File.OpenRead(target))
                            using (SHA256 sha = SHA256.Create())
                                if (Hex(sha.ComputeHash(file)) != line.Substring(0, split)) throw new InvalidDataException("文件校验失败：" + line.Substring(split + 2));
                        }
                        File.WriteAllText(marker, digest, new UTF8Encoding(false));
                        Trace("EXTRACT_AND_HASH_OK");
                    }
                }
                finally { if (acquired) gate.ReleaseMutex(); }
            }
            Directory.CreateDirectory(Path.Combine(app, "outputs", "logs"));
            logPath = Path.Combine(app, "outputs", "logs", "singlefile_" + DateTime.Now.ToString("yyyyMMdd_HHmmss") + ".log");
            bool selfTest = Array.IndexOf(args,"--self-test") >= 0;
            string arguments = selfTest ? "-I -u " + Quote(Path.Combine(app,"app","thview_station","entry.py")) + " self-test" : "";
            foreach (string argument in args) if (argument != "--no-dialog" && argument != "--self-test") arguments += " " + Quote(argument);
            ProcessStartInfo start = new ProcessStartInfo(selfTest ? Path.Combine(app,"runtime","python.exe") : Path.Combine(app,"app","StationUI.exe"), arguments);
            start.WorkingDirectory = app;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            string original = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
            start.EnvironmentVariables["MS01_GPU_DEPS"] = Path.Combine(original,"gpu-deps");
            start.EnvironmentVariables["MS01_SOURCE_ROOT"] = Directory.Exists(Path.Combine(original,"source")) ? Path.Combine(original,"source") : Path.Combine(app,"source");
            start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            using (StreamWriter log = new StreamWriter(logPath, false, new UTF8Encoding(false)))
            using (Process process = new Process())
            {
                object sync = new object(); log.AutoFlush = true; process.StartInfo = start;
                DataReceivedEventHandler write = delegate(object sender, DataReceivedEventArgs data) { if (data.Data != null) lock (sync) { log.WriteLine(data.Data); } };
                process.OutputDataReceived += write; process.ErrorDataReceived += write;
                process.Start(); process.BeginOutputReadLine(); process.BeginErrorReadLine(); process.WaitForExit();
                Trace("PYTHON_EXIT " + process.ExitCode + " log=" + logPath);
                if (process.ExitCode == 11)
                {
                    if (Array.IndexOf(args,"--no-dialog")<0) MessageBox.Show("MS01 已在运行，请使用已有窗口，或关闭后再启动。", "MS01", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return 11;
                }
                else if (process.ExitCode != 0) throw new IOException("程序退出代码 " + process.ExitCode + "。\n日志：" + logPath);
                return 0;
            }
        }
        catch (Exception error)
        {
            Trace("ERROR " + error.ToString());
            if (Array.IndexOf(args,"--no-dialog")<0) MessageBox.Show("MS01 启动失败：\n" + error.Message + (logPath == null ? "" : "\n日志：" + logPath), "MS01 预览版", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
