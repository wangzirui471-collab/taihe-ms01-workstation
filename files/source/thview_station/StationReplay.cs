// 泰合 Taihe · TH-MS01 红外感知台：StationReplay 模块（规范 V2.0：文件头 + 说明"为什么"）。
//
// 回放页要回答的是"刚才那一段到底发生了什么"，所以它只读录制落盘的原样数据：
// IR 是当时界面上那一帧，深度是同一帧的 SDK 原始值，关键点是同一帧的推理结果。
// 三者在录制时一次写入，回放时不做任何重新推理 —— 否则"回放"就变成了"用新模型
// 再猜一遍"，跟证据没有关系了。
//
// 读取端必须和 Python 的 session_recorder.py 逐字节对齐：
//   frames.jsonl  每帧一行，ir/depth/kp 各是 [偏移, 长度]
//   ir.bin        JPEG，直接交给 GDI+ 解码
//   depth.bin     zlib 压缩的 uint16 小端（.NET 没有 zlib 封装，这里补 2 字节头尾）
//   keypoints.bin UTF-8 JSON，结构与实时 latest_keypoints.json 相同
// 索引里指向文件末尾之外的帧会被丢弃：正在录制的会话也能放已录部分，但不能播出
// 半帧数据当作完整一帧。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

/// <summary>一帧回放数据。Image/Depth 由调用方 Dispose。</summary>
public class ReplayFrame : IDisposable {
    public long Sequence;
    public double TimeMs;
    public int People = -1;
    public Bitmap Image;
    public ushort[] Depth;
    public int DepthWidth, DepthHeight;
    public Dictionary<string,object> Keypoints;
    public void Dispose(){
        if(Image!=null){Image.Dispose();Image=null;}
        Depth=null;Keypoints=null;
    }
}

public static class ReplayFormat {
    /// <summary>zlib 容器 = 2 字节头 + raw deflate + 4 字节 Adler-32。Python 的 zlib.compress 就是这个。</summary>
    public static byte[] ZlibCompress(byte[] data){
        using(var output=new MemoryStream()){
            output.WriteByte(0x78);output.WriteByte(0x9C);
            using(var deflate=new DeflateStream(output,CompressionMode.Compress,true))
                deflate.Write(data,0,data.Length);
            uint sum=Adler32(data);
            output.WriteByte((byte)(sum>>24));output.WriteByte((byte)(sum>>16));
            output.WriteByte((byte)(sum>>8));output.WriteByte((byte)sum);
            return output.ToArray();
        }
    }

    public static byte[] ZlibDecompress(byte[] packed){
        if(packed==null||packed.Length<6)throw new InvalidDataException("zlib payload too short");
        // 跳过 2 字节头；尾部 Adler-32 由 DeflateStream 自己停在流结束处，不需要手动去掉。
        using(var input=new MemoryStream(packed,2,packed.Length-2))
        using(var deflate=new DeflateStream(input,CompressionMode.Decompress))
        using(var output=new MemoryStream()){
            deflate.CopyTo(output);
            return output.ToArray();
        }
    }

    static uint Adler32(byte[] data){
        const uint Modulus=65521;
        uint a=1,b=0;
        foreach(byte value in data){
            a=(a+value)%Modulus;
            b=(b+a)%Modulus;
        }
        return (b<<16)|a;
    }

    public static byte[] AsJpeg(Bitmap image){
        using(var memory=new MemoryStream()){
            image.Save(memory,ImageFormat.Jpeg);
            return memory.ToArray();
        }
    }

    public static Bitmap FromJpeg(byte[] payload){
        using(var memory=new MemoryStream(payload))
        using(var loaded=Image.FromStream(memory))
            return new Bitmap(loaded);   // 复制一份，松开 MemoryStream 后仍可用
    }
}

/// <summary>一个录制会话。只暴露完整落盘的帧。</summary>
public class ReplaySession : IDisposable {
    public string Path, Name, State, StopReason, StartedAt, PoseBackend, HandBackend;
    public int Width=640, Height=480;
    public double DepthScaleM; public bool DepthVerified;
    public long ManifestFrames, ManifestDropped, ManifestBytes;
    public readonly List<double> Times=new List<double>();
    public readonly List<long> Sequences=new List<long>();
    public readonly List<int> People=new List<int>();
    readonly List<long> irOffset=new List<long>(), irLength=new List<long>();
    readonly List<long> depthOffset=new List<long>(), depthLength=new List<long>();
    readonly List<long> kpOffset=new List<long>(), kpLength=new List<long>();
    FileStream irStream, depthStream, kpStream;
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    public int Truncated;

    public int Count{get{return Times.Count;}}
    public double DurationMs{get{return Times.Count==0?0:Times[Times.Count-1];}}
    public double TimeMs(int index){return index>=0&&index<Times.Count?Times[index]:0;}

    public static ReplaySession Open(string directory){
        string manifest=System.IO.Path.Combine(directory,"session.json");
        if(!File.Exists(manifest))throw new IOException("不是会话目录（没有 session.json）："+directory);
        var data=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(manifest,Encoding.UTF8));
        var session=new ReplaySession();
        session.Path=directory;
        session.Name=System.IO.Path.GetFileName(directory.TrimEnd(System.IO.Path.DirectorySeparatorChar,'/'));
        session.State=Text(data,"state");
        session.StopReason=Text(data,"stop_reason");
        session.StartedAt=Text(data,"started_at");
        session.PoseBackend=Text(data,"pose_backend");
        session.HandBackend=Text(data,"hand_backend");
        session.ManifestFrames=Number(data,"frames");
        session.ManifestDropped=Number(data,"dropped");
        session.ManifestBytes=Number(data,"bytes");
        object size;
        if(data.TryGetValue("image_size",out size)){
            var parts=size as System.Collections.IEnumerable;
            if(parts!=null){
                var values=new List<int>();
                foreach(var part in parts)values.Add(Convert.ToInt32(part));
                if(values.Count>=2&&values[0]>0&&values[1]>0){session.Width=values[0];session.Height=values[1];}
            }
        }
        object scale;
        if(data.TryGetValue("depth_scale_m",out scale)&&scale!=null){
            double parsed;
            if(double.TryParse(Convert.ToString(scale),out parsed))session.DepthScaleM=parsed;
        }
        object verified;
        if(data.TryGetValue("depth_scale_verified",out verified)&&verified!=null)
            session.DepthVerified=Convert.ToBoolean(verified);
        session.LoadIndex();
        return session;
    }

    void LoadIndex(){
        string index=System.IO.Path.Combine(Path,"frames.jsonl");
        if(!File.Exists(index))return;
        long irSize=LengthOf(System.IO.Path.Combine(Path,"ir.bin"));
        long depthSize=LengthOf(System.IO.Path.Combine(Path,"depth.bin"));
        long kpSize=LengthOf(System.IO.Path.Combine(Path,"keypoints.bin"));
        int lines=0;
        foreach(string raw in File.ReadAllLines(index,Encoding.UTF8)){
            string line=raw.Trim();
            if(line.Length==0)continue;
            lines++;
            Dictionary<string,object> entry;
            try{entry=json.Deserialize<Dictionary<string,object>>(line);}catch(Exception){continue;}
            if(entry==null)continue;
            long offset,length;
            if(!Span(entry,"ir",irSize,out offset,out length)){continue;}
            irOffset.Add(offset);irLength.Add(length);
            if(Span(entry,"depth",depthSize,out offset,out length)){depthOffset.Add(offset);depthLength.Add(length);}
            else{depthOffset.Add(-1);depthLength.Add(0);}
            if(Span(entry,"kp",kpSize,out offset,out length)){kpOffset.Add(offset);kpLength.Add(length);}
            else{kpOffset.Add(-1);kpLength.Add(0);}
            double time=0;object timeValue;
            if(entry.TryGetValue("t",out timeValue)&&timeValue!=null)double.TryParse(Convert.ToString(timeValue),out time);
            Times.Add(time);
            object sequence,people;
            Sequences.Add(entry.TryGetValue("seq",out sequence)&&sequence!=null?Convert.ToInt64(sequence):Times.Count);
            People.Add(entry.TryGetValue("people",out people)&&people!=null?Convert.ToInt32(people):-1);
        }
        Truncated=lines-Times.Count;
    }

    static long LengthOf(string path){
        try{return new FileInfo(path).Length;}catch(Exception){return 0;}
    }

    /// <summary>取 [偏移,长度]，并对"指向文件末尾之外"的帧返回 false。</summary>
    static bool Span(Dictionary<string,object> entry,string key,long fileSize,out long offset,out long length){
        offset=-1;length=0;
        object value;
        if(!entry.TryGetValue(key,out value)||value==null)return false;
        var parts=value as System.Collections.IEnumerable;
        if(parts==null||value is string)return false;
        var numbers=new List<long>();
        foreach(var part in parts)numbers.Add(Convert.ToInt64(part));
        if(numbers.Count<2)return false;
        offset=numbers[0];length=numbers[1];
        if(length<0)return false;
        if(key=="kp"&&length==0)return false;
        return offset+length<=fileSize;
    }

    public int IndexAtTime(double milliseconds){
        if(Times.Count==0)return 0;
        int low=0,high=Times.Count-1;
        while(low<high){
            int middle=(low+high+1)/2;
            if(Times[middle]<=milliseconds)low=middle;else high=middle-1;
        }
        return low;
    }

    FileStream OpenStream(string name,ref FileStream stream){
        if(stream==null)stream=new FileStream(System.IO.Path.Combine(Path,name),FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);
        return stream;
    }

    static byte[] ReadBlock(FileStream stream,long offset,long length){
        if(stream==null||length<=0)return null;
        var buffer=new byte[length];
        stream.Seek(offset,SeekOrigin.Begin);
        int read=0;
        while(read<buffer.Length){
            int got=stream.Read(buffer,read,buffer.Length-read);
            if(got<=0)return null;
            read+=got;
        }
        return buffer;
    }

    public ReplayFrame Frame(int index){
        if(index<0||index>=Times.Count)return null;
        var frame=new ReplayFrame{Sequence=Sequences[index],TimeMs=Times[index],People=People[index]};
        try{
            byte[] ir=ReadBlock(OpenStream("ir.bin",ref irStream),irOffset[index],irLength[index]);
            if(ir!=null)frame.Image=ReplayFormat.FromJpeg(ir);
            if(depthOffset[index]>=0){
                byte[] packed=ReadBlock(OpenStream("depth.bin",ref depthStream),depthOffset[index],depthLength[index]);
                if(packed!=null){
                    byte[] raw=ReplayFormat.ZlibDecompress(packed);
                    if(raw.Length==Width*Height*2){
                        frame.Depth=new ushort[Width*Height];
                        Buffer.BlockCopy(raw,0,frame.Depth,0,raw.Length);
                        frame.DepthWidth=Width;frame.DepthHeight=Height;
                    }
                }
            }
            if(kpOffset[index]>=0){
                byte[] payload=ReadBlock(OpenStream("keypoints.bin",ref kpStream),kpOffset[index],kpLength[index]);
                if(payload!=null&&payload.Length>1)
                    frame.Keypoints=json.Deserialize<Dictionary<string,object>>(Encoding.UTF8.GetString(payload));
            }
        }catch(Exception){
            frame.Dispose();
            throw;
        }
        return frame;
    }

    public void Dispose(){
        foreach(var stream in new[]{irStream,depthStream,kpStream}){
            try{if(stream!=null)stream.Dispose();}catch(Exception){}
        }
        irStream=depthStream=kpStream=null;
    }

    static string Text(Dictionary<string,object> data,string name){
        object value;
        return data!=null&&data.TryGetValue(name,out value)&&value!=null?Convert.ToString(value):"";
    }

    static long Number(Dictionary<string,object> data,string name){
        object value;
        if(data!=null&&data.TryGetValue(name,out value)&&value!=null){
            long parsed;
            if(long.TryParse(Convert.ToString(value),out parsed))return parsed;
        }
        return 0;
    }
}

/// <summary>给界面自检造一个会话：C# 写、C# 读，证明读取端认这套格式。</summary>
public static class ReplayFixture {
    public static string Write(string sessionsRoot,string name,int frames,Dictionary<string,object> keypoints){
        string directory=Path.Combine(sessionsRoot,name);
        Directory.CreateDirectory(directory);
        int width=640,height=480;
        var ir=new List<byte[]>();
        var depth=new List<byte[]>();
        var kp=new List<byte[]>();
        for(int index=0;index<frames;index++){
            using(var image=new Bitmap(width,height)){
                using(var graphics=Graphics.FromImage(image)){
                    graphics.Clear(Color.FromArgb(40+index*10,40+index*10,40+index*10));
                    using(var brush=new SolidBrush(Color.White))graphics.FillRectangle(brush,200,100,60,40);
                }
                ir.Add(ReplayFormat.AsJpeg(image));
            }
            var plane=new byte[width*height*2];
            for(int i=0;i<width*height;i++){
                ushort value=(ushort)(1000+index);
                plane[i*2]=(byte)(value&0xFF);plane[i*2+1]=(byte)(value>>8);
            }
            depth.Add(ReplayFormat.ZlibCompress(plane));
            var sample=new Dictionary<string,object>(keypoints);
            sample["sequence"]=index+1;
            kp.Add(new UTF8Encoding(false).GetBytes(new JavaScriptSerializer().Serialize(sample)));
        }
        using(var irFile=new FileStream(Path.Combine(directory,"ir.bin"),FileMode.Create))
        using(var depthFile=new FileStream(Path.Combine(directory,"depth.bin"),FileMode.Create))
        using(var kpFile=new FileStream(Path.Combine(directory,"keypoints.bin"),FileMode.Create))
        using(var indexFile=new StreamWriter(Path.Combine(directory,"frames.jsonl"),false,new UTF8Encoding(false))){
            for(int index=0;index<frames;index++){
                long irAt=irFile.Position,depthAt=depthFile.Position,kpAt=kpFile.Position;
                irFile.Write(ir[index],0,ir[index].Length);
                depthFile.Write(depth[index],0,depth[index].Length);
                kpFile.Write(kp[index],0,kp[index].Length);
                indexFile.Write(string.Format(System.Globalization.CultureInfo.InvariantCulture,
                    "{{\"seq\":{0},\"t\":{1},\"ir\":[{2},{3}],\"depth\":[{4},{5}],\"kp\":[{6},{7}],\"people\":1}}\n",
                    index+1,index*100,irAt,ir[index].Length,depthAt,depth[index].Length,kpAt,kp[index].Length));
            }
        }
        var manifest=new Dictionary<string,object>{
            {"format",1},{"state","finished"},{"session",name},{"source","autotest fixture"},
            {"started_at","2026-01-01T00:00:00"},{"ended_at","2026-01-01T00:00:10"},
            {"image_size",new object[]{width,height}},
            {"ir_encoding","jpeg-gray-q92"},{"depth_encoding","zlib-uint16-le"},
            {"keypoints_encoding","json-utf8"},{"frames",frames},{"dropped",0},
            {"bytes",0},{"duration_s",(frames-1)*0.1},{"stop_reason","unit"},
            {"depth_scale_m",null},{"depth_scale_verified",false},
            {"pose_backend","mediapipe"},{"hand_backend","rtmpose"}};
        File.WriteAllText(Path.Combine(directory,"session.json"),
            new JavaScriptSerializer().Serialize(manifest),new UTF8Encoding(false));
        return directory;
    }
}

public partial class StationForm {
    ReplaySession replay;
    int replayIndex=-1; bool replayPlaying; bool replayGuarded;
    readonly System.Diagnostics.Stopwatch replayClock=new System.Diagnostics.Stopwatch();
    double replayBaseMs; double replayRate=1.0;
    ushort[] replayDepth; int replayDepthWidth,replayDepthHeight;
    string replayRoot; DateTime lastSessionScan=DateTime.MinValue; string sessionSignature="";
    readonly ListView sessionList=new ListView();
    readonly LiveImageBox replayPicture=new LiveImageBox();
    readonly TrackBar replayTrack=new TrackBar();
    readonly Label replayInfo=new Label(), replayMeta=new Label(), replayProbe=new Label();
    readonly Button replayPlay=new Button(), replayFirst=new Button(), replayPrev=new Button();
    readonly Button replayNext=new Button(), replayLast=new Button(), replayRefresh=new Button();
    readonly ComboBox replaySpeed=new ComboBox();
    readonly CheckBox replaySkeleton=new CheckBox();
    System.Windows.Forms.Timer replayTimer;

    string ReplayRoot(){
        if(replayRoot!=null)return replayRoot;
        return Path.Combine(root,"outputs","sessions");
    }

    static string DurationText(double milliseconds){
        double seconds=Math.Max(0,milliseconds)/1000.0;
        return ((int)(seconds/60)).ToString("00")+":"+(seconds%60).ToString("00.0");
    }

    static string SizeText(long bytes){
        if(bytes>=1024L*1024*1024)return (bytes/(1024.0*1024*1024)).ToString("0.00")+" GB";
        if(bytes>=1024*1024)return (bytes/(1024.0*1024)).ToString("0.0")+" MB";
        if(bytes>=1024)return (bytes/1024.0).ToString("0")+" KB";
        return bytes+" B";
    }

    static Button ReplayButton(string text,int width){
        var button=new Button{Text=text,Width=width,Height=26,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),
            Font=new Font("Microsoft YaHei UI",8.5f),Margin=new Padding(0,0,6,0)};
        button.FlatAppearance.BorderSize=0;
        return button;
    }


    // 把选中的会话导出成动捕数据（npy/csv/meta）。只写数据文件，不引入 FreeMoCap 代码：
    // 它是 AGPL-3.0，打包进来会传染，而且需要多相机与非实时处理。
    void ExportMocapForSelected(){
        try{
            if(sessionList.SelectedItems.Count==0){UiLog("先在列表里选一个会话，再导出动捕数据");return;}
            string path=Convert.ToString(sessionList.SelectedItems[0].Tag);
            if(string.IsNullOrEmpty(path)||!Directory.Exists(path)){UiLog("会话目录不存在："+path);return;}
            string python=Path.Combine(root,"runtime","python.exe");
            string script=Path.Combine(root,"app","export_mocap.py");
            if(!File.Exists(python)||!File.Exists(script)){UiLog("缺少导出脚本或 python");return;}
            var start=new ProcessStartInfo(python,"\""+script+"\" \""+path+"\""){WorkingDirectory=Path.Combine(root,"app"),UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true};
            SetStartEnv(start,"PYTHONPATH",String.Join(";",new string[]{".",Path.Combine(root,"app","pose-win-deps"),
                Path.Combine(root,"app","hand21-deps"),Path.Combine(root,"app","thview_station")}));
            SetStartEnv(start,"PYTHONIOENCODING","utf-8");
            using(var process=Process.Start(start)){
                string output=process.StandardOutput.ReadToEnd();
                string error=process.StandardError.ReadToEnd();
                process.WaitForExit(120000);
                if(process.ExitCode!=0){
                    UiLog("动捕导出失败："+(error.Length>0?error:output));
                    MessageBox.Show("导出失败：\n"+(error.Length>0?error:output),"导出动捕数据");
                    return;
                }
                string folder=Path.Combine(path,"mocap_export");
                UiLog("动捕数据已导出："+folder);
                MessageBox.Show("已导出到：\n"+folder+"\n\n含 mocap_pose33.npy / .csv / meta 与导入说明。","导出动捕数据");
            }
        }catch(Exception error){UiLog("动捕导出异常："+error.Message);}
    }

    void BuildReplayPage(TabPage page){
        page.BackColor=Color.FromArgb(10,16,24);
        var left=new Panel{Dock=DockStyle.Left,Width=306,BackColor=Color.FromArgb(13,21,31),Padding=new Padding(10,10,10,8)};
        var head=new Label{Text="会话录制",Dock=DockStyle.Top,Height=26,ForeColor=Color.White,
            Font=new Font("Microsoft YaHei UI",10f,FontStyle.Bold)};
        var hint=new Label{Text="录制在“实时感知”右侧面板：点“● 开始录制”，停止即生成一个会话。",
            Dock=DockStyle.Top,Height=38,ForeColor=Color.FromArgb(130,160,180),Font=new Font("Microsoft YaHei UI",8f)};
        var buttons=new FlowLayoutPanel{Dock=DockStyle.Bottom,Height=34,FlowDirection=FlowDirection.LeftToRight,WrapContents=false};
        replayRefresh.Text="刷新列表";replayRefresh.Width=84;replayRefresh.Height=26;replayRefresh.FlatStyle=FlatStyle.Flat;
        replayRefresh.BackColor=Color.FromArgb(24,40,57);replayRefresh.ForeColor=Color.FromArgb(206,224,238);
        replayRefresh.Font=new Font("Microsoft YaHei UI",8.5f);replayRefresh.FlatAppearance.BorderSize=0;
        replayRefresh.Click+=(s,e)=>RefreshReplaySessions(true);
        var openFolder=ReplayButton("打开目录",84);
        openFolder.Click+=(s,e)=>OpenFolder(ReplayRoot());
        var exportMocap=ReplayButton("导出动捕数据",104);
        exportMocap.Click+=(s,e)=>ExportMocapForSelected();
        buttons.Controls.Add(replayRefresh);buttons.Controls.Add(openFolder);buttons.Controls.Add(exportMocap);
        sessionList.Dock=DockStyle.Fill;sessionList.View=View.Details;sessionList.FullRowSelect=true;
        sessionList.MultiSelect=false;sessionList.HideSelection=false;sessionList.GridLines=false;
        sessionList.BorderStyle=BorderStyle.None;sessionList.Font=new Font("Microsoft YaHei UI",8.5f);
        sessionList.BackColor=Color.FromArgb(9,15,22);sessionList.ForeColor=Color.FromArgb(226,238,246);
        sessionList.Columns.Add("会话",126);sessionList.Columns.Add("帧",42);
        sessionList.Columns.Add("时长",60);sessionList.Columns.Add("大小",58);
        sessionList.SelectedIndexChanged+=(s,e)=>{
            if(replayGuarded||sessionList.SelectedItems.Count==0)return;
            var item=sessionList.SelectedItems[0];
            string path=Convert.ToString(item.Tag);
            if(path==null||path.Length==0)return;
            OpenReplaySession(path);
        };
        left.Controls.Add(sessionList);left.Controls.Add(buttons);left.Controls.Add(hint);left.Controls.Add(head);

        var right=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(8,13,20)};
        var transport=new Panel{Dock=DockStyle.Bottom,Height=96,BackColor=Color.FromArgb(19,33,46)};
        var controls=new FlowLayoutPanel{Dock=DockStyle.Top,Height=34,FlowDirection=FlowDirection.LeftToRight,
            WrapContents=false,Padding=new Padding(8,5,8,0)};
        replayFirst.Text="|◀";replayFirst.Width=36;
        replayPrev.Text="◀";replayPrev.Width=36;
        replayPlay.Text="播放 ▶";replayPlay.Width=78;
        replayNext.Text="▶";replayNext.Width=36;
        replayLast.Text="▶|";replayLast.Width=36;
        var transportButtons=new[]{replayFirst,replayPrev,replayPlay,replayNext,replayLast};
        foreach(var button in transportButtons){
            button.Height=26;button.FlatStyle=FlatStyle.Flat;button.BackColor=Color.FromArgb(24,40,57);
            button.ForeColor=Color.FromArgb(206,224,238);button.Font=new Font("Microsoft YaHei UI",8.5f);
            button.FlatAppearance.BorderSize=0;button.Margin=new Padding(0,0,6,0);
            controls.Controls.Add(button);
        }
        replayPlay.BackColor=Theme.Accent;replayPlay.ForeColor=Color.FromArgb(6,12,18);
        replayPlay.Click+=(s,e)=>ToggleReplay();
        replayFirst.Click+=(s,e)=>SeekReplay(0);
        replayPrev.Click+=(s,e)=>SeekReplay(replayIndex-1);
        replayNext.Click+=(s,e)=>SeekReplay(replayIndex+1);
        replayLast.Click+=(s,e)=>SeekReplay(replay==null?0:replay.Count-1);
        replaySpeed.Items.AddRange(new object[]{"0.5×","1×","2×","4×"});
        replaySpeed.SelectedIndex=1;replaySpeed.DropDownStyle=ComboBoxStyle.DropDownList;
        replaySpeed.Width=62;replaySpeed.Margin=new Padding(4,0,10,0);
        replaySpeed.SelectedIndexChanged+=(s,e)=>{
            replayRate=replaySpeed.SelectedIndex==0?0.5:(replaySpeed.SelectedIndex==1?1.0:(replaySpeed.SelectedIndex==2?2.0:4.0));
            if(replayPlaying)ReplayPlay();
        };
        controls.Controls.Add(replaySpeed);
        replaySkeleton.Text="叠加骨骼";replaySkeleton.Width=104;replaySkeleton.Height=26;
        replaySkeleton.ForeColor=Color.FromArgb(198,220,236);replaySkeleton.Checked=true;
        replaySkeleton.CheckedChanged+=(s,e)=>{if(replayIndex>=0)ShowReplayFrame(replayIndex);};
        controls.Controls.Add(replaySkeleton);
        var trackHost=new Panel{Dock=DockStyle.Top,Height=34,Padding=new Padding(14,2,14,0)};
        replayTrack.Dock=DockStyle.Fill;replayTrack.Minimum=0;replayTrack.Maximum=0;
        replayTrack.TickStyle=TickStyle.None;replayTrack.BackColor=Color.FromArgb(19,33,46);
        replayTrack.ValueChanged+=(s,e)=>{
            if(replayGuarded||replay==null)return;
            ShowReplayFrame(replayTrack.Value);
            if(replayPlaying)ReplayPlay();
        };
        trackHost.Controls.Add(replayTrack);
        replayInfo.Dock=DockStyle.Top;replayInfo.Height=20;replayInfo.ForeColor=Color.FromArgb(150,180,200);
        replayInfo.Font=new Font("Consolas",9f);replayInfo.Text="还没有选择会话";replayInfo.Padding=new Padding(10,0,0,0);
        transport.Controls.Add(replayInfo);transport.Controls.Add(trackHost);transport.Controls.Add(controls);

        var stage=new ViewportPanel{Dock=DockStyle.Fill,Padding=new Padding(8)};
        replayPicture.Dock=DockStyle.Fill;replayPicture.BackColor=Theme.Viewport;
        replayPicture.SizeMode=PictureBoxSizeMode.Zoom;
        replayPicture.MouseMove+=(s,e)=>ReplayProbe(e.Location);
        replayPicture.MouseLeave+=(s,e)=>{replayProbe.Visible=false;};
        replayProbe.AutoSize=true;replayProbe.Visible=false;replayProbe.BackColor=Color.FromArgb(160,0,0,0);
        replayProbe.ForeColor=Color.FromArgb(255,236,120);replayProbe.Font=new Font("Consolas",9f);
        replayMeta.AutoSize=false;replayMeta.Dock=DockStyle.Top;replayMeta.Height=24;
        replayMeta.ForeColor=Color.FromArgb(140,170,192);replayMeta.Padding=new Padding(12,4,0,0);
        replayMeta.Font=new Font("Microsoft YaHei UI",8.5f);replayMeta.Text="";
        stage.Controls.Add(replayPicture);stage.Controls.Add(replayProbe);stage.Controls.Add(replayMeta);
        replayProbe.BringToFront();
        right.Controls.Add(stage);right.Controls.Add(transport);
        page.Controls.Add(right);page.Controls.Add(left);

        replayTimer=new System.Windows.Forms.Timer{Interval=40};
        replayTimer.Tick+=(s,e)=>ReplayTick();
        page.Enter+=(s,e)=>RefreshReplaySessions(true);
        RefreshReplaySessions(true);
    }

    void RefreshReplaySessions(bool force){
        if(sessionList==null)return;
        var now=DateTime.UtcNow;
        if(!force&&(now-lastSessionScan).TotalSeconds<2.5)return;
        lastSessionScan=now;
        string directory=ReplayRoot();
        var rows=new List<string[]>();
        var paths=new List<string>();
        if(Directory.Exists(directory)){
            var folders=Directory.GetDirectories(directory);
            Array.Sort(folders,StringComparer.Ordinal);Array.Reverse(folders);
            var json=new JavaScriptSerializer();
            foreach(var folder in folders){
                string manifest=Path.Combine(folder,"session.json");
                if(!File.Exists(manifest))continue;
                try{
                    var data=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(manifest,Encoding.UTF8));
                    if(data==null)continue;
                    long bytes=0;
                    foreach(string name in new[]{"ir.bin","depth.bin","keypoints.bin"}){
                        try{bytes+=new FileInfo(Path.Combine(folder,name)).Length;}catch(Exception){}
                    }
                    string state=Value(data,"state","");
                    double seconds=0;object duration;
                    if(data.TryGetValue("duration_s",out duration)&&duration!=null)double.TryParse(Convert.ToString(duration),out seconds);
                    rows.Add(new string[]{
                        Path.GetFileName(folder)+(state=="recording"?"（录制中）":""),
                        Value(data,"frames","0"),
                        DurationText(seconds*1000),
                        SizeText(bytes)});
                    paths.Add(folder);
                }catch(Exception){}
            }
        }
        string signature=rows.Count+"|"+(rows.Count>0?rows[0][0]+"|"+rows[0][1]:"");
        if(!force&&signature==sessionSignature)return;
        sessionSignature=signature;
        string keep=replay==null?null:replay.Path;
        replayGuarded=true;
        sessionList.BeginUpdate();
        sessionList.Items.Clear();
        for(int index=0;index<rows.Count;index++){
            var item=new ListViewItem(rows[index]);
            item.Tag=paths[index];
            item.BackColor=index%2==0?Color.FromArgb(9,15,22):Color.FromArgb(15,24,35);
            sessionList.Items.Add(item);
            if(keep!=null&&string.Equals(keep,paths[index],StringComparison.OrdinalIgnoreCase))item.Selected=true;
        }
        sessionList.EndUpdate();
        replayGuarded=false;
        if(rows.Count==0)replayInfo.Text="还没有会话：先在实时页点“● 开始录制”，停止后会出现在这里";
    }

    void OpenReplaySession(string path){
        if(replay!=null){replay.Dispose();replay=null;}
        replayIndex=-1;
        try{
            replay=ReplaySession.Open(path);
        }catch(Exception error){
            UiLog("回放打开失败："+error.Message);
            replayInfo.Text="打不开这个会话："+error.Message;
            return;
        }
        replayGuarded=true;
        replayTrack.Maximum=Math.Max(0,replay.Count-1);
        replayTrack.Value=0;
        replayGuarded=false;
        string depthNote=replay.DepthScaleM>0
            ?"深度 uint16 已标定 "+replay.DepthScaleM.ToString("0.0000000")+" m/单位"
            :"深度 uint16 未标定（SDK 原始单位）";
        replayMeta.Text="IR jpeg 8 位 · "+depthNote
            +" · 模型 "+(replay.PoseBackend.Length>0?replay.PoseBackend:"未记录")
            +" + "+(replay.HandBackend.Length>0?replay.HandBackend:"未记录")
            +(replay.Truncated>0?(" · 忽略未写完整 "+replay.Truncated+" 帧"):"");
        if(replay.Count==0){
            var oldImage=replayPicture.Image;replayPicture.Image=null;if(oldImage!=null)oldImage.Dispose();
            replayDepth=null;
            replayInfo.Text="这个会话没有完整落盘的帧（可能刚开始录就停了）";
            return;
        }
        ShowReplayFrame(0);
        UiLog("打开回放："+path+" 帧数 "+replay.Count+" 时长 "+DurationText(replay.DurationMs));
    }

    void ShowReplayFrame(int index){
        if(replay==null||replay.Count==0)return;
        if(index<0)index=0;
        if(index>replay.Count-1)index=replay.Count-1;
        ReplayFrame frame;
        try{
            frame=replay.Frame(index);
        }catch(Exception error){
            replayInfo.Text="这一帧解码失败："+error.Message;
            return;
        }
        if(frame==null)return;
        replayIndex=index;
        replayDepth=frame.Depth;replayDepthWidth=frame.DepthWidth;replayDepthHeight=frame.DepthHeight;
        Bitmap shown=frame.Image;
        if(shown!=null){
            frame.Image=null;            // 交给画框，后面统一释放
            if(replaySkeleton.Checked&&frame.Keypoints!=null){
                var composed=StationRenderer.Compose(shown,frame.Keypoints,useChinese);
                if(composed!=null&&!ReferenceEquals(composed,shown)){shown.Dispose();shown=composed;}
            }
            var applied=ApplyPaneViews(shown);
            var old=replayPicture.Image;
            replayPicture.Image=applied;
            if(old!=null)old.Dispose();
        }
        frame.Dispose();
        replayGuarded=true;
        replayTrack.Value=Math.Min(replayTrack.Maximum,index);
        replayGuarded=false;
        replayInfo.Text="帧 "+(index+1)+"/"+replay.Count
            +" · "+DurationText(frame.TimeMs)+" / "+DurationText(replay.DurationMs)
            +(frame.People>=0?(" · "+frame.People+" 人"):"")
            +" · 序列 "+frame.Sequence
            +(replay.DepthScaleM>0?"":" · 距离未标定，深度按 SDK 原始单位");
    }

    void SeekReplay(int index){
        if(replay==null||replay.Count==0)return;
        ShowReplayFrame(index);
        if(replayPlaying)ReplayPlay();
    }

    void ToggleReplay(){
        if(replayPlaying)ReplayPause();else ReplayPlay();
    }

    void ReplayPlay(){
        if(replay==null||replay.Count<2)return;
        if(replayIndex>=replay.Count-1)ShowReplayFrame(0);
        replayBaseMs=replay.TimeMs(replayIndex);
        replayClock.Restart();
        replayPlaying=true;
        replayPlay.Text="暂停 ⏸";
        replayTimer.Start();
    }

    void ReplayPause(){
        replayPlaying=false;
        replayClock.Stop();
        if(replayTimer!=null)replayTimer.Stop();
        replayPlay.Text="播放 ▶";
    }

    void ReplayTick(){
        if(!replayPlaying||replay==null)return;
        if(replay.Count==0){ReplayPause();return;}
        // 按墙上时间定位帧号，而不是"每 tick 加一"：定时器抖动不会让回放越走越慢。
        double now=replayBaseMs+replayClock.Elapsed.TotalMilliseconds*replayRate;
        if(now>=replay.DurationMs){ShowReplayFrame(replay.Count-1);ReplayPause();return;}
        int index=replay.IndexAtTime(now);
        if(index!=replayIndex)ShowReplayFrame(index);
    }

    void ReplayProbe(Point client){
        if(replayDepth==null||replayDepthWidth<=0){
            replayProbe.Visible=false;
            return;
        }
        PointF normalized;
        if(!replayPicture.TryImagePoint(client,out normalized)){
            replayProbe.Visible=false;
            return;
        }
        // 画面可能被整体旋转/镜像过，深度数组仍是相机原始朝向，坐标要跟着转回去。
        if(rotateWhole){normalized=new PointF(1f-normalized.X,1f-normalized.Y);}
        if(mirrorWhole){normalized=new PointF(1f-normalized.X,normalized.Y);}
        int x=(int)(normalized.X*replayDepthWidth);
        int y=(int)(normalized.Y*replayDepthHeight);
        if(x<0||y<0||x>=replayDepthWidth||y>=replayDepthHeight){replayProbe.Visible=false;return;}
        int value=replayDepth[y*replayDepthWidth+x];
        double scale=replay==null?0:replay.DepthScaleM;
        replayProbe.Text=value==0
            ?"深度：无效点"
            :(scale>0?("深度 "+value+" → "+(value*scale).ToString("0.00")+" m")
                     :("深度 "+value+" 单位（SDK 原始，未标定）"));
        replayProbe.Location=new Point(client.X+14,client.Y+10);
        replayProbe.Visible=true;replayProbe.BringToFront();
    }
}
