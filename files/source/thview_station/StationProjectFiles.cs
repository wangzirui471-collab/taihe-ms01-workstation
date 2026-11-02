using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

public partial class StationForm {
    void OpenFolder(string path){Directory.CreateDirectory(path);Process.Start(new ProcessStartInfo(path){UseShellExecute=true});}
    void OpenFile(string path){if(File.Exists(path))Process.Start(new ProcessStartInfo(path){UseShellExecute=true});else MessageBox.Show("文件未找到："+path);}
}
