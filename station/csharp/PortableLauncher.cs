using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Kill-on-close job at the outermost layer: even if the page crashes or the
// launcher is killed from Task Manager, Python/capture children cannot survive.
sealed class LauncherJob : IDisposable {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr handle);

    [StructLayout(LayoutKind.Sequential)]
    struct BasicLimit {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct IoCounters {
        public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount;
        public ulong ReadTransferCount, WriteTransferCount, OtherTransferCount;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct ExtendedLimit {
        public BasicLimit Basic;
        public IoCounters Io;
        public ulong ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }
    const int ExtendedLimitInformation = 9;
    const uint KillOnJobClose = 0x2000;
    IntPtr handle;

    public LauncherJob() {
        handle = CreateJobObject(IntPtr.Zero, null);
        if (handle == IntPtr.Zero) return;
        var info = new ExtendedLimit();
        info.Basic.LimitFlags = KillOnJobClose;
        int size = Marshal.SizeOf(info);
        IntPtr buffer = Marshal.AllocHGlobal(size);
        try {
            Marshal.StructureToPtr(info, buffer, false);
            SetInformationJobObject(handle, ExtendedLimitInformation, buffer, (uint)size);
        } finally { Marshal.FreeHGlobal(buffer); }
    }
    public bool Attach(Process process) {
        if (handle == IntPtr.Zero || process == null) return false;
        try { return AssignProcessToJobObject(handle, process.Handle); }
        catch (Exception) { return false; }
    }
    public void Dispose() {
        if (handle != IntPtr.Zero) { CloseHandle(handle); handle = IntPtr.Zero; }
    }
}

// Small launcher only. Python, models and SDK files live beside it in files/.
static class PortableLauncher {
    static string Quote(string value) { return "\""+value.Replace("\"","\\\"")+"\""; }
    // 环境块里同时存在 HTTPS_PROXY 与 https_proxy 时，ProcessStartInfo.EnvironmentVariables
    // 一构造就抛"已添加项"；TrySetEnv 吞掉异常后子进程会拿到**残缺的环境**（缺 SystemRoot/PATH），
    // 于是 System.Web.Extensions 加载失败：HRESULT 0x8009001D（加密提供程序 DLL 未能初始化）。
    // 现场踩过：MS01.exe 起 StationUI 必崩，直接双击 StationUI.exe 却正常。启动器先消毒。
    static void SanitizeEnvironmentDuplicates(){
        try{
            var entries=new List<string[]>();
            foreach(System.Collections.DictionaryEntry entry in Environment.GetEnvironmentVariables())
                entries.Add(new string[]{Convert.ToString(entry.Key),Convert.ToString(entry.Value)});
            var groups=new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
            var keep=new List<string[]>();
            var extra=new List<string[]>();
            foreach(var item in entries){
                string first;
                if(groups.TryGetValue(item[0],out first))extra.Add(item);
                else{groups.Add(item[0],item[0]);keep.Add(item);}
            }
            if(extra.Count==0)return;
            foreach(var item in extra)Environment.SetEnvironmentVariable(item[0],null);
            // SetEnvironmentVariable 大小写不敏感，可能把同组保留项一起删掉；写回保留项。
            foreach(var item in keep)Environment.SetEnvironmentVariable(item[0],item[1]);
        }catch(Exception){}
    }
    static void TrySetEnv(ProcessStartInfo start,string name,string value){
        try{start.EnvironmentVariables[name]=value;}catch(ArgumentException){}
    }
    static void TryRemoveEnv(ProcessStartInfo start,string name){
        try{start.EnvironmentVariables.Remove(name);}catch(ArgumentException){}
    }
    [STAThread] static int Main(string[] args) {
        SanitizeEnvironmentDuplicates();
        string logPath=null;
        bool quiet=Array.IndexOf(args,"--no-dialog")>=0;
        try {
            string home=AppDomain.CurrentDomain.BaseDirectory;
            string root=Path.Combine(home,"files");
            string python=Path.Combine(root,"runtime","python.exe");
            if(!File.Exists(python)||!File.Exists(Path.Combine(root,"app","thview_station","portable_start.py")))
                throw new FileNotFoundException("请完整解压软件包，保留 EXE 同目录的 files 文件夹。不要只复制这个小 EXE。");
            var pass=new List<string>();foreach(string arg in args)if(arg!="--no-dialog"&&arg!="--settings"&&arg!="--self-test")pass.Add(arg);
            bool tests=Array.IndexOf(args,"--self-test")>=0;
            bool settings=true;  // both entry names open the same page (no old OpenCV window)
            string executable=settings&&!tests?Path.Combine(root,"app","StationUI.exe"):python;
            string arguments="";
            if(tests)arguments="-I -u "+Quote(Path.Combine(root,"app","thview_station","entry.py"))+" self-test";
            else if(!settings)arguments="-I -u "+Quote(Path.Combine(root,"app","thview_station","portable_start.py"));
            // MS01.exe is the documented "double-click and see the skeleton"
            // entry, so it starts local recognition on its own; the workstation
            // exe stays manual because that flow also runs the GPU server role.
            if(settings&&!tests&&pass.IndexOf("--auto")<0&&
               string.Equals(Path.GetFileName(Application.ExecutablePath),"MS01.exe",StringComparison.OrdinalIgnoreCase))
                pass.Add("--auto");
            foreach(string value in pass)arguments+=" "+Quote(value);
            string logs=Path.Combine(root,"outputs","launcher_logs");Directory.CreateDirectory(logs);
            logPath=Path.Combine(logs,"run_"+DateTime.Now.ToString("yyyyMMdd_HHmmss_fff")+".log");
            var start=new ProcessStartInfo(executable,arguments) {WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
            // 同名不同大小写的环境变量（HTTPS_PROXY/https_proxy）会让
            // ProcessStartInfo.EnvironmentVariables 抛"已添加项"，启动器就再也起不来。
            TrySetEnv(start,"MS01_GPU_DEPS",Path.Combine(home,"gpu-deps"));
            TrySetEnv(start,"MS01_SOURCE_ROOT",Directory.Exists(Path.Combine(home,"source"))?Path.Combine(home,"source"):Path.Combine(root,"source"));
            TrySetEnv(start,"PYTHONUTF8","1");TrySetEnv(start,"PYTHONIOENCODING","utf-8");
            TryRemoveEnv(start,"PYTHONHOME");TryRemoveEnv(start,"PYTHONPATH");
            using(var job=new LauncherJob())
            using(var log=new StreamWriter(logPath,false,new UTF8Encoding(false)))using(var child=new Process()) {
                object sync=new object();log.AutoFlush=true;child.StartInfo=start;
                DataReceivedEventHandler output=delegate(object sender,DataReceivedEventArgs e) {if(e.Data!=null)lock(sync)log.WriteLine(e.Data);};
                child.OutputDataReceived+=output;child.ErrorDataReceived+=output;
                child.Start();job.Attach(child);child.BeginOutputReadLine();child.BeginErrorReadLine();child.WaitForExit();
                if(child.ExitCode==11) {
                    if(!quiet)MessageBox.Show("MS01 相机已被本程序的其他窗口占用。请先关闭旧识别窗口，或在旧控制台中点“断开”，再打开新版。","MS01",MessageBoxButtons.OK,MessageBoxIcon.Information);
                    return 11;
                }
                if(child.ExitCode!=0&& !quiet)MessageBox.Show("程序未正常启动，代码 "+child.ExitCode+"。\n日志："+logPath,"MS01",MessageBoxButtons.OK,MessageBoxIcon.Error);
                return child.ExitCode;
            }
        } catch(Exception error) {
            if(!quiet)MessageBox.Show(error.Message+(logPath==null?"":"\n日志："+logPath),"MS01 启动失败",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
