using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace TaiheStationLauncher
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string exeDir = Path.GetDirectoryName(Application.ExecutablePath) ?? Environment.CurrentDirectory;
            string repoRoot = Path.GetFullPath(Path.Combine(exeDir, ".."));
            string mainPy = Path.Combine(repoRoot, "station", "qt", "main.py");
            if (!File.Exists(mainPy))
            {
                MessageBox.Show("未找到工作站入口文件：\n" + mainPy, "泰合 TH-MS03", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }

            string pythonw = @"C:\ProgramData\anaconda3\pythonw.exe";
            string fileName;
            string argLine;
            bool hideWindow = false;
            if (File.Exists(pythonw))
            {
                fileName = pythonw;
                argLine = "\"" + mainPy + "\"";
            }
            else if (FindOnPath("pyw.exe") != null)
            {
                fileName = "pyw.exe";
                argLine = "-3.12 \"" + mainPy + "\"";
            }
            else
            {
                fileName = "python.exe";
                argLine = "\"" + mainPy + "\"";
                hideWindow = true;
            }

            if (args != null && args.Length > 0)
            {
                foreach (string a in args)
                {
                    argLine += " \"" + a.Replace("\"", "\\\"") + "\"";
                }
            }

            var psi = new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = argLine,
                WorkingDirectory = repoRoot,
                UseShellExecute = false,
                CreateNoWindow = hideWindow,
            };
            Process.Start(psi);
            return 0;
        }

        private static string FindOnPath(string name)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string dir in pathEnv.Split(';'))
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                try
                {
                    string cand = Path.Combine(dir.Trim(), name);
                    if (File.Exists(cand)) return cand;
                }
                catch { }
            }
            return null;
        }
    }
}
