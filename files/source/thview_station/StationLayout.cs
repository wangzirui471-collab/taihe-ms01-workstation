// 泰合 Taihe · TH-MS01 红外感知台：StationLayout 模块（规范 V2.0：文件头 + 说明"为什么"）。
using System;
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

public partial class StationForm : Form {
    // 页签序号写死过一次就出过事：插入"回放"页时设备页从 1 变成 2，散落的字面量
    // 会让自检默默检查错的页面。集中成常量。
    const int LiveTab=0, ReplayTab=1, DeviceTab=2, CalibTab=3, TrainTab=4;
    readonly string root,project;
    readonly string session=Guid.NewGuid().ToString("N");
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    Process worker; string output; bool busy=false;
    string lastRemote,lastToken,lastError;
    string testFrame;
    Process legacyProc; string legacyDir; DateTime lastLegacyStamp=DateTime.MinValue;
    DateTime lastKeypointRead=DateTime.MinValue,lastStatsRead=DateTime.MinValue,lastKeypointStamp=DateTime.MinValue;
    int legacyBody,legacyHands,legacyFingers,legacyPeople;
    DateTime lastFpsAt=DateTime.MinValue,lastPreviewAt=DateTime.MinValue;
    int legacyRetries; bool legacyRetryPending; bool closing;
    int lastCaptureRestarts; bool bodyIsRtmw; int faceMode=1;
    FlowLayoutPanel badges;
    // 品牌标题与型号副标题：17 pt 的字比写死的位置宽，副标题写死在 (90,17) 时会压在
    // "泰合 Taihe" 上（截图里"Taihe"整段被盖住）。位置在 FitHeader 里按实际字宽算。
    Label brandTitle,brandSubtitle;
    // Projectors and scaled laptops give a working area smaller than the design
    // size; a fixed minimum then pushes the panes off screen and nothing is
    // clickable, so shrink to whatever the display actually offers.
    void FitToScreen(){
        try{
            var area=Screen.FromPoint(new Point(24,24)).WorkingArea;
            int maxWidth=Math.Max(560,area.Width-16), maxHeight=Math.Max(360,area.Height-16);
            if(MinimumSize.Width>maxWidth||MinimumSize.Height>maxHeight)
                MinimumSize=new Size(Math.Min(MinimumSize.Width,maxWidth),Math.Min(MinimumSize.Height,maxHeight));
            Size=new Size(Math.Max(MinimumSize.Width,Math.Min(Size.Width,maxWidth)),
                          Math.Max(MinimumSize.Height,Math.Min(Size.Height,maxHeight)));
            Location=new Point(Math.Max(area.Left,Math.Min(area.Right-Width-8,Location.X)),
                               Math.Max(area.Top,Math.Min(area.Bottom-Height-8,Location.Y)));
        }catch(Exception){}
        // Right panel share: min sizes first (SplitContainer throws when a min
        // exceeds the current width), then a ~300 px panel the user can drag.
        LayoutSplits();
        FitHeader();
    }
    // 两条分隔条的宽度：右抽屉 380（双画面开）/470（关），第二画面 230，IR 铺满剩余。
    // 窗口变化时按这几个像素值重算，简单可预测 —— 用 SplitContainer.FixedPanel 或
    // 记忆拖动位置都会和程序设 SplitterDistance 打架（实测 IR 会被挤成 255 px 窄条）。
    // 防重入：改 SplitterDistance 会触发 Resize→LayoutSplits，不挡住会递归。
    bool layingOut=false;
    void LayoutSplits(){
        if(layingOut)return;
        layingOut=true;
        try{
            if(split!=null&&split.Width>700){
                split.Panel1MinSize=Math.Min(340,split.Width-300);
                split.Panel2MinSize=Math.Min(280,split.Width-360);
                // 右抽屉按窗口宽度走比例（不是写死 380）：窗口越大，抽屉和数据表跟着
                // 变宽，列名/单位不会被挤；窗口小的时候仍有 380 的保底。
                int panel2=DualPaneVisible()
                    ?Math.Max(380,Math.Min(440,(int)(split.Width*0.30f)))
                    :Math.Max(470,Math.Min(560,(int)(split.Width*0.36f)));
                int want=split.Width-split.SplitterWidth-panel2;
                if(want>=split.Panel1MinSize)split.SplitterDistance=want;
                // 不刷新布局的话 dual.Width 滞后一步（还停在旧宽度），第二步算出来的
                // SplitterDistance 就是错的 —— 最大化后 IR 被挤成窄条就是这么来的。
                split.PerformLayout();
            }
            if(dual!=null&&dual.Width>440&&!dual.Panel2Collapsed){
                // 第二块画面同理：大窗口给它更多宽度（230 → 最多 320），全屏时看得清。
                int pane2=Math.Max(230,Math.Min(320,(int)(dual.Width*0.26f)));
                dual.Panel1MinSize=Math.Min(260,dual.Width-220);
                dual.Panel2MinSize=Math.Min(180,dual.Width-300);
                int want=dual.Width-dual.SplitterWidth-pane2;
                if(want<dual.Panel1MinSize)want=dual.Panel1MinSize;
                int limit=dual.Width-dual.Panel2MinSize-dual.SplitterWidth;
                if(want<=limit)dual.SplitterDistance=want;
            }
        }finally{layingOut=false;}
    }
    void FitHeader(){
        if(badges==null)return;
        bool narrow=ClientSize.Width<1040;
        fpsBadge.Visible=!narrow;
        displayConfLabel.Visible=!narrow;
        if(narrow){
            // 窄屏收窄徽标，保证显示阈值滑块仍完整可拖（自检有一条断言专门看这个）。
            backendBadge.Width=96;bodyBadge.Width=88;handBadge.Width=88;
            badges.Width=470;
        }else{
            backendBadge.Width=132;bodyBadge.Width=100;handBadge.Width=104;
            // 宽度按徽标+标签+滑块实测留 20 px 余量：写 620 时滑块右边界是 639，
            // 会被 display_slider_visible 这条断言判不通过。
            badges.Width=692;
        }
        PositionBrandBlock();
        FitStatusRow();
    }
    // 状态行左边是五个胶囊（固定宽度合计 644 px），右边是"收起/双画面"按钮（236 px）。
    // 两边的宽度加起来超过窗口时，按钮会被胶囊压住 —— 之前"双画面 开"在 860 px 的
    // 窗口里只剩一个"开"字，等于把开关藏了。窄窗口把右侧栏收窄，互不重叠。
    void FitStatusRow(){
        if(statusRow==null||statusRight==null||statusRow.Parent==null)return;
        int rightWidth=ClientSize.Width<1040?208:236;
        statusRight.Width=rightWidth;
        statusRow.Width=Math.Max(320,statusRow.Parent.ClientSize.Width-rightWidth-6);
    }
    // 副标题跟着标题的实际宽度走，并垂直居中于 48 px 的标题行。右边是徽标区，
    // 空间不够时宁可整段藏掉，也不让它压到标题或徽标上（窄窗口/高分屏都会遇到）。
    void PositionBrandBlock(){
        if(brandTitle==null||brandSubtitle==null)return;
        var host=brandTitle.Parent;
        if(host==null)return;
        brandSubtitle.Height=brandSubtitle.PreferredHeight;
        brandSubtitle.Left=brandTitle.Right+10;
        brandSubtitle.Top=Math.Max(0,(host.Height-brandSubtitle.Height)/2);
        int limit=host.ClientSize.Width-(badges==null?0:badges.Width)-8;
        int width=limit-brandSubtitle.Left;
        brandSubtitle.Visible=width>=110;
        if(brandSubtitle.Visible)brandSubtitle.Width=width;
    }
    void LoadFaceMode(){
        try{string path=Path.Combine(root,"config","face_points.txt");
            if(File.Exists(path)&&int.TryParse(File.ReadAllText(path).Trim(),out faceMode)){}}catch(Exception){}
        if(faceMode<0||faceMode>2)faceMode=1;
    }
    void SaveFaceMode(){
        try{Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(Path.Combine(root,"config","face_points.txt"),faceMode.ToString());}catch(Exception){}
    }
    void UpdateFaceMenu(ToolStripMenuItem item){
        item.Text=faceMode==0?"面部点位：不显示":(faceMode==2?"面部点位：总是显示":"面部点位：自动（仅高精度档显示）");
    }
    void ApplyFaceMode(){StationRenderer.ShowFacePoints=faceMode==2||(faceMode==1&&bodyIsRtmw);}
    static Button DrawerTab(string text,int width){
        var button=new Button{Text=text,Width=width,Height=24,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(198,220,236)};
        button.FlatAppearance.BorderSize=0;button.Margin=new Padding(0);
        return button;
    }
    void BuildDrawer(){
        drawer.Dock=DockStyle.Fill;drawer.BackColor=Color.FromArgb(11,18,27);
        drawerHead=new Panel{Dock=DockStyle.Top,Height=58,BackColor=Color.FromArgb(19,33,46)};
        var head=drawerHead;
        tabJoint=DrawerTab("关节数据",92);tabJoint.Location=new Point(6,4);
        tabDepth=DrawerTab("深度图",80);tabDepth.Location=new Point(102,4);
        tabSkeleton=DrawerTab("黑底骨骼",92);tabSkeleton.Location=new Point(186,4);
        tabLog=DrawerTab("日志",62);tabLog.Location=new Point(282,4);
        var exportCsv=DrawerTab("导出本帧数据",118);exportCsv.Location=new Point(6,31);
        // 收起/展开按钮在顶部状态行（BuildStatusRow 创建），这里只挂事件。
        recordToggle=DrawerTab("● 开始录制",112);recordToggle.Location=new Point(128,31);
        tabJoint.Click+=(s,e)=>ShowDrawerTab(0);
        tabDepth.Click+=(s,e)=>ShowDrawerTab(1);
        tabSkeleton.Click+=(s,e)=>ShowDrawerTab(2);
        tabLog.Click+=(s,e)=>ShowDrawerTab(3);
        exportCsv.Click+=(s,e)=>ExportJointCsv();
        toggleDrawer.Click+=(s,e)=>SetDrawerOpen(!drawerOpen);
        recordToggle.Click+=(s,e)=>ToggleRecording();
        head.Controls.Add(tabJoint);head.Controls.Add(tabDepth);head.Controls.Add(tabSkeleton);head.Controls.Add(tabLog);
        head.Controls.Add(exportCsv);head.Controls.Add(recordToggle);
        // 这里千万不要再写 head.Anchor=...：给控件设 Anchor 会把 Dock 清成 None
        // （实测 Bounds 里 dock=None），于是这条 58 px 的按钮栏就"浮"在内容层上面，
        // 把下面的提示行压掉一半，表格也跟着往上顶。Dock=Top 本身就够用。

        drawerBody=new Panel{Dock=DockStyle.Fill};
        jointPanel=new TableLayoutPanel{Dock=DockStyle.Fill,ColumnCount=1,RowCount=2};
        jointPanel.RowStyles.Add(new RowStyle(SizeType.Absolute,22));
        jointPanel.RowStyles.Add(new RowStyle(SizeType.Percent,100));
        drawerHint.Dock=DockStyle.Fill;drawerHint.TextAlign=ContentAlignment.MiddleLeft;
        // 提示行只有一行高时，后半句（"未做现场标定…点一行高亮"）会被直接切掉，
        // 看不出是被截断还是就这些字。高度按换行后的实际文字高度算，最多三行。
        drawerHint.Text=HintFull;
        drawerHint.ForeColor=Color.FromArgb(140,170,192);drawerHint.Font=new Font("Microsoft YaHei UI",8f);
        drawerHint.BackColor=Color.FromArgb(13,21,31);
        jointPanel.Resize+=(s,e)=>FitDrawerHint();
        jointTable.Dock=DockStyle.Fill;jointTable.View=View.Details;jointTable.FullRowSelect=true;
        // Native grid lines are white and turn an empty table into a lattice;
        // alternating row tints read better on the dark theme.
        jointTable.GridLines=false;jointTable.MultiSelect=false;jointTable.HideSelection=false;
        jointTable.BorderStyle=BorderStyle.None;jointTable.Font=new Font("Consolas",9.5f);
        jointTable.BackColor=Color.FromArgb(9,15,22);jointTable.ForeColor=Color.FromArgb(226,238,246);
        // X/Y stay in the row data (highlight + CSV) but not as columns: at a
        // 470 px panel they only fit as "1..", which helps nobody.
        // 列名按最窄抽屉（353 px）量过：带空格的"状态 / 原因""角度 / 手势"光表头就要
        // 170 px，5 列一起放不下，会被截成"状态...""角..."。这里用短列名，手势值仍然
        // 显示在"角度"列里（单元格是"96°"或"捏取"），说明写在抽屉提示行。
        jointTable.Columns.Add("关节",72);jointTable.Columns.Add("可见性",56);
        jointTable.Columns.Add("距离",72);jointTable.Columns.Add("状态",88);
        jointTable.Columns.Add("角度",72);
        jointTable.Resize+=(s,e)=>SizeJointColumns();
        SizeJointColumns();
        jointTable.SelectedIndexChanged+=(s,e)=>HighlightSelectedJoint();
        jointPanel.Controls.Add(drawerHint,0,0);
        jointPanel.Controls.Add(jointTable,0,1);

        drawerLog.Dock=DockStyle.Fill;drawerLog.Multiline=true;drawerLog.ReadOnly=true;
        drawerLog.ScrollBars=ScrollBars.Both;drawerLog.WordWrap=false;drawerLog.BorderStyle=BorderStyle.None;
        drawerLog.BackColor=Color.FromArgb(9,15,22);drawerLog.ForeColor=Color.FromArgb(206,224,238);
        drawerLog.Font=new Font("Consolas",9.5f);

        drawerBody.Controls.Add(jointPanel);drawerBody.Controls.Add(depthView);drawerBody.Controls.Add(drawerLog);
        drawer.Controls.Add(drawerBody);drawer.Controls.Add(head);
        // 启动时停在"关节数据"（数据表）：深度/黑底骨骼由第二画面的下拉切换，
        // 不再从 right_pane.txt 恢复页签 —— 那个文件只管深度/骨骼模式，
        // 拿它当页签记忆会让启动时抽屉停在黑底视图，用户找不到数据表。
        ShowDrawerTab(0);
    }
    void ShowDrawerTab(int index){
        drawerTab=index;
        jointPanel.Visible=index==0;
        depthView.Visible=index==1||index==2;
        drawerLog.Visible=index==3;
        if(index==1||index==2){
            // Both picture tabs drive the old mode selector, so the renderer and
            // the persisted config keep one code path instead of two.
            int wanted=index==1?0:1;
            if(rightPaneMode.SelectedIndex!=wanted)rightPaneMode.SelectedIndex=wanted;
            else{
                lastDepthStamp=DateTime.MinValue;
                if(wanted==1)RefreshSkeletonPane();
            }
        }
        if(index==3)drawerLog.Text=logs.Text;
        StyleDrawerTab(tabJoint,index==0);
        StyleDrawerTab(tabDepth,index==1);
        StyleDrawerTab(tabSkeleton,index==2);
        StyleDrawerTab(tabLog,index==3);
        if(index==0)RefreshJointTable(true);
        try{Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(Path.Combine(root,"config","right_pane.txt"),
                index==1?"depth":(index==2?"skeleton":"data"));}catch(Exception){}
    }
    static void StyleDrawerTab(Button tab,bool selected){
        tab.BackColor=selected?Theme.Accent:Color.FromArgb(24,40,57);
        tab.ForeColor=selected?Color.FromArgb(6,12,18):Color.FromArgb(198,220,236);
    }
    void SetDrawerOpen(bool open){
        drawerOpen=open;
        if(split!=null)split.Panel2Collapsed=!open;
        toggleDrawer.Text=open?"收起 ▶":"展开 ◀";
        if(open&&drawerTab==0)RefreshJointTable(true);
        // 收起/展开会改变可用宽度：不重算的话重新展开时 SplitterDistance 还是旧的，
        // 抽屉可能只露出几十像素（窗口在收起期间变过大小就一定会踩到）。
        LayoutSplits();
        if(open)RefreshSecondPane(true);
    }
    bool DualPaneVisible(){return dual!=null&&!dual.Panel2Collapsed;}
    // 关节表列宽：按可用宽度分配，状态列吃剩余。抽屉被拖窄或双画面挤掉宽度时
    // 自动收窄，不会出现"左…"这种只显示一个字的列（第一版写死列宽就踩了）。
    void SizeJointColumns(){
        if(jointTable==null||jointTable.Columns.Count<5)return;
        int avail=Math.Max(220,jointTable.ClientSize.Width-8);
        // 两条硬约束按优先级排：
        //   1) 列名必须写全（表头文字读不全 = 用户不知道这列是什么）；
        //   2) 关节名最长 4 个字（"左眼内角"），这一列不能被压到只剩"左…"。
        // 剩下的宽度给"状态/原因"（原因文字最长）。真放不下时按比例缩，绝不溢出 ——
        // 横向滚动条会盖住最后一行，比列名略窄更糟。
        int[] floor=new int[5],prefer=new int[5];
        for(int i=0;i<5;i++)floor[i]=HeaderWidth(i)+6;
        // 数据侧的最低宽度按真实字体量：最长关节名 4 个字、可见性"0.90"、状态"无数据"。
        // 之前按 72/50/70/76/56 猜，结果 4 个字的关节名被截成"左…"。
        int nameNeed=DataWidth("左眼内角");
        int stateNeed=DataWidth("无数据");
        prefer[0]=Math.Max(nameNeed,floor[0]);
        prefer[1]=Math.Max(DataWidth("0.90"),floor[1]);
        prefer[2]=Math.Max(62,floor[2]);
        prefer[3]=Math.Max(stateNeed,floor[3]);
        prefer[4]=Math.Max(DataWidth("177°平"),floor[4]);
        int[] widths=new int[5];
        for(int i=0;i<5;i++)widths[i]=prefer[i];
        int used=0;foreach(int value in widths)used+=value;
        if(used<avail){
            // 余量不是全塞给"状态"：抽屉变宽以后距离列能放下"234 → 23 cm*"、
            // 角度列能放下"177°平"，按 6:2:2 分，剩下的一点零头留给状态列。
            int extra=avail-used;
            int toState=extra*6/10,toDistance=extra*2/10,toAngle=extra*2/10;
            widths[3]+=toState;widths[2]+=toDistance;widths[4]+=toAngle;
            widths[3]+=extra-toState-toDistance-toAngle;
        }else if(used>avail){
            int over=used-avail;
            int[] order=new int[]{4,1,3,2,0};      // 先压角度、可见性，最后才动关节名
            for(int i=0;i<order.Length&&over>0;i++){
                int index=order[i];
                int room=widths[index]-floor[index];
                if(room<=0)continue;
                int cut=Math.Min(over,room);
                widths[index]-=cut;over-=cut;
            }
            int sum=0;foreach(int value in widths)sum+=value;
            if(sum>avail){
                // 极端窄：按比例缩到刚好放下，最小 24 px。
                for(int i=0;i<5;i++)widths[i]=Math.Max(24,widths[i]*avail/sum);
                int guard=0;
                while(SumOf(widths)>avail&&guard++<200){
                    int widest=0;
                    for(int i=1;i<5;i++)if(widths[i]>widths[widest])widest=i;
                    if(widths[widest]<=24)break;
                    widths[widest]--;
                }
            }
        }
        for(int i=0;i<5;i++)jointTable.Columns[i].Width=widths[i];
    }
    static int SumOf(int[] values){
        int sum=0;foreach(int value in values)sum+=value;return sum;
    }
    int HeaderWidth(int index){
        try{return TextRenderer.MeasureText(jointTable.Columns[index].Text,jointTable.Font).Width;}
        catch(Exception){return 48;}
    }
    // 单元格文字实际占多宽（含 ListView 的行缩进与内边距）。
    int DataWidth(string sample){
        try{return TextRenderer.MeasureText(sample,jointTable.Font).Width+12;}
        catch(Exception){return 64;}
    }
    bool fittingHint;
    // 提示行高度跟着换行结果走：22 px 固定高只够一行，长句会被静默切掉。
    // 抽屉被拖窄时改用短句，避免"为了说明一件事吃掉半个表格"。
    const string HintFull="距离列前一个数是 SDK 原始单位，带 * 为厂商毫米约定换算、未现场标定；角度带“平”是图像平面角。点一行高亮该关节。";
    const string HintBrief="距离列前数为 SDK 原始单位，* 为毫米换算；角度“平”为平面角。点一行高亮。";
    void FitDrawerHint(){
        if(jointPanel==null||drawerHint==null||jointPanel.RowStyles.Count==0||fittingHint)return;
        fittingHint=true;
        try{
            int width=Math.Max(140,drawerHint.Width);
            string wanted=width<320?HintBrief:HintFull;
            if(drawerHint.Text!=wanted)drawerHint.Text=wanted;
            int need=TextRenderer.MeasureText(drawerHint.Text,drawerHint.Font,new Size(width,int.MaxValue),
                TextFormatFlags.WordBreak).Height+4;
            float want=Math.Max(20,Math.Min(84,need));
            if(Math.Abs(jointPanel.RowStyles[0].Height-want)>0.5f)jointPanel.RowStyles[0].Height=want;
        }finally{fittingHint=false;}
    }
    void SetDualPane(bool open){SetDualPane(open,true);}
    void SetDualPane(bool open,bool persist){
        dualOpen=open;
        if(dual==null)return;
        try{dual.Panel2Collapsed=!open;}catch(Exception){}
        if(dualToggle!=null)dualToggle.Text=open?"双画面 开":"双画面 关";
        if(persist){
            try{
                Directory.CreateDirectory(Path.Combine(root,"config"));
                File.WriteAllText(Path.Combine(root,"config","dual_pane.txt"),open?"on":"off");
            }catch(Exception){}
        }
        // 切回来时第二块画面是空的，立刻补一帧，别让操作员盯着一块黑。
        if(open)RefreshSecondPane(true);
        else{
            var old=panePicture.Image;panePicture.Image=null;if(old!=null)old.Dispose();
        }
        // 开关双画面会改变可用宽度，两条分隔条的默认占比要跟着走一次。
        LayoutSplits();
    }
    void LoadDualPane(){
        bool open=true;
        try{
            string path=Path.Combine(root,"config","dual_pane.txt");
            if(File.Exists(path))open=File.ReadAllText(path).Trim()!="off";
        }catch(Exception){}
        // 读配置时不回写：自检或只读目录都不该改掉操作员的选择。
        SetDualPane(open,false);
    }
    System.Windows.Forms.Timer legacyRetryTimer;
    DateTime lastDepthStamp=DateTime.MinValue;
    int lastProcessed=0; double inferFps=0,displayFps=0,keypointAgeMs=0,lastInferenceMs=0;
    Form deviceWindow,logWindow; bool rotateWhole,mirrorWhole;
    bool useChinese=true; System.Collections.Generic.Dictionary<string,object> lastKeypoints;
    readonly TextBox remote=new TextBox(), token=new TextBox(), cameraIp=new TextBox(), logs=new TextBox();
    readonly ComboBox role=new ComboBox(), fps=new ComboBox(), provider=new ComboBox(), display=new ComboBox(), perfMode=new ComboBox(), execDevice=new ComboBox();
    readonly Button connect=new Button(), disconnect=new Button();
    readonly Label state=new Label(), telemetry=new Label(), device=new Label(), temp=new Label();
    readonly Label hudLeft=new Label(), hudRight=new Label();
    readonly ToolStripStatusLabel statusItem=new ToolStripStatusLabel();
    readonly TabControl tabs=new TabControl();
    readonly System.Windows.Forms.Timer tick=new System.Windows.Forms.Timer();
    MemoryMappedFile mapping;MemoryMappedViewAccessor view;FileStream previewStream;ulong lastVersion=0;byte[] pixels;
    readonly ViewportPanel viewport=new ViewportPanel();
    readonly ViewportPanel depthView=new ViewportPanel();
    readonly LiveImageBox depthPicture=new LiveImageBox();
    readonly ComboBox rightPaneMode=new ComboBox();
    readonly ComboBox paneMode=new ComboBox();
    readonly LiveImageBox picture=new LiveImageBox();
    readonly Panel drawer=new Panel();
    readonly ListView jointTable=new ListView();
    readonly TextBox drawerLog=new TextBox();
    readonly Label drawerHint=new Label();
    TableLayoutPanel jointPanel; Panel drawerBody,drawerHead; SplitContainer split;
    Button tabJoint,tabDepth,tabSkeleton,tabLog,toggleDrawer,recordToggle;
    readonly Panel rail=new Panel();
    Button[] railButtons;
    readonly Label deviceStatus=new Label();
    readonly NumericUpDown calibKnown=new NumericUpDown();
    readonly Label calibInfo=new Label(), probeLabel=new Label();
    DateTime lastDeviceRefresh=DateTime.MinValue, depthRawStamp=DateTime.MinValue;
    byte[] depthRaw; int depthW, depthH; string depthRawPath; double depthScaleM;
    readonly ComboBox bodyModel=new ComboBox(), handModel=new ComboBox();
    readonly Label modelHint=new Label();
    readonly List<string> bodyKeys=new List<string>(), handKeys=new List<string>();
    readonly List<bool> bodyReady=new List<bool>(), handReady=new List<bool>();
    int lastBodyChoice,lastHandChoice;
    int drawerTab; bool drawerOpen=true; DateTime lastTableAt=DateTime.MinValue;
    readonly Panel devicePanel=new Panel();
    readonly Badge backendBadge=new Badge(), bodyBadge=new Badge(), handBadge=new Badge(), fpsBadge=new Badge();
    // 方案 A：状态从各处文字收成一行胶囊（相机/执行/标定/录制），并在画面右侧
    // 常驻第二块画面（深度或黑底骨骼）。两块画面能同时看，不必在页签里切换。
    readonly Badge camBadge=new Badge(), execBadge=new Badge(), calibBadge=new Badge(), recordBadge=new Badge();
    readonly Badge tempBadge=new Badge();
    FlowLayoutPanel statusRow,statusRight;
    SplitContainer dual; Panel paneHost;
    readonly LiveImageBox panePicture=new LiveImageBox();
    readonly Label paneCaption=new Label();
    readonly Label infoBar=new Label();
    Button dualToggle;
    bool dualOpen=true; DateTime lastStatusAt=DateTime.MinValue;
    readonly NumericUpDown poseConf=new NumericUpDown();
    readonly TrackBar displayConf=new TrackBar();
    readonly Label displayConfLabel=new Label();
    public StationForm(string basePath,string sourcePath){
        root=basePath;project=sourcePath;
        LoadDepthScale();
        Text="泰合 Taihe · TH-MS01 红外感知台";
        MinimumSize=new Size(820,520);Size=new Size(1120,680);
        Font=new Font("Microsoft YaHei UI",9);BackColor=Color.FromArgb(8,13,20);
        AutoScaleMode=AutoScaleMode.Dpi;AutoScaleDimensions=new SizeF(96F,96F);
        DoubleBuffered=true;
        StartPosition=FormStartPosition.Manual;Location=new Point(24,24);
        Load+=(s,e)=>FitToScreen();
        // 窗口变化（含最大化）时必须重算两条分隔条，否则 IR 区不铺满、右侧面板
        // 被挤出可视区 —— 用户全屏后画面小、右边空白就是这个原因。
        Resize+=(s,e)=>{FitHeader();LayoutSplits();};

        var header=new Panel{Dock=DockStyle.Fill,BackColor=Theme.Header};
        brandTitle=new Label{Text="泰合 Taihe",ForeColor=Color.White,Font=new Font("Microsoft YaHei UI",17f,FontStyle.Bold),AutoSize=true,Location=new Point(18,3)};
        brandSubtitle=new Label{Text="TH-MS01 · 骨骼与指尖距离",ForeColor=Color.FromArgb(120,180,205),Font=new Font("Microsoft YaHei UI",8f),AutoSize=false,AutoEllipsis=true,Location=new Point(150,17)};
        var title=brandTitle;
        var subtitle=brandSubtitle;
        // Width must fit the four badges + label + trackbar; the old 480 px
        // clipped the slider so the threshold could not be dragged at all.
        badges=new FlowLayoutPanel{Dock=DockStyle.Right,Width=692,FlowDirection=FlowDirection.LeftToRight,WrapContents=false,Padding=new Padding(0,12,12,0),BackColor=Theme.Header};
        // 徽标宽度：84 px 时"后端 本机识别"会被截成"后端 本"（第一版就是这样）。
        backendBadge.Width=132;bodyBadge.Width=100;handBadge.Width=104;fpsBadge.Width=88;
        foreach(var badge in new[]{backendBadge,bodyBadge,handBadge,fpsBadge}){badge.Height=24;badges.Controls.Add(badge);}
        displayConf.Minimum=10;displayConf.Maximum=90;displayConf.TickFrequency=10;displayConf.Value=50;
        displayConf.Width=110;displayConf.Height=24;displayConf.AutoSize=false;displayConf.BackColor=Theme.Header;
        displayConfLabel.Text="显示阈值 0.50";displayConfLabel.ForeColor=Color.FromArgb(170,195,215);
        displayConfLabel.AutoSize=true;displayConfLabel.Font=new Font("Microsoft YaHei UI",8f);
        displayConf.ValueChanged+=(s,e)=>{
            StationRenderer.MinVisibility=displayConf.Value/100.0;
            displayConfLabel.Text="显示阈值 "+(displayConf.Value/100.0).ToString("0.00");
        };
        badges.Controls.Add(displayConfLabel);badges.Controls.Add(displayConf);
        backendBadge.Set("后端 未连接",Theme.BadgeIdle);bodyBadge.Set("骨骼 --/33",Theme.BadgeIdle);
        handBadge.Set("手指 --",Theme.BadgeIdle);fpsBadge.Set("帧 --",Theme.BadgeIdle);
        header.Controls.Add(badges);header.Controls.Add(subtitle);header.Controls.Add(title);
        var accentLine=new Panel{Dock=DockStyle.Bottom,Height=2,BackColor=Theme.Accent};
        header.Controls.Add(accentLine);

        var menu=new MenuStrip{Dock=DockStyle.Fill,BackColor=Color.FromArgb(12,20,28),ForeColor=Color.FromArgb(210,228,240),Padding=new Padding(10,2,0,2)};
        var fileMenu=new ToolStripMenuItem("文件");
        fileMenu.DropDownItems.Add("连接设备…",null,(s,e)=>ToggleDevicePanel());
        fileMenu.DropDownItems.Add("本机识别",null,(s,e)=>StartLegacy());
        fileMenu.DropDownItems.Add("断开",null,(s,e)=>{if(worker!=null)StopWorker();else StopLegacy();});
        fileMenu.DropDownItems.Add(new ToolStripSeparator());
        fileMenu.DropDownItems.Add("查看日志（程序内）",null,(s,e)=>ShowLogWindow());
        fileMenu.DropDownItems.Add("打开日志目录",null,(s,e)=>OpenFolder(legacyDir??output??Path.Combine(root,"outputs")));
        fileMenu.DropDownItems.Add("保存当前结果（JSON）",null,(s,e)=>ExportResult());
        fileMenu.DropDownItems.Add("诊断信息",null,(s,e)=>ShowDiagnostics());
        fileMenu.DropDownItems.Add(new ToolStripSeparator());
        fileMenu.DropDownItems.Add("标注与训练…",null,(s,e)=>{using(var form=new AnnotationForm(root)){string savedProject=AnnotationProjectPath();if(savedProject.Length>0&&Directory.Exists(savedProject))form.OpenProject(savedProject);form.ShowDialog(this);}});
        fileMenu.DropDownItems.Add("退出",null,(s,e)=>Close());
        var viewMenu=new ToolStripMenuItem("显示");
        viewMenu.DropDownItems.Add("保存当前画面",null,(s,e)=>SaveSnapshot());
        viewMenu.DropDownItems.Add(new ToolStripSeparator());
        var rotateItem=new ToolStripMenuItem("旋转 180°"){CheckOnClick=true};
        var mirrorItem=new ToolStripMenuItem("水平镜像"){CheckOnClick=true};
        rotateItem.CheckedChanged+=(s,e)=>{rotateWhole=rotateItem.Checked;lastDepthStamp=DateTime.MinValue;RefreshRightPaneMode();};
        mirrorItem.CheckedChanged+=(s,e)=>{mirrorWhole=mirrorItem.Checked;lastDepthStamp=DateTime.MinValue;RefreshRightPaneMode();};
        viewMenu.DropDownItems.Add(rotateItem);viewMenu.DropDownItems.Add(mirrorItem);
        // IR face landmarks from MediaPipe land on the shoulder, so the face
        // chain is opt-in per backend instead of always drawn.
        var faceItem=new ToolStripMenuItem();
        faceItem.Click+=(s,e)=>{faceMode=(faceMode+1)%3;SaveFaceMode();ApplyFaceMode();UpdateFaceMenu(faceItem);};
        viewMenu.DropDownItems.Add(faceItem);
        LoadFaceMode();UpdateFaceMenu(faceItem);ApplyFaceMode();
        var langMenu=new ToolStripMenuItem("语言 / Language");
        var zhItem=new ToolStripMenuItem("中文"){CheckOnClick=true,Checked=true};
        var enItem=new ToolStripMenuItem("English"){CheckOnClick=true};
        zhItem.Click+=(s,e)=>{useChinese=true;zhItem.Checked=true;enItem.Checked=false;SaveLanguage();UpdateConnectLabel();};
        enItem.Click+=(s,e)=>{useChinese=false;enItem.Checked=true;zhItem.Checked=false;SaveLanguage();UpdateConnectLabel();};
        langMenu.DropDownItems.Add(zhItem);langMenu.DropDownItems.Add(enItem);
        var aboutMenu=new ToolStripMenuItem("关于");
        aboutMenu.DropDownItems.Add("使用教程",null,(s,e)=>OpenFile(Path.Combine(project,"README.md")));
        aboutMenu.DropDownItems.Add("关于本软件",null,(s,e)=>MessageBox.Show(
            "泰合 Taihe · TH-MS01 红外感知台\n\nIR 画面叠加人体 33 点与每手 21 点，关节点显示 SDK 深度换算的距离（cm）。\n"+
            "人体置信度 0.4/0.4/0.3（沿用旧版数值），手部使用 RTM ONNX。\n"+
            "点云 / RGB / 相机标定 / 厂商 Reboot 在现有 SDK 中不可用，界面不伪造。","关于"));
        menu.Items.Add(fileMenu);menu.Items.Add(viewMenu);menu.Items.Add(langMenu);menu.Items.Add(aboutMenu);MainMenuStrip=menu;
        KeyPreview=true;
        KeyDown+=(s,e)=>{
            if(e.KeyCode==Keys.F11){WindowState=WindowState==FormWindowState.Maximized?FormWindowState.Normal:FormWindowState.Maximized;e.Handled=true;}
            else if(e.KeyCode==Keys.F9){SetDrawerOpen(!drawerOpen);e.Handled=true;}
            else if(e.Control&&e.KeyCode==Keys.S){SaveSnapshot();e.Handled=true;}
            else if(e.Control&&e.KeyCode==Keys.L){ShowLogWindow();e.Handled=true;}
            else if(e.KeyCode==Keys.F1){ShowDiagnostics();e.Handled=true;}
            else if(e.KeyCode==Keys.Space&&tabs.SelectedIndex==ReplayTab){ToggleReplay();e.Handled=true;}
            else if(e.KeyCode==Keys.Enter&&roiEditing){if(roiDrawMode=="poly"&&roiDraft!=null&&roiDraft.Points.Count>=3)CommitDraft();e.Handled=true;}
            else if(e.KeyCode==Keys.Escape&&roiEditing){roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);e.Handled=true;}
            else if(e.KeyCode==Keys.Delete&&roiEditing){RoiDeleteSelected();e.Handled=true;}
        };
        var top=new TableLayoutPanel{Dock=DockStyle.Top,ColumnCount=1,RowCount=3,Height=112};
        top.RowStyles.Add(new RowStyle(SizeType.Absolute,48));top.RowStyles.Add(new RowStyle(SizeType.Absolute,30));
        top.RowStyles.Add(new RowStyle(SizeType.Absolute,32));
        top.Controls.Add(header,0,0);top.Controls.Add(menu,0,1);
        top.Controls.Add(BuildStatusRow(),0,2);

        tabs.Dock=DockStyle.Fill;
        // A-style navigation: the tab strip is hidden and the left rail drives it.
        tabs.SizeMode=TabSizeMode.Fixed;
        tabs.Appearance=TabAppearance.FlatButtons;
        tabs.ItemSize=new Size(0,1);
        tabs.Multiline=false;
        tabs.Padding=new Point(0,0);
        // WinForms keeps a minimum tab height, so clip the control to the page
        // area itself: the strip then neither paints nor swallows clicks.
        tabs.HandleCreated+=(s,e)=>ClipTabStrip();
        tabs.Resize+=(s,e)=>ClipTabStrip();
        tabs.SelectedIndexChanged+=(s,e)=>ClipTabStrip();
        var live=new TabPage("实时感知");
        var replayTab=new TabPage("回放");
        var devicePage=new TabPage("设备");
        var calibPage=new TabPage("标定");
        var trainPage=new TabPage("标注 / 训练");
        tabs.TabPages.AddRange(new TabPage[]{live,replayTab,devicePage,calibPage,trainPage});
        var mainArea=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(8,13,20)};
        mainArea.Controls.Add(tabs);
        rail.Dock=DockStyle.Left;rail.Width=148;rail.BackColor=Color.FromArgb(9,15,22);
        mainArea.Controls.Add(rail);
        BuildRail();
        BuildReplayPage(replayTab);
        BuildDevicePage(devicePage);
        BuildCalibPage(calibPage);

        picture.Dock=DockStyle.Fill;picture.BackColor=Theme.Viewport;picture.SizeMode=PictureBoxSizeMode.Zoom;
        hudLeft.Text="等待连接";hudLeft.ForeColor=Theme.Accent;hudLeft.BackColor=Color.Transparent;
        hudLeft.AutoSize=true;hudLeft.Font=new Font("Consolas",9.5f,FontStyle.Bold);
        hudRight.Text="";hudRight.ForeColor=Color.FromArgb(255,196,0);hudRight.BackColor=Color.Transparent;
        hudRight.AutoSize=true;hudRight.Anchor=AnchorStyles.Top|AnchorStyles.Right;
        // A 方案的底部信息条：这一帧是什么、多新鲜、花了多久、距离什么口径。
        // 常驻在画面底部，操作员不用切到设备页。
        infoBar.Dock=DockStyle.Bottom;infoBar.Height=22;infoBar.BackColor=Color.FromArgb(8,22,36);
        infoBar.ForeColor=Color.FromArgb(150,190,215);infoBar.Font=new Font("Consolas",8.5f);
        infoBar.TextAlign=ContentAlignment.MiddleLeft;infoBar.Padding=new Padding(8,0,0,0);
        infoBar.Text="";
        viewport.Dock=DockStyle.Fill;viewport.Padding=new Padding(10);
        hudLeft.Location=new Point(14,10);hudRight.Location=new Point(600,10);
        viewport.Controls.Add(picture);viewport.Controls.Add(infoBar);viewport.Controls.Add(hudLeft);viewport.Controls.Add(hudRight);
        probeLabel.Text="";probeLabel.AutoSize=true;probeLabel.Visible=false;probeLabel.BackColor=Color.FromArgb(160,0,0,0);
        probeLabel.ForeColor=Color.FromArgb(255,236,120);probeLabel.Font=new Font("Consolas",9f);
        viewport.Controls.Add(probeLabel);
        picture.MouseMove+=(s,e)=>{if(roiEditing)RoiMouseMove(e);else UpdateDepthProbe(e.Location);};
        picture.MouseLeave+=(s,e)=>{probeLabel.Visible=false;};
        viewport.Resize+=(s,e)=>PositionHud();viewport.Layout+=(s,e)=>PositionHud();
        viewport.Controls.SetChildIndex(hudLeft,0);viewport.Controls.SetChildIndex(hudRight,0);
        depthPicture.Dock=DockStyle.Fill;depthPicture.BackColor=Theme.Viewport;depthPicture.SizeMode=PictureBoxSizeMode.Zoom;
        var depthHeader=new Panel{Dock=DockStyle.Top,Height=30,BackColor=Color.FromArgb(23,38,54)};
        var depthCaption=new Label{Text="SDK 深度（近=红/远=蓝）",Dock=DockStyle.Fill,BackColor=Color.Transparent,
            ForeColor=Color.FromArgb(200,216,232),TextAlign=ContentAlignment.MiddleLeft,Padding=new Padding(8,0,0,0)};
        rightPaneMode.Items.AddRange(new object[]{"深度图","骨骼（黑底）"});
        rightPaneMode.DropDownStyle=ComboBoxStyle.DropDownList;rightPaneMode.Dock=DockStyle.Right;
        rightPaneMode.Width=118;rightPaneMode.Margin=new Padding(0,3,4,3);
        try{string paneFile=Path.Combine(root,"config","right_pane.txt");
            if(File.Exists(paneFile)&&File.ReadAllText(paneFile).Trim()=="skeleton")rightPaneMode.SelectedIndex=1;
            else rightPaneMode.SelectedIndex=0;}catch(Exception){rightPaneMode.SelectedIndex=0;}
        depthCaption.Text=rightPaneMode.SelectedIndex==1?"IR 骨骼（黑底，旧版视图）":"SDK 深度（近=红/远=蓝）";
        rightPaneMode.SelectedIndexChanged+=(s,e)=>{
            depthCaption.Text=rightPaneMode.SelectedIndex==1?"IR 骨骼（黑底，旧版视图）":"SDK 深度（近=红/远=蓝）";
            if(paneMode.SelectedIndex!=rightPaneMode.SelectedIndex)paneMode.SelectedIndex=rightPaneMode.SelectedIndex;
            try{Directory.CreateDirectory(Path.Combine(root,"config"));
                File.WriteAllText(Path.Combine(root,"config","right_pane.txt"),rightPaneMode.SelectedIndex==1?"skeleton":"depth");
            }catch(Exception){}
            var oldImage=depthPicture.Image;depthPicture.Image=null;if(oldImage!=null)oldImage.Dispose();
            lastDepthStamp=DateTime.MinValue;
            RefreshRightPaneMode();
        };
        depthHeader.Controls.Add(depthCaption);
        depthView.Dock=DockStyle.Fill;depthView.Padding=new Padding(6);
        depthView.Controls.Add(depthPicture);depthView.Controls.Add(depthHeader);
        BuildDrawer();
        // 双画面：IR 与深度（或黑底骨骼）并排常驻。右侧的第二块画面不是页签的
        // 复制品 —— 抽屉可以收起/切到别的页，第二块画面照样更新（看深度的人
        // 不必牺牲关节表）。
        // 第二画面标题栏：左边写当前显示什么，右边直接切换"深度图 / 骨骼（黑底）"。
        // 切换器必须在这里，不能只藏在右抽屉里 —— 双画面开着时抽屉可能被挤窄或收起，
        // 那样用户就没有任何入口换视图了（全屏后正是这么丢的）。
        var paneHeader=new Panel{Dock=DockStyle.Top,Height=26,BackColor=Color.FromArgb(20,32,45)};
        paneCaption.Text="深度图（SDK 原始值）";paneCaption.Dock=DockStyle.Fill;
        paneCaption.ForeColor=Color.FromArgb(198,220,236);paneCaption.TextAlign=ContentAlignment.MiddleLeft;
        paneCaption.Padding=new Padding(8,0,0,0);paneCaption.Font=new Font("Microsoft YaHei UI",8f);
        // 窄栏里标题放不下时自动换短名（ApplyPaneCaption），别硬截成"骨骼（黑底，同"。
        paneCaption.AutoEllipsis=true;
        paneCaption.Resize+=(s,e)=>ApplyPaneCaption();
        var paneTip=new ToolTip();paneTip.SetToolTip(paneCaption,"第二块画面：开关在右上角（双画面），视图切换用右边的下拉框");
        SetPaneCaption("深度图（SDK 原始值）");
        paneMode.Items.AddRange(new object[]{"深度图","骨骼（黑底）"});
        paneMode.DropDownStyle=ComboBoxStyle.DropDownList;paneMode.Dock=DockStyle.Right;
        paneMode.Width=112;paneMode.Margin=new Padding(0,3,4,3);
        try{paneMode.SelectedIndex=rightPaneMode.SelectedIndex;}catch(Exception){paneMode.SelectedIndex=0;}
        paneMode.SelectedIndexChanged+=(s,e)=>{
            // 与右抽屉的切换器共用一个状态（rightPaneMode），渲染与配置只走一条路。
            if(rightPaneMode.SelectedIndex!=paneMode.SelectedIndex)rightPaneMode.SelectedIndex=paneMode.SelectedIndex;
        };
        paneHeader.Controls.Add(paneCaption);paneHeader.Controls.Add(paneMode);
        // 父容器 Resize 也要盯：Dock=Fill 的标签在父级重排时不一定先收到自己的
        // Resize，只挂标签那一处会漏掉"窗口变化后标题没换回全称/短名"。
        paneHeader.Resize+=(s,e)=>ApplyPaneCaption();
        panePicture.Dock=DockStyle.Fill;panePicture.BackColor=Theme.Viewport;panePicture.SizeMode=PictureBoxSizeMode.Zoom;
        paneHost=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(8,13,20),Padding=new Padding(0)};
        paneHost.Controls.Add(panePicture);paneHost.Controls.Add(paneHeader);
        dual=new SplitContainer{Dock=DockStyle.Fill,Orientation=Orientation.Vertical,
            BackColor=Theme.Header,SplitterWidth=5};
        dual.Panel1.Controls.Add(viewport);
        dual.Panel2.Controls.Add(paneHost);
        split=new SplitContainer{Dock=DockStyle.Fill,Orientation=Orientation.Vertical,
            BackColor=Theme.Header,SplitterWidth=5};
        split.Panel1.Controls.Add(dual);
        split.Panel2.Controls.Add(drawer);
        // 分隔条要跟着自己的尺寸重算，不能只挂窗体 Resize：窗体 Resize 时 split
        // 还没重新布局，拿到的是旧宽度，算出来的 SplitterDistance 无效。
        split.Resize+=(s,e)=>LayoutSplits();
        dual.Resize+=(s,e)=>LayoutSplits();
        live.Controls.Add(split);

        var trainLayout=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,Padding=new Padding(28,22,28,22),AutoScroll=true,BackColor=Color.FromArgb(10,16,24)};
        trainLayout.Controls.Add(new Label{Text="标注与训练",Font=new Font("Microsoft YaHei UI",13f,FontStyle.Bold),ForeColor=Color.White,AutoSize=true,Margin=new Padding(0,0,0,6)});
        trainLayout.Controls.Add(new Label{Text="选择项目文件夹后可直接插入图片、人工点选 33/21 点或 AI 预标注；每张保存到项目内 annotations.sqlite，并导出 YOLO-pose 训练集。",ForeColor=Color.FromArgb(130,160,180),AutoSize=true,Margin=new Padding(0,0,0,14)});
        var openAnnotator=new Button{Text="打开标注与训练（人工点选）",Width=230,Height=40,FlatStyle=FlatStyle.Flat,BackColor=Theme.Accent,ForeColor=Color.FromArgb(6,12,18),Margin=new Padding(0,0,0,10)};
        openAnnotator.FlatAppearance.BorderSize=0;
        openAnnotator.Click+=(s,e)=>{using(var form=new AnnotationForm(root)){string savedProject=AnnotationProjectPath();if(savedProject.Length>0&&Directory.Exists(savedProject))form.OpenProject(savedProject);form.ShowDialog(this);}};
        trainLayout.Controls.Add(openAnnotator);
        // The annotator can only label files it can see, so the live IR frame
        // needs a one-click path into the project folder.
        var captureFrame=new Button{Text="抓取当前画面到标注项目",Width=230,Height=34,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,0,0,10)};
        captureFrame.FlatAppearance.BorderSize=0;
        captureFrame.Click+=(s,e)=>CaptureToAnnotationProject();
        trainLayout.Controls.Add(captureFrame);
        trainLayout.Controls.Add(new Label{Text="外部标注工作台（可选）："+TrainingStudioPath(),AutoSize=true,ForeColor=Color.FromArgb(200,225,240),Margin=new Padding(0,0,0,10)});
        var openStudio=new Button{Text="打开外部标注工作台",Width=170,Height=34,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,0,0,8)};
        openStudio.FlatAppearance.BorderSize=0;
        openStudio.Click+=(s,e)=>{string path=TrainingStudioPath();if(Directory.Exists(path))OpenFolder(path);else MessageBox.Show("未找到标注工作台：\n"+path,"标注");};
        var openGuide=new Button{Text="打开标注/训练教程",Width=170,Height=34,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,0,0,8)};
        openGuide.Click+=(s,e)=>{string path=Path.Combine(TrainingStudioPath(),"教程.md");if(File.Exists(path))OpenFile(path);else MessageBox.Show("未找到教程："+path,"标注");};
        var openOutputs=new Button{Text="打开采集/导出目录",Width=170,Height=34,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,0,0,8)};
        openOutputs.Click+=(s,e)=>OpenFolder(Path.Combine(root,"outputs"));
        trainLayout.Controls.Add(openStudio);trainLayout.Controls.Add(openGuide);trainLayout.Controls.Add(openOutputs);
        trainPage.Controls.Add(trainLayout);

        BuildDevicePanel();

        var bottom=new StatusStrip{BackColor=Color.FromArgb(12,20,28)};
        statusItem.Text="未连接 | 传感器温度 "+sensorTemperature+"（寄存器 0x33C8）";statusItem.Spring=true;statusItem.TextAlign=ContentAlignment.MiddleRight;
        statusItem.ForeColor=Color.FromArgb(150,180,200);
        bottom.Items.Add(statusItem);

        Controls.Add(mainArea);Controls.Add(bottom);Controls.Add(top);
        StyleTabs();
        connect.Click+=(s,e)=>{bool server=role.SelectedIndex==1;if(server||remote.Text.Trim().Length>0)StartWorker();else StartLegacy();};
        disconnect.Click+=(s,e)=>{if(legacyProc!=null)StopLegacy();else if(worker!=null)StopWorker();};
        role.SelectedIndexChanged+=(s,e)=>{bool server=role.SelectedIndex==1;remote.Enabled=!server;cameraIp.Enabled=!server;fps.Enabled=!server;if(server&&token.Text.Length<24)token.Text=Guid.NewGuid().ToString("N")+Guid.NewGuid().ToString("N");UpdateConnectLabel();};
        remote.TextChanged+=(s,e)=>UpdateConnectLabel();
        UpdateConnectLabel();
        tick.Interval=33;int cycles=0;
        tick.Tick+=(s,e)=>{
            try{
                PositionHud();
                if(legacyProc!=null)RefreshLegacy();else RefreshImage();
                RefreshJointTable(false);
                RefreshDevicePage(false);
                RefreshStatusPills();
                if(roiEditing)RefreshRoiEditor();
                if(++cycles%15==0&&worker!=null)RefreshStats();
            }catch(Exception error){Log("界面刷新异常（已忽略）："+error.Message);UiLog("定时器异常："+error.Message);}
        };
        tick.Start();
        Application.ApplicationExit+=(s,e)=>{try{StopLegacy();}catch(Exception){}try{StopBlocking();}catch(Exception){}};
        AppDomain.CurrentDomain.ProcessExit+=(s,e)=>{try{StopLegacy();}catch(Exception){}try{StopBlocking();}catch(Exception){}};
        FormClosing+=(s,e)=>{closing=true;tick.Stop();StopLegacy();StopBlocking();ReleaseSession();ReleaseImage();};
        LoadDualPane();
        BuildRoiEditor();
        LoadLanguage();
    }
    Button StatusButton(string text,int width){
        var button=new Button{Text=text,Width=width,Height=24,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),
            Font=new Font("Microsoft YaHei UI",8.5f),Margin=new Padding(6,0,0,0)};
        button.FlatAppearance.BorderSize=0;
        return button;
    }
    // 状态行：把散在各处（状态栏、设备页、按钮文字）的结论收成四个胶囊，
    // 操作员不点任何页面就能判断"相机在不在、跑在什么设备、标没标、录没录"。
    Panel BuildStatusRow(){
        var host=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(12,21,31)};
        statusRow=new FlowLayoutPanel{Dock=DockStyle.Left,Width=780,FlowDirection=FlowDirection.LeftToRight,
            WrapContents=false,Padding=new Padding(10,4,0,0),BackColor=Color.FromArgb(12,21,31)};
        camBadge.Width=118;execBadge.Width=118;calibBadge.Width=152;recordBadge.Width=110;tempBadge.Width=96;
        foreach(var badge in new[]{camBadge,execBadge,calibBadge,recordBadge,tempBadge}){
            badge.Height=24;badge.Margin=new Padding(0,0,8,0);statusRow.Controls.Add(badge);
        }
        camBadge.Set("相机 未连接",Theme.BadgeIdle);
        execBadge.Set("执行 未定",Theme.BadgeIdle);
        calibBadge.Set("距离·内参 未标定",Theme.BadgeIdle);
        recordBadge.Set("未录制",Theme.BadgeIdle);
        tempBadge.Set("温度 --",Theme.BadgeIdle);
        var right=statusRight=new FlowLayoutPanel{Dock=DockStyle.Right,Width=236,FlowDirection=FlowDirection.RightToLeft,
            WrapContents=false,Padding=new Padding(0,4,14,0),BackColor=Color.FromArgb(12,21,31)};
        // 收起/展开右面板的按钮放在顶部状态行，不放在抽屉里：抽屉一收起，原来那个
        // 按钮跟着整个面板一起消失，用户再也找不到入口（全屏后正是这样）。
        toggleDrawer=StatusButton("收起 ▶",88);
        toggleDrawer.Click+=(s,e)=>SetDrawerOpen(!drawerOpen);
        dualToggle=StatusButton("双画面 开",108);
        dualToggle.Click+=(s,e)=>SetDualPane(!dualOpen);
        right.Controls.Add(dualToggle);right.Controls.Add(toggleDrawer);
        host.Controls.Add(statusRow);host.Controls.Add(right);
        return host;
    }
    // ---------- A-style rail / device page / calibration page ----------
    void BuildRail(){
        var nav=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,BackColor=Color.FromArgb(9,15,22)};
        var caption=new Label{Text="泰合 TH-MS01",Dock=DockStyle.Top,Height=44,ForeColor=Color.White,
            Font=new Font("Microsoft YaHei UI",10f,FontStyle.Bold),TextAlign=ContentAlignment.MiddleCenter};
        rail.Controls.Add(nav);rail.Controls.Add(caption);
        string[] names={"实时感知","回放","设备","标定","标注 / 训练"};
        railButtons=new Button[names.Length];
        for(int i=0;i<names.Length;i++){
            int index=i;
            var button=new Button{Text=names[i],Width=138,Height=40,FlatStyle=FlatStyle.Flat,
                TextAlign=ContentAlignment.MiddleLeft,Padding=new Padding(18,0,0,0),
                BackColor=Color.FromArgb(9,15,22),ForeColor=Color.FromArgb(150,176,196),
                Font=new Font("Microsoft YaHei UI",9.5f)};
            button.FlatAppearance.BorderSize=0;
            button.Click+=(s,e)=>{if(index<tabs.TabPages.Count)tabs.SelectedIndex=index;};
            railButtons[i]=button;nav.Controls.Add(button);
        }
        tabs.SelectedIndexChanged+=(s,e)=>{StyleRail();if(tabs.SelectedIndex!=0)probeLabel.Visible=false;
            // 离开回放页就停下来：没人看着的时候继续解码只会白占 CPU。
            if(tabs.SelectedIndex!=ReplayTab)ReplayPause();};
        StyleRail();
    }
    void ClipTabStrip(){
        if(!tabs.IsHandleCreated)return;
        // 这里绝对不能拿 DisplayRectangle 的宽高来算裁剪区：Resize 事件里它还是
        // 上一次的尺寸，Region 就永远落后一步。表现是"把窗口拉大/最大化以后，整个
        // 页面只剩左上角一小块"（双画面、抽屉、右侧切换器全在裁剪区外，看起来像
        // 功能没了）。ClientSize 在 Resize 时已经是新值，只用它，只借 DisplayRect
        // 的 Y 当作被压扁的页签条高度。
        int strip=Math.Max(1,tabs.DisplayRectangle.Y);
        Size client=tabs.ClientSize;
        if(client.Width<=0||client.Height<=strip+2)return;
        var area=new Rectangle(0,strip,client.Width,client.Height-strip);
        var previous=tabs.Region;
        tabs.Region=new Region(area);
        // 每次 Resize 都 new 一个 Region，不释放旧的就是在漏 GDI 句柄。
        if(previous!=null)previous.Dispose();
    }
    void StyleRail(){
        if(railButtons==null)return;
        for(int i=0;i<railButtons.Length;i++){
            bool on=i==tabs.SelectedIndex;
            railButtons[i].BackColor=on?Color.FromArgb(19,33,46):Color.FromArgb(9,15,22);
            railButtons[i].ForeColor=on?Color.White:Color.FromArgb(150,176,196);
        }
    }
    void BuildDevicePage(TabPage page){
        page.BackColor=Color.FromArgb(10,16,24);
        var flow=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,
            AutoScroll=true,Padding=new Padding(24,20,24,20),BackColor=page.BackColor};
        flow.Controls.Add(new Label{Text="设备与运行状态",Font=new Font("Microsoft YaHei UI",14f,FontStyle.Bold),
            ForeColor=Color.White,AutoSize=true,Margin=new Padding(0,0,0,10)});
        deviceStatus.Width=860;deviceStatus.Height=330;deviceStatus.ForeColor=Color.FromArgb(206,224,238);
        deviceStatus.Font=new Font("Consolas",10f);deviceStatus.Text="读取中…";
        var row=new FlowLayoutPanel{Width=860,Height=40};
        var refresh=new Button{Text="刷新",Width=90,Height=30,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238)};
        var copy=new Button{Text="复制诊断信息",Width=130,Height=30,FlatStyle=FlatStyle.Flat,Margin=new Padding(8,0,0,0),
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238)};
        refresh.FlatAppearance.BorderSize=0;copy.FlatAppearance.BorderSize=0;
        refresh.Click+=(s,e)=>RefreshDevicePage(true);
        copy.Click+=(s,e)=>{try{Clipboard.SetText(DiagnosticsText());UiLog("诊断信息已复制到剪贴板");}catch(Exception error){UiLog("复制失败："+error.Message);}};
        row.Controls.Add(refresh);row.Controls.Add(copy);
        flow.Controls.Add(deviceStatus);flow.Controls.Add(row);
        page.Controls.Add(flow);
    }
    void RefreshDevicePage(bool force){
        if(tabs.SelectedIndex!=DeviceTab)return;
        var now=DateTime.UtcNow;
        if(!force&&(now-lastDeviceRefresh).TotalMilliseconds<600)return;
        lastDeviceRefresh=now;
        var lines=new List<string>();
        lines.Add("程序目录      "+root);
        lines.Add("相机枚举      "+(cameraPresent?"已枚举 VID_1D6B&PID_0102":"未枚举（检查 USB / 驱动）"));
        foreach(string item in Ms01Devices())lines.Add("              · "+item);
        lines.Add("采集          "+(legacyProc==null?"未运行":("运行中 pid="+legacyProc.Id)));
        if(legacyDir!=null)lines.Add("输出目录      "+legacyDir);
        lines.Add("");
        lines.Add("已处理帧      "+lastProcessed+"        显示 "+displayFps.ToString("0.0")+" fps");
        lines.Add("结果年龄      "+keypointAgeMs.ToString("0")+" ms      推理 "+lastInferenceMs.ToString("0")+" ms");
        lines.Add("人数 / 骨骼   "+legacyPeople+" / "+legacyBody+"/33      手 "+legacyHands+" / "+legacyFingers+" 点");
        lines.Add("采集重开      "+lastCaptureRestarts+" 次");
        lines.Add("会话录制      "+RecordSummaryText()+"      会话目录 "+ReplayRoot());
        lines.Add("");
        lines.Add("执行设备      "+execDevice.Text);
        lines.Add("人体模型      "+bodyModel.Text);
        lines.Add("手部模型      "+handModel.Text);
        string presetScale,presetHand;
        lines.Add("性能档位      "+PerfPreset(out presetScale,out presetHand)+"（缩放 "+presetScale+"，手部每 "+presetHand+" 帧）");
        lines.Add("传感器温度    "+sensorTemperature);
        lines.Add("");
        lines.Add("距离标定      "+(depthScaleM>0
            ?("已标定，1 单位 = "+(depthScaleM*1000).ToString("0.00")+" mm（米制生效）")
            :"未标定（关节距离显示为“原始 → 按毫米推算*”）"));
        deviceStatus.Text=string.Join(Environment.NewLine,lines.ToArray());
        deviceStatus.Height=Math.Max(220,18+lines.Count*20);
    }
    void BuildCalibPage(TabPage page){
        page.BackColor=Color.FromArgb(10,16,24);
        var flow=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,
            AutoScroll=true,Padding=new Padding(24,20,24,20),BackColor=page.BackColor};
        flow.Controls.Add(new Label{Text="距离标定",Font=new Font("Microsoft YaHei UI",14f,FontStyle.Bold),
            ForeColor=Color.White,AutoSize=true,Margin=new Padding(0,0,0,8)});
        flow.Controls.Add(new Label{Width=780,Height=64,ForeColor=Color.FromArgb(160,186,204),
            Text="做法：把一块平板或纸板垂直放在相机正前方，量出相机镜头到板面的实际距离（米），填到下面，\n"
                +"点“用当前画面标定”。程序取画面中心约 1/10 区域的深度中位数作为基准，算出“1 个 SDK 单位 = 多少米”。\n"
                +"标定值写入 files\\config\\depth_scale.txt；重新点“本机识别”后，关节表里的距离就是真实米制（不再带 *）。"});
        var row=new FlowLayoutPanel{Width=780,Height=40,Margin=new Padding(0,6,0,0)};
        row.Controls.Add(new Label{Text="实际距离（米）",Width=110,Height=30,TextAlign=ContentAlignment.MiddleLeft,
            ForeColor=Color.FromArgb(160,186,204)});
        calibKnown.Minimum=.2m;calibKnown.Maximum=5m;calibKnown.Increment=.01m;calibKnown.DecimalPlaces=2;
        calibKnown.Value=1.00m;calibKnown.Width=90;calibKnown.Height=28;
        row.Controls.Add(calibKnown);
        var apply=new Button{Text="用当前画面标定",Width=140,Height=30,FlatStyle=FlatStyle.Flat,Margin=new Padding(10,0,0,0)};
        var clear=new Button{Text="清除标定",Width=100,Height=30,FlatStyle=FlatStyle.Flat,Margin=new Padding(8,0,0,0),
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238)};
        apply.FlatAppearance.BorderSize=0;clear.FlatAppearance.BorderSize=0;
        apply.BackColor=Theme.Accent;apply.ForeColor=Color.FromArgb(6,12,18);
        apply.Click+=(s,e)=>ApplyCalibration();
        clear.Click+=(s,e)=>{depthScaleM=0;SaveDepthScale();calibInfo.Text="已清除标定，距离恢复为“原始 → 按毫米推算*”。";};
        row.Controls.Add(apply);row.Controls.Add(clear);
        calibInfo.Width=780;calibInfo.Height=170;calibInfo.ForeColor=Color.FromArgb(206,224,238);
        calibInfo.Font=new Font("Consolas",10f);calibInfo.Margin=new Padding(0,12,0,0);
        calibInfo.Text="当前状态："+(depthScaleM>0?"已标定":"未标定");
        flow.Controls.Add(row);flow.Controls.Add(calibInfo);
        page.Controls.Add(flow);
    }
    void LoadDepthScale(){
        try{
            string path=Path.Combine(root,"config","depth_scale.txt");
            if(!File.Exists(path))return;
            double value;
            if(double.TryParse(File.ReadAllText(path).Trim(),System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture,out value)&&value>0&&value<1)depthScaleM=value;
        }catch(Exception){}
    }
    void SaveDepthScale(){
        try{
            Directory.CreateDirectory(Path.Combine(root,"config"));
            string path=Path.Combine(root,"config","depth_scale.txt");
            if(depthScaleM>0)File.WriteAllText(path,depthScaleM.ToString("0.0000000",System.Globalization.CultureInfo.InvariantCulture));
            else if(File.Exists(path))File.Delete(path);
        }catch(Exception){}
    }
    void ApplyCalibration(){
        if(!LoadDepthRaw(true)){calibInfo.Text="没有可用的深度帧。先点“本机识别”，确认左窗有画面（采集在跑）再标定。";return;}
        int cx=depthW/2,cy=depthH/2,half=Math.Max(6,depthW/22);
        var samples=new List<int>();
        for(int y=cy-half;y<=cy+half;y+=2)
            for(int x=cx-half;x<=cx+half;x+=2){
                int offset=(y*depthW+x)*2;
                if(offset+1>=depthRaw.Length)continue;
                int value=BitConverter.ToUInt16(depthRaw,offset);
                if(value>0)samples.Add(value);
            }
        if(samples.Count<20){calibInfo.Text="画面中心没有足够的有效深度（可能对着反光/空洞），换个平板或挪一下位置再试。";return;}
        samples.Sort();
        int median=samples[samples.Count/2];
        double known=(double)calibKnown.Value;
        depthScaleM=known/median;
        SaveDepthScale();
        calibInfo.Text="标定完成\n中心原始值 "+median+"（采样 "+samples.Count+" 点） → 实际 "+known.ToString("0.00")+" m\n"
            +"系数 "+depthScaleM.ToString("0.0000000")+" m/单位（1 单位 ≈ "+(depthScaleM*1000).ToString("0.00")+" mm）\n"
            +"已写入 files\\config\\depth_scale.txt。\n点“本机识别”重新连接后生效：关节表距离变为真实米制，不再带 *。";
        UiLog("距离标定：center_raw="+median+" known_m="+known.ToString("0.00")+" scale="+depthScaleM.ToString("0.0000000"));
    }
    bool LoadDepthRaw(bool force){
        string path=legacyDir==null?null:Path.Combine(legacyDir,"latest_depth16.raw");
        if(path==null||!File.Exists(path))return false;
        var stamp=File.GetLastWriteTimeUtc(path);
        if(!force&&stamp==depthRawStamp&&depthRaw!=null)return true;
        try{
            byte[] bytes=File.ReadAllBytes(path);
            if(bytes.Length<640*480*2)return false;
            depthRaw=bytes;depthRawPath=path;depthRawStamp=stamp;
            depthW=640;depthH=bytes.Length/(2*640);
            return true;
        }catch(Exception){return false;}
    }
    void UpdateDepthProbe(Point clientPoint){
        if(!LoadDepthRaw(false)){probeLabel.Visible=false;return;}
        PointF normalized;
        if(!picture.TryImagePoint(clientPoint,out normalized)){probeLabel.Visible=false;return;}
        int x=(int)(normalized.X*depthW),y=(int)(normalized.Y*depthH);
        if(x<0||y<0||x>=depthW||y>=depthH){probeLabel.Visible=false;return;}
        int offset=(y*depthW+x)*2;
        if(offset+1>=depthRaw.Length){probeLabel.Visible=false;return;}
        int value=BitConverter.ToUInt16(depthRaw,offset);
        probeLabel.Text=value==0
            ?"深度：无效点"
            :(depthScaleM>0?("深度 "+value+" → "+(value*depthScaleM).ToString("0.00")+" m")
                           :("深度 "+value+" 单位（≈"+(value*0.001).ToString("0.00")+" m*）"));
        probeLabel.Location=new Point(clientPoint.X+14,clientPoint.Y+10);
        probeLabel.Visible=true;probeLabel.BringToFront();
    }
    void PositionHud(){
        hudLeft.Location=new Point(14,10);
        hudRight.Location=new Point(Math.Max(14,viewport.ClientSize.Width-hudRight.Width-18),10);
        if(roiPanel!=null&&roiPanel.Visible)roiPanel.Location=new Point(8,viewport.ClientSize.Height-roiPanel.Height-26);
    }
    public void StartLocal(){if(legacyProc==null)StartLegacy();}
    void ShowLogWindow(){
        if(logWindow==null||logWindow.IsDisposed){
            logWindow=new Form{Text="运行日志",ClientSize=new Size(760,420),StartPosition=FormStartPosition.CenterParent,
                BackColor=Color.FromArgb(14,22,31),ForeColor=Color.Gainsboro,Font=Font};
            logs.Dock=DockStyle.Fill;logs.Multiline=true;logs.ReadOnly=true;logs.ScrollBars=ScrollBars.Both;
            logs.WordWrap=false;logs.BackColor=Color.FromArgb(10,16,24);logs.ForeColor=Color.Gainsboro;
            logs.Font=new Font("Consolas",9.5f);
            logWindow.Controls.Add(logs);
            logWindow.FormClosing+=(s,e)=>{e.Cancel=true;logWindow.Hide();};
        }
        Log("---- 日志窗口 "+DateTime.Now.ToString("HH:mm:ss")+" ----");
        logWindow.Show(this);logWindow.BringToFront();
    }
    void SaveLanguage(){try{File.WriteAllText(Path.Combine(root,"config","lang.txt"),useChinese?"zh":"en");}catch(Exception){}}
    void LoadLanguage(){try{string path=Path.Combine(root,"config","lang.txt");if(File.Exists(path))useChinese=File.ReadAllText(path).Trim()!="en";}catch(Exception){}}
    void UpdateConnectLabel(){
        bool server=role.SelectedIndex==1;
        bool local=remote.Text.Trim().Length==0;
        if(useChinese)connect.Text=server?"启动 GPU 服务":(local?"本机识别":"连接 GPU 服务");
        else connect.Text=server?"Start GPU service":(local?"Local recognition":"Connect GPU service");
    }
    void BuildDevicePanel(){
        devicePanel.BackColor=Color.FromArgb(14,22,31);devicePanel.BorderStyle=BorderStyle.None;
        var body=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true,Padding=new Padding(14,10,14,10),BackColor=Color.FromArgb(14,22,31)};
        body.Controls.Add(new Label{Text="TH-MS01 USB Camera",Width=350,Height=26,Font=new Font(Font.FontFamily,9.5f,FontStyle.Bold),TextAlign=ContentAlignment.MiddleCenter,BackColor=Color.FromArgb(20,32,44),ForeColor=Color.White,BorderStyle=BorderStyle.FixedSingle});
        body.Controls.Add(new Label{Text="GPU 地址留空 = 本机识别；填写地址 = 双机 GPU 服务",Width=350,Height=26,ForeColor=Color.FromArgb(130,160,180),Font=new Font(Font.FontFamily,8f)});
        // A demo laptop can carry a built-in camera plus several MS01 units. The
        // vendor SDK opens whichever it finds, so the list plus a hard stop is
        // the only honest way to keep "which camera" from being luck.
        var deviceList=new ListBox{Width=350,Height=76,BackColor=Color.FromArgb(10,16,24),ForeColor=Color.Gainsboro,
            BorderStyle=BorderStyle.FixedSingle,Font=new Font("Consolas",9f)};
        var deviceRefresh=new Button{Text="刷新设备列表",Width=110,Height=26,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,4,0,6)};
        deviceRefresh.FlatAppearance.BorderSize=0;
        Action populateDevices=()=>{
            deviceList.Items.Clear();
            foreach(string line in Ms01Devices())deviceList.Items.Add(line);
            if(deviceList.Items.Count==0)deviceList.Items.Add("未发现 MS01（VID_1D6B&PID_0102）");
        };
        deviceRefresh.Click+=(s,e)=>populateDevices();
        body.Controls.Add(new Label{Text="本机 MS01 相机（多于 1 台时不会自动连）",Width=350,Height=20,ForeColor=Color.FromArgb(130,160,180),Font=new Font(Font.FontFamily,8f)});
        body.Controls.Add(deviceList);body.Controls.Add(deviceRefresh);
        populateDevices();
        perfMode.Items.AddRange(new object[]{"精细（全分辨率，手部每帧）","均衡（0.75 缩放，手部每 2 帧）","流畅（0.75 缩放，手部每 3 帧）"});
        perfMode.SelectedIndex=1;perfMode.DropDownStyle=ComboBoxStyle.DropDownList;Field(body,"性能档位（只影响速度）",perfMode);
        BuildModelSelectors(body);
        fps.Items.AddRange(new object[]{"设备默认","30","15","10"});fps.SelectedIndex=0;fps.DropDownStyle=ComboBoxStyle.DropDownList;Field(body,"相机帧率（SDK 请求）",fps);
        execDevice.Items.AddRange(new object[]{"CPU（默认，稳定）","GPU（CUDA 优先，DirectML 回退）"});execDevice.SelectedIndex=0;execDevice.DropDownStyle=ComboBoxStyle.DropDownList;
        try{
            string deviceFile=Path.Combine(root,"config","execution_device.txt");
            if(File.Exists(deviceFile)&&File.ReadAllText(deviceFile).Trim().Equals("gpu",StringComparison.OrdinalIgnoreCase))execDevice.SelectedIndex=1;
        }catch(Exception){}
        execDevice.SelectedIndexChanged+=(s,e)=>{
            try{Directory.CreateDirectory(Path.Combine(root,"config"));
                File.WriteAllText(Path.Combine(root,"config","execution_device.txt"),execDevice.SelectedIndex==1?"gpu":"cpu");
            }catch(Exception){}
        };
        Field(body,"执行设备（本机识别）",execDevice);
        body.Controls.Add(new Label{Text="GPU 需安装目录含 gpu-deps；不可用时自动回退 CPU 并在日志注明",Width=350,Height=22,ForeColor=Color.FromArgb(120,150,170),Font=new Font(Font.FontFamily,8f),Margin=new Padding(0,2,0,6)});
        poseConf.Minimum=.20m;poseConf.Maximum=.80m;poseConf.Increment=.05m;poseConf.DecimalPlaces=2;poseConf.Value=.40m;poseConf.Width=90;
        body.Controls.Add(new Label{Text="检测置信度（人体）",Width=350,Height=20,ForeColor=Color.FromArgb(130,160,180)});
        body.Controls.Add(poseConf);
        body.Controls.Add(new Label{Text="局域网 GPU（可选，留空即本机识别）",Width=350,Height=22,ForeColor=Color.FromArgb(120,150,170),Font=new Font(Font.FontFamily,8f),Margin=new Padding(0,6,0,0)});
        remote.Text="";Field(body,"GPU 地址 http://局域网IP:8890",remote);
        token.UseSystemPasswordChar=true;Field(body,"GPU 配对码",token);
        var row=new FlowLayoutPanel{Width=350,Height=42};
        connect.Text="本机识别";connect.Width=158;connect.Height=32;connect.BackColor=Theme.Accent;connect.ForeColor=Color.FromArgb(6,12,18);connect.FlatStyle=FlatStyle.Flat;
        connect.FlatAppearance.BorderSize=0;
        disconnect.Text="断开";disconnect.Width=80;disconnect.Height=32;disconnect.Enabled=false;
        var reboot=new Button{Text="Reboot",Width=80,Height=32,Enabled=false};
        var rebootTip=new ToolTip();rebootTip.SetToolTip(reboot,"当前 MS01 SDK 未提供相机重启接口，不能伪造");
        row.Controls.Add(connect);row.Controls.Add(disconnect);row.Controls.Add(reboot);
        body.Controls.Add(row);
        devicePanel.Controls.Add(body);
    }
    void Field(FlowLayoutPanel parent,string caption,Control control){
        parent.Controls.Add(new Label{Text=caption,Width=350,Height=20,Padding=new Padding(0,2,0,0),ForeColor=Color.FromArgb(130,160,180)});
        control.Width=346;parent.Controls.Add(control);
    }
    bool ModelFile(string relative){
        try{return File.Exists(Path.Combine(root,(relative??string.Empty).Replace('/',Path.DirectorySeparatorChar)));}catch(Exception){return false;}
    }
    void AddBodyModel(string key,string caption,bool ready){
        bodyKeys.Add(key);bodyReady.Add(ready);
        bodyModel.Items.Add(ready?caption:caption+"（缺模型文件）");
    }
    void AddHandModel(string key,string caption,bool ready){
        handKeys.Add(key);handReady.Add(ready);
        handModel.Items.Add(ready?caption:caption+"（缺模型文件）");
    }
    void BuildModelSelectors(FlowLayoutPanel body){
        bodyModel.DropDownStyle=ComboBoxStyle.DropDownList;
        handModel.DropDownStyle=ComboBoxStyle.DropDownList;
        AddBodyModel("mp_full","MediaPipe 完整版 full（33 点，默认）",ModelFile("app/pose_landmarker_full.task"));
        AddBodyModel("mp_lite","MediaPipe 轻量版 lite（33 点，更快更抖）",ModelFile("app/pose_landmarker_lite.task"));
        AddBodyModel("mp_heavy","MediaPipe 重量版 heavy（33 点，最慢）",ModelFile("app/pose_landmarker_heavy.task"));
        AddBodyModel("yolo","YOLO26n-pose ONNX（COCO 17 点，面部与手指留空）",ModelFile("app/yolo26n-pose.onnx"));
        AddBodyModel("rtmw","RTMW 全身 133 点 ONNX（面部最准，约 3 次/秒）",
            ModelFile("app/body-gpu-models/wholebody/model.onnx")&&ModelFile("app/body-gpu-models/person/model.onnx"));
        AddHandModel("rtmpose","RTMPose 手部 21 点 ONNX（推荐）",
            ModelFile("app/hand21-models/det/model.onnx")&&ModelFile("app/hand21-models/pose/model.onnx"));
        AddHandModel("mp_hands","MediaPipe 手部（无 ONNX 时用）",ModelFile("app/hand_landmarker.task"));
        LoadModelChoice(bodyModel,"body_model.txt",bodyKeys,ref lastBodyChoice);
        LoadModelChoice(handModel,"hand_model.txt",handKeys,ref lastHandChoice);
        bodyModel.SelectedIndexChanged+=(s,e)=>ChooseModel(bodyModel,bodyKeys,bodyReady,"body_model.txt",ref lastBodyChoice,UpdateModelHint);
        handModel.SelectedIndexChanged+=(s,e)=>ChooseModel(handModel,handKeys,handReady,"hand_model.txt",ref lastHandChoice,UpdateModelHint);
        Field(body,"人体模型",bodyModel);
        Field(body,"手部模型",handModel);
        modelHint.Width=346;modelHint.Height=46;modelHint.AutoSize=false;
        modelHint.ForeColor=Color.FromArgb(140,170,192);modelHint.Font=new Font(Font.FontFamily,8f);
        body.Controls.Add(modelHint);
        UpdateModelHint();
    }
    void LoadModelChoice(ComboBox box,string file,List<string>keys,ref int chosen){
        int index=0;
        try{
            string path=Path.Combine(root,"config",file);
            if(File.Exists(path)){
                string saved=File.ReadAllText(path).Trim();
                int found=keys.IndexOf(saved);
                if(found>=0)index=found;
            }
        }catch(Exception){}
        box.SelectedIndex=index;chosen=index;
    }
    void ChooseModel(ComboBox box,List<string>keys,List<bool>ready,string file,ref int chosen,Action refresh){
        int index=box.SelectedIndex;
        if(index<0)return;
        if(index>=ready.Count||!ready[index]){
            MessageBox.Show(this,"这个模型的文件不在包里，选不了。\n换用列表里其他模型，或把对应模型文件放进 files\\app 后重开。",
                "缺模型文件",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            box.SelectedIndex=chosen;refresh();
            return;
        }
        chosen=index;
        try{Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(Path.Combine(root,"config",file),keys[index]);}catch(Exception){}
        refresh();
    }
    string BodyModelKey(){
        int index=bodyModel.SelectedIndex;
        return index>=0&&index<bodyKeys.Count?bodyKeys[index]:"mp_full";
    }
    string HandModelKey(){
        int index=handModel.SelectedIndex;
        return index>=0&&index<handKeys.Count?handKeys[index]:"rtmpose";
    }
    void UpdateModelHint(){
        string key=BodyModelKey();string text;
        if(key=="rtmw")text="RTMW：红外面部点位实测最准（冻结帧 6/6 落在脸上）。本机 DirectML 实测 263 ms/帧 ≈ 3 次/秒，纯 CPU 约 0.85 s/帧；IR 画面仍按相机帧率刷新。";
        else if(key=="yolo")text="YOLO-pose：只输出 COCO 17 点，面部 11 点与手指没有值（表里显示为不可用），适合只要躯干四肢的场合。";
        else if(key=="mp_lite")text="MediaPipe lite：比 full 快，关节抖动更明显；红外上面部同样会偏。";
        else if(key=="mp_heavy")text="MediaPipe heavy：精度介于 full 与 RTMW 之间，模型文件默认不随包。";
        else text="MediaPipe full：默认档，本机实测约 8 fps；红外面部点位不稳，界面默认不画面部（显示菜单可改）。";
        if(HandModelKey()=="mp_hands")text+="\n手部用 MediaPipe（RTMPose 缺席时的后备）。";
        modelHint.Text=text;
    }
    string TrainingStudioPath(){
        try{
            string config=Path.Combine(root,"config","training_studio.txt");
            if(File.Exists(config)){string value=File.ReadAllText(config).Trim();if(value.Length>0)return value;}
            else{
                Directory.CreateDirectory(Path.GetDirectoryName(config));
                string seeded=GetDefaultStudioPath();
                File.WriteAllText(config,seeded+Environment.NewLine);
                return seeded;
            }
        }catch(IOException){}
        return GetDefaultStudioPath();
    }
    string GetDefaultStudioPath(){
        string[] candidates={
            Path.Combine(root,"..","MS01_Training_Studio"),
            @"C:\Users\Administrator\Documents\Codex\2026-10-22\https-github-com-ultralytics-ultralytics-https\outputs\MS01_Training_Studio"};
        foreach(string candidate in candidates){try{if(Directory.Exists(Path.GetFullPath(candidate)))return Path.GetFullPath(candidate);}catch(Exception){}}
        return Path.GetFullPath(candidates[0]);
    }
    void ToggleDevicePanel(){
        if(deviceWindow==null){
            deviceWindow=new Form{Text="连接设备",ClientSize=new Size(392,492),StartPosition=FormStartPosition.CenterParent,
                FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowIcon=false,
                BackColor=Color.FromArgb(14,22,31),ForeColor=Color.White,Font=Font};
            devicePanel.Dock=DockStyle.Fill;
            deviceWindow.Controls.Add(devicePanel);
            deviceWindow.FormClosing+=(s,e)=>{e.Cancel=true;deviceWindow.Hide();};
        }
        deviceWindow.Show(this);deviceWindow.BringToFront();
    }
}
