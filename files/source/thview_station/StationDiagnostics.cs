// 泰合 Taihe · TH-MS01 红外感知台：StationDiagnostics 模块（规范 V2.0：文件头 + 说明"为什么"）。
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
using System.Text;
using System.Windows.Forms;

public partial class StationForm {
    // 版面探针：把"窗口变大后各层容器到底拿了多大"写成 JSON，再抓两张窗口图。
    // 只靠截图判断"谁没跟着长大"很容易看错（DrawToBitmap 还画不出原生控件），
    // 所以这里直接读 Bounds。
    public void RunLayoutProbe(string directory){
        Directory.CreateDirectory(directory);
        Show();Application.DoEvents();PerformLayout();Application.DoEvents();
        var rows=new List<object>();
        rows.Add(SnapLayout("normal"));
        // 收起右侧抽屉：用户报"点了收起没反应，左边没有全屏"。这里在窄窗口和常规窗口
        // 各量一次，并截图，避免只靠肉眼判断。
        Size=new Size(640,860);Application.DoEvents();PerformLayout();Application.DoEvents();
        SetDrawerOpen(false);Application.DoEvents();
        rows.Add(SnapLayout("narrow-collapsed"));
        UiShot(directory,"probe_collapsed_narrow.png",this);
        SetDrawerOpen(true);Application.DoEvents();
        rows.Add(SnapLayout("narrow-open"));
        SetDrawerOpen(false);Application.DoEvents();
        Size=new Size(1280,820);for(int i=0;i<4;i++){Application.DoEvents();System.Threading.Thread.Sleep(30);}
        rows.Add(SnapLayout("wide-collapsed"));
        UiShot(directory,"probe_collapsed_wide.png",this);
        SetDrawerOpen(true);Application.DoEvents();
        // 现场更常见的顺序：先手动把窗口拉大，再最大化/全屏。Region 之类的"裁切"
        // 状态最容易在这种连续变化里停在上一次的大小上。
        Size=new Size(1400,820);for(int i=0;i<5;i++){Application.DoEvents();System.Threading.Thread.Sleep(30);}
        rows.Add(SnapLayout("resized-1400"));
        WindowState=FormWindowState.Maximized;
        for(int i=0;i<10;i++){Application.DoEvents();System.Threading.Thread.Sleep(40);}
        // 注意：这里故意不调用 PerformLayout()。加一句就会把"最大化后没重排"的
        // 故障掩盖掉（探针自己把版面修好了，现场却不会）。
        rows.Add(SnapLayout("maximized-raw"));
        UiShot(directory,"probe_max_raw.png",this);
        PerformLayout();Application.DoEvents();
        rows.Add(SnapLayout("maximized-after-performlayout"));
        WindowState=FormWindowState.Normal;
        File.WriteAllText(Path.Combine(directory,"layout_probe.json"),
            json.Serialize(rows),new UTF8Encoding(false));
    }
    Dictionary<string,object> SnapLayout(string label){
        var map=new Dictionary<string,object>();
        map["label"]=label;
        map["windowState"]=WindowState.ToString();
        map["client"]=ClientSize.Width+"x"+ClientSize.Height;
        map["bounds"]=Bounds.ToString();
        int index=0;
        foreach(Control child in Controls)
            map["child"+(index++)]=child.GetType().Name+" dock="+child.Dock+" "+child.Bounds;
        if(tabs.Parent!=null)map["tabsHost"]=tabs.Parent.Bounds.ToString();
        map["tabs"]=tabs.Bounds+" display="+tabs.DisplayRectangle;
        map["rail"]=rail.Bounds.ToString();
        map["split"]=split.Bounds+" p1="+split.Panel1.Width+" p2="+split.Panel2.Width+" dist="+split.SplitterDistance;
        map["dual"]=dual.Bounds+" collapsed="+dual.Panel2Collapsed+" p1="+dual.Panel1.Width+" p2="+dual.Panel2.Width;
        map["drawer"]=drawer.Bounds+" visible="+drawer.Visible;
        map["paneHost"]=paneHost.Bounds.ToString();
        map["paneCaption"]=paneCaption.Bounds+" text="+paneCaption.Text;
        map["paneMode"]=paneMode.Bounds.ToString();
        map["jointTable"]=jointTable.Bounds+" client="+jointTable.ClientSize;
        map["drawerHint"]=drawerHint.Bounds+" visible="+drawerHint.Visible+" rowH="+
            (jointPanel==null||jointPanel.RowStyles.Count==0?0:jointPanel.RowStyles[0].Height)+
            " text="+drawerHint.Text.Length+"ch";
        int childIndex=0;
        foreach(Control child in drawer.Controls)
            map["drawerChild"+(childIndex++)]=child.GetType().Name+" dock="+child.Dock+" "+child.Bounds;
        if(drawerBody!=null&&jointPanel!=null)
            map["jointPanel"]=jointPanel.Bounds+" rowCount="+jointPanel.RowStyles.Count;
        // TabControl 被 Region 裁过（用来藏页签条）：Region 一旦停在小尺寸，整个
        // 页面就只会在左上角那一块里画出来 —— 看起来就是"全屏后内容只有一小块"。
        string region="null";
        try{
            if(tabs.Region!=null)
                using(var g=tabs.CreateGraphics()){
                    var r=tabs.Region.GetBounds(g);
                    region=r.ToString()+" client="+tabs.ClientSize;
                }
        }catch(Exception error){region="err="+error.Message;}
        map["tabRegion"]=region;
        return map;
    }
    public void SaveUiTest(string directory){Directory.CreateDirectory(directory);Show();Application.DoEvents();PerformLayout();Refresh();Application.DoEvents();
        using(var bitmap=new Bitmap(Width,Height)){DrawToBitmap(bitmap,new Rectangle(0,0,Width,Height));bitmap.Save(Path.Combine(directory,"station_ui.png"),ImageFormat.Png);}
        if(!connect.Enabled||disconnect.Enabled||tabs.TabPages.Count<2)throw new Exception("UI state self-test failed");
        ToggleDevicePanel();Application.DoEvents();
        if(deviceWindow!=null){deviceWindow.Show();Application.DoEvents();
            using(var shot=new Bitmap(deviceWindow.Width,deviceWindow.Height)){
                deviceWindow.DrawToBitmap(shot,new Rectangle(0,0,deviceWindow.Width,deviceWindow.Height));
                shot.Save(Path.Combine(directory,"station_device.png"),ImageFormat.Png);}
        }
        File.WriteAllText(Path.Combine(directory,"ui_test.json"),json.Serialize(new{passed=true,tabs=tabs.TabPages.Count,temperature=sensorTemperature,
            device_dialog=new{hosted=deviceWindow!=null,width=devicePanel.Width},viewport=viewport.Bounds.ToString(),
            execution_device=new{options=new[]{"CPU","GPU"},selected=execDevice.SelectedIndex,note="GPU uses DirectML bundle in gpu-deps"},
            scope="app-rendered UI bitmap, not desktop automation"}));}
    void UiShot(string directory,string name,Control control){
        try{
            using(var bitmap=new Bitmap(Math.Max(1,control.Width),Math.Max(1,control.Height))){
                control.DrawToBitmap(bitmap,new Rectangle(0,0,bitmap.Width,bitmap.Height));
                bitmap.Save(Path.Combine(directory,name),ImageFormat.Png);
            }
        }catch(Exception error){Log("DrawToBitmap 截图失败（已忽略）："+error.Message);}
        // DrawToBitmap 画不出原生 ListView 表头、也不认 Region 裁剪，所以版面问题
        // 光看它会把"其实是好的"当成坏的、把"其实是坏的"看漏。再存一张窗口自绘
        // 抓图（real_ 前缀）做对照：PrintWindow 问的是窗口自己的合成表面，窗口被
        // 其它程序挡住、或根本没在前台，都不会抓到别人家的画面。
        if(control!=this)return;
        try{
            using(var bitmap=new Bitmap(Math.Max(1,Width),Math.Max(1,Height))){
                using(var graphics=Graphics.FromImage(bitmap)){
                    IntPtr hdc=graphics.GetHdc();
                    try{PrintWindow(Handle,hdc,2);}finally{graphics.ReleaseHdc(hdc);}
                }
                bitmap.Save(Path.Combine(directory,"real_"+name),ImageFormat.Png);
            }
        }catch(Exception error){Log("窗口抓图失败（已忽略）："+error.Message);}
    }
    // 原生表头的真实矩形只能问系统要：ListView 的 Header 是个子窗口。
    const int LVM_GETHEADER=0x1000+31;
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window,int message,IntPtr wParam,IntPtr lParam);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window,out NativeRect rect);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr window,IntPtr dc,uint flags);
    struct NativeRect{public int Left,Top,Right,Bottom;}
    string JointHeaderDetail(){
        try{
            IntPtr header=SendMessage(jointTable.Handle,LVM_GETHEADER,IntPtr.Zero,IntPtr.Zero);
            if(header==IntPtr.Zero)return "noheader";
            NativeRect rect;if(!GetWindowRect(header,out rect))return "norect";
            Point origin=jointTable.PointToScreen(Point.Empty);
            int bodyTop=origin.Y, bodyBottom=origin.Y+jointTable.ClientSize.Height;
            return "header="+rect.Top+".."+rect.Bottom+" body="+bodyTop+".."+bodyBottom
                +" h="+(rect.Bottom-rect.Top)+" inside="+(rect.Top>=bodyTop&&rect.Bottom<=bodyBottom);
        }catch(Exception error){return "err="+error.Message;}
    }
    bool JointHeaderVisible(){
        try{
            IntPtr header=SendMessage(jointTable.Handle,LVM_GETHEADER,IntPtr.Zero,IntPtr.Zero);
            if(header==IntPtr.Zero)return false;
            NativeRect rect;if(!GetWindowRect(header,out rect))return false;
            Point origin=jointTable.PointToScreen(Point.Empty);
            // 表头必须整块落在表格可视区里：上面被面板压住时 rect.Top 会小于 bodyTop。
            return rect.Bottom-rect.Top>=14&&rect.Top>=origin.Y&&rect.Bottom<=origin.Y+jointTable.ClientSize.Height;
        }catch(Exception){return false;}
    }
    int UiNonBlack(Bitmap bitmap){
        int count=0;
        var data=bitmap.LockBits(new Rectangle(0,0,bitmap.Width,bitmap.Height),ImageLockMode.ReadOnly,PixelFormat.Format24bppRgb);
        try{
            byte[] buffer=new byte[data.Stride*data.Height];
            System.Runtime.InteropServices.Marshal.Copy(data.Scan0,buffer,0,buffer.Length);
            for(int i=0;i+2<buffer.Length;i+=3){
                if(buffer[i]>20||buffer[i+1]>20||buffer[i+2]>20)count++;
            }
        }finally{bitmap.UnlockBits(data);}
        return count;
    }
    int UiCount(System.Collections.IEnumerable items){int count=0;if(items!=null)foreach(var item in items)count++;return count;}
    bool TabPageExists(string title){
        foreach(TabPage page in tabs.TabPages)if(page.Text==title)return true;
        return false;
    }
    void UiWriteAnnotation(string folder,string image,List<object> points){
        var data=new Dictionary<string,object>{{"image",image},{"kpt_shape",new object[]{33,3}},
            {"points",points},{"source","autotest"}};
        File.WriteAllText(Path.Combine(folder,"annotations",Path.GetFileNameWithoutExtension(image)+"_33.json"),
            new JavaScriptSerializer().Serialize(data),new UTF8Encoding(false));
    }
    public bool RunUiAutoTest(string directory){
        // Exercises menus-free UI behaviour plus renderer/annotation code paths
        // that a screenshot cannot prove. No camera and no modal dialogs.
        Directory.CreateDirectory(directory);
        var checks=new List<Dictionary<string,object>>();
        Action<string,Func<bool>,string> check=(name,test,detail)=>{
            bool ok=false;string error="";
            try{ok=test();}catch(Exception exception){error=exception.Message;}
            checks.Add(new Dictionary<string,object>{{"name",name},{"ok",ok},
                {"detail",error.Length>0?error:detail}});
        };
        Show();Application.DoEvents();PerformLayout();Refresh();Application.DoEvents();
        check("tabs_two",()=>tabs.TabPages.Count>=2,"pages="+tabs.TabPages.Count);
        check("connect_idle",()=>connect.Enabled&&!disconnect.Enabled,"");
        check("execution_options",()=>execDevice.Items.Count==2,"");
        check("perf_modes",()=>perfMode.Items.Count==3,"count="+perfMode.Items.Count);
        // heavy 已下线；现在 5 项：mp_full / mp_lite / yolo / cigpose / rtmw。
        check("body_model_options",()=>bodyModel.Items.Count==5&&bodyKeys.Count==5
            &&bodyKeys.Contains("yolo")&&bodyKeys.Contains("rtmw")&&bodyKeys.Contains("cigpose")
            &&!bodyKeys.Contains("mp_heavy"),
            "items="+bodyModel.Items.Count);
        check("hand_model_options",()=>handModel.Items.Count==2&&handKeys.Count==2,"items="+handModel.Items.Count);
        int fullIndex=bodyKeys.IndexOf("mp_full");
        check("model_availability",()=>fullIndex>=0&&bodyReady[fullIndex],"mp_full_ready="+(fullIndex>=0&&bodyReady[fullIndex]));
        string yoloArgs=BodyModelArgs("yolo");
        check("model_args_mapping",()=>BodyModelArgs("rtmw").IndexOf("rtmw",StringComparison.OrdinalIgnoreCase)>=0
            &&yoloArgs.IndexOf("yolo",StringComparison.OrdinalIgnoreCase)>=0&&yoloArgs.IndexOf("pose-model",StringComparison.OrdinalIgnoreCase)>=0,
            "yolo="+yoloArgs);
        check("display_slider_visible",()=>displayConf.Parent!=null
            &&displayConf.Right<=displayConf.Parent.ClientSize.Width
            &&displayConfLabel.Right<=displayConf.Parent.ClientSize.Width,
            displayConf.Parent==null?"no parent":"right="+displayConf.Right+"/"+displayConf.Parent.ClientSize.Width);
        ToggleDevicePanel();Application.DoEvents();
        check("device_dialog_visible",()=>deviceWindow!=null&&deviceWindow.Visible,"");
        check("device_dialog_hosted",()=>deviceWindow!=null&&deviceWindow.Controls.Contains(devicePanel),"");
        if(deviceWindow!=null)UiShot(directory,"ui_auto_device.png",deviceWindow);
        useChinese=false;UpdateConnectLabel();
        check("english_connect_label",()=>connect.Text=="Local recognition","got "+connect.Text);
        // 整界面英文：切到英文后把树重刷一遍，再数还剩多少汉字。
        // 漏译一处就在这里现形（语言菜单里的"中文"二字是故意保留的，不计）。
        Lang.Zh=false;
        try{RefreshDevicePage(true);RefreshStatusPills(true);RefreshJointTable(true);}catch(Exception){}
        ApplyLang(true);Application.DoEvents();
        var englishLeftovers=new List<string>();
        // 扫描也要覆盖设备窗/日志窗：它们是独立 Form，只扫主窗会漏掉一整块界面。
        int englishCjk=Lang.ScanChinese(this,englishLeftovers);
        if(deviceWindow!=null)englishCjk+=Lang.ScanChinese(deviceWindow,englishLeftovers);
        if(logWindow!=null)englishCjk+=Lang.ScanChinese(logWindow,englishLeftovers);
        check("lang_english_complete",()=>englishCjk==0,"cjk_left="+englishCjk+(englishLeftovers.Count>0?" e.g. "+string.Join(" | ",englishLeftovers.ToArray()):""));
        UiShot(directory,"ui_auto_english.png",this);
        // 切回中文后同样要全部回到中文（不能只换一半）。
        Lang.Zh=true;
        try{RefreshDevicePage(true);RefreshStatusPills(true);RefreshJointTable(true);}catch(Exception){}
        ApplyLang(true);Application.DoEvents();
        var chineseLeftovers=new List<string>();
        int englishStill=Lang.CountEnglish(this,chineseLeftovers);
        if(deviceWindow!=null)englishStill+=Lang.CountEnglish(deviceWindow,chineseLeftovers);
        if(logWindow!=null)englishStill+=Lang.CountEnglish(logWindow,chineseLeftovers);
        check("lang_chinese_restore",()=>englishStill==0&&connect.Text=="本机识别",
            "en_left="+englishStill+" connect="+connect.Text+(chineseLeftovers.Count>0?" e.g. "+string.Join(" | ",chineseLeftovers.ToArray()):""));
        useChinese=true;UpdateConnectLabel();
        check("chinese_connect_label",()=>connect.Text=="本机识别","got "+connect.Text);
        rotateWhole=true;bool rotateOk=false;
        using(var probe=new Bitmap(2,1)){
            probe.SetPixel(0,0,Color.Red);probe.SetPixel(1,0,Color.Blue);
            var flipped=ApplyPaneViews(probe);
            rotateOk=flipped.GetPixel(0,0).B>200&&flipped.GetPixel(1,0).R>200;
        }
        rotateWhole=false;
        check("rotate_180",()=>rotateOk,"");
        mirrorWhole=true;bool mirrorOk=false;
        using(var probe=new Bitmap(2,1)){
            probe.SetPixel(0,0,Color.Red);probe.SetPixel(1,0,Color.Blue);
            var flipped=ApplyPaneViews(probe);
            mirrorOk=flipped.GetPixel(0,0).B>200;
        }
        mirrorWhole=false;
        check("mirror_x",()=>mirrorOk,"");

        var keypoints=new Dictionary<string,object>();
        var pose=new List<object>();for(int i=0;i<33;i++)pose.Add(new object[]{0.2+i*0.01,0.3+i*0.005,0.0,0.9});
        var ranges=new object[33];
        // 角度与手势都是 Python 侧算好、C# 只负责显示的字段，这里按真实发布结构造。
        var angles=new Dictionary<string,object>{
            {"左肘",new Dictionary<string,object>{{"angle_deg",96.0},{"plane","3d"},{"method","back_projection"}}},
            {"左膝",new Dictionary<string,object>{{"angle_deg",178.0},{"plane","image"},{"method","image_plane"}}}};
        keypoints["people"]=new object[]{new Dictionary<string,object>{{"id",1},{"pose33_model",pose},{"range33",ranges},{"angles",angles}}};
        var hands=new List<object>();for(int i=0;i<21;i++)hands.Add(new object[]{0.5+i*0.002,0.4,0.0});
        keypoints["hands21"]=new object[]{new Dictionary<string,object>{{"points",hands},{"part","left"},
            {"gesture",new Dictionary<string,object>{{"label","比二"},{"certain",true},{"code","victory"}}}}};
        keypoints["roi"]=new Dictionary<string,object>{{"text","门口 2 人"},
            {"counts",new Dictionary<string,object>{{"门口",2}}}};
        bool drawOk=false;int drawnPixels=0;
        using(var frame=new Bitmap(640,480)){
            StationRenderer.LastError=null;
            var composed=StationRenderer.Compose(frame,keypoints,true);
            drawnPixels=UiNonBlack(frame);
            drawOk=composed!=null&&composed.Width==640&&StationRenderer.LastError==null&&drawnPixels>50;
            if(composed!=null&&composed!=frame)composed.Dispose();
        }
        check("renderer_draw",()=>drawOk,"pixels="+drawnPixels);
        bool handDraw=false;int handPixels=0;
        var handOnly=new Dictionary<string,object>();
        var handPts=new List<object>();
        for(int i=0;i<21;i++)handPts.Add(new object[]{0.35+i*0.012,0.45+i*0.004,0.0});
        handOnly["hands21"]=new object[]{new Dictionary<string,object>{{"points",handPts},{"part","right"}}};
        using(var frame=new Bitmap(640,480)){
            StationRenderer.Compose(frame,handOnly,true);
            handPixels=UiNonBlack(frame);
            handDraw=handPixels>20;
        }
        check("renderer_hand_pixels",()=>handDraw,"pixels="+handPixels);
        int faceOnPixels=0,faceOffPixels=0;
        using(var frame=new Bitmap(640,480)){
            StationRenderer.ShowFacePoints=true;StationRenderer.Compose(frame,keypoints,true);faceOnPixels=UiNonBlack(frame);
        }
        using(var frame=new Bitmap(640,480)){
            StationRenderer.ShowFacePoints=false;StationRenderer.Compose(frame,keypoints,true);faceOffPixels=UiNonBlack(frame);
        }
        StationRenderer.ShowFacePoints=faceMode==2||(faceMode==1&&bodyIsRtmw);
        check("renderer_face_gate",()=>faceOnPixels>faceOffPixels,"face="+faceOnPixels+" body_only="+faceOffPixels);
        // 面部独立模型（FaceLandmarker 478 点）：只有脸、没有人体时也要画出来，
        // 这正是"选 YOLO 也有脸"的那条路。用一圈 478 个点验证渲染，不依赖相机。
        var ring=new List<object>();
        for(int i=0;i<478;i++){
            double angle=i*Math.PI*2/478;
            ring.Add(new object[]{0.5+0.18*Math.Cos(angle),0.45+0.22*Math.Sin(angle),0});
        }
        var faceOnly=new Dictionary<string,object>{
            {"people",new object[0]},
            {"faces",new object[]{new Dictionary<string,object>{{"person_id",1},{"points",ring}}}}};
        int faceOnlyPixels=0,faceHiddenPixels=0;
        using(var frame=new Bitmap(640,480)){
            StationRenderer.ShowFacePoints=true;StationRenderer.Compose(frame,faceOnly,true);faceOnlyPixels=UiNonBlack(frame);
            // 留一张图，方便肉眼确认"面部到底画成什么样"（合成点，不是真人）。
            try{frame.Save(Path.Combine(directory,"face_render.png"),System.Drawing.Imaging.ImageFormat.Png);}catch(Exception){}
        }
        using(var frame=new Bitmap(640,480)){
            StationRenderer.ShowFacePoints=false;StationRenderer.Compose(frame,faceOnly,true);faceHiddenPixels=UiNonBlack(frame);
        }
        StationRenderer.ShowFacePoints=faceMode==2||(faceMode==1&&bodyIsRtmw);
        check("face_landmarks_drawn",()=>faceOnlyPixels>200&&faceHiddenPixels==0,
            "on="+faceOnlyPixels+" off="+faceHiddenPixels);
        check("face_mode_range",()=>faceMode>=0&&faceMode<=2,"mode="+faceMode);
        var workingArea=Screen.FromControl(this).WorkingArea;
        check("window_fits_screen",()=>Right<=workingArea.Right+2&&Bottom<=workingArea.Bottom+2&&Width<=workingArea.Width,
            "win="+Width+"x"+Height+" area="+workingArea.Width+"x"+workingArea.Height);
        check("camera_hint_text",()=>CameraHint().Length>8,"");
        check("right_pane_options",()=>rightPaneMode.Items.Count==2,"");
        lastKeypoints=keypoints;
        rightPaneMode.SelectedIndex=1;
        RefreshSkeletonPane();
        var paneImage=depthPicture.Image as Bitmap;
        int panePixels=paneImage==null?0:UiNonBlack(paneImage);
        check("right_pane_skeleton",()=>paneImage!=null&&panePixels>50,"pixels="+panePixels);
        UiShot(directory,"ui_auto_skeleton.png",depthView);
        rightPaneMode.SelectedIndex=0;
        check("right_pane_restore",()=>rightPaneMode.SelectedIndex==0,"");
        ShowDrawerTab(0);Application.DoEvents();
        check("drawer_tabs",()=>jointTable.Visible&&!depthView.Visible&&!drawerLog.Visible&&drawerTab==0,"");
        ShowDrawerTab(1);Application.DoEvents();
        check("drawer_switch_pane",()=>depthView.Visible&&!jointTable.Visible&&rightPaneMode.SelectedIndex==0,"");
        ShowDrawerTab(2);Application.DoEvents();
        check("view_tab_skeleton",()=>depthView.Visible&&rightPaneMode.SelectedIndex==1,"");
        ShowDrawerTab(3);Application.DoEvents();
        check("view_tab_log",()=>drawerLog.Visible&&!depthView.Visible&&!jointTable.Visible,"");
        ShowDrawerTab(0);Application.DoEvents();
        check("side_panel_split",()=>split!=null&&!split.Panel2Collapsed&&split.Panel2.Controls.Contains(drawer),"");
        SetDrawerOpen(false);Application.DoEvents();
        check("side_panel_collapse",()=>split.Panel2Collapsed,"");
        SetDrawerOpen(true);Application.DoEvents();
        check("side_panel_restore",()=>!split.Panel2Collapsed&&drawer.Width>=340,
            "drawerW="+drawer.Width);
        RefreshJointTable(true);
        int jointRows=jointTable.Items.Count;
        check("joint_table_rows",()=>jointRows>=33,"rows="+jointRows);
        check("joint_table_columns",()=>jointTable.Columns.Count==5,"cols="+jointTable.Columns.Count);
        // 列宽要同时满足两件事：表头文字完整、关节名（最长 4 字）不被截。
        // 只压缩"状态 / 原因"列，别把前四列压到读不出字。
        SizeJointColumns();
        int cw0=jointTable.Columns[0].Width,cw1=jointTable.Columns[1].Width,cw2=jointTable.Columns[2].Width,
            cw3=jointTable.Columns[3].Width,cw4=jointTable.Columns[4].Width;
        int csum=cw0+cw1+cw2+cw3+cw4;
        check("joint_columns_fit_width",()=>csum<=jointTable.ClientSize.Width-2,
            "sum="+csum+" client="+jointTable.ClientSize.Width+" w="+cw0+"/"+cw1+"/"+cw2+"/"+cw3+"/"+cw4);
        check("joint_name_column_wide",()=>cw0>=64||jointTable.ClientSize.Width<330,
            "nameCol="+cw0+" client="+jointTable.ClientSize.Width);
        string elbowAngle="",kneeAngle="",handGesture="";
        foreach(var row in lastJointRows){
            if(row[0]=="左肘")elbowAngle=row[4];
            if(row[0]=="左膝")kneeAngle=row[4];
            if(row[0].StartsWith("左手 1 "))handGesture=row[4];
        }
        check("joint_angle_column",()=>elbowAngle=="96°","got "+elbowAngle);
        // 图像平面角必须带"平"，否则操作员会当成真实解剖角
        check("joint_angle_plane_marked",()=>kneeAngle=="178°平","got "+kneeAngle);
        check("hand_gesture_in_table",()=>handGesture=="比二","got "+handGesture);
        check("overlay_gesture_and_roi",()=>{string value=OverlayText();
            return value.Contains("比二")&&value.Contains("门口 2 人");},OverlayText());

        // 第二块画面已停用：深度图/黑底骨骼并进右侧抽屉，用"视图 ▾"切换。
        // 这里盯住三件事：中间不再有第二块画面、视图菜单有四项且能切换、抽屉能收能开。
        check("second_pane_disabled",()=>dual!=null&&dual.Panel2Collapsed&&!DualPaneVisible(),
            "collapsed="+(dual==null?"null":dual.Panel2Collapsed.ToString()));
        check("drawer_view_menu",()=>drawerViewMenu!=null&&drawerViewMenu.Items.Count==5,
            "items="+(drawerViewMenu==null?0:drawerViewMenu.Items.Count));
        ShowDrawerTab(1);Application.DoEvents();
        bool depthViewShown=depthView.Visible&&!jointPanel.Visible;
        bool titleFollows=drawerView.Text.StartsWith("深度图");
        // 走一次真实点击（PerformClick），证明菜单项真的接上了，而不是只有函数能切。
        drawerViewMenu.Items[2].PerformClick();Application.DoEvents();
        bool menuClickWorks=drawerTab==2&&depthView.Visible&&drawerView.Text.StartsWith("黑底骨骼");
        bool skeletonViewShown=depthView.Visible&&rightPaneMode.SelectedIndex==1;
        ShowDrawerTab(3);Application.DoEvents();
        bool logViewShown=drawerLog.Visible&&!depthView.Visible;
        ShowDrawerTab(0);Application.DoEvents();
        check("drawer_view_switch",()=>depthViewShown&&titleFollows&&menuClickWorks&&skeletonViewShown&&logViewShown,
            "depth="+depthViewShown+" title="+titleFollows+" menu="+menuClickWorks+" skeleton="+skeletonViewShown+" log="+logViewShown);
        bool savedDrawerState=drawerOpen;
        SetDrawerOpen(false);Application.DoEvents();
        bool collapsedOk=split.Panel2Collapsed;
        SetDrawerOpen(true);Application.DoEvents();
        check("drawer_collapse_roundtrip",()=>collapsedOk&&!split.Panel2Collapsed&&drawer.Width>=340,
            "collapsed="+collapsedOk+" width="+drawer.Width);
        // 真的点一下按钮：之前 Click 被绑了两次，一次点击=收起+展开，肉眼就是"没反应"。
        SetDrawerOpen(true);Application.DoEvents();
        toggleDrawer.PerformClick();Application.DoEvents();
        bool clickCollapsed=split.Panel2Collapsed;
        int viewportWhenCollapsed=viewport.Width;
        toggleDrawer.PerformClick();Application.DoEvents();
        bool clickReopened=!split.Panel2Collapsed;
        check("drawer_toggle_click",()=>clickCollapsed&&clickReopened,
            "collapsed="+clickCollapsed+" reopened="+clickReopened+" viewport="+viewportWhenCollapsed);
        SetDrawerOpen(savedDrawerState);
        // ---- 隐私档位：四个档必须真的关掉对应部位（否则就是"假隐私"）----
        int savedPrivacy=privacyMode;
        bool[] savedGates={StationRenderer.ShowFacePoints,StationRenderer.ShowHandPoints,StationRenderer.ShowBodyPoints};
        bool bodyOk=false,handsOk=false,skelOk=false,fullOk=false;
        privacyMode=1;ApplyPrivacyMode();
        bodyOk=!StationRenderer.ShowHandPoints&&!StationRenderer.ShowFacePoints&&StationRenderer.ShowBodyPoints;
        privacyMode=2;ApplyPrivacyMode();
        handsOk=StationRenderer.ShowHandPoints&&!StationRenderer.ShowBodyPoints;
        privacyMode=3;ApplyPrivacyMode();
        skelOk=StationRenderer.ShowHandPoints&&StationRenderer.ShowBodyPoints;
        privacyMode=0;ApplyPrivacyMode();
        fullOk=StationRenderer.ShowHandPoints&&StationRenderer.ShowBodyPoints;
        check("privacy_modes_gate_rendering",()=>bodyOk&&handsOk&&skelOk&&fullOk,
            "body="+bodyOk+" hands="+handsOk+" skeleton="+skelOk+" full="+fullOk);
        // 隐私档写盘/读回：先设成 body 再存，读回来必须还是 body
        //（注意顺序：上一段结束时 privacyMode 已被设回 0，得先改回 1 才存得对）。
        privacyMode=1;SavePrivacyMode();
        string privacyFile=Path.Combine(root,"config","privacy_mode.txt");
        string privacyWritten=File.Exists(privacyFile)?File.ReadAllText(privacyFile).Trim():"(missing)";
        privacyMode=0;LoadPrivacyMode();
        bool privacyRestored=(privacyMode==1&&privacyWritten=="body");
        check("privacy_config_roundtrip",()=>privacyRestored,
            "wrote="+privacyWritten+" reread_mode="+privacyMode);
        privacyMode=savedPrivacy;SavePrivacyMode();ApplyPrivacyMode();
        StationRenderer.ShowFacePoints=savedGates[0];StationRenderer.ShowHandPoints=savedGates[1];StationRenderer.ShowBodyPoints=savedGates[2];
        // ---- 高级参数面板：写入必须能读回，且非法字符被拒 ----
        string advPath=AdvArgsPath();
        string advBackup=null;
        try{if(File.Exists(advPath))advBackup=File.ReadAllText(advPath);}catch(Exception){}
        var advRows=BuildAdvRows();
        EnsureAdvBoxes(advRows);      // 自检也要有控件才能走读写路径
        advRows[0].Box.Value=0.55m;   // pose-tracking
        advRows[5].Box.Value=0.75m;   // pose-scale
        SaveAdvValues(advRows);
        string advText=File.Exists(advPath)?File.ReadAllText(advPath):"";
        bool advHasTracking=advText.Contains("pose-tracking=0.55");
        bool advHasScale=advText.Contains("pose-scale=0.75");
        foreach(var row in advRows)row.Box.Value=row.Default;
        LoadAdvValues(advRows);
        bool advReadBack=(advRows[0].Box.Value==0.55m&&advRows[5].Box.Value==0.75m);
        // 注入测试：配置里写 --max-people 999 之类必须被 AdvancedArg 拒掉
        File.WriteAllText(advPath,"max-people=2; --inject\npose-tracking=0.55\n");
        bool advRejectsInjection=AdvancedArg("max-people","4")=="4";
        bool advAcceptsClean=AdvancedArg("pose-tracking","0.3")=="0.55";
        check("advanced_args_roundtrip",()=>advHasTracking&&advHasScale&&advReadBack&&advRejectsInjection&&advAcceptsClean,
            "tracking="+advHasTracking+" scale="+advHasScale+" readback="+advReadBack
            +" rejectInjection="+advRejectsInjection+" acceptClean="+advAcceptsClean);
        try{
            if(advBackup!=null)File.WriteAllText(advPath,advBackup);
            else if(File.Exists(advPath))File.Delete(advPath);
        }catch(Exception){}
        // ---- 新特性（第十四轮）：3D 视图 / OSC / 动作识别 / 背景替换 ----
        // 3D 视图：切到第 5 项必须真的画出东西（不是空白）
        int savedDrawerTab=drawerTab;
        ShowDrawerTab(4);Application.DoEvents();
        var view3d=depthPicture.Image as Bitmap;
        int view3dPixels=view3d==null?0:UiNonBlack(view3d);
        bool view3dHasAxes=view3dPixels>200;
        check("view_3d_renders",()=>view3dHasAxes,"pixels="+view3dPixels);
        ShowDrawerTab(savedDrawerTab);Application.DoEvents();
        // 背景替换开关必须真的改状态
        bool savedBg=BackgroundRemoval;
        BackgroundRemoval=true;bool bgOn=BackgroundRemoval;
        BackgroundRemoval=false;bool bgOff=!BackgroundRemoval;
        BackgroundRemoval=savedBg;
        check("background_removal_toggle",()=>bgOn&&bgOff,"on="+bgOn+" off="+bgOff);
        // OSC 开关
        bool savedOsc=StationOsc.Enabled;
        StationOsc.Enabled=true;bool oscOn=StationOsc.Enabled;
        StationOsc.Enabled=false;StationOsc.Close();bool oscOff=!StationOsc.Enabled;
        StationOsc.Enabled=savedOsc;
        check("osc_toggle",()=>oscOn&&oscOff,"on="+oscOn+" off="+oscOff);
        // 聚焦字段存在（多人时循环，0=全部）
        check("focus_person_field",()=>focusPersonIndex>=0,"index="+focusPersonIndex);
        // A 方案的状态胶囊与底部信息条：必须真的有内容，不能是四个空壳。
        RefreshStatusPills(true);
        check("status_pills_and_info_bar",()=>camBadge.Text.Contains("相机")&&execBadge.Text.Contains("执行")
            &&calibBadge.Text.Contains("内参")&&recordBadge.Text.Contains("未录制")&&tempBadge.Text.Contains("温度")
            &&infoBar.Text.Contains("帧")&&infoBar.Text.Contains("推理")
            &&(infoBar.Text.Contains("标定")||infoBar.Text.Contains("轴向")||infoBar.Text.Contains("三维")||infoBar.Text.Contains("带*")),
            camBadge.Text+" | "+tempBadge.Text+" | "+infoBar.Text);
        // 距离与内参都齐时，信息条必须明确写"三维距离可用"，不能含糊其辞。
        string cfgDir=Path.Combine(root,"config");
        Directory.CreateDirectory(cfgDir);
        string intrPath=Path.Combine(cfgDir,"intrinsics.json");
        bool hadIntrinsics=File.Exists(intrPath);
        if(!hadIntrinsics)File.WriteAllText(intrPath,
            "{\"fx\":1500,\"fy\":1500,\"cx\":320,\"cy\":240,\"width\":640,\"height\":480,\"source\":\"known_width\"}");
        double savedScaleValue=depthScaleM;depthScaleM=0.001;
        RefreshStatusPills(true);
        string caliberText=infoBar.Text;
        depthScaleM=savedScaleValue;
        if(!hadIntrinsics){try{File.Delete(intrPath);}catch(Exception){}}
        RefreshStatusPills(true);
        check("info_bar_caliber_when_calibrated",()=>caliberText.Contains("三维距离可用"),caliberText);

        // 本轮修复的回归保护：全屏布局、右侧面板可见性、视图切换入口。
        // 1) 抽屉里的"视图 ▾"必须真的驱动右侧画面（上面 drawer_view_switch 已覆盖）。
        // 2) 收起/展开按钮不许长在抽屉里：抽屉收起后按钮也消失，就再也没有入口了。
        bool toggleOutsideDrawer=true;
        for(Control parent=toggleDrawer;parent!=null;parent=parent.Parent)if(parent==drawer){toggleOutsideDrawer=false;break;}
        check("drawer_toggle_outside_drawer",()=>toggleOutsideDrawer&&!toggleDrawer.IsDisposed,"insideDrawer="+(!toggleOutsideDrawer));
        // 3) 窗口变化后右抽屉必须仍在合法范围（第二块画面已停用，不再参与分配）。
        int drawerWidth=split.Width-split.SplitterDistance-split.SplitterWidth;
        check("split_right_panels_sized",()=>drawerWidth>=280,"drawer="+drawerWidth);
        Application.DoEvents();
        check("drawer_hint_visible",()=>drawerHint.Visible&&drawerHint.Height>=18&&drawerHint.Text.Length>10,
            "hint="+drawerHint.Visible+" h="+drawerHint.Height+" w="+drawerHint.Width+" loc="+drawerHint.Location);
        // 提示行如果不够高，后半句会被静默切掉 —— 用户分不清"就这些字"还是"字被吃了"。
        int hintNeed=TextRenderer.MeasureText(drawerHint.Text,drawerHint.Font,
            new Size(Math.Max(140,drawerHint.Width),int.MaxValue),TextFormatFlags.WordBreak).Height;
        check("drawer_hint_fits",()=>hintNeed<=drawerHint.Height+1,
            "need="+hintNeed+" have="+drawerHint.Height);
        // 品牌标题 17 pt，副标题写死坐标会压在它身上（"泰合 Taihe"的 Taihe 整段被盖住）。
        check("brand_subtitle_clear",()=>brandSubtitle.Left>=brandTitle.Right,
            "titleRight="+brandTitle.Right+" subLeft="+brandSubtitle.Left+" visible="+brandSubtitle.Visible);
        // 左五胶囊 + 右"收起/双画面"按钮：宽度加起来不能超过窗口，否则按钮被压住。
        check("status_row_no_overlap",()=>statusRow.Right<=statusRight.Left,
            "pillsRight="+statusRow.Right+" buttonsLeft="+statusRight.Left);
        // DrawToBitmap renders native ListViews oddly; the reliable check is the
        // layout itself: the table must start below the hint row.
        check("joint_table_below_hint",()=>jointTable.Top>=drawerHint.Bottom,
            "tableTop="+jointTable.Top+" hintBottom="+drawerHint.Bottom);
        check("joint_header_visible",()=>JointHeaderVisible(),JointHeaderDetail());
        // 抽屉顶部按钮栏必须是 Dock=Top：设过 Anchor 会把它变成浮动面板，
        // 直接压在提示行和表格上（本轮用户报的"数据面板看着乱"就是这个）。
        check("drawer_head_docked",()=>drawerHead!=null&&drawerHead.Dock==DockStyle.Top
            &&drawerBody!=null&&drawerBody.Top>=drawerHead.Height-1,
            "dock="+(drawerHead==null?"null":drawerHead.Dock.ToString())
            +" headH="+(drawerHead==null?0:drawerHead.Height)+" bodyTop="+(drawerBody==null?0:drawerBody.Top));
        if(jointTable.Items.Count>0){jointTable.Items[0].Selected=true;HighlightSelectedJoint();}
        check("joint_highlight_no_throw",()=>lastJointRows.Count==jointRows,"");
        string csvBefore=null;
        try{
            ExportJointCsv();
            var files=Directory.GetFiles(Path.Combine(root,"outputs"),"joint_data_*.csv");
            if(files.Length>0)csvBefore=files[files.Length-1];
        }catch(Exception){}
        check("joint_csv_export",()=>csvBefore!=null&&new FileInfo(csvBefore).Length>200,csvBefore==null?"none":csvBefore);
        int deviceCount=0;bool deviceListSafe=true;
        try{deviceCount=Ms01Devices().Count;}catch(Exception){deviceListSafe=false;}
        check("device_list_safe",()=>deviceListSafe,"found="+deviceCount);
        int physicalWidth=0;
        try{
            using(var searcher=new System.Management.ManagementObjectSearcher("SELECT CurrentHorizontalResolution FROM Win32_VideoController"))
                foreach(System.Management.ManagementBaseObject item in searcher.Get()){
                    int value;
                    if(item["CurrentHorizontalResolution"]!=null&&int.TryParse(Convert.ToString(item["CurrentHorizontalResolution"]),out value))
                        physicalWidth=Math.Max(physicalWidth,value);
                }
        }catch(Exception){}
        // A DPI-unaware process sees a shrunk virtual screen; equality with the
        // real panel width is the proof the manifest took effect.
        check("dpi_aware_screen",()=>physicalWidth==0||Screen.PrimaryScreen.Bounds.Width>=physicalWidth,
            "screen="+Screen.PrimaryScreen.Bounds.Width+" panel="+physicalWidth);
        UiShot(directory,"ui_auto_drawer.png",this);
        // 标定页已下线：4 页（实时感知 / 回放 / 设备 / 标注·训练），且不许再冒出"标定"页。
        check("rail_pages",()=>tabs.TabPages.Count==4&&railButtons!=null&&railButtons.Length==4
            &&!TabPageExists("标定"),
            "pages="+tabs.TabPages.Count+" rail="+(railButtons==null?0:railButtons.Length));
        ClipTabStrip();
        check("tab_strip_clipped",()=>tabs.Region!=null&&tabs.DisplayRectangle.Top>0,
            "stripTop="+tabs.DisplayRectangle.Top+" region="+(tabs.Region!=null));
        int savedTab=tabs.SelectedIndex;
        tabs.SelectedIndex=DeviceTab;Application.DoEvents();
        RefreshDevicePage(true);
        check("device_page",()=>deviceStatus.Text.Contains("程序目录")&&deviceStatus.Text.Contains("相机枚举"),
            "len="+deviceStatus.Text.Length);
        UiShot(directory,"ui_auto_device_page.png",this);
        tabs.SelectedIndex=savedTab;Application.DoEvents();
        bool mapOk=false;
        using(var probe=new Bitmap(640,480)){
            picture.Image=probe;
            PointF norm;
            if(picture.TryImagePoint(new Point(picture.ClientSize.Width/2,picture.ClientSize.Height/2),out norm))
                mapOk=Math.Abs(norm.X-.5f)<.03f&&Math.Abs(norm.Y-.5f)<.03f;
            picture.Image=null;
        }
        check("depth_probe_mapping",()=>mapOk,"");
        // 标定页已下线，"1 单位 = 多少米"只剩 config\depth_scale.txt 这一条路。
        // 这里验证：写进去能读到、删掉就回到 0（界面带 *），别让口径悄悄变。
        double savedScale=depthScaleM;
        bool scaleRead=false,scaleCleared=false;
        string scaleCfg=Path.Combine(root,"config","depth_scale.txt");
        try{
            Directory.CreateDirectory(Path.Combine(root,"config"));
            depthScaleM=0;
            File.WriteAllText(scaleCfg,"0.0010000",new UTF8Encoding(false));
            LoadDepthScale();
            scaleRead=Math.Abs(depthScaleM-0.001)<1e-9;
            depthScaleM=0;
            if(File.Exists(scaleCfg))File.Delete(scaleCfg);
            LoadDepthScale();
            scaleCleared=depthScaleM==0;
        }catch(Exception){}
        check("depth_scale_from_config",()=>scaleRead&&scaleCleared,"read="+scaleRead+" cleared="+scaleCleared);
        // 关程序必须把子进程杀干净：起一个本项目 runtime 的 python 睡 60 秒，
        // 兜底清扫之后它必须已经消失（就是用户在任务管理器里看到的那种残留）。
        int sleeperPid=0;bool sweepKilled=false;
        try{
            string py=Path.Combine(root,"runtime","python.exe");
            var psi=new ProcessStartInfo(py,"-c \"import time;time.sleep(60)\""){UseShellExecute=false,CreateNoWindow=true};
            using(var sleeper=Process.Start(psi)){
                sleeperPid=sleeper.Id;
                System.Threading.Thread.Sleep(500);
                KillLeftovers();
                System.Threading.Thread.Sleep(200);
                try{using(var again=Process.GetProcessById(sleeperPid)){sweepKilled=again.HasExited;}}catch(Exception){sweepKilled=true;}
            }
        }catch(Exception error){Log("清扫自检失败："+error.Message);}
        check("leftover_sweep",()=>sweepKilled,"pid="+sleeperPid);
        // 路径判定回归：采集程序在 app\windows_capture\ 下，不在 app\ 根上。
        // 之前按精确路径匹配，采集进程永远扫不到 —— 关窗后它活着，相机被占住。
        string captureExe=Path.Combine(root,"app","windows_capture","ms01_capture_win.exe");
        bool ownerRule=IsOwnedPath(captureExe)
            &&IsOwnedPath(Path.Combine(root,"runtime","python.exe"))
            &&!IsOwnedPath(@"C:\Windows\System32\notepad.exe");
        check("owner_path_rule",()=>ownerRule,"capture="+IsOwnedPath(captureExe)
            +" python="+IsOwnedPath(Path.Combine(root,"runtime","python.exe")));
        // GPU 模式下 MediaPipe（CPU 专用实现）必须被换掉，否则"选了 GPU 还在跑 CPU"。
        int savedBodyIndex=bodyModel.SelectedIndex,savedHandIndex=handModel.SelectedIndex,savedExecIndex=execDevice.SelectedIndex;
        string gpuBody="",gpuHand="";
        try{
            bodyModel.SelectedIndex=bodyKeys.IndexOf("mp_full");
            handModel.SelectedIndex=handKeys.IndexOf("mp_hands");
            execDevice.SelectedIndex=1;
            EffectiveModelKeys(true,out gpuBody,out gpuHand);
        }catch(Exception){}
        check("gpu_skips_cpu_models",()=>gpuBody.Length>0&&!gpuBody.StartsWith("mp_")&&gpuHand=="rtmpose",
            "body="+gpuBody+" hand="+gpuHand);
        try{bodyModel.SelectedIndex=savedBodyIndex;handModel.SelectedIndex=savedHandIndex;execDevice.SelectedIndex=savedExecIndex;}catch(Exception){}        depthScaleM=savedScale;
        try{
            if(savedScale>0)File.WriteAllText(scaleCfg,savedScale.ToString("0.0000000"));
            else if(File.Exists(scaleCfg))File.Delete(scaleCfg);
        }catch(Exception){}
        bool malformedOk=false;
        var bad=new Dictionary<string,object>{{"people",new object[]{
            new Dictionary<string,object>{{"pose33_model",new object[]{new object[]{0.1,0.2}}}}}}};
        using(var frame=new Bitmap(64,48)){
            try{StationRenderer.Compose(frame,bad,true);malformedOk=true;}catch(Exception){malformedOk=false;}
        }
        check("renderer_malformed_survives",()=>malformedOk,"");

        string ann=Path.Combine(directory,"annotation_core");
        Directory.CreateDirectory(Path.Combine(ann,"annotations"));
        using(var image=new Bitmap(640,480)){
            image.Save(Path.Combine(ann,"one.png"));
            image.Save(Path.Combine(ann,"two.png"));
        }
        var points=new List<object>();for(int i=0;i<33;i++)points.Add(new object[]{0.2+i*0.02,0.3+i*0.01,2});
        UiWriteAnnotation(ann,"one.png",points);
        UiWriteAnnotation(ann,"two.png",points);
        File.WriteAllText(Path.Combine(ann,"annotations","broken.json"),"{ not json",new UTF8Encoding(false));
        var exported=AnnotationForm.ExportCore(ann);
        check("annotation_export_count",()=>Convert.ToInt32(exported["count"])==2,"");
        check("annotation_export_skipped",()=>Convert.ToInt32(exported["skipped"])==1,"");
        check("annotation_export_yaml",()=>exported["output"]!=null&&File.Exists(Path.Combine(Convert.ToString(exported["output"]),"data.yaml")),"");
        check("annotation_export_labels",()=>{
            string output=Convert.ToString(exported["output"]);
            return output!=null&&Directory.GetFiles(Path.Combine(output,"labels"),"*.txt",SearchOption.AllDirectories).Length==2;
        },"");
        var store=new AnnotationStore(ann,root);
        string dbError;
        int dbInitial=store.Init(out dbError);
        var dbPoints=new List<object[]>();
        for(int i=0;i<33;i++)dbPoints.Add(new object[]{0.2+i*0.02,0.3+i*0.01,2});
        int dbCount=store.Save("one.png",33,dbPoints,"autotest",out dbError);
        store.Save("two.png",33,dbPoints,"autotest",out dbError);
        dbPoints[0]=new object[]{0.55,0.66,2};
        dbCount=store.Save("one.png",33,dbPoints,"autotest",out dbError);
        var dbRecords=store.Load(out dbError);
        check("annotation_db_init",()=>dbInitial>=0,"error="+dbError);
        check("annotation_db_count",()=>dbRecords!=null&&dbRecords.Count==2,"count="+(dbRecords==null?0:dbRecords.Count));
        check("annotation_db_updated",()=>{
            if(dbRecords==null)return false;
            foreach(var record in dbRecords){
                if(Convert.ToString(record["image"])!="one.png")continue;
                var values=record["points"] as System.Collections.IEnumerable;
                if(values==null)return false;
                foreach(var point in values){
                    var parts=point as System.Collections.IEnumerable;
                    if(parts==null)return false;
                    var list=new List<double>();foreach(var v in parts)list.Add(Convert.ToDouble(v));
                    return list.Count>=2&&Math.Abs(list[0]-0.55)<0.001&&Math.Abs(list[1]-0.66)<0.001;
                }
            }
            return false;
        },"");
        var dbExported=AnnotationForm.ExportCore(ann,dbRecords);
        check("annotation_export_from_db",()=>Convert.ToInt32(dbExported["count"])==2,"");
        string importedFolder=Path.Combine(directory,"annotation_import");
        Directory.CreateDirectory(importedFolder);
        string sourceImage=Path.Combine(directory,"import_source.png");
        using(var image=new Bitmap(320,240))image.Save(sourceImage);
        int imported=AnnotationForm.ImportImages(importedFolder,new string[]{sourceImage});
        check("annotation_import_copy",()=>imported==1&&File.Exists(Path.Combine(importedFolder,"images","import_source.png")),
            "imported="+imported);
        var importStore=new AnnotationStore(importedFolder,root);
        string importError;int importInitial=importStore.Init(out importError);
        var importPoints=new List<object[]>();
        for(int i=0;i<33;i++)importPoints.Add(new object[]{0.2+i*0.01,0.3+i*0.01,2});
        importStore.Save("images/import_source.png",33,importPoints,"autotest",out importError);
        var importRecords=importStore.Load(out importError);
        var importExported=AnnotationForm.ExportCore(importedFolder,importRecords);
        check("annotation_nested_image_export",()=>importInitial>=0&&importRecords!=null
            &&Convert.ToInt32(importExported["count"])==1,"count="+Convert.ToInt32(importExported["count"]));
        string editorFolder=Path.Combine(directory,"annotation_editor");
        Directory.CreateDirectory(editorFolder);
        File.Copy(sourceImage,Path.Combine(editorFolder,"e1.png"),true);
        bool editorOk=false;string editorDetail="";
        using(var editor=new AnnotationForm(root))editorOk=editor.RunEditorSelfTest(editorFolder,out editorDetail);
        check("annotation_form_editor",()=>editorOk,editorDetail);
        string multi=Path.Combine(directory,"annotation_multi");
        Directory.CreateDirectory(multi);
        using(var image=new Bitmap(640,480)){
            image.Save(Path.Combine(multi,"m1.png"));
            image.Save(Path.Combine(multi,"m2.png"));
            image.Save(Path.Combine(multi,"m3.png"));
        }
        var multiStore=new AnnotationStore(multi,root);
        string multiError;multiStore.Init(out multiError);
        var onePoints=new List<object[]>();
        for(int i=0;i<33;i++)onePoints.Add(new object[]{0.2+i*0.01,0.3+i*0.01,2});
        var twoRows=new List<Dictionary<string,object>>();
        for(int instance=0;instance<2;instance++){
            var instancePoints=new List<object[]>();
            for(int i=0;i<33;i++)instancePoints.Add(new object[]{0.2+i*0.01+instance*0.02,0.3+i*0.01,2});
            twoRows.Add(new Dictionary<string,object>{{"kpt",33},{"instance",instance},{"points",instancePoints},{"source","autotest"}});
        }
        multiStore.ReplaceImage("m1.png",twoRows,out multiError);
        var singleRows=new List<Dictionary<string,object>>{new Dictionary<string,object>{{"kpt",33},{"instance",0},{"points",onePoints},{"source","autotest"}}};
        multiStore.ReplaceImage("m2.png",singleRows,out multiError);
        multiStore.ReplaceImage("m3.png",singleRows,out multiError);
        var multiLoaded=multiStore.LoadImage("m1.png",out multiError);
        var multiAll=multiStore.LoadAll(out multiError);
        check("annotation_multi_instances",()=>multiLoaded!=null&&multiLoaded.Count==2,"count="+(multiLoaded==null?0:multiLoaded.Count));
        var yoloMulti=AnnotationForm.ExportCore(multi,multiAll,"yolo",0.66);
        string yoloOut=Convert.ToString(yoloMulti["output"]);
        int lineCount=0,trainImages=0,valImages=0;
        if(yoloOut!=null){
            if(Directory.Exists(Path.Combine(yoloOut,"labels")))
                foreach(var file in Directory.GetFiles(Path.Combine(yoloOut,"labels"),"*.txt",SearchOption.AllDirectories))
                    lineCount+=File.ReadAllLines(file).Length;
            if(Directory.Exists(Path.Combine(yoloOut,"images","train")))trainImages=Directory.GetFiles(Path.Combine(yoloOut,"images","train")).Length;
            if(Directory.Exists(Path.Combine(yoloOut,"images","val")))valImages=Directory.GetFiles(Path.Combine(yoloOut,"images","val")).Length;
        }
        check("annotation_yolo_multi",()=>Convert.ToInt32(yoloMulti["count"])==4&&lineCount==4,"lines="+lineCount+" count="+Convert.ToInt32(yoloMulti["count"]));
        check("annotation_split_ratio",()=>trainImages==2&&valImages==1,"train="+trainImages+" val="+valImages);
        var cocoMulti=AnnotationForm.ExportCore(multi,multiAll,"coco",0.8);
        string cocoOut=Convert.ToString(cocoMulti["output"]);
        int cocoImages=0,cocoAnns=0;bool cocoPixels=false;
        if(cocoOut!=null&&File.Exists(Path.Combine(cocoOut,"annotations.json"))){
            var coco=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(cocoOut,"annotations.json")));
            cocoImages=UiCount(coco["images"] as System.Collections.IEnumerable);
            var annotations=coco["annotations"] as System.Collections.IEnumerable;
            cocoAnns=UiCount(annotations);
            if(annotations!=null)foreach(var item in annotations){
                var annotation=item as Dictionary<string,object>;
                var cocoKeypoints=annotation["keypoints"] as System.Collections.IEnumerable;
                foreach(var kpValue in cocoKeypoints){cocoPixels=Convert.ToDouble(kpValue)>1.0;break;}
                break;
            }
        }
        check("annotation_coco",()=>cocoImages==3&&cocoAnns==4&&cocoPixels,"images="+cocoImages+" anns="+cocoAnns+" px="+cocoPixels);
        var lsMulti=AnnotationForm.ExportCore(multi,multiAll,"labelstudio",0.8);
        string lsOut=Convert.ToString(lsMulti["output"]);
        int lsTasks=0,lsResults=0;
        if(lsOut!=null&&File.Exists(Path.Combine(lsOut,"tasks.json"))){
            var tasks=json.Deserialize<List<object>>(File.ReadAllText(Path.Combine(lsOut,"tasks.json")));
            lsTasks=tasks.Count;
            if(tasks.Count>0){
                var first=tasks[0] as Dictionary<string,object>;
                var annotations=first["annotations"] as System.Collections.IEnumerable;
                if(annotations!=null)foreach(var item in annotations){
                    var annotation=item as Dictionary<string,object>;
                    lsResults=UiCount(annotation["result"] as System.Collections.IEnumerable);
                    break;
                }
            }
        }
        check("annotation_labelstudio",()=>lsTasks==3&&lsResults==66,"tasks="+lsTasks+" results="+lsResults);
        var vocMulti=AnnotationForm.ExportCore(multi,multiAll,"voc",0.8);
        string vocOut=Convert.ToString(vocMulti["output"]);
        int vocFiles=0,vocObjects=0;
        if(vocOut!=null&&Directory.Exists(Path.Combine(vocOut,"Annotations"))){
            var files=Directory.GetFiles(Path.Combine(vocOut,"Annotations"),"*.xml");
            vocFiles=files.Length;
            foreach(var file in files){
                string text=File.ReadAllText(file);int at=0;
                while((at=text.IndexOf("<object>",at))>=0){vocObjects++;at+=8;}
            }
        }
        check("annotation_voc",()=>vocFiles==3&&vocObjects==4,"files="+vocFiles+" objects="+vocObjects);
        var prefillData=new Dictionary<string,object>();
        var prefillPose=new List<object>();
        for(int i=0;i<33;i++)prefillPose.Add(new object[]{0.3,0.4,0.0,i<20?0.9:0.1});
        prefillData["people"]=new object[]{new Dictionary<string,object>{{"pose33_model",prefillPose}}};
        var prefillHand=new List<object>();for(int i=0;i<21;i++)prefillHand.Add(new object[]{0.5,0.5,0.0});
        prefillData["hands21"]=new object[]{new Dictionary<string,object>{{"points",prefillHand}}};
        var bodyPoints=AnnotationForm.PointsFromKeypoints(prefillData,0);
        var handPoints=AnnotationForm.PointsFromKeypoints(prefillData,1);
        check("prefill_body_points",()=>bodyPoints.Count==33&&bodyPoints.FindAll(p=>p.X<0).Count==13,"");
        check("prefill_hand_points",()=>handPoints.Count==21,"");

        ShowLogWindow();Application.DoEvents();
        string logState=logWindow==null?"null":"visible="+logWindow.Visible+",handle="+logWindow.IsHandleCreated+
            ",owner="+(logWindow.Owner==null?"none":"set")+",parentVisible="+logWindow.Owner.Visible;
        check("log_window",()=>logWindow!=null&&logWindow.Visible,logState);
        if(logWindow!=null)logWindow.Hide();
        check("diagnostics_text",()=>DiagnosticsText().Contains("泰合"),"");

        // 回放：C# 造一个会话再读回来。写入格式必须和 Python 的 session_recorder.py
        // 一致（zlib 深度、JPEG IR、jsonl 索引），这条路径读不通就等于回放页不存在。
        string savedReplayRoot=replayRoot;
        replayRoot=Path.Combine(directory,"replay_sessions");
        string fixture=ReplayFixture.Write(replayRoot,"session_fixture",3,keypoints);
        int fixtureFrames=0,seeked=-1;bool imageOk=false,depthOk=false,pointsOk=false,renderOk=false;
        int replayPixels=0;
        using(var session=ReplaySession.Open(fixture)){
            fixtureFrames=session.Count;
            using(var frame=session.Frame(1)){
                imageOk=frame!=null&&frame.Image!=null&&frame.Image.Width==640&&frame.Image.Height==480;
                depthOk=frame!=null&&frame.Depth!=null&&frame.Depth.Length==640*480&&frame.Depth[100*640+200]==1001;
                pointsOk=frame!=null&&frame.Keypoints!=null&&Convert.ToInt32(frame.Keypoints["sequence"])==2;
            }
            seeked=session.IndexAtTime(150);
        }
        check("replay_session_read",()=>fixtureFrames==3,"frames="+fixtureFrames);
        check("replay_frame_decode",()=>imageOk,"");
        check("replay_depth_units",()=>depthOk,"");
        check("replay_keypoints_paired",()=>pointsOk,"");
        check("replay_seek_binary",()=>seeked==1,"index="+seeked);
        RefreshReplaySessions(true);
        int listedSessions=sessionList.Items.Count;
        check("replay_session_listed",()=>listedSessions>=1,"rows="+listedSessions);
        OpenReplaySession(fixture);
        Application.DoEvents();
        var replayImage=replayPicture.Image as Bitmap;
        replayPixels=replayImage==null?0:UiNonBlack(replayImage);
        renderOk=replayIndex==0&&replayImage!=null&&replayPixels>50;
        check("replay_render",()=>renderOk,"pixels="+replayPixels);
        SeekReplay(1);
        check("replay_seek_step",()=>replayIndex==1,"index="+replayIndex);
        // 时间轴拖动已经测过，但"按下播放会不会自己往前走"是另一条路径（定时器 + 时钟）。
        SeekReplay(0);
        ReplayPlay();
        bool timerRunning=replayTimer!=null&&replayTimer.Enabled;
        System.Threading.Thread.Sleep(160);
        ReplayTick();
        bool advanced=replayIndex>0;
        ReplayPause();
        check("replay_playback_advances",()=>timerRunning&&advanced&&!replayPlaying,
            "timer="+timerRunning+" index="+replayIndex);
        int savedReplayTab=tabs.SelectedIndex;
        tabs.SelectedIndex=ReplayTab;Application.DoEvents();
        UiShot(directory,"ui_auto_replay.png",this);
        tabs.SelectedIndex=savedReplayTab;Application.DoEvents();
        if(replay!=null){replay.Dispose();replay=null;}
        replayIndex=-1;
        replayRoot=savedReplayRoot;

        // ROI 编辑（待办4 收尾）：进入编辑、程序化写入两个区域并保存，验证 JSON 可被
        // roi_counter 解析；然后退出编辑。不依赖相机。
        ToggleRoiEdit();Application.DoEvents();
        check("roi_editor_enter",()=>roiEditing&&roiPanel!=null&&roiPanel.Visible,roiPanel==null?"no panel":"visible="+roiPanel.Visible);
        var roiR1=new RoiRegion{Name="门口",Closed=true,Points=new List<PointF>{new PointF(0.1f,0.1f),new PointF(0.4f,0.1f),new PointF(0.4f,0.4f),new PointF(0.1f,0.4f)}};
        var roiR2=new RoiRegion{Name="出口",Closed=true,Points=new List<PointF>{new PointF(0.6f,0.5f),new PointF(0.9f,0.5f),new PointF(0.9f,0.8f),new PointF(0.6f,0.8f)}};
        picture.SetRoiRegions(new List<RoiRegion>{roiR1,roiR2});
        RoiSave();Application.DoEvents();
        bool roiJsonOk=false;
        try{
            var rd=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(RoiConfigPath(),Encoding.UTF8));
            object rv;
            if(rd.TryGetValue("regions",out rv)&&rv is System.Collections.IEnumerable){
                var en=(System.Collections.IEnumerable)rv;
                int c=0;foreach(var x in en)c++;roiJsonOk=c==2;
            }
        }catch(Exception){}
        check("roi_save_json",()=>roiJsonOk,"");
        ToggleRoiEdit();Application.DoEvents();
        check("roi_editor_exit",()=>!roiEditing&&roiPanel!=null&&!roiPanel.Visible,"");
        // 窄窗口回归：现场笔记本 1366×768 或用户把窗口拖到很小的时候，标题块、
        // 五列列宽、抽屉提示行都不许溢出。这几处以前都是写死坐标/比例，只有窗口
        // 变窄才暴露，正常尺寸下自检看不出来。
        var normalSize=Size;
        string narrowDetail="";
        bool narrowOk=false;
        try{
            // 窗口被人最小化/抢焦点时 Size 会被系统改写，量出来的数就没意义。
            if(WindowState!=FormWindowState.Normal){WindowState=FormWindowState.Normal;Application.DoEvents();}
            Size=new Size(860,560);Application.DoEvents();PerformLayout();Application.DoEvents();
            FitHeader();SizeJointColumns();FitDrawerHint();Application.DoEvents();
            int narrowSum=0;foreach(ColumnHeader column in jointTable.Columns)narrowSum+=column.Width;
            bool brandOk=brandSubtitle.Left>=brandTitle.Right;
            bool colsOk=narrowSum<=jointTable.ClientSize.Width-2;
            bool statusOk=statusRow.Right<=statusRight.Left;
            bool hintOk=TextRenderer.MeasureText(drawerHint.Text,drawerHint.Font,
                new Size(Math.Max(140,drawerHint.Width),int.MaxValue),TextFormatFlags.WordBreak).Height<=drawerHint.Height+1;
            narrowOk=brandOk&&colsOk&&statusOk&&hintOk;
            narrowDetail="sum="+narrowSum+" client="+jointTable.ClientSize.Width+" brand="+brandOk
                +" status="+statusOk+" hint="+hintOk+" win="+Width+"x"+Height;
            UiShot(directory,"ui_auto_narrow.png",this);
        }catch(Exception error){narrowDetail="err="+error.Message;}
        finally{try{Size=normalSize;Application.DoEvents();LayoutSplits();}catch(Exception){}}
        check("narrow_window_layout",()=>narrowOk,narrowDetail);
        // 画面自适应：LiveImageBox 把图像等比缩放到控件大小，所以只要 IR 画布跟着
        // 窗口长，画面就跟着长。这条盯的是"画面区不随窗口走"这种退化。
        var beforeScale=Size;
        string scaleDetail="";
        bool scaleOk=false;
        try{
            if(WindowState!=FormWindowState.Normal){WindowState=FormWindowState.Normal;Application.DoEvents();}
            Size=new Size(1100,700);Application.DoEvents();PerformLayout();Application.DoEvents();
            var small=picture.ClientSize;
            Size=new Size(1560,940);
            for(int i=0;i<6;i++){Application.DoEvents();System.Threading.Thread.Sleep(20);}
            var big=picture.ClientSize;
            scaleOk=big.Width>small.Width+80&&big.Height>small.Height+50;
            scaleDetail="small="+small.Width+"x"+small.Height+" big="+big.Width+"x"+big.Height;
        }catch(Exception error){scaleDetail="err="+error.Message;}
        finally{try{Size=beforeScale;Application.DoEvents();LayoutSplits();}catch(Exception){}}
        check("picture_area_scales",()=>scaleOk,scaleDetail);
        // 全屏回归（用户现场报的 bug）：最大化后内容区必须铺满。
        // 根因是 tabs 的裁剪 Region 落后一次 Resize，页面只在旧尺寸的框里画。
        var beforeMax=WindowState;
        string maxDetail="";
        bool maxOk=false;
        try{
            WindowState=FormWindowState.Maximized;
            for(int i=0;i<8;i++){Application.DoEvents();System.Threading.Thread.Sleep(30);}
            int rw=0,rh=0;
            if(tabs.Region!=null)using(var g=tabs.CreateGraphics()){var rr=tabs.Region.GetBounds(g);rw=(int)Math.Round(rr.Width);rh=(int)Math.Round(rr.Height);}
            int cw=tabs.ClientSize.Width,chh=tabs.ClientSize.Height-tabs.DisplayRectangle.Y;
            bool regionOk=Math.Abs(rw-cw)<=2&&Math.Abs(rh-chh)<=2;
            bool hostOk=tabs.Parent!=null&&tabs.Parent.Width>=ClientSize.Width-200;
            maxOk=regionOk&&hostOk;
            maxDetail="region="+rw+"x"+rh+" client="+cw+"x"+chh+" host="+(tabs.Parent==null?0:tabs.Parent.Width)+" win="+ClientSize.Width;
            UiShot(directory,"ui_auto_maximized.png",this);
        }catch(Exception error){maxDetail="err="+error.Message;}
        finally{try{WindowState=beforeMax;Application.DoEvents();}catch(Exception){}}
        check("maximized_layout_fills",()=>maxOk,maxDetail);
        bool passed=checks.TrueForAll(item=>Convert.ToBoolean(item["ok"]));
        File.WriteAllText(Path.Combine(directory,"ui_autotest.json"),
            json.Serialize(new Dictionary<string,object>{{"passed",passed},{"checks",checks},
                {"execution_device",execDevice.Text},{"temperature",sensorTemperature},
                {"scope","programmatic WinForms exercise; no camera, no modal dialogs"}}),
            new UTF8Encoding(false));
        if(deviceWindow!=null)deviceWindow.Hide();
        return passed;
    }
    public void BeginLiveCapture(string directory,int seconds){
        // Deterministic acceptance shot: the app renders itself while the real
        // camera pipeline runs, so window occlusion cannot spoil the evidence.
        Directory.CreateDirectory(directory);
        Shown+=(s,e)=>{
            StartLegacy();
            var timer=new System.Windows.Forms.Timer{Interval=Math.Max(6,seconds)*1000};
            timer.Tick+=(a,b)=>{
                timer.Stop();
                try{
                    using(var bitmap=new Bitmap(Width,Height)){
                        DrawToBitmap(bitmap,new Rectangle(0,0,Width,Height));
                        bitmap.Save(Path.Combine(directory,"station_live.png"),ImageFormat.Png);
                    }
                    File.WriteAllText(Path.Combine(directory,"live_ui.json"),json.Serialize(new{
                        processed=lastProcessed,people=legacyPeople,body=legacyBody,hands=legacyHands,fingers=legacyFingers,
                        state=state.Text,device=device.Text,hudLeft=hudLeft.Text,
                        capture_restarts=lastCaptureRestarts,telemetry=telemetry.Text,
                        keypoint_age_ms=Math.Round(keypointAgeMs),inference_ms=Math.Round(lastInferenceMs),
                        log_tail=logs.Text.Substring(Math.Max(0,logs.TextLength-1500))}),new UTF8Encoding(false));
                }catch(Exception error){UiLog("实时截图失败："+error.Message);}
                Close();
            };
            timer.Start();
        };
    }
    public void BeginLegacySmoke(int seconds){
        Shown+=(s,e)=>{StartLegacy();var timer=new System.Windows.Forms.Timer{Interval=Math.Max(3,seconds)*1000};
            timer.Tick+=(a,b)=>{timer.Stop();Close();};timer.Start();};
    }
    public void BeginPipelineTest(string directory,string frame){
        testFrame=frame;var started=DateTime.UtcNow;var timer=new System.Windows.Forms.Timer {Interval=100};
        Shown+=(s,e)=>{File.SetLastWriteTimeUtc(frame,DateTime.UtcNow);timer.Start();StartWorker();};
        timer.Tick+=async(s,e)=>{File.SetLastWriteTimeUtc(frame,DateTime.UtcNow);bool passed=picture.Image!=null&&lastVersion>0&&state.Text.Contains("USB");if(passed||(DateTime.UtcNow-started).TotalSeconds>20){
            timer.Stop();Directory.CreateDirectory(directory);Refresh();using(var bitmap=new Bitmap(Width,Height)){DrawToBitmap(bitmap,new Rectangle(0,0,Width,Height));bitmap.Save(Path.Combine(directory,"pipeline_ui.png"),ImageFormat.Png);}
            File.WriteAllText(Path.Combine(directory,"pipeline_ui_test.json"),json.Serialize(new{passed=passed,version=lastVersion,state=state.Text,logs=logs.Text}));await StopWorker();Close();
        }};
    }
}
