using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

public partial class StationForm {
    void OpenFolder(string path){Directory.CreateDirectory(path);Process.Start(new ProcessStartInfo(path){UseShellExecute=true});}
    void OpenFile(string path){if(File.Exists(path))Process.Start(new ProcessStartInfo(path){UseShellExecute=true});else MessageBox.Show("文件未找到："+path);}

    // 直接打开录像存储文件夹，并高亮最新的一段会话 —— 回答"录的东西存哪了"。
    // 客户版的"开始录制"不生成 mp4，而是在 outputs\sessions\session_* 目录里
    // 一帧一帧落盘（ir.bin / depth.bin / keypoints.bin），操作员按视频去找永远找不到。
    void OpenRecordingsFolder(){
        string sessions=Path.Combine(root,"outputs","sessions");
        Directory.CreateDirectory(sessions);
        string newest=null;
        try{
            foreach(string dir in Directory.GetDirectories(sessions,"session_*")){
                if(newest==null||Directory.GetLastWriteTimeUtc(dir)>Directory.GetLastWriteTimeUtc(newest))newest=dir;
            }
        }catch(Exception){}
        try{
            if(newest!=null)
                Process.Start(new ProcessStartInfo("explorer.exe","/select,\""+newest+"\""){UseShellExecute=true});
            else
                Process.Start(new ProcessStartInfo(sessions){UseShellExecute=true});
        }catch(Exception error){MessageBox.Show(this,"打开录像文件夹失败："+error.Message,"录像位置",MessageBoxButtons.OK,MessageBoxIcon.Error);}
    }

    // 录像回看。为什么不在 WinForms 里自己解码：包里没有任何视频解码库，
    // 而 Python 侧已经装好了 onnxruntime 和 18 点模型。再写一套 C# 侧的解码
    // + 推理，只会多出一处要同步维护的坑，所以这里只负责把播放器拉起来。
    void OpenVideoViewer(){
        string script=Path.Combine(root,"app","video_open.py");
        if(!File.Exists(script)){
            MessageBox.Show("包里缺少播放器脚本：\n"+script,"打开视频",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return;
        }
        string target=null;
        string sessions=Path.Combine(root,"outputs","sessions");
        using(var pick=new OpenFileDialog{
            Title="选一个视频文件；要回看“开始录制”的内容，点取消后再选会话目录",
            Filter="视频文件|*.mp4;*.avi;*.mkv;*.mov;*.flv;*.ts;*.m4v;*.wmv|所有文件|*.*",
            InitialDirectory=Directory.Exists(sessions)?sessions:Path.Combine(root,"outputs")}){
            if(pick.ShowDialog(this)==DialogResult.OK)target=pick.FileName;
        }
        if(target==null){
            // 录制的会话没有 mp4 扩展名，用目录选择框最直观。
            using(var dir=new FolderBrowserDialog{
                Description="选会话目录（session_ 开头，里面应有 session.json）",
                SelectedPath=Directory.Exists(sessions)?sessions:Path.Combine(root,"outputs")}){
                if(dir.ShowDialog(this)!=DialogResult.OK)return;
                target=dir.SelectedPath;
            }
        }
        if(!Directory.Exists(target)&&!File.Exists(target)){
            MessageBox.Show("路径不存在：\n"+target,"打开视频",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return;
        }
        var start=new ProcessStartInfo(Path.Combine(root,"runtime","python.exe"),"-u "+Q(script)+" "+Q(target)){
            WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=false};
        SetStartEnv(start,"PYTHONPATH",string.Join(";",new string[]{
            Path.Combine(root,"app"),Path.Combine(root,"app","pose-win-deps"),
            Path.Combine(root,"app","hand21-deps"),Path.Combine(root,"app","thview_station")}));
        SetStartEnv(start,"PYTHONIOENCODING","utf-8");
        try{Process.Start(start);}
        catch(Exception error){MessageBox.Show(this,"启动播放器失败："+error.Message,"打开视频",MessageBoxButtons.OK,MessageBoxIcon.Error);}
    }
}
