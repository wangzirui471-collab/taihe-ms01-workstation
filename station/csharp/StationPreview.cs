// 泰合 Taihe · TH-MS01 红外感知台：StationPreview 模块（规范 V2.0：文件头 + 说明"为什么"）。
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
    void SaveDisplay(){if(output!=null)try{File.WriteAllText(Path.Combine(output,"display.json"),json.Serialize(new{mode=display.SelectedIndex==0?"fusion":display.SelectedIndex==2?"depth":"ir",depth=display.SelectedIndex==2}));}catch(IOException){}}
    void ReleaseImage(){if(view!=null){view.Dispose();view=null;}if(mapping!=null){mapping.Dispose();mapping=null;}if(previewStream!=null){try{previewStream.Dispose();}catch(Exception){}previewStream=null;}var image=picture.Image;picture.Image=null;if(image!=null)image.Dispose();lastVersion=0;}
    void RefreshImage(){if(worker==null||output==null)return;try{
        string path=Path.Combine(output,"preview.mmap");if(!File.Exists(path))return;
        if(view==null){
            // Keep the FileStream alive for the lifetime of the mapping: the
            // mapping does not own a passed-in stream, and a collected stream
            // would invalidate it.
            if(new FileInfo(path).Length<40)return;
            previewStream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);
            mapping=MemoryMappedFile.CreateFromFile(previewStream,null,0,MemoryMappedFileAccess.Read,null,HandleInheritability.None,false);
            view=mapping.CreateViewAccessor(0,0,MemoryMappedFileAccess.Read);
        }
        ulong version=view.ReadUInt64(24);if(version==0||version==lastVersion||(version&1)!=0)return;
        if(view.ReadUInt32(0)!=0x5650534D)throw new IOException("预览协议不匹配");int w=view.ReadInt32(4),h=view.ReadInt32(8),length=view.ReadInt32(16);
        if((w!=1280&&w!=640)||h!=480||length!=w*h*3)return;if(pixels==null||pixels.Length!=length)pixels=new byte[length];view.ReadArray(40,pixels,0,length);System.Threading.Thread.MemoryBarrier();if(view.ReadUInt64(24)!=version)return;
        var image=new Bitmap(w,h,PixelFormat.Format24bppRgb);var data=image.LockBits(new Rectangle(0,0,w,h),ImageLockMode.WriteOnly,PixelFormat.Format24bppRgb);Marshal.Copy(pixels,0,data.Scan0,length);image.UnlockBits(data);var old=picture.Image;picture.Image=image;if(old!=null)old.Dispose();lastVersion=version;
    }catch(IOException){}catch(ObjectDisposedException){}catch(ArgumentException){ReleaseImage();}}
    string Value(Dictionary<string,object> data,string name,string fallback="--"){object v;return data.TryGetValue(name,out v)&&v!=null?Convert.ToString(v):fallback;}
    void RefreshStats(){if(worker==null||output==null)return;try{
        string path=Path.Combine(output,"stats.json");if(File.Exists(path)){var data=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path));string s=Value(data,"state");
            state.Text=(s=="connected"?"USB 已连接":s=="server_ready"?"推理服务已就绪 | 端口 8890":s=="waiting"?"等待有效 SDK 帧":s=="error"?"运行出错":s);
            string gpuNames="";object gpuValue;
            if(data.TryGetValue("gpu_devices",out gpuValue)&&gpuValue is System.Collections.IEnumerable&&!(gpuValue is string))foreach(var gpu in (System.Collections.IEnumerable)gpuValue)gpuNames+=Convert.ToString(gpu)+" ";
            device.Text="人体 / 手部："+Value(data,"provider","未连接")+"\n"+Value(data,"body_stage","等待服务端信息")+"\nGPU 模型执行检查："+Value(data,"gpu_verified","未检查")+(gpuNames.Length>0?"\n"+gpuNames:"");
            telemetry.Text="采集："+Value(data,"capture_fps")+" fps\n预览："+Value(data,"preview_fps")+" fps\n识别："+Value(data,"inference_hz")+" Hz\n模型 / 往返："+Value(data,"model_ms")+" / "+Value(data,"network_ms")+" ms\n结果年龄："+Value(data,"result_age_ms")+" ms";
            statusItem.Text="采集 "+Value(data,"capture_fps")+" fps | 预览 "+Value(data,"preview_fps")+" fps | 识别 "+Value(data,"inference_hz")+" Hz | 传感器温度 "+sensorTemperature;
            fpsBadge.Text=Value(data,"provider","--")+" | 识别 "+Value(data,"inference_hz")+" Hz";
            if((s=="connected"||s=="server_ready")&&!connectToastShown){
                connectToastShown=true;
                Toast(s=="connected"?"连接成功 · 相机已就绪":"连接成功 · 推理服务已就绪",
                      true);
            }
            if(data.ContainsKey("error")){
                lastError=Value(data,"error");state.Text="运行出错："+lastError;Log(lastError);
                if(!connectToastShown)Toast("连接失败："+lastError,false);
            }
            if(data.ContainsKey("inference_error")&&data["inference_error"]!=null)state.Text="USB 预览中；识别未就绪：\n"+Value(data,"inference_error");
        }if(worker.HasExited&&!busy){Log("进程退出，代码 "+worker.ExitCode);FinishWorker();}
    }catch(IOException){}catch(ArgumentException){}}

}
