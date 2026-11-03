// 泰合 Taihe · TH-MS01 红外感知台：StationShell 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

public static class Theme {
    public static readonly Color Ink = Color.FromArgb(24, 34, 45);
    public static readonly Color Muted = Color.FromArgb(110, 124, 138);
    public static readonly Color Accent = Color.FromArgb(45, 140, 255);
    public static readonly Color Header = Color.FromArgb(18, 30, 42);
    public static readonly Color HeaderEdge = Color.FromArgb(38, 56, 74);
    public static readonly Color Viewport = Color.FromArgb(10, 28, 46);
    public static readonly Color Rail = Color.FromArgb(22, 35, 48);
    public static readonly Color RailButton = Color.FromArgb(34, 50, 66);
    public static readonly Color Card = Color.White;
    public static readonly Color CardEdge = Color.FromArgb(220, 227, 233);
    public static readonly Color Ok = Color.FromArgb(38, 166, 91);
    public static readonly Color BadgeIdle = Color.FromArgb(40, 54, 68);
    public static readonly Color BadgeOk = Color.FromArgb(20, 96, 120);
    public static readonly Color TabSelected = Color.FromArgb(19, 33, 46);
    public static readonly Color TabIdle = Color.FromArgb(13, 23, 32);
    public static readonly Color Warn = Color.FromArgb(230, 162, 60);
}

// WinForms' PictureBox invalidates its whole client area every time Image is
// swapped, and at camera rate that reads as flicker. This one keeps the same
// Image property but paints itself, double buffered, with a fixed interpolation
// so the picture does not shimmer between frames.
public class LiveImageBox : PictureBox {
    PointF? highlight;
    // ROI 编辑叠加：已提交区域、正在画的草稿、橡皮筋预览点、选中态。
    List<RoiRegion> roiRegions;
    RoiRegion roiDraft;
    RoiRegion roiSelected;
    PointF? roiRubber;
    bool roiEditMode;
    public LiveImageBox(){
        SetStyle(ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|
                 ControlStyles.UserPaint|ControlStyles.ResizeRedraw,true);
    }
    public void SetHighlight(PointF? point){
        if(point.HasValue==highlight.HasValue&&(!point.HasValue||point.Value==highlight.Value))return;
        highlight=point;Invalidate();
    }
    // Client point -> normalized image point, honouring the letterboxed zoom.
    public bool TryImagePoint(Point client,out PointF normalized){
        normalized=PointF.Empty;
        var image=Image;
        if(image==null)return false;
        var box=Fit(image.Width,image.Height,ClientRectangle);
        if(box.IsEmpty||!box.Contains(client))return false;
        normalized=new PointF((client.X-box.X)/(float)box.Width,(client.Y-box.Y)/(float)box.Height);
        return true;
    }
    static Rectangle Fit(int iw,int ih,Rectangle area){
        if(iw<=0||ih<=0)return Rectangle.Empty;
        float scale=Math.Min((float)area.Width/iw,(float)area.Height/ih);
        int w=Math.Max(1,(int)(iw*scale)),h=Math.Max(1,(int)(ih*scale));
        return new Rectangle(area.X+(area.Width-w)/2,area.Y+(area.Height-h)/2,w,h);
    }
    protected override void OnPaint(PaintEventArgs e){
        var g=e.Graphics;
        g.Clear(BackColor);
        var image=Image;
        if(image==null)return;
        g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.Bilinear;
        g.PixelOffsetMode=System.Drawing.Drawing2D.PixelOffsetMode.Half;
        var box=Fit(image.Width,image.Height,ClientRectangle);
        if(box.IsEmpty)return;
        g.DrawImage(image,box);
        if(highlight.HasValue&&highlight.Value.X>=0){
            float x=box.X+highlight.Value.X*box.Width,y=box.Y+highlight.Value.Y*box.Height;
            float r=Math.Max(9f,box.Width/26f);
            using(var pen=new Pen(Color.FromArgb(255,236,0),2f))g.DrawEllipse(pen,x-r,y-r,r*2,r*2);
            using(var cross=new Pen(Color.FromArgb(150,255,236,0))) {
                g.DrawLine(cross,x-r*1.7f,y,x+r*1.7f,y);
                g.DrawLine(cross,x,y-r*1.7f,x,y+r*1.7f);
            }
        }
        DrawRoi(g);
    }
    // 在 letterbox 后的图像矩形内绘制 ROI 区域、草稿与选中高亮，坐标与
    // TryImagePoint 完全对称（同一 Fit 矩形），画出来和鼠标命中的位置一致。
    void DrawRoi(Graphics g){
        if(roiRegions==null&&roiDraft==null)return;
        var image=Image;if(image==null)return;
        var box=Fit(image.Width,image.Height,ClientRectangle);
        if(box.IsEmpty)return;
        if(roiRegions!=null){
            foreach(var r in roiRegions){
                if(r.Points.Count<2)continue;
                var pts=r.Points.ConvertAll(p=>new PointF(box.X+p.X*box.Width,box.Y+p.Y*box.Height));
                bool sel=(r==roiSelected);
                Color stroke=sel?Color.FromArgb(230,162,60):Color.FromArgb(45,140,255);
                if(r.Closed&&r.Points.Count>=3){
                    using(var brush=new SolidBrush(Color.FromArgb(sel?60:34,stroke.R,stroke.G,stroke.B)))g.FillPolygon(brush,pts.ToArray());
                }
                using(var pen=new Pen(stroke,sel?2.5f:1.8f))
                    if(r.Closed)g.DrawPolygon(pen,pts.ToArray());else g.DrawLines(pen,pts.ToArray());
                using(var hb=new SolidBrush(stroke))
                    foreach(var p in pts)g.FillRectangle(hb,p.X-3,p.Y-3,6,6);
                if(r.Points.Count>0){
                    var c=pts[0];
                    using(var font=new Font("Microsoft YaHei UI",9f,FontStyle.Bold))
                    using(var tb=new SolidBrush(Color.FromArgb(235,245,255)))
                    using(var bg=new SolidBrush(Color.FromArgb(150,0,0,0))){
                        var s=g.MeasureString(r.Name,font);
                        g.FillRectangle(bg,c.X,c.Y-s.Height-4,s.Width+6,s.Height+4);
                        g.DrawString(r.Name,font,tb,c.X+3,c.Y-s.Height-2);
                    }
                }
            }
        }
        if(roiDraft!=null&&roiDraft.Points.Count>0){
            var pts=roiDraft.Points.ConvertAll(p=>new PointF(box.X+p.X*box.Width,box.Y+p.Y*box.Height));
            using(var pen=new Pen(Color.FromArgb(120,255,170),1.6f){DashStyle=DashStyle.Dash})
                if(roiDraft.Points.Count>=3)g.DrawPolygon(pen,pts.ToArray());else g.DrawLines(pen,pts.ToArray());
            if(roiRubber.HasValue){
                var rp=new PointF(box.X+roiRubber.Value.X*box.Width,box.Y+roiRubber.Value.Y*box.Height);
                using(var lpen=new Pen(Color.FromArgb(120,255,170),1.2f))g.DrawLine(lpen,pts[pts.Count-1],rp);
                using(var hb=new SolidBrush(Color.FromArgb(120,255,170)))g.FillRectangle(hb,rp.X-3,rp.Y-3,6,6);
            }
            using(var hb=new SolidBrush(Color.FromArgb(120,255,170)))
                foreach(var p in pts)g.FillRectangle(hb,p.X-3,p.Y-3,6,6);
        }
    }
    public void SetRoiRegions(List<RoiRegion> regions){roiRegions=regions;Invalidate();}
    public List<RoiRegion> GetRoiRegions(){return roiRegions;}
    public void SetRoiDraft(RoiRegion draft){roiDraft=draft;Invalidate();}
    public RoiRegion GetRoiDraft(){return roiDraft;}
    public void SetRoiRubber(PointF? p){roiRubber=p;Invalidate();}
    public void SetRoiEditMode(bool on){roiEditMode=on;Invalidate();}
    public void SetRoiSelected(RoiRegion sel){roiSelected=sel;Invalidate();}
    public bool TryRoiNormalized(Point client,out PointF normalized){return TryImagePoint(client,out normalized);}
    public PointF RoiNormalizedToClient(PointF n){
        var image=Image;if(image==null)return PointF.Empty;
        var box=Fit(image.Width,image.Height,ClientRectangle);
        if(box.IsEmpty)return PointF.Empty;
        return new PointF(box.X+n.X*box.Width,box.Y+n.Y*box.Height);
    }
    public bool RoiVertexAt(Point client,float tol,out RoiRegion region,out int index){
        region=null;index=-1;
        if(roiRegions==null)return false;
        foreach(var r in roiRegions){
            for(int i=0;i<r.Points.Count;i++){
                PointF c=RoiNormalizedToClient(r.Points[i]);
                if(Math.Abs(c.X-client.X)<=tol&&Math.Abs(c.Y-client.Y)<=tol){region=r;index=i;return true;}
            }
        }
        return false;
    }
    public bool RoiRegionAt(Point client,out RoiRegion region){
        region=null;if(roiRegions==null)return false;
        PointF n;if(!TryImagePoint(client,out n))return false;
        foreach(var r in roiRegions){if(PointInPolygon(r.Points,n)){region=r;return true;}}
        return false;
    }
    static bool PointInPolygon(List<PointF> pts,PointF p){
        if(pts==null||pts.Count<3)return false;
        bool inside=false;int n=pts.Count;
        for(int i=0,j=n-1;i<n;j=i++){
            double xi=pts[i].X,yi=pts[i].Y,xj=pts[j].X,yj=pts[j].Y;
            if(((yi>p.Y)!=(yj>p.Y))&&(p.X<(xj-xi)*(p.Y-yi)/(yj-yi)+xi))inside=!inside;
        }
        return inside;
    }
}

public class ViewportPanel : Panel {
    public ViewportPanel(){
        SetStyle(ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.UserPaint|ControlStyles.ResizeRedraw,true);
        BackColor=Theme.Viewport;
    }
    protected override void OnPaint(PaintEventArgs e){
        var g=e.Graphics;g.Clear(BackColor);g.SmoothingMode=SmoothingMode.AntiAlias;
        using(var pen=new Pen(Color.FromArgb(26,56,84))){for(int x=0;x<Width;x+=56)g.DrawLine(pen,x,0,x,Height);for(int y=0;y<Height;y+=56)g.DrawLine(pen,0,y,Width,y);}
        using(var axis=new Pen(Color.FromArgb(46,92,136),1.2f)){
            int cx=Width/2,cy=Height/2;g.DrawLine(axis,cx,0,cx,Height);g.DrawLine(axis,0,cy,Width,cy);g.DrawEllipse(axis,cx-3,cy-3,6,6);
        }
        using(var font=new Font("Consolas",8.5f))
        using(var brush=new SolidBrush(Color.FromArgb(96,132,168))){
            g.DrawString("Y-Axis",font,brush,10,Height/2-18);g.DrawString("X-Axis",font,brush,Width-70,Height-26);
        }
        base.OnPaint(e);
    }
}

public class RailButton : Button {
    public RailButton(string text,string tip,EventHandler click){
        Text=text;Width=42;Height=36;FlatStyle=FlatStyle.Flat;BackColor=Theme.RailButton;ForeColor=Color.Gainsboro;
        Font=new Font("Microsoft YaHei UI",9f);Margin=new Padding(0,2,0,0);TabStop=false;Cursor=Cursors.Hand;
        FlatAppearance.BorderColor=Theme.HeaderEdge;FlatAppearance.MouseOverBackColor=Color.FromArgb(48,72,96);
        Click+=click;var tipHost=new ToolTip();tipHost.SetToolTip(this,tip);
    }
}

public class Badge : Label {
    public Badge(){AutoSize=false;Height=22;TextAlign=ContentAlignment.MiddleCenter;ForeColor=Color.White;
        Font=new Font("Microsoft YaHei UI",8.5f);Padding=new Padding(8,0,8,0);}
    public void Set(string text,Color back){Text=text;BackColor=back;}
}

public partial class StationForm {
    /// <summary>整图旋转/镜像：预览是一张 IR 图，不能再按两半切开处理。</summary>
    Bitmap ApplyPaneViews(Bitmap source){
        try{
            if(!rotateWhole&&!mirrorWhole)return source;
            if(rotateWhole)source.RotateFlip(RotateFlipType.Rotate180FlipNone);
            if(mirrorWhole)source.RotateFlip(RotateFlipType.RotateNoneFlipX);
            return source;
        }catch(Exception){return source;}
    }
    void RefreshRightPaneMode(){
        if(drawerTab==4&&depthView.Visible)Refresh3DPane();
        try{PushOsc();}catch(Exception){}
        if(rightPaneMode.SelectedIndex==1&&(depthView.Visible||DualPaneVisible()))RefreshSkeletonPane();
    }
    /// <summary>第二块画面（双画面）用的副本：源图仍归抽屉那边管，这里只复制。</summary>
    void SetSecondPaneImage(Bitmap source){
        if(!DualPaneVisible())return;
        Bitmap copy=null;
        try{if(source!=null)copy=new Bitmap(source);}catch(Exception){}
        var old=panePicture.Image;
        panePicture.Image=copy;
        if(old!=null)old.Dispose();
    }
    void RefreshSecondPane(bool force){
        if(!DualPaneVisible())return;
        SetPaneCaption(rightPaneMode.SelectedIndex==1
            ?"骨骼（黑底，同帧）"
            :"深度图（SDK 原始值）");
        if(rightPaneMode.SelectedIndex==1)RefreshSkeletonPane();
        else RefreshDepthPane(force);
    }
    // 第二画面标题栏在双画面模式下只有 200 多像素宽，右边还要放"深度图/骨骼"下拉框，
    // 14 个字的标题必然被切成"骨骼（黑底，同"。规则：放得下写全称，放不下写短名，
    // 具体选了什么由旁边的下拉框表达，不再靠截断的标题。
    string paneCaptionFull="",paneCaptionBrief="";
    void SetPaneCaption(string full){
        paneCaptionFull=full;
        paneCaptionBrief=full.StartsWith("骨骼")?"骨骼":"深度";
        ApplyPaneCaption();
    }
    void ApplyPaneCaption(){
        if(paneCaption==null)return;
        // 用完整的标题文字去量，而不是量"当前显示的这段"——否则一旦切成短名，
        // 再量自己就是"放得下"，永远回不到全称。
        string full=paneCaptionFull.Length>0?paneCaptionFull:"深度图（SDK 原始值）";
        string brief=paneCaptionBrief.Length>0?paneCaptionBrief:"深度";
        int need=TextRenderer.MeasureText(full,paneCaption.Font).Width;
        paneCaption.Text=Lang.T(need<=paneCaption.Width-8?full:brief);
    }
    // 聚焦：数一下当前有几个人（供"聚焦下一人"循环）
    int FocusablePersonCount(){
        if(lastKeypoints==null)return 0;
        object people;
        if(!lastKeypoints.TryGetValue("people",out people)||!(people is System.Collections.IEnumerable)||people is string)return 0;
        int n=0;
        foreach(var item in (System.Collections.IEnumerable)people){n++;}
        return n;
    }
    // OSC：每帧把关键点发出去（Enabled 时才发）
    void PushOsc(){
        if(!StationOsc.Enabled||lastKeypoints==null)return;
        StationOsc.SendFrame(lastKeypoints);
    }
    // 3D 骨骼：用 ToF 深度当 Z，正交投影。见 Station3D.cs。
    // ---- 背景替换（隐私增强）-------------------------------------------------
    // 用 ToF 深度把"人"那一层从 IR 原图里抹掉，只留背景，再把骨架画上去。
    // 这样原图里根本没有人 —— 比"不录原图"更进一步：现场实时画面也看不到人。
    // 判定"人"用的是关节的原始深度值（range33.raw），不依赖米制标定。
    public bool BackgroundRemoval;
    void ApplyBackgroundRemoval(Bitmap frame){
        if(!BackgroundRemoval||legacyDir==null||lastKeypoints==null)return;
        try{
            double personRaw=MedianPersonDepth(lastKeypoints);
            if(personRaw<=0)return;
            string path=Path.Combine(legacyDir,"latest_depth16.raw");
            if(!File.Exists(path))return;
            byte[] raw;
            using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
            using(var memory=new MemoryStream()){stream.CopyTo(memory);raw=memory.ToArray();}
            int expected=frame.Width*frame.Height*2;
            if(raw.Length<expected)return;
            double lo=personRaw*0.75, hi=personRaw*1.30;
            // 用 LockBits + Marshal.Copy 而不是 unsafe 指针：本项目编译不开 /unsafe。
            var rect=new Rectangle(0,0,frame.Width,frame.Height);
            var data=frame.LockBits(rect,System.Drawing.Imaging.ImageLockMode.ReadWrite,
                System.Drawing.Imaging.PixelFormat.Format32bppArgb);
            try{
                int stride=data.Stride;
                byte[] pixels=new byte[stride*frame.Height];
                System.Runtime.InteropServices.Marshal.Copy(data.Scan0,pixels,0,pixels.Length);
                for(int y=0;y<frame.Height;y++){
                    int row=y*stride;
                    for(int x=0;x<frame.Width;x++){
                        int di=(y*frame.Width+x)*2;
                        double d=raw[di]|(raw[di+1]<<8);
                        if(d>=lo&&d<=hi){
                            int px=row+x*4;
                            // 抹成暗灰，保留一点轮廓感但看不清是谁
                            pixels[px]=(byte)(pixels[px]/4+18);
                            pixels[px+1]=(byte)(pixels[px+1]/4+18);
                            pixels[px+2]=(byte)(pixels[px+2]/4+18);
                        }
                    }
                }
                System.Runtime.InteropServices.Marshal.Copy(pixels,0,data.Scan0,pixels.Length);
            }finally{frame.UnlockBits(data);}
        }catch(Exception){}
    }
    /// <summary>取第一个人所有有效关节的深度中位数（SDK 原始单位）。</summary>
    static double MedianPersonDepth(System.Collections.Generic.Dictionary<string,object> keypoints){
        var values=new List<double>();
        object people;
        if(!keypoints.TryGetValue("people",out people)||!(people is System.Collections.IEnumerable)||people is string)return 0;
        foreach(var item in (System.Collections.IEnumerable)people){
            var person=item as Dictionary<string,object>;
            if(person==null)continue;
            object ranges;
            if(!person.TryGetValue("range33",out ranges)||!(ranges is System.Collections.IEnumerable)||ranges is string)break;
            foreach(var r in (System.Collections.IEnumerable)ranges){
                var entry=r as Dictionary<string,object>;
                if(entry==null)continue;
                object v;
                if(entry.TryGetValue("value",out v)&&v!=null){
                    try{double d=Convert.ToDouble(v);if(d>0)values.Add(d);}catch(Exception){}
                }else if(entry.TryGetValue("raw",out v)&&v!=null){
                    try{double d=Convert.ToDouble(v);if(d>0)values.Add(d);}catch(Exception){}
                }
            }
            break;
        }
        if(values.Count==0)return 0;
        values.Sort();
        return values[values.Count/2];
    }
    void Refresh3DPane(){
        if(depthPicture==null)return;
        var canvas=new Bitmap(640,480);
        Station3D.Compose(canvas,lastKeypoints,useChinese);
        var old=depthPicture.Image;depthPicture.Image=canvas;if(old!=null)old.Dispose();
    }
    void RefreshSkeletonPane(){
        // Old-style view: black canvas with body/hand skeleton only, no IR.
        var canvas=new Bitmap(640,480);
        using(var clear=Graphics.FromImage(canvas))clear.Clear(Color.Black);
        bool hasData=false;
        if(lastKeypoints!=null){
            object value;
            if(lastKeypoints.TryGetValue("people",out value)&&value is System.Collections.IEnumerable&&!(value is string))
                foreach(var item in (System.Collections.IEnumerable)value){hasData=true;break;}
            if(!hasData&&lastKeypoints.TryGetValue("hands21",out value)&&value is System.Collections.IEnumerable&&!(value is string))
                foreach(var item in (System.Collections.IEnumerable)value){hasData=true;break;}
        }
        StationRenderer.LastError=null;
        var shown=ApplyPaneViews(StationRenderer.Compose(canvas,lastKeypoints,useChinese));
        if(!hasData){
            using(var g=Graphics.FromImage(shown))
            using(var font=new Font("Microsoft YaHei UI",12f))
            using(var brush=new SolidBrush(Color.FromArgb(120,150,170)))
                g.DrawString("等待骨骼数据…",font,brush,20,20);
        }
        var old=depthPicture.Image;depthPicture.Image=shown;if(old!=null)old.Dispose();
        SetSecondPaneImage(shown);
    }
    /// <summary>抽屉里的"深度图"页与第二块画面共用这一份加载逻辑，别写两遍。</summary>
    void RefreshDepthPane(bool force){
        if(legacyDir==null)return;
        string depthPath=Path.Combine(legacyDir,"latest_depth.png");
        if(!File.Exists(depthPath)){
            // Producer deletes the file when the stream stops; do not leave the
            // last depth frame frozen on either pane.
            if(depthPicture.Image!=null){var oldDepth=depthPicture.Image;depthPicture.Image=null;oldDepth.Dispose();}
            if(panePicture.Image!=null){var oldPane=panePicture.Image;panePicture.Image=null;oldPane.Dispose();}
            lastDepthStamp=DateTime.MinValue;
            return;
        }
        var depthStamp=File.GetLastWriteTimeUtc(depthPath);
        if(!force&&depthStamp==lastDepthStamp)return;
        try{
            byte[] bytes;
            using(var stream=new FileStream(depthPath,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
                using(var memory=new MemoryStream()){stream.CopyTo(memory);bytes=memory.ToArray();}
            }
            using(var source=new MemoryStream(bytes))
            using(var loaded=Image.FromStream(source)){
                var copy=new Bitmap(loaded);var shownDepth=ApplyPaneViews(copy);
                var oldDepth=depthPicture.Image;
                depthPicture.Image=shownDepth;if(oldDepth!=null)oldDepth.Dispose();
                SetSecondPaneImage(shownDepth);
            }
            lastDepthStamp=depthStamp;
        }catch(Exception){}
    }
    void SaveSnapshot(){
        if(picture.Image==null){Log("当前没有可保存的画面");return;}
        try{
            string directory=legacyDir??output??Path.Combine(root,"outputs");
            Directory.CreateDirectory(directory);
            string path=Path.Combine(directory,"snapshot_"+DateTime.Now.ToString("HHmmss_fff")+".png");
            picture.Image.Save(path,ImageFormat.Png);Log("已保存画面："+path);
        }catch(Exception error){Log(error.Message);}
    }
    void StyleTabs(){
        // The left rail is the navigation now. The old owner-drawn tab bar forced
        // a 116x30 strip back on screen, so keep the strip at zero height and let
        // ClipTabStrip remove it entirely.
        tabs.DrawMode=TabDrawMode.Normal;
        tabs.SizeMode=TabSizeMode.Fixed;
        tabs.ItemSize=new Size(0,1);
    }
    System.Management.ManagementObjectSearcher cameraSearcher;
    bool cameraEnumerated; DateTime cameraChecked=DateTime.MinValue;
    bool CheckCameraEnumerated(){
        // A demo machine usually has no MS01 driver installed; "相机未就绪" alone
        // sends people looking at the cable. WMI says which half is wrong.
        if((DateTime.UtcNow-cameraChecked).TotalSeconds<5)return cameraEnumerated;
        cameraChecked=DateTime.UtcNow;
        try{
            if(cameraSearcher!=null)cameraSearcher.Dispose();
            cameraSearcher=new System.Management.ManagementObjectSearcher(
                "SELECT Status FROM Win32_PnPEntity WHERE DeviceID LIKE '%VID_1D6B&PID_0102%' AND Status='OK'");
            using(var results=cameraSearcher.Get()){cameraEnumerated=results.Count>0;}
        }catch(Exception){cameraEnumerated=false;}
        return cameraEnumerated;
    }
    string CameraHint(){
        return CheckCameraEnumerated()
            ?"（系统能看到 MS01，但打不开：多半被其他程序占用，或该接口未绑定 WinUSB 驱动）"
            :"（系统没有枚举到 MS01 USB 设备：换数据线/USB 口，或在演示机先装厂商 MS01 驱动）";
    }
    List<string> Ms01Devices(){
        var found=new List<string>();
        try{
            using(var searcher=new System.Management.ManagementObjectSearcher(
                "SELECT Name,Status,DeviceID FROM Win32_PnPEntity WHERE DeviceID LIKE '%VID_1D6B&PID_0102%'")){
                foreach(System.Management.ManagementBaseObject item in searcher.Get()){
                    string status=Convert.ToString(item["Status"]);
                    string id=Convert.ToString(item["DeviceID"])??"";
                    if(status!="OK"||id.Length==0)continue;
                    // Interface children (…&MI_00) describe the same cable run;
                    // only the composite entry carries the unit's serial number.
                    if(id.IndexOf("&MI_",StringComparison.OrdinalIgnoreCase)>=0)continue;
                    int cut=id.LastIndexOf('\\');
                    string serial=cut>=0?id.Substring(cut+1):id;
                    found.Add(Convert.ToString(item["Name"])+"  序列号 "+serial);
                }
            }
        }catch(Exception){}
        return found;
    }
    void UiLog(string message){
        message=Lang.LogText(message);   // 日志恒为英文（用户要求）
        try{string dir=Path.Combine(root,"outputs");Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir,"station_ui.log"),DateTime.Now.ToString("HH:mm:ss ")+message+Environment.NewLine);}catch(Exception){}
    }
    // ---------------- legacy backend (payload from E:\zi\app\MS01.exe) ----------------
    string LegacyRoot(){return Path.Combine(root,"legacy","MS01_Windows_Portable");}
    ProcessJob legacyJob;
    void KillStaleLegacy(){
        // A previous page may have died without closing its capture child; that
        // child keeps the USB device, so the next start fails. Only processes
        // whose command line or path points at this package are touched.
        try{
            string legacyRoot=LegacyRoot();
            // Only the local viewer/capture pair owns the USB camera. Matching
            // every python under the package would also kill a running GPU
            // service or an annotation prefill job.
            string query="Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -and $_.CommandLine -like '*"+legacyRoot+"*' -and $_.CommandLine -notlike '*--image*' -and ($_.CommandLine -like '*ms01_detail_viewer_v4.py*' -or $_.CommandLine -like '*portable_start.py*')) -or ($_.Name -in @('ms01_live_capture.exe','ms01_capture_win.exe') -and $_.ExecutablePath -like '*"+legacyRoot+"*') } | ForEach-Object { $_.ProcessId }";
            var psi=new ProcessStartInfo("powershell","-NoProfile -Command \""+query+"\""){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true};
            using(var queryProcess=Process.Start(psi)){
                string ids=queryProcess.StandardOutput.ReadToEnd();queryProcess.WaitForExit(4000);
                foreach(var part in ids.Split(new char[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)){
                    int pid;if(int.TryParse(part.Trim(),out pid)){
                        try{Process.Start(new ProcessStartInfo("taskkill","/T /F /PID "+pid){UseShellExecute=false,CreateNoWindow=true});Log("清理残留进程 "+pid);}catch(Exception){}
                    }
                }
            }
        }catch(Exception){}
    }
    // The speed preset no longer picks a network: the model selectors in the
    // connect dialog do that, so "流畅" cannot silently swap the body model.
    // 高级参数：config/advanced_args.txt 里 key=value，覆盖启动参数的硬编码默认值。
    // 文件不存在或没有该键时用 fallback（保持旧行为不变）。数值一律用 InvariantCulture，
    // 否则小数逗号地区会拼出 --pose-conf 0,40 让 python 报错。
    string AdvancedArg(string key,string fallback){
        try{
            string path=Path.Combine(root,"config","advanced_args.txt");
            if(!File.Exists(path))return fallback;
            foreach(string line in File.ReadAllLines(path)){
                int eq=line.IndexOf('=');
                if(eq<=0)continue;
                if(!string.Equals(line.Substring(0,eq).Trim(),key,StringComparison.OrdinalIgnoreCase))continue;
                string value=line.Substring(eq+1).Trim();
                if(value.Length==0)continue;
                // 只放行安全字符，避免有人往配置里写 -- 让命令行注入别的参数
                foreach(char c in value)if(!(char.IsDigit(c)||c=='.'||c=='-'||c=='+'))return fallback;
                return value;
            }
        }catch(Exception){}
        return fallback;
    }
    string PerfPreset(out string poseScale,out string handEvery){
        switch(perfMode.SelectedIndex){
            case 0:poseScale="1.0";handEvery="1";return "精细";
            case 2:poseScale="0.75";handEvery="3";return "流畅";
            default:poseScale="0.75";handEvery="2";return "均衡";
        }
    }
    // CIGPose 两段式：姿态模型 + YOLOX 检测器。路径固定，缺任一个就不让选（避免启动才报错）。
    string CigPoseModelPath(){return Path.Combine(root,"app","body-gpu-models","cigpose","cigpose-l_coco-wholebody_384x288.onnx");}
    string CigPoseDetectorPath(){return Path.Combine(root,"app","body-gpu-models","cigpose","yolox_nano.onnx");}
    string BodyModelArgs(string key){
        switch(key){
            case "mp_lite":return " --pose-backend mediapipe --pose-landmarker lite";
            case "mp_heavy":return " --pose-backend mediapipe --pose-landmarker heavy";
            case "yolo":return " --pose-backend yolo --pose-model "+Q(Path.Combine(root,"app","yolo26n-pose.onnx"));
            case "rtmw":return " --pose-backend rtmw";

            case "cigpose":return " --pose-backend cigpose"

                +" --pose-model "+Q(CigPoseModelPath())

                +" --pose-detector "+Q(CigPoseDetectorPath());
            default:return " --pose-backend mediapipe --pose-landmarker full";
        }
    }
    // 环境块里同名不同大小写的变量（HTTPS_PROXY / https_proxy 在装了代理工具的机器上
    // 很常见）会让 ProcessStartInfo.EnvironmentVariables 抛 ArgumentException
    // "已添加项"，整条启动链就断在这一行赋值上，操作员只看到"本机识别失败"。
    // 这些变量多数父进程已经有了，漏设一个也不能拦住启动。
    static void SetStartEnv(ProcessStartInfo start,string name,string value){
        try{start.EnvironmentVariables[name]=value;}catch(ArgumentException){}
    }
    System.Windows.Forms.Timer temperatureTimer;
    string sensorTemperature="--";
    volatile bool temperatureBusy;
    void StartTemperaturePolling(){
        if(temperatureTimer!=null)return;
        temperatureTimer=new System.Windows.Forms.Timer{Interval=10000};
        temperatureTimer.Tick+=(s,e)=>System.Threading.Tasks.Task.Run(()=>RefreshTemperature());
        temperatureTimer.Start();
        System.Threading.Tasks.Task.Run(()=>RefreshTemperature());
    }
    void RefreshTemperature(){
        // ms01_open() takes the USB device. Opening it while the recognition
        // process is streaming can drop frames or fail, so only probe when the
        // SDK is idle, and never overlap two probes.
        if(temperatureBusy||legacyProc!=null||worker!=null)return;
        temperatureBusy=true;
        try{
            string script=Path.Combine(root,"app","thview_station","sensor_temp.py");
            if(!File.Exists(script)){sensorTemperature="--";return;}
            var start=new ProcessStartInfo(Path.Combine(root,"runtime","python.exe"),"-u "+Q(script)){
                UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
                WorkingDirectory=root};
            using(var process=Process.Start(start)){
                // Read both pipes asynchronously: a child that dies on a full
                // stderr pipe must not block the UI thread forever.
                var stdout=process.StandardOutput.ReadToEndAsync();
                var stderr=process.StandardError.ReadToEndAsync();
                if(!process.WaitForExit(8000)){try{process.Kill();}catch(Exception){}}
                string output=stdout.Result;
                // ms01_open prints the whole device-configuration block first, so
                // the JSON is the last line, not the whole stream.
                string payload=null;
                foreach(var line in output.Split(new char[]{'\r','\n'},StringSplitOptions.RemoveEmptyEntries)){
                    string trimmed=line.Trim();
                    if(trimmed.StartsWith("{")&&trimmed.EndsWith("}"))payload=trimmed;
                }
                if(payload==null){sensorTemperature="--";return;}
                var data=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(payload);
                object ok,celsius;
                if(data.TryGetValue("ok",out ok)&&Convert.ToBoolean(ok)&&data.TryGetValue("celsius",out celsius)){
                    sensorTemperature=Convert.ToString(celsius)+" °C";
                }else{
                    sensorTemperature="--";
                }
            }
        }catch(Exception){sensorTemperature="--";}
        finally{temperatureBusy=false;}
    }
    System.Windows.Forms.Timer deviceTimer;
    bool cameraPresent;
    void StartDeviceWatch(){
        if(deviceTimer!=null)return;
        deviceTimer=new System.Windows.Forms.Timer{Interval=5000};
        deviceTimer.Tick+=(s,e)=>System.Threading.Tasks.Task.Run(()=>PollCamera());
        deviceTimer.Start();
        System.Threading.Tasks.Task.Run(()=>PollCamera());
    }
    void PollCamera(){
        try{
            string query="Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '*1D6B*0102*' } | Select-Object -First 1 | ForEach-Object { 'yes' }";
            var start=new ProcessStartInfo("powershell","-NoProfile -Command \""+query+"\""){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true};
            using(var process=Process.Start(start)){
                string output=process.StandardOutput.ReadToEnd();
                process.WaitForExit(4000);
                cameraPresent=output.Trim()=="yes";
            }
        }catch(Exception){cameraPresent=false;}
        try{
            if(IsDisposed)return;
            BeginInvoke(new Action(()=>{
                if(legacyProc==null){
                    string state=cameraPresent?"相机已连接（未开始识别）":"相机未连接：请检查 USB/驱动";
                    statusItem.Text=state+" | 传感器温度 "+sensorTemperature;
                }
            }));
        }catch(Exception){}
    }
    string DiagnosticsText(){
        var lines=new System.Text.StringBuilder();
        lines.AppendLine("泰合 Taihe · TH-MS01 红外感知台");
        lines.AppendLine("程序目录：" + root);
        lines.AppendLine("相机：" + (cameraPresent?"已枚举":"未枚举（检查 USB/驱动）"));
        lines.AppendLine("传感器温度：" + sensorTemperature + "（寄存器 0x33C8 原值，无标定曲线）");
        lines.AppendLine("本机识别：" + (legacyProc==null?"未运行":"运行中 pid="+legacyProc.Id));
        if(legacyDir!=null)lines.AppendLine("输出目录：" + legacyDir);
        lines.AppendLine("人数：" + legacyPeople + "  骨骼：" + legacyBody + "/33  手指：" + legacyHands + " 手 / " + legacyFingers + " 点");
        lines.AppendLine("推理：" + inferFps.ToString("0.0") + " fps  显示：" + displayFps.ToString("0.0") + " fps");
        lines.AppendLine("会话录制：" + RecordSummaryText());
        string presetScale,presetHand;string presetName=PerfPreset(out presetScale,out presetHand);
        lines.AppendLine("性能档位：" + presetName + "  人体模型：" + bodyModel.Text + "  手部模型：" + handModel.Text);
        lines.AppendLine("检测置信度：" + poseConf.Value.ToString("0.00"));
        lines.AppendLine("模型：pose_landmarker_full.task / yolo26n-pose.onnx / RTMDet+RTMPose hand5");
        lines.AppendLine("日志：files\\outputs\\station_ui.log  崩溃：files\\outputs\\ui_crash.log");
        return lines.ToString();
    }
    void ShowDiagnostics(){
        var box=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Both,WordWrap=false,Dock=DockStyle.Fill,
            BackColor=Color.FromArgb(10,16,24),ForeColor=Color.Gainsboro,Font=new Font("Consolas",9.5f),Text=DiagnosticsText()};
        var window=new Form{Text="诊断信息",ClientSize=new Size(680,360),StartPosition=FormStartPosition.CenterParent,BackColor=Color.FromArgb(14,22,31),Font=Font};
        window.Controls.Add(box);
        window.Show(this);
    }
    void ExportResult(){
        try{
            if(lastKeypoints==null){MessageBox.Show("当前没有可导出的结果","导出");return;}
            string directory=legacyDir??Path.Combine(root,"outputs");
            Directory.CreateDirectory(directory);
            string path=Path.Combine(directory,"result_"+DateTime.Now.ToString("HHmmss")+".json");
            File.WriteAllText(path,json.Serialize(lastKeypoints),new System.Text.UTF8Encoding(false));
            Log("已导出结果："+path);
            MessageBox.Show("已导出：\n"+path,"导出");
        }catch(Exception error){MessageBox.Show(error.Message,"导出");}
    }
    void StartLegacy(){
        if(closing||legacyProc!=null||busy)return;
        // ms01_open() has no arguments, so with two cameras attached the SDK
        // picks one and the operator cannot tell which. Refuse instead of
        // silently demoing the wrong device.
        var attached=Ms01Devices();
        if(attached.Count>1){
            UiLog("检测到 "+attached.Count+" 台 MS01，已拒绝自动连接："+string.Join(" | ",attached.ToArray()));
            MessageBox.Show(this,"检测到 "+attached.Count+" 台 MS01 相机：\n"+string.Join("\n",attached.ToArray())+
                "\n\n厂商 SDK 的 ms01_open() 没有参数，无法指定打开哪一台，随机连上不算可用交付。\n请只保留一台连接（其余拔掉或在设备管理器里禁用），再点本机识别。",
                "需要选择相机",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return;
        }
        if(attached.Count==0)UiLog("未检测到 MS01（VID_1D6B&PID_0102）：按 2 秒重试，插上即自动恢复");
        UiLog("本机识别：开始");
        KillStaleLegacy();
        try{
            string python=Path.Combine(root,"runtime","python.exe");
            string script=Path.Combine(root,"app","ms01_detail_viewer_v4.py");
            if(!File.Exists(python)||!File.Exists(script))
                throw new Exception("找不到本机识别入口：\n"+script+"\n请确认 files 完整。");
            legacyDir=Path.Combine(root,"outputs","local_"+DateTime.Now.ToString("HHmmss"));
            Directory.CreateDirectory(legacyDir);
            try{File.Delete(Path.Combine(legacyDir,"stop.request"));}catch(Exception){}
            // 重连（相机掉线自动重试）时把录制意图重新写一遍：控制文件在新目录里。
            WriteRecordControl();
            // Confidence values stay the shipped defaults; the body and hand
            // networks come from the connect dialog selectors.
            string poseScale,handEvery;
            string preset=PerfPreset(out poseScale,out handEvery);
            string bodyKey=BodyModelKey();
            string handKey=HandModelKey();
            bool useGpu=execDevice.SelectedIndex==1;
            if(useGpu&&!HasGpuProvider()){
                // 说清楚再让用户决定，别静默跑 CPU —— 现场会以为在用显卡。
                var answer=MessageBox.Show(
                    "没有找到 GPU 运行库：gpu-deps\\onnxruntime\\capi 里缺少 DirectML.dll。\n\n"
                    +"是：这次先用 CPU 启动\n否：取消启动，先装 GPU 运行库",
                    "GPU 检查",MessageBoxButtons.YesNo,MessageBoxIcon.Warning);
                if(answer!=DialogResult.Yes){
                    UiLog("已取消启动：GPU 运行库缺失");
                    state.Text="已取消启动：GPU 运行库缺失。";
                    return;
                }
                useGpu=false;
                execDevice.SelectedIndex=0;
                UiLog("GPU 运行库缺失，本次改用 CPU 启动");
            }
            string wantedBody,wantedHand;
            EffectiveModelKeys(useGpu,out wantedBody,out wantedHand);
            if(wantedBody!=bodyKey){
                Log("GPU 模式：人体模型由 "+bodyModel.Text+" 换成 YOLO26n-pose（MediaPipe 只有 CPU 实现）");
                UiLog("GPU 模式下不跑 CPU 模型：人体已切到 YOLO26n-pose");
                bodyKey=wantedBody;
            }
            if(wantedHand!=handKey){
                Log("GPU 模式：手部模型换成 RTMPose（MediaPipe Hands 只有 CPU 实现）");
                handKey=wantedHand;
            }
            string args="-u "+Q(script)+" --native-capture --headless --rotate 180"
                       +" --hand-budget "+AdvancedArg("hand-budget","2")
                       +" --pose-conf "+poseConf.Value.ToString("0.00",System.Globalization.CultureInfo.InvariantCulture)
                       +" --pose-tracking "+AdvancedArg("pose-tracking","0.3")
                       +" --keep-seconds "+AdvancedArg("keep-seconds","10")
                       +" --pose-scale "+AdvancedArg("pose-scale",poseScale)
                       +" --hand-every "+AdvancedArg("hand-every",handEvery)
                       +" --hand-hits "+AdvancedArg("hand-hits","1")
                       +" --hold-ms "+AdvancedArg("hold-ms","300")
                       +" --duplicate-iou "+AdvancedArg("duplicate-iou","0.45")
                       +" --max-people "+AdvancedArg("max-people","4")
                       +" --hand-conf "+AdvancedArg("hand-conf","0.3")
                       +" --face-every "+AdvancedArg("face-every","2")
                       +" --export-hz 30 --raw-preview --depth-preview --stop-file "+Q(Path.Combine(legacyDir,"stop.request"))
                       +(bodyKey.StartsWith("mp_")?" --no-fallback":"");
            // 隐私档位：后端按档位过滤发布内容并决定是否落 IR/深度原图。
            args+=" --privacy "+(privacyMode==1?"body":privacyMode==2?"hands":privacyMode==3?"skeleton":"full");
            args+=" --hand-backend "+(handKey=="mp_hands"?"mediapipe":"rtmpose");
            // 面部是独立模型（MediaPipe FaceLandmarker，478 点），和人体模型无关：
            // 选 YOLO 也有脸。默认每 2 帧跑一次，菜单里关掉就不跑，省 CPU。
            if(faceMode>0)args+=" --faces --face-every 2";
            args+=BodyModelArgs(bodyKey);
            // A saved known-distance calibration switches the backend from raw
            // SDK units to metres; without it the ranges stay labelled as raw.
            if(depthScaleM>0)
                args+=" --depth-scale-m "+depthScaleM.ToString("0.0000000",System.Globalization.CultureInfo.InvariantCulture)+" --depth-scale-verified";
            args+=" --output-dir "+Q(legacyDir);
            UiLog("性能档位="+preset+" 人体模型="+bodyModel.Text+" 手部模型="+handModel.Text+" pose_scale="+poseScale+" hand_every="+handEvery);
            var start=new ProcessStartInfo(python,args){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,
                RedirectStandardOutput=true,RedirectStandardError=true};
            SetStartEnv(start,"PYTHONPATH",String.Join(";",new string[]{
                Path.Combine(root,"app"),Path.Combine(root,"app","pose-win-deps"),
                Path.Combine(root,"app","hand21-deps"),Path.Combine(root,"app","thview_station")}));
            SetStartEnv(start,"PYTHONIOENCODING","utf-8");
            // "auto" prefers CUDA, then DirectML, but never silently claims a
            // GPU when only the CPU provider exists (viewer falls back to CPU).
            SetStartEnv(start,"MS01_EXECUTION_PROVIDER",useGpu?"auto":"cpu-test");
            SetStartEnv(start,"MS01_GPU_DEPS",Path.GetFullPath(Path.Combine(root,"..","gpu-deps")));
            UiLog("执行设备="+(useGpu?"GPU(auto: CUDA→DirectML)":"CPU"));
            legacyProc=new Process{StartInfo=start};
            legacyProc.OutputDataReceived+=(s,e)=>{if(e.Data!=null)Log(e.Data);};
            legacyProc.ErrorDataReceived+=(s,e)=>{if(e.Data!=null&&e.Data.IndexOf("W0000")<0&&e.Data.IndexOf("INFO:")<0)Log(e.Data);};
            legacyJob=new ProcessJob();
            legacyProc.Start();legacyProc.BeginOutputReadLine();legacyProc.BeginErrorReadLine();
            UiLog("本机识别：进程已启动 pid="+legacyProc.Id+" out="+legacyDir);
            if(legacyJob.Attach(legacyProc))Log("后台进程已加入作业对象，关闭页面会一并结束。");
            lastLegacyStamp=DateTime.MinValue;legacyBody=legacyHands=legacyFingers=0;
            lastKeypointRead=DateTime.MinValue;lastKeypointStamp=DateTime.MinValue;keypointAgeMs=0;lastInferenceMs=0;
            connect.Enabled=false;disconnect.Enabled=true;role.Enabled=false;remote.Enabled=false;cameraIp.Enabled=false;
            provider.Enabled=false;fps.Enabled=false;token.Enabled=false;execDevice.Enabled=false;
            backendBadge.Set("后端 本机",Color.FromArgb(29,111,165));
            state.Text="旧版后端启动中……\n相机取流后显示骨骼与手指。";
            Log("启动旧版后端："+python);
        }catch(Exception error){legacyProc=null;UiLog("本机识别失败："+error);Log(error.Message);MessageBox.Show(error.Message,"本机识别");}
    }
    // GPU 运行库预检：gpu-deps\onnxruntime\capi 里必须有 DirectML/CUDA 的 provider。
    // 参考包里的 HasGpuProvider 只认 onnxruntime_providers_dml.dll，但 DirectML 版
    // onnxruntime 是把 EP 编进 onnxruntime.dll 的（只多一个 DirectML.dll），按那个
    // 写法会误判"没有 GPU"、直接劝人退回 CPU。这里三种文件认一个就行。
    bool HasGpuProvider(){
        try{
            var folders=new List<string>();
            folders.Add(Path.GetFullPath(Path.Combine(root,"..","gpu-deps")));
            folders.Add(Path.GetFullPath(Path.Combine(root,"gpu-deps")));
            string env=Environment.GetEnvironmentVariable("MS01_GPU_DEPS");
            if(!string.IsNullOrEmpty(env))folders.Add(env);
            foreach(var folder in folders){
                string capi=Path.Combine(folder,"onnxruntime","capi");
                if(!Directory.Exists(capi))continue;
                if(File.Exists(Path.Combine(capi,"DirectML.dll"))
                    ||File.Exists(Path.Combine(capi,"onnxruntime_providers_dml.dll"))
                    ||File.Exists(Path.Combine(capi,"onnxruntime_providers_cuda.dll")))return true;
            }
        }catch(Exception){}
        return false;
    }
    // GPU 模式下不许再用 MediaPipe 的模型：它们只有 CPU 实现，选了 GPU 也是白选。
    // 启动路径和自检都走这一处，别在两边各写一份判断。
    void EffectiveModelKeys(bool useGpu,out string bodyKey,out string handKey){
        bodyKey=BodyModelKey();handKey=HandModelKey();
        if(!useGpu)return;
        if(bodyKey.StartsWith("mp_"))bodyKey="yolo";
        if(handKey=="mp_hands")handKey="rtmpose";
    }
    // 兜底清扫：关窗时 python / 采集子进程偶尔杀不干净（taskkill 超时、进程正好在
    // 重启采集），界面关了它还在跑，文件也被占着。这里按"可执行文件路径"再扫一遍，
    // 只认本项目 runtime\python.exe 与 app\ms01_capture_win.exe，不碰别人家的 python。
    // 关窗兜底清扫：把"本项目目录下"的 python.exe 与 ms01*.exe 全找出来。
    // 上一版按两个精确路径匹配（app\ms01_capture_win.exe），可采集程序其实在
    // app\windows_capture\ms01_capture_win.exe —— 永远匹配不到，所以关窗后
    // 采集进程一直活着。现在改成"名字匹配 + 路径必须落在 root 之下"。
    // 判定"这个可执行文件是不是本项目的"：只认路径落在 root 之下。
    // 单独抽出来是为了能被自检直接断言（之前就是靠这条例，采集程序在
    // app\windows_capture\ 下，按 app\ms01_capture_win.exe 精确匹配永远不中）。
    bool IsOwnedPath(string exe){
        if(string.IsNullOrEmpty(exe))return false;
        try{
            string rootFull=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar)+Path.DirectorySeparatorChar;
            return Path.GetFullPath(exe).StartsWith(rootFull,StringComparison.OrdinalIgnoreCase);
        }catch(Exception){return false;}
    }
    List<int> FindOwnedProcesses(){
        var found=new List<int>();
        try{
            using(var searcher=new System.Management.ManagementObjectSearcher(
                "SELECT ProcessId,ExecutablePath,CommandLine FROM Win32_Process WHERE Name='python.exe' OR Name LIKE 'ms01%'"))
            foreach(System.Management.ManagementBaseObject item in searcher.Get()){
                string exe=Convert.ToString(item["ExecutablePath"]);
                if(!IsOwnedPath(exe))continue;
                int pid;
                if(int.TryParse(Convert.ToString(item["ProcessId"]),out pid)&&pid!=Process.GetCurrentProcess().Id)found.Add(pid);
            }
        }catch(Exception error){Log("清扫进程失败（已忽略）："+error.Message);}
        return found;
    }
    int KillLeftovers(){
        int killed=0;
        // 扫两遍：第一遍杀 python 时，它可能在退出前又拉起采集子进程，
        // 隔 250 ms 再扫一次才收得干净。
        for(int pass=0;pass<2;pass++){
            var pids=FindOwnedProcesses();
            if(pids.Count==0)break;
            foreach(int pid in pids){
                try{
                    using(var process=Process.GetProcessById(pid)){
                        process.Kill();
                        process.WaitForExit(3000);
                        killed++;
                        Log("兜底清扫：已结束残留进程 pid="+pid+" "+process.ProcessName);
                    }
                }catch(Exception){}
            }
            if(pass==0)System.Threading.Thread.Sleep(250);
        }
        if(killed>0)UiLog("关闭时清理残留子进程 "+killed+" 个");
        return killed;
    }
    void StopLegacy(){
        if(legacyRetryTimer!=null){try{legacyRetryTimer.Stop();legacyRetryTimer.Dispose();}catch(Exception){}legacyRetryTimer=null;}
        legacyRetryPending=false;
        var process=legacyProc;legacyProc=null;
        var job=legacyJob;legacyJob=null;
        // Ask the viewer to close the SDK device itself; a hard kill leaves the
        // libusb handle wedged and the camera stops streaming until re-plugged.
        try{
            if(legacyDir!=null){Directory.CreateDirectory(legacyDir);File.WriteAllText(Path.Combine(legacyDir,"stop.request"),"stop");}
            if(process!=null){for(int i=0;i<30&&!process.HasExited;i++)System.Threading.Thread.Sleep(100);}
        }catch(Exception){}
        if(job!=null){try{job.KillAll();}catch(Exception){}}
        try{if(process!=null&&!process.HasExited){
            try{Process.Start(new ProcessStartInfo("taskkill","/T /F /PID "+process.Id){UseShellExecute=false,CreateNoWindow=true});}catch(Exception){}
            process.WaitForExit(4000);}}catch(Exception){}
        try{if(process!=null)process.Dispose();}catch(Exception){}
        if(job!=null){try{job.Dispose();}catch(Exception){}}
        legacyDir=null;lastLegacyStamp=DateTime.MinValue;
        ResetRecordingUi();
        connect.Enabled=true;disconnect.Enabled=false;role.Enabled=true;remote.Enabled=role.SelectedIndex==0;
        cameraIp.Enabled=role.SelectedIndex==0;provider.Enabled=true;fps.Enabled=role.SelectedIndex==0;token.Enabled=true;
        execDevice.Enabled=true;
        backendBadge.Set("后端 未连接",Color.FromArgb(120,132,144));
        bodyBadge.Set("骨骼 --/33",Color.FromArgb(120,132,144));
        handBadge.Set("手指 --",Color.FromArgb(120,132,144));
        fpsBadge.Set("-- fps",Color.FromArgb(120,132,144));
        state.Text="已断开";picture.Image=null;
        if(depthPicture.Image!=null){var oldDepth=depthPicture.Image;depthPicture.Image=null;oldDepth.Dispose();}
        if(panePicture.Image!=null){var oldPane=panePicture.Image;panePicture.Image=null;oldPane.Dispose();}
        lastDepthStamp=DateTime.MinValue;lastKeypointStamp=DateTime.MinValue;
        hudLeft.Text="等待连接";hudRight.Text="";
    }
    string ReadSharedText(string path){
        try{
            using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
                using(var reader=new StreamReader(stream,Encoding.UTF8))return reader.ReadToEnd();
            }
        }catch(IOException){return null;}catch(UnauthorizedAccessException){return null;}
    }
    // ---------------- 会话录制（回放页的数据来源） ----------------
    // 界面和识别进程之间只用一个文件对话：<输出目录>\record_control.txt 写 on/off，
    // 后端把它当成"想要的状态"而不是一次事件。这样相机掉线、识别进程被看门狗重启
    // 之后，操作员按下的录制意图还在，不会悄悄停录。
    bool recordWanted; DateTime lastRecordPoll=DateTime.MinValue;
    Dictionary<string,object> recordState;
    string RecordControlPath(){return legacyDir==null?null:Path.Combine(legacyDir,"record_control.txt");}
    void WriteRecordControl(){
        try{
            string path=RecordControlPath();
            if(path==null)return;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllText(path,recordWanted?"on":"off");
        }catch(Exception error){UiLog("录制控制写入失败："+error.Message);}
    }
    void ToggleRecording(){
        if(legacyProc==null||legacyDir==null){
            UiLog("先点“本机识别”，有画面之后才能录制会话");
            recordToggle.Text="● 开始录制";
            return;
        }
        recordWanted=!recordWanted;
        WriteRecordControl();
        recordToggle.Text=recordWanted?"● 正在开始…":"● 正在停止…";
        UiLog(recordWanted?"请求开始录制会话":"请求停止录制会话");
    }
    string RecordSummaryText(){
        if(recordState==null)return legacyProc==null?"未运行":"未录制";
        string state=Value(recordState,"state","unknown");
        if(state=="recording")return "录制中 "+Value(recordState,"frames","0")+" 帧 / "+Value(recordState,"seconds","0")+" s";
        if(state=="finished")return "已停止（"+Value(recordState,"stop_reason","-")+"）"+Value(recordState,"frames","0")+" 帧";
        return state;
    }
    void RefreshRecording(){
        if(recordToggle==null)return;
        if((DateTime.UtcNow-lastRecordPoll).TotalMilliseconds<400)return;
        lastRecordPoll=DateTime.UtcNow;
        string path=legacyDir==null?null:Path.Combine(legacyDir,"recording.json");
        Dictionary<string,object> data=null;
        if(path!=null&&File.Exists(path)){
            string text=ReadSharedText(path);
            if(text!=null&&text.Trim().Length>2){
                try{data=json.Deserialize<Dictionary<string,object>>(text);}catch(Exception){}
            }
        }
        recordState=data;
        string state=data==null?"unknown":Value(data,"state","unknown");
        double seconds=0;object value;
        if(data!=null&&data.TryGetValue("seconds",out value)&&value!=null)double.TryParse(Convert.ToString(value),out seconds);
        if(state=="recording"){
            recordToggle.Text="■ 停止录 "+(int)seconds+"s";
            recordToggle.BackColor=Color.FromArgb(150,42,48);
            recordToggle.ForeColor=Color.White;
        }else{
            recordToggle.Text=recordWanted?(legacyProc==null?"● 开始录制":"● 等待画面…"):"● 开始录制";
            recordToggle.BackColor=Color.FromArgb(24,40,57);
            recordToggle.ForeColor=Color.FromArgb(198,220,236);
        }
    }
    void ResetRecordingUi(){
        recordWanted=false;recordState=null;lastRecordPoll=DateTime.MinValue;
        if(recordToggle!=null){
            recordToggle.Text="● 开始录制";
            recordToggle.BackColor=Color.FromArgb(24,40,57);
            recordToggle.ForeColor=Color.FromArgb(198,220,236);
        }
    }
    string AnnotationProjectPath(){
        string saved=ReadSharedText(Path.Combine(root,"config","annotation_project.txt")).Trim();
        return saved;
    }
    void RememberAnnotationProject(string project){
        try{Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(Path.Combine(root,"config","annotation_project.txt"),project);}catch(Exception){}
    }
    void CaptureToAnnotationProject(){
        string source=legacyDir==null?null:Path.Combine(legacyDir,"latest_preview.png");
        if(source==null||!File.Exists(source)){UiLog("先点“本机识别”，有画面后才能抓取当前帧");return;}
        string project=AnnotationProjectPath();
        if(project.Length==0||!Directory.Exists(project)){
            using(var dialog=new System.Windows.Forms.FolderBrowserDialog{Description="选择标注项目文件夹（会在其中建立 images）"}){
                if(dialog.ShowDialog(this)!=System.Windows.Forms.DialogResult.OK)return;
                project=dialog.SelectedPath;RememberAnnotationProject(project);
            }
        }
        string target=Path.Combine(project,"images","ir_"+DateTime.Now.ToString("yyyyMMdd_HHmmss_fff")+".png");
        try{
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            File.Copy(source,target,true);
            UiLog("已抓取当前画面："+target+"；在标注窗口选这张后点“AI 预标注”");
        }catch(Exception error){UiLog("抓取失败："+error.Message);}
    }
    bool RenderPreview(string path,System.Collections.Generic.Dictionary<string,object> keypoints){
        try{
            // The producer rewrites this file every frame; decoding a half-written
            // PNG throws GDI+ "参数无效". Copy first, decode from memory.
            byte[] bytes;
            using(var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){
                using(var memory=new MemoryStream()){stream.CopyTo(memory);bytes=memory.ToArray();}
            }
            using(var source=new MemoryStream(bytes))
            using(var loaded=Image.FromStream(source)){
                var copy=new Bitmap(loaded);
                if(BackgroundRemoval)ApplyBackgroundRemoval(copy);
                var composed=StationRenderer.Compose(copy,keypoints,useChinese);
                var shown=ApplyPaneViews(composed);
                var old=picture.Image;picture.Image=shown;if(old!=null)old.Dispose();
            }
            return true;
        }catch(Exception){return false;}
    }
    void NotePreview(){
        var nowPreview=DateTime.UtcNow;
        if(lastPreviewAt!=DateTime.MinValue){
            double delta=(nowPreview-lastPreviewAt).TotalSeconds;
            if(delta>0.001)displayFps=displayFps*.7+(1/delta)*.3;
        }
        lastPreviewAt=nowPreview;
    }
    static readonly string[] BodyNames={
        "鼻尖","左眼内角","左眼中","左眼外角","右眼内角","右眼中","右眼外角","左耳","右耳","左嘴角","右嘴角",
        "左肩","右肩","左肘","右肘","左腕","右腕","左小指","左拇指","右小指","右拇指","左食指","右食指",
        "左髋","右髋","左膝","右膝","左踝","右踝","左脚跟","左脚尖","右脚跟","右脚尖"};
    static string RangeReason(string key){
        switch(key){
            case "low_2d_visibility":return "该点可见性低";
            case "competing_depth_surfaces":return "深度面冲突";
            case "depth_not_available":return "本帧无深度";
            case "local_surface":return "有效采样";
            case "":return "无数据";
            default:return key;
        }
    }
    static List<string[]> JointRows(Dictionary<string,object> data){
        var rows=new List<string[]>();
        if(data==null)return rows;
        object peopleValue;
        var people=data.TryGetValue("people",out peopleValue)?peopleValue as System.Collections.IEnumerable:null;
        Dictionary<string,object> first=null;
        int personCount=0;
        foreach(var item in people??new object[0]){
            var person=item as Dictionary<string,object>;
            if(person==null)continue;
            if(first==null)first=person;
            personCount++;
        }
        if(first!=null){
            object poseValue,ranges;
            var pose=first.TryGetValue("pose33_model",out poseValue)?poseValue as System.Collections.IEnumerable:null;
            var rangeList=first.TryGetValue("range33",out ranges)?ranges as System.Collections.IEnumerable:null;
            var rangeItems=new List<Dictionary<string,object>>();
            foreach(var entry in rangeList??new object[0]){
                var map=entry as Dictionary<string,object>;if(map!=null)rangeItems.Add(map);
            }
            var angleMap=AngleMap(first);
            int index=0;
            foreach(var point in pose??new object[0]){
                if(index>=33)break;
                var values=point as System.Collections.IEnumerable;
                var list=new List<double>();
                if(values!=null)foreach(var v in values)list.Add(Convert.ToDouble(v));
                var item=index<rangeItems.Count?rangeItems[index]:null;
                string name=index<BodyNames.Length?BodyNames[index]:"关节 "+index;
                string angle="",found;
                // TryGetValue 未命中会把 out 置 null，不能直接往已初始化的变量里取。
                if(angleMap.TryGetValue(name,out found)&&found!=null)angle=found;
                rows.Add(JointRow(name,list,item,angle));
                index++;
            }
            if(personCount>1)rows.Add(new string[]{"另有 "+(personCount-1)+" 人未列出","-","-","数据表只展开第 1 人","--","-","-"});
        }
        object handsValue;
        var hands=data.TryGetValue("hands21",out handsValue)?handsValue as System.Collections.IEnumerable:null;
        int handNumber=0;
        foreach(var entry in hands??new object[0]){
            var hand=entry as Dictionary<string,object>;if(hand==null)continue;
            handNumber++;
            object pointsValue,rangesValue;
            var points=hand.TryGetValue("points",out pointsValue)?pointsValue as System.Collections.IEnumerable:null;
            var rangeList=hand.TryGetValue("ranges21",out rangesValue)?rangesValue as System.Collections.IEnumerable:null;
            var rangeItems=new List<Dictionary<string,object>>();
            foreach(var r in rangeList??new object[0]){var map=r as Dictionary<string,object>;if(map!=null)rangeItems.Add(map);}
            object partValue;
            string part=hand.TryGetValue("part",out partValue)&&partValue!=null?Convert.ToString(partValue):"";
            string side=part=="left"?"左手":(part=="right"?"右手":"未归属手");
            string gesture=HandGesture(hand);
            int index=0;
            foreach(var point in points??new object[0]){
                if(index>=21)break;
                var values=point as System.Collections.IEnumerable;
                var list=new List<double>();
                if(values!=null)foreach(var v in values)list.Add(Convert.ToDouble(v));
                var item=index<rangeItems.Count?rangeItems[index]:null;
                // 手部点没有关节角，第 5 列放"这只手当前的手势"，只在第一行出现。
                rows.Add(JointRow(side+" "+(index+1)+" 点",list,item,index==0&&gesture.Length>0?gesture:""));
                index++;
            }
        }
        return rows;
    }
    static string[] JointRow(string name,List<double> point,Dictionary<string,object> range,string angle){
        string x="--",y="--",visible="--",distance="--",state="无数据";
        if(point.Count>=2){x=(point[0]*640).ToString("0");y=(point[1]*480).ToString("0");}
        if(point.Count>=4)visible=point[3].ToString("0.00");
        bool usable=point.Count>=4?point[3]>=.5:point.Count>=2;
        if(range!=null){
            object value;
            double parsed=0;bool hasRaw=false;
            if(range.TryGetValue("raw_value",out value)&&value!=null)hasRaw=double.TryParse(Convert.ToString(value),out parsed);
            double metersValue=0;bool hasMeters=false;
            if(range.TryGetValue("meters",out value)&&value!=null)hasMeters=double.TryParse(Convert.ToString(value),out metersValue);
            if(hasMeters)distance=(metersValue*100).ToString("0")+" cm";
            else if(hasRaw)distance=((int)parsed).ToString()+" → "+(parsed*0.1).ToString("0")+" cm*";
            object valid;bool ok=false;
            if(range.TryGetValue("valid",out valid)&&valid!=null)bool.TryParse(Convert.ToString(valid),out ok);
            string reason="";object reasonValue;
            if(range.TryGetValue("reason",out reasonValue)&&reasonValue!=null)reason=RangeReason(Convert.ToString(reasonValue));
            state=(ok?"有效":"不可用")+(reason.Length>0?" · "+reason:"");
        }
        if(!usable&&state=="无数据")state="不可用 · 该点可见性低";
        return new string[]{name,visible,distance,state,angle.Length>0?angle:"--",x,y};
    }

    // 角度取 Python 侧算好的值：三维角只在有内参时才有，图像平面角要标出来，
    // 别让操作员把投影角当成真实解剖角。
    static Dictionary<string,string> AngleMap(Dictionary<string,object> person){
        var map=new Dictionary<string,string>();
        object value;
        if(person==null||!person.TryGetValue("angles",out value))return map;
        var angles=value as Dictionary<string,object>;
        if(angles==null)return map;
        foreach(var pair in angles){
            var detail=pair.Value as Dictionary<string,object>;
            if(detail==null)continue;
            object degrees,plane;
            if(!detail.TryGetValue("angle_deg",out degrees)||degrees==null)continue;
            double parsed;
            if(!double.TryParse(Convert.ToString(degrees),out parsed))continue;
            bool flat=detail.TryGetValue("plane",out plane)&&Convert.ToString(plane)!="3d";
            map[pair.Key]=parsed.ToString("0")+"°"+(flat?"平":"");
        }
        return map;
    }
    static string HandGesture(Dictionary<string,object> hand){
        object value;
        if(hand==null||!hand.TryGetValue("gesture",out value))return "";
        var gesture=value as Dictionary<string,object>;
        if(gesture==null)return "";
        object label,certain;
        string text=gesture.TryGetValue("label",out label)&&label!=null?Convert.ToString(label):"";
        bool confirmed=gesture.TryGetValue("certain",out certain)&&certain!=null&&Convert.ToBoolean(certain);
        return confirmed?text:"";
    }
    List<string[]> lastJointRows=new List<string[]>();
    void RefreshJointTable(bool force){
        if(jointTable==null||!jointTable.Visible)return;
        var now=DateTime.UtcNow;
        if(!force&&(now-lastTableAt).TotalMilliseconds<250)return;
        lastTableAt=now;
        var rows=JointRows(lastKeypoints);
        lastJointRows=rows;
        jointTable.BeginUpdate();
        int selected=jointTable.SelectedIndices.Count>0?jointTable.SelectedIndices[0]:-1;
        jointTable.Items.Clear();
        int rowIndex=0;
        foreach(var row in rows){
            var item=new ListViewItem(row);
            item.BackColor=rowIndex%2==0?Color.FromArgb(9,15,22):Color.FromArgb(15,24,35);
            if(row.Length>3&&row[3].StartsWith("不可用"))item.ForeColor=Color.FromArgb(150,170,188);
            jointTable.Items.Add(item);rowIndex++;
        }
        if(selected>=0&&selected<jointTable.Items.Count)jointTable.Items[selected].Selected=true;
        jointTable.EndUpdate();
    }
    void HighlightSelectedJoint(){
        if(jointTable.SelectedIndices.Count==0){picture.SetHighlight(null);return;}
        int index=jointTable.SelectedIndices[0];
        if(index<0||index>=lastJointRows.Count)return;
        double x,y;
        if(!double.TryParse(lastJointRows[index][5],out x)||!double.TryParse(lastJointRows[index][6],out y))return;
        var point=new PointF((float)(x/640f),(float)(y/480f));
        picture.SetHighlight(point);depthPicture.SetHighlight(point);
    }
    void ExportJointCsv(){
        RefreshJointTable(true);
        if(lastJointRows.Count==0){UiLog("本帧还没有关节数据可导出");return;}
        try{
            Directory.CreateDirectory(Path.Combine(root,"outputs"));
            string path=Path.Combine(root,"outputs","joint_data_"+DateTime.Now.ToString("yyyyMMdd_HHmmss")+".csv");
            var text=new StringBuilder();
            text.AppendLine("关节,可见性,距离(原始→按毫米换算;未现场标定),状态,角度(平=图像平面角),X像素,Y像素");
            foreach(var row in lastJointRows)text.AppendLine(string.Join(",",row));
            File.WriteAllText(path,text.ToString(),new UTF8Encoding(true));
            UiLog("已导出本帧关节数据："+path);
        }catch(Exception error){UiLog("导出失败："+error.Message);}
    }
    // 画面右上角那行只放"当前真正值得看"的两件事：手在做什么、哪个区域有几个人。
    // 都不成立时返回空串，别用占位符把 HUD 撑长。
    string OverlayText(){
        var parts=new List<string>();
        if(lastKeypoints!=null){
            object value;
            var hands=lastKeypoints.TryGetValue("hands21",out value)?value as System.Collections.IEnumerable:null;
            foreach(var item in hands??new object[0]){
                var hand=item as Dictionary<string,object>;
                string gesture=HandGesture(hand);
                if(gesture.Length==0)continue;
                object part;
                string side=hand!=null&&hand.TryGetValue("part",out part)&&part!=null?Convert.ToString(part):"";
                parts.Add((side=="left"?"左":(side=="right"?"右":""))+gesture);
            }
            if(lastKeypoints.TryGetValue("roi",out value)){
                var roi=value as Dictionary<string,object>;
                object text;
                if(roi!=null&&roi.TryGetValue("text",out text)&&text!=null){
                    string summary=Convert.ToString(text);
                    if(summary.Length>0&&summary!="无 ROI")parts.Add(summary);
                }
            }
        }
        return string.Join(" · ",parts.ToArray());
    }
    // 顶部状态胶囊：只在有变化时重画，400 ms 一次足够，别每帧刷四个 Badge。
    void RefreshStatusPills(){RefreshStatusPills(false);}
    void RefreshStatusPills(bool force){
        if(camBadge==null)return;
        var now=DateTime.UtcNow;
        if(!force&&(now-lastStatusAt).TotalMilliseconds<400)return;
        lastStatusAt=now;
        bool live=legacyProc!=null||worker!=null;
        camBadge.Set(live?"相机 已连接":"相机 未连接",live?Theme.BadgeOk:Theme.BadgeIdle);
        string exec=device.Text??"";
        int cut=exec.IndexOf('\n');
        if(cut>0)exec=exec.Substring(0,cut);
        exec=exec.Replace("执行设备：","").Trim();
        if(exec.Length==0)exec="未定";
        if(exec.Length>13)exec=exec.Substring(0,13);
        // 选了 GPU 却在跑 CPU（运行库缺失/初始化失败）：必须红着说，不能显示成正常。
        bool wantGpu=execDevice!=null&&execDevice.SelectedIndex==1;
        if(wantGpu&&exec.IndexOf("CPU",StringComparison.OrdinalIgnoreCase)>=0){
            execBadge.Set("GPU 未生效",Color.FromArgb(176,58,46));
        }else{
            execBadge.Set("执行 "+exec,live?Theme.BadgeOk:Theme.BadgeIdle);
        }
        // 距离与内参分开报：只标了距离就说"内参缺"，否则三维距离会被误读成已有。
        bool hasIntrinsics=false;
        try{hasIntrinsics=File.Exists(Path.Combine(root,"config","intrinsics.json"));}catch(Exception){}
        bool hasRange=depthScaleM>0;
        string calib=hasRange&&hasIntrinsics?"距离·内参 已标定"
            :hasRange?"距离已标定 · 内参缺"
            :hasIntrinsics?"内参已标定 · 距离缺"
            :"距离·内参 未标定";
        calibBadge.Set(calib,(hasRange&&hasIntrinsics)?Theme.BadgeOk:Theme.BadgeIdle);
        bool recording=recordWanted&&legacyProc!=null;
        recordBadge.Set(recording?"● 录制中":"未录制",recording?Color.FromArgb(150,42,48):Theme.BadgeIdle);
        // 传感器温度是 SDK 寄存器 0x33C8 的值（变量里已带单位），读不到就 --，
        // 不用 CPU/GPU 温度冒充。
        string temp=string.IsNullOrEmpty(sensorTemperature)?"--":sensorTemperature;
        if(tempBadge!=null)tempBadge.Set("温度 "+temp,temp=="--"?Theme.BadgeIdle:Theme.BadgeOk);
        // 底部信息条：这一帧是谁、多久以前、花了多久算出来、距离什么口径。
        // 字数按 330 px 窄画面算过（第一版写全称被截断），详细口径看状态胶囊。
        string caliber=Lang.T(hasRange&&hasIntrinsics?"三维距离可用"
            :hasRange?"仅轴向差"
            :hasIntrinsics?"深度带*"
            :"未标定");
        if(infoBar!=null)infoBar.Text=Lang.T("帧")+lastProcessed+" · "+Lang.T("骨骼")+Math.Round(keypointAgeMs)+"ms · "+Lang.T("推理")
            +Math.Round(lastInferenceMs)+"ms · "+caliber;
    }
    void RefreshLegacy(){
        if(legacyProc==null||legacyDir==null)return;
        if(legacyProc.HasExited){
            int exitCode=legacyProc.ExitCode;
            Log("本机识别退出，代码 "+exitCode);
            StopLegacy();
            // Camera missing or busy: retry on its own so a re-plug recovers
            // without the operator pressing anything again.
            if(legacyRetries<60&&!legacyRetryPending&&!closing){
                legacyRetries++;legacyRetryPending=true;
                UiLog("相机未就绪，2 秒后自动重试（第 "+legacyRetries+" 次）"+CameraHint());
                var retry=new System.Windows.Forms.Timer{Interval=2000};
                legacyRetryTimer=retry;
                retry.Tick+=(s,e)=>{
                    retry.Stop();retry.Dispose();
                    bool current=legacyRetryTimer==retry;
                    if(current)legacyRetryTimer=null;
                    legacyRetryPending=false;
                    if(current&&!closing)StartLegacy();
                };
                retry.Start();
            }
            return;
        }
        try{
            string preview=Path.Combine(legacyDir,"latest_preview.png");
            string publish=Path.Combine(legacyDir,"latest_publish.json");
            bool shownPair=false;
            if(File.Exists(preview)&&File.Exists(publish)){
                var stamp=File.GetLastWriteTimeUtc(publish);
                if(stamp!=lastLegacyStamp){
                    string manifestText=ReadSharedText(publish);
                    string keyText=ReadSharedText(Path.Combine(legacyDir,"latest_keypoints.json"));
                    if(manifestText!=null&&keyText!=null){
                        try{
                            var manifest=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(manifestText);
                            var paired=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(keyText);
                            bool stale=false;object sv;
                            if(manifest.TryGetValue("stale",out sv)&&sv!=null)stale=Convert.ToBoolean(sv);
                            long manifestSequence=0,keySequence=-1;object value;
                            if(manifest.TryGetValue("sequence",out value))long.TryParse(Convert.ToString(value),out manifestSequence);
                            if(paired.TryGetValue("sequence",out value))long.TryParse(Convert.ToString(value),out keySequence);
                            // Only show a skeleton on the image it was inferred
                            // from. A newer keypoint file on an older PNG is what
                            // made the skeleton look detached from the body.
                            if(stale||manifestSequence==keySequence){
                                if(RenderPreview(preview,paired)){
                                    lastKeypoints=paired;
                                    if(rightPaneMode.SelectedIndex==1&&(depthView.Visible||DualPaneVisible()))RefreshSkeletonPane();
                                    lastLegacyStamp=stamp;lastVersion++;
                                    if(legacyRetries!=0){legacyRetries=0;UiLog("相机已恢复，重试计数清零");}
                                    NotePreview();
                                    shownPair=true;
                                }
                            }
                        }catch(Exception){}
                    }
                }
            }
            if(!shownPair&&!File.Exists(publish)&&File.Exists(preview)){
                // Compatibility with outputs written before the publish manifest.
                var stamp=File.GetLastWriteTimeUtc(preview);
                if(stamp!=lastLegacyStamp&&RenderPreview(preview,lastKeypoints)){
                    lastLegacyStamp=stamp;lastVersion++;NotePreview();
                }
            }
            if(rightPaneMode.SelectedIndex==0&&(depthView.Visible||DualPaneVisible()))RefreshDepthPane(false);
            string keypoints=Path.Combine(legacyDir,"latest_keypoints.json");
            string keypointsText=null;DateTime keypointsStamp=DateTime.MinValue;
            if(File.Exists(keypoints)){
                keypointsStamp=File.GetLastWriteTimeUtc(keypoints);
                if(keypointsStamp!=lastKeypointStamp&&(DateTime.UtcNow-lastKeypointRead).TotalMilliseconds>60)
                    keypointsText=ReadSharedText(keypoints);
            }
            if(keypointsText!=null){
                lastKeypointStamp=keypointsStamp;lastKeypointRead=DateTime.UtcNow;
                double ageMs=(DateTime.UtcNow-keypointsStamp).TotalMilliseconds;
                keypointAgeMs=keypointAgeMs<=0?ageMs:keypointAgeMs*.7+ageMs*.3;
                var data=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(keypointsText);
                lastKeypoints=data;
                // The right pane is refreshed from the paired preview below, so
                // it cannot show a skeleton newer than the left image.
                if(StationRenderer.LastError!=null){UiLog("叠加绘制失败："+StationRenderer.LastError);StationRenderer.LastError=null;}
                int people=0,body=0,hands=0,fingers=0;double meanConf=0;
                object list;
                if(data.TryGetValue("people",out list)&&list is System.Collections.IEnumerable&&!(list is string)){
                    foreach(var item in (System.Collections.IEnumerable)list){
                        people++;
                        var person=item as System.Collections.Generic.Dictionary<string,object>;if(person==null)continue;
                        object pose;int visible=0;double confSum=0;
                        if(person.TryGetValue("pose33_model",out pose)&&pose is System.Collections.IEnumerable&&!(pose is string))
                            foreach(var point in (System.Collections.IEnumerable)pose){
                                var values=point as System.Collections.IEnumerable;if(values==null)continue;var arr=new System.Collections.Generic.List<object>();foreach(var v in values)arr.Add(v);
                                if(arr.Count>3&&Convert.ToDouble(arr[3])>=.5){visible++;confSum+=Convert.ToDouble(arr[3]);}
                            }
                        if(visible>0)meanConf=confSum/visible;
                        body=Math.Max(body,visible);
                        object handList;
                        if(person.TryGetValue("hands21",out handList)&&handList is System.Collections.IEnumerable&&!(handList is string))
                            foreach(var hand in (System.Collections.IEnumerable)handList){
                                var h=hand as System.Collections.Generic.Dictionary<string,object>;if(h==null)continue;
                                object points;if(h.TryGetValue("points",out points)&&points is System.Collections.IEnumerable&&!(points is string)){
                                    int n=0;foreach(var p in (System.Collections.IEnumerable)points)n++;
                                    if(n>=21){hands++;fingers+=n;}
                                }
                            }
                    }
                }
                object topHands;
                if(data.TryGetValue("hands21",out topHands)&&topHands is System.Collections.IEnumerable&&!(topHands is string)){
                    int topCount=0,topPoints=0;
                    foreach(var item in (System.Collections.IEnumerable)topHands){
                        var hand=item as System.Collections.Generic.Dictionary<string,object>;if(hand==null)continue;
                        object points;if(!hand.TryGetValue("points",out points)||!(points is System.Collections.IEnumerable)||points is string)continue;
                        int n=0;foreach(var p in (System.Collections.IEnumerable)points)n++;
                        if(n>=21){topCount++;topPoints+=n;}
                    }
                    if(topCount>hands){hands=topCount;fingers=topPoints;}
                }
                legacyBody=body;legacyHands=hands;legacyFingers=fingers;legacyPeople=people;
                bodyBadge.Set("骨骼 "+body+"/33",body>=8?Theme.BadgeOk:Theme.Warn);
                backendBadge.Set("后端 本机",Color.FromArgb(29,111,165));
                hudLeft.Text=useChinese
                    ?("人数 "+people+"  ·  骨骼 "+body+"/33  ·  置信度 "+meanConf.ToString("0.00")+"  ·  手指 "+hands+" 手 / "+fingers+" 点")
                    :("Body "+body+"/33  |  conf "+meanConf.ToString("0.00")+"  |  hands "+hands+" / "+fingers+" pts");
                handBadge.Set(hands>0?("手指 "+hands+"手/"+fingers+"点"):"手指 0",hands>0?Theme.Ok:Color.FromArgb(120,132,144));
                state.Text=people>0?"旧版后端运行中：检测到 "+people+" 人":"旧版后端运行中：等待人体";
            }
            string stats=Path.Combine(legacyDir,"live_stats.json");
            if(File.Exists(stats)&&(DateTime.UtcNow-lastStatsRead).TotalMilliseconds>800){
                lastStatsRead=DateTime.UtcNow;
                var data=json.Deserialize<System.Collections.Generic.Dictionary<string,object>>(File.ReadAllText(stats,Encoding.UTF8));
                double inferenceValue;
                if(double.TryParse(Value(data,"inference_ms"),out inferenceValue))lastInferenceMs=inferenceValue;
                string value=Value(data,"version")+" · 人体 "+Value(data,"pose_backend")+" · 手部 "+Value(data,"hand_backend");
                // 自动档只在 RTMW 高精度后端下画面部：MediaPipe 的红外面部点会跑到肩上。
                bool rtmwBackend=Value(data,"pose_backend").IndexOf("rtmw",StringComparison.OrdinalIgnoreCase)>=0;
                if(rtmwBackend!=bodyIsRtmw){bodyIsRtmw=rtmwBackend;ApplyFaceMode();}
                string execRaw=Value(data,"execution_provider","");
                string proof=Value(data,"gpu_verified","False").Trim().ToLowerInvariant()=="true"?"通过":"未通过";
                string execLabel;
                if(execRaw.IndexOf("Dml",StringComparison.OrdinalIgnoreCase)>=0)execLabel="GPU DirectML · 启动校验"+proof;
                else if(execRaw.IndexOf("CUDA",StringComparison.OrdinalIgnoreCase)>=0)execLabel="GPU CUDA · 启动校验"+proof;
                else if(execRaw.IndexOf("CPU",StringComparison.OrdinalIgnoreCase)>=0)execLabel="CPU";
                else execLabel="未上报（所选="+(execDevice.SelectedIndex==1?"GPU":"CPU")+"）";
                device.Text="执行设备："+execLabel+"\n"+value+"\n相机："+Value(data,"source");
                telemetry.Text="已处理帧："+Value(data,"processed")+"\n序列号："+Value(data,"sequence")+"\n手部帧："+Value(data,"hand_frames")
                    +"\n结果年龄："+keypointAgeMs.ToString("0")+" ms · 推理 "+lastInferenceMs.ToString("0")+" ms"
                    +(lastCaptureRestarts>0?("\n采集通道重开："+lastCaptureRestarts+" 次"):"");
                statusItem.Text="本机识别 | 人体 "+Value(data,"pose_backend")+" | 手部 "+Value(data,"hand_backend")+" | 传感器温度 "+sensorTemperature;
                // The capture child can open the camera and still deliver nothing
                // after a previous session was killed. The backend reopens it on
                // its own; say so, otherwise a two-second pause looks like a hang.
                int restarts=0,parsedRestarts;
                if(int.TryParse(Value(data,"capture_restarts"),out parsedRestarts))restarts=parsedRestarts;
                if(restarts!=lastCaptureRestarts){
                    if(restarts>lastCaptureRestarts)UiLog("相机流未就绪，已自动重新打开采集通道（累计 "+restarts+" 次）");
                    lastCaptureRestarts=restarts;
                }
                fpsBadge.Set("帧 "+Value(data,"processed"),Color.FromArgb(40,54,68));
                int processed=lastProcessed;int parsedValue;
                if(int.TryParse(Value(data,"processed"),out parsedValue))processed=parsedValue;
                var nowFps=DateTime.UtcNow;
                if(lastFpsAt!=DateTime.MinValue){
                    double seconds=(nowFps-lastFpsAt).TotalSeconds;
                    if(seconds>0.2){inferFps=inferFps*.6+((processed-lastProcessed)/seconds)*.4;}
                }
                lastFpsAt=nowFps;lastProcessed=processed;
                string overlay=OverlayText();
                hudRight.Text=(useChinese
                    ?("推理 "+inferFps.ToString("0.0")+" fps · 显示 "+displayFps.ToString("0.0")+" fps")
                    :(inferFps.ToString("0.0")+" fps infer · "+displayFps.ToString("0.0")+" fps display"))
                    +(overlay.Length>0?" · "+overlay:"");
            }
        }catch(IOException){}
        catch(Exception error){UiLog("刷新异常："+error.Message);}
        try{RefreshRecording();}catch(Exception error){UiLog("录制状态刷新异常："+error.Message);}
    }
}
