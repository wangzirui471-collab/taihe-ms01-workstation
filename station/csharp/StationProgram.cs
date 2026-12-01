// 泰合 Taihe · TH-MS01 红外感知台：StationProgram 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
using System.Collections.Generic;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

static class TextBoxCompat {public static void PlaceholderCompat(this TextBox box,string text){box.Text="";box.AccessibleDescription=text;}}
static class Program {
    static string logDir;
    internal static void LogCrash(string source,Exception error){
        try{
            string folder=logDir??Path.GetTempPath();
            Directory.CreateDirectory(folder);
            File.AppendAllText(Path.Combine(folder,"ui_crash.log"),
                DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss")+" ["+source+"] "+error+Environment.NewLine+Environment.NewLine);
        }catch(Exception){}
    }
    /// <summary>不启动界面，验证一个会话能否回放；结论写进该会话目录的 replay_check.json。</summary>
    static int ReplayCheck(string directory){
        var report=new Dictionary<string,object>();
        bool ok=false;
        try{
            using(var session=ReplaySession.Open(directory)){
                report["session"]=session.Name;
                report["frames"]=session.Count;
                report["duration_ms"]=Math.Round(session.DurationMs);
                report["image_size"]=new object[]{session.Width,session.Height};
                report["depth_scale_m"]=session.DepthScaleM;
                report["truncated"]=session.Truncated;
                if(session.Count>0){
                    var frame=session.Frame(0);
                    if(frame==null)throw new InvalidDataException("第 1 帧读不出来");
                    using(frame){
                        bool image=frame.Image!=null&&frame.Image.Width==session.Width;
                        bool depth=frame.Depth!=null&&frame.Depth.Length==session.Width*session.Height;
                        report["image_decoded"]=image;
                        report["depth_decoded"]=depth;
                        report["keypoints"]=frame.Keypoints==null?0:1;
                        if(depth)report["depth_center"]=Convert.ToInt32(frame.Depth[(session.Height/2)*session.Width+session.Width/2]);
                        ok=image;
                    }
                }
            }
        }catch(Exception error){
            report["error"]=error.GetType().Name+": "+error.Message;
        }
        report["ok"]=ok;
        try{
            File.WriteAllText(Path.Combine(directory,"replay_check.json"),
                new JavaScriptSerializer().Serialize(report),new UTF8Encoding(false));
        }catch(Exception){}
        return ok?0:1;
    }
    /// <summary>
    /// 清掉环境块里大小写重复的变量（HTTPS_PROXY / https_proxy 这类）。
    /// ProcessStartInfo 的环境字典大小写不敏感，一旦存在重复键，任何
    /// EnvironmentVariables 赋值都会抛"已添加项"，于是子进程拿不到 PYTHONPATH，
    /// Python 侧报 No module named 'gpu_runtime'（现场真跑出来过）。启动时先消毒。
    /// </summary>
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
            var dropped=new StringBuilder();
            foreach(var item in extra){
                dropped.Append(item[0]).Append('=').Append(item[1]).Append("; ");
                Environment.SetEnvironmentVariable(item[0],null);
            }
            // SetEnvironmentVariable 大小写不敏感，可能把同组的保留项一起删掉；写回保留项。
            foreach(var item in keep)Environment.SetEnvironmentVariable(item[0],item[1]);
            try{
                string folder=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"..","outputs");
                Directory.CreateDirectory(folder);
                File.AppendAllText(Path.Combine(folder,"station_ui.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss")+" [env] 已移除大小写重复变量："+dropped+Environment.NewLine);
            }catch(Exception){}
        }catch(Exception){}
    }
    [STAThread] static int Main(string[] args){
        SanitizeEnvironmentDuplicates();
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        string root;
        try{root=Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar)).FullName;}
        catch(Exception){root=AppDomain.CurrentDomain.BaseDirectory;}
        logDir=Path.Combine(root,"outputs");
        // Never drop the WinForms error dialog on the operator: log it and keep
        // the page alive so a single bad frame cannot end the session.
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException+=(s,e)=>{
            LogCrash("ThreadException",e.Exception);
            try{Exception inner=e.Exception;while(inner.InnerException!=null)inner=inner.InnerException;
                var form=s as Form;
                MessageBox.Show("界面发生异常，已记录到 outputs\\ui_crash.log，程序继续运行。\n\n"+inner.Message,"提示",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            }catch(Exception){}
        };
        AppDomain.CurrentDomain.UnhandledException+=(s,e)=>{LogCrash("UnhandledException",e.ExceptionObject as Exception??new Exception("unknown"));};
        try{
            int shot=Array.IndexOf(args,"--annotation-shot");
            if(shot>=0){
                using(var form=new AnnotationForm(root)){
                    form.OpenProject(args[shot+1]);
                    form.Show();Application.DoEvents();form.PerformLayout();Application.DoEvents();
                    using(var bitmap=new Bitmap(form.Width,form.Height)){
                        form.DrawToBitmap(bitmap,new Rectangle(0,0,form.Width,form.Height));
                        bitmap.Save(args[shot+2],System.Drawing.Imaging.ImageFormat.Png);
                    }
                }
                return 0;
            }
            string source=Environment.GetEnvironmentVariable("MS01_SOURCE_ROOT")??Path.Combine(root,"source");
            // 现场排障用：不开界面，只验证一个会话能不能播，并把结论写进会话目录。
            int replay=Array.IndexOf(args,"--replay-check");
            if(replay>=0&&replay+1<args.Length)return ReplayCheck(args[replay+1]);
            using(var form=new StationForm(root,source)){
                int i=Array.IndexOf(args,"--ui-autotest");if(i>=0)return form.RunUiAutoTest(args[i+1])?0:1;
                i=Array.IndexOf(args,"--ui-layout-probe");if(i>=0){form.RunLayoutProbe(args[i+1]);return 0;}
                i=Array.IndexOf(args,"--ui-self-test");if(i>=0){form.SaveUiTest(args[i+1]);return 0;}
                i=Array.IndexOf(args,"--ui-live-shot");if(i>=0){form.BeginLiveCapture(args[i+1],int.Parse(args[i+2]));Application.Run(form);return 0;}
                i=Array.IndexOf(args,"--ui-legacy-smoke");if(i>=0){form.BeginLegacySmoke(int.Parse(args[i+1]));Application.Run(form);return 0;}
                if(Array.IndexOf(args,"--auto")>=0)form.Shown+=(s,e)=>form.StartLocal();
                i=Array.IndexOf(args,"--ui-pipeline-test");if(i>=0)form.BeginPipelineTest(args[i+1],args[i+2]);
                Application.Run(form);
            }
            return 0;
        }catch(Exception e){LogCrash("Main",e);return 1;}
    }
}
