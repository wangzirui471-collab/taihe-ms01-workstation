// 泰合 Taihe · TH-MS01 红外感知台：StationProgram 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
using System.IO;
using System.Drawing;
using System.Diagnostics;
using System.Threading;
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
    [STAThread] static int Main(string[] args){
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
            using(var form=new StationForm(root,source)){
                int i=Array.IndexOf(args,"--ui-autotest");if(i>=0)return form.RunUiAutoTest(args[i+1])?0:1;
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
