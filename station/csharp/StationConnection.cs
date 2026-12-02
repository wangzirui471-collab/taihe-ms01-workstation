// 泰合 Taihe · TH-MS01 红外感知台：StationConnection 模块（规范 V2.0：文件头 + 说明"为什么"）。
﻿using System;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Drawing;
using System.Drawing.Imaging;
using System.Diagnostics;
using System.Net;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using System.Windows.Forms;

public partial class StationForm {
    Task legacyReleaseTask;

    internal static bool CanRetryCapture(int exitCode,string reason,string captureState){
        if(exitCode==11)return false;
        switch(reason){
            case "device_not_found":
            case "initialization_failed":
            case "stream_failed":
            case "stream_negotiation_failed":
            case "capture_stalled":return true;
            case "capture_exited":return captureState=="gave_up";
        }
        return String.IsNullOrEmpty(reason)&&captureState=="gave_up";
    }

    internal static int CaptureRetryDelay(int retries){return Math.Min(20000,2000*(1<<Math.Min(retries,4)));}

    void CancelLegacyRetry(){
        var retry=legacyRetryTimer;
        legacyRetryTimer=null;
        if(retry!=null){retry.Stop();retry.Dispose();}
    }

    void HandleLegacyExit(){
        int code=legacyProc.ExitCode;
        string folder=legacyDir;
        string stats=ReadSharedText(Path.Combine(folder,"live_stats.json"));
        Dictionary<string,object> result=null;
        try{if(stats!=null)result=json.Deserialize<Dictionary<string,object>>(stats);}catch(ArgumentException){}
        if(result==null)result=new Dictionary<string,object>();
        string error=Value(result,"error","");
        string reason=Value(result,"capture_failure_reason",null);
        string captureState=Value(result,"capture_state",null);
        Log("本机识别退出，代码 "+code+(error.Length==0?"":" · "+error));
        UiLog("本机识别退出，代码 "+code+" · "+reason+" · "+folder);
        StopLegacy();
        if(closing)return;
        if(!CanRetryCapture(code,reason,captureState)||legacyRetries>=60){
            if(code==11)state.Text="相机已被另一实例使用";
            else if(error.Length>0)state.Text=error;
            return;
        }
        int delay=CaptureRetryDelay(legacyRetries++);
        var retry=new System.Windows.Forms.Timer{Interval=delay};
        legacyRetryTimer=retry;
        connect.Enabled=false;disconnect.Enabled=true;role.Enabled=false;
        state.Text=(error.Length==0?"相机未就绪":error)+" · "+(delay/1000)+" 秒后重试";
        UiLog("相机自动重试（第 "+legacyRetries+" 次）"+CameraHint());
        retry.Tick+=(s,e)=>{
            if(legacyRetryTimer!=retry)return;
            CancelLegacyRetry();
            if(!closing)StartLegacyProcess();
        };
        retry.Start();
    }

    async void DisconnectCapture(){
        if(busy||closing)return;
        if(worker!=null){await StopWorker();return;}
        CancelLegacyRetry();
        if(legacyProc==null){ResetLegacyUi();return;}
        busy=true;
        disconnect.Enabled=false;
        state.Text="正在断开并释放相机……";
        var process=legacyProc;var job=legacyJob;var folder=legacyDir;
        legacyProc=null;legacyJob=null;
        legacyReleaseTask=Task.Run(()=>ReleaseLegacyProcess(process,job,folder));
        try{await legacyReleaseTask;}
        finally{
            legacyReleaseTask=null;busy=false;
            if(!closing)ResetLegacyUi();
        }
    }

    static string Q(string value){return "\""+value.Replace("\"","\\\"")+"\"";}
    static string LanOrigin(string value){
        var uri=new Uri(value.Trim().TrimEnd('/'),UriKind.Absolute);
        if((uri.Scheme!="http"&&uri.Scheme!="https")||uri.UserInfo!=""||uri.AbsolutePath!="/"||uri.Query!=""||uri.Fragment!="")throw new ArgumentException("GPU 地址必须是局域网 HTTP(S) 地址，不能包含账号、路径或查询参数。");
        if(uri.Host!="localhost"){
            IPAddress ip;if(!IPAddress.TryParse(uri.Host.Trim('[',']'),out ip))throw new ArgumentException("GPU 地址请填写局域网数字 IP。");var b=ip.GetAddressBytes();
            bool local=IPAddress.IsLoopback(ip)||(b.Length==4&&(b[0]==10||(b[0]==172&&b[1]>=16&&b[1]<=31)||(b[0]==192&&b[1]==168)||(b[0]==169&&b[1]==254)))||(b.Length==16&&((b[0]&254)==252||ip.IsIPv6LinkLocal));
            if(!local)throw new ArgumentException("只允许连接局域网或本机 GPU 地址。");
        }return uri.GetLeftPart(UriPartial.Authority);
    }
    void StartWorker(){
        if(worker!=null||legacyProc!=null||legacyRetryTimer!=null||busy||closing)return;
        try{
            lastError=null;
            bool server=role.SelectedIndex==1;
            // Local recognition is served by the validated 2026-10-29 build. This
            // console only carries the LAN/GPU path; starting a remote-less client
            // here would show preview without any skeleton.
            if(!server&&remote.Text.Trim().Length==0){LaunchLocalBackend();return;}
            if(!server&&cameraIp.Text.Trim().Length>0)throw new Exception("当前提供的 MS01 SDK 尚无相机 TCP 接口。请留空相机 IP 使用 USB；GPU 地址填在单独的服务地址栏。");
            if((server||remote.Text.Trim().Length>0)&&token.Text.Length<24)throw new Exception("请填写服务端显示的配对码，至少 24 个字符。");
            if(!server&&remote.Text.Trim().Length>0)remote.Text=LanOrigin(remote.Text);
            output=Path.Combine(root,"outputs","station_"+session+"_"+DateTime.Now.ToString("HHmmssfff"));Directory.CreateDirectory(output);SaveDisplay();
            string entry=Path.Combine(root,"app","thview_station","entry.py");
            string arguments="-I -u "+Q(entry)+(server?" server":" client")+" --out "+Q(output);
            if(server)arguments+=" --provider "+provider.Text+" --bind 0.0.0.0 --port 8890";
            else {arguments+=" --session "+session+" --rotate 180 --camera-fps "+(fps.SelectedIndex==0?"0":fps.Text);if(remote.Text.Trim().Length>0)arguments+=" --remote "+Q(remote.Text.Trim());}
            if(!server&&testFrame!=null)arguments+=" --shared-frame "+Q(testFrame);
            if(!server&&remote.Text.Trim().Length>0){lastRemote=remote.Text.Trim().TrimEnd('/');lastToken=token.Text;}
            var start=new ProcessStartInfo(Path.Combine(root,"runtime","python.exe"),arguments){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
            SetStartEnv(start,"MS01_PAIR_TOKEN",token.Text);SetStartEnv(start,"PYTHONIOENCODING","utf-8");
            worker=new Process {StartInfo=start};worker.OutputDataReceived+=(s,e)=>{if(e.Data!=null)Log(e.Data);};worker.ErrorDataReceived+=(s,e)=>{if(e.Data!=null)Log(e.Data);};worker.Start();worker.BeginOutputReadLine();worker.BeginErrorReadLine();
            connect.Enabled=false;disconnect.Enabled=true;role.Enabled=false;cameraIp.Enabled=false;remote.Enabled=false;token.Enabled=false;fps.Enabled=false;provider.Enabled=false;
            state.Text=server?"GPU 模型正在初始化……\n就绪后监听端口 8890。":"相机正在连接……";lastVersion=0;connectToastShown=false;Log(server?"服务仅供局域网配对客户端访问。请将本机 IPv4 地址和配对码填写到相机电脑。":"USB 相机连接已请求，等待 SDK 原始帧。");
        }catch(Exception error){if(worker!=null){worker.Dispose();worker=null;}Log(error.Message);MessageBox.Show(error.Message,"连接失败");}
    }
    string LocalBackendPath(){
        // Default to the launcher shipped beside files/, never to a path on the
        // developer machine.
        string defaultExe=Path.GetFullPath(Path.Combine(root,"..","MS01.exe"));
        string config=Path.Combine(root,"config","local_backend.txt");
        try{
            if(File.Exists(config)){
                string value=File.ReadAllText(config).Trim();
                if(value.Length>0)return value;
            }else{
                Directory.CreateDirectory(Path.GetDirectoryName(config));
                File.WriteAllText(config,defaultExe+Environment.NewLine);
            }
        }catch(IOException){}
        return defaultExe;
    }
    void LaunchLocalBackend(){
        string exe=LocalBackendPath();
        if(!File.Exists(exe)){
            string missing="找不到本机骨骼识别后端：\n"+exe+"\n\n把旧版 MS01.exe 放到该路径，或在 config\\local_backend.txt 里写一行新路径。";
            Log(missing);MessageBox.Show(missing,"本机识别");return;
        }
        try{
            Process.Start(new ProcessStartInfo(exe){WorkingDirectory=Path.GetDirectoryName(exe),UseShellExecute=true});
            state.Text="本机骨骼识别已启动（旧版后端，独立窗口）\n"+exe;
            Log("启动本机骨骼识别后端："+exe);
            fpsBadge.Text="旧版后端 | 外部窗口";
        }catch(Exception error){Log(error.Message);MessageBox.Show(error.Message,"本机识别");}
    }
    async Task StopWorker(){if(worker==null||busy)return;busy=true;disconnect.Enabled=false;state.Text="正在断开并释放相机……";try{File.WriteAllText(Path.Combine(output,"stop.request"),"stop");var p=worker;bool exited=await Task.Run(()=>p.WaitForExit(8000));if(!exited)p.Kill();}catch(Exception e){Log(e.Message);}finally{FinishWorker();busy=false;}}
    void StopBlocking(){if(worker==null)return;try{File.WriteAllText(Path.Combine(output,"stop.request"),"stop");if(!worker.WaitForExit(1500))worker.Kill();}catch{}finally{if(worker!=null)worker.Dispose();worker=null;}}
    void ReleaseSession(){if(String.IsNullOrEmpty(lastRemote))return;try{var request=(HttpWebRequest)WebRequest.Create(lastRemote+"/release");request.Method="POST";request.ContentLength=0;request.Timeout=800;request.Proxy=null;request.Headers["Authorization"]="Bearer "+lastToken;request.Headers["X-MS01-Session"]=session;using(var response=request.GetResponse()){} }catch{} }
    void FinishWorker(){if(worker!=null){worker.Dispose();worker=null;}ReleaseImage();connect.Enabled=true;disconnect.Enabled=false;role.Enabled=true;cameraIp.Enabled=role.SelectedIndex==0;remote.Enabled=role.SelectedIndex==0;token.Enabled=true;fps.Enabled=role.SelectedIndex==0;provider.Enabled=true;state.Text=String.IsNullOrEmpty(lastError)?"已断开":"启动失败："+lastError;telemetry.Text="采集：-- fps\n预览：-- fps\n识别：-- Hz";device.Text="执行设备：未连接";statusItem.Text="已断开 | 传感器温度 "+sensorTemperature+"（寄存器 0x33C8）";fpsBadge.Text="未连接";}
    void Log(string text){if(IsDisposed)return;if(InvokeRequired){try{BeginInvoke(new Action<string>(Log),text);}catch(InvalidOperationException){}return;}logs.AppendText(text+Environment.NewLine);if(drawerLog.Visible)drawerLog.AppendText(text+Environment.NewLine);if(logs.TextLength>80000)logs.Text=logs.Text.Substring(logs.TextLength-40000);}
    // The joint drawer is a second reader of the same buffer; keeping it in sync
    // avoids a timer that would repaint a hidden control at camera rate.
    void SyncDrawerLog(){if(drawerLog!=null&&drawerLog.Visible&&drawerTab==2)drawerLog.Text=logs.Text;}

}
