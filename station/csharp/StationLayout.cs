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
    // 标定页已按需求移除（2026-11-05）：页签 0..3，TrainTab 从 4 前移到 3。
    const int LiveTab=0, ReplayTab=1, DeviceTab=2, TrainTab=3;
    readonly string root,project;
    readonly string session=Guid.NewGuid().ToString("N");
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    Process worker; string output; bool busy=false;
    string lastRemote,lastToken,lastError;
    string testFrame;
    Process legacyProc; string legacyDir; DateTime lastLegacyStamp=DateTime.MinValue;
    DateTime lastKeypointRead=DateTime.MinValue,lastStatsRead=DateTime.MinValue,lastKeypointStamp=DateTime.MinValue;
    int legacyBody,legacyHands,legacyFingers,legacyPeople;
    // 人体模型能填的槽位数（17/25/29/33）：关节数按它做分母
    int poseSlots=33;
    DateTime lastFpsAt=DateTime.MinValue,lastPreviewAt=DateTime.MinValue;
    int legacyRetries; bool legacyRetryPending; bool closing; bool allowClose; bool shutdownRunning;
    // bodyHasFace 语义（字段名沿用 bodyIsRtmw）：当前模型是否输出面部点。
    // 初值 true，否则启动后要等第一帧 live_stats 才允许画面部，前 1 秒脸是空的；
    // 若模型确实没有面部点，对应槽位全是 0，多允许一次也不会画出东西。
    int lastCaptureRestarts; bool bodyIsRtmw=true; int faceMode=1;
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
        LoadSplitWidths();
        LayoutSplits();
        FitHeader();
    }
    // 两条分隔条的宽度：右抽屉 380（双画面开）/470（关），第二画面 230，IR 铺满剩余。
    // 窗口变化时按这几个像素值重算，简单可预测 —— 用 SplitContainer.FixedPanel 或
    // 记忆拖动位置都会和程序设 SplitterDistance 打架（实测 IR 会被挤成 255 px 窄条）。
    // 防重入：改 SplitterDistance 会触发 Resize→LayoutSplits，不挡住会递归。
    bool layingOut=false;
    // 用户拖过分隔条之后就按他给的像素宽度走，不再按窗口比例重算。
    // 之前 dual.Resize 也接到整套 LayoutSplits 上：拖外分隔条时 Panel1 变化会触发
    // dual.Resize，于是把 SplitterDistance 又按比例算回去 —— 表现就是"拖左边有效、
    // 右边不动"。0 表示还没手动拖过，用默认比例。
    int drawerWidthManual, paneWidthManual;
    bool draggingOuter, draggingInner, programmaticOuter, programmaticInner;
    System.Windows.Forms.Timer splitSaveTimer;
    void LayoutSplits(){LayoutOuter();LayoutInner();}
    void LayoutOuter(){
        if(layingOut||draggingOuter||split==null||split.Width<=700)return;
        layingOut=true;
        try{
            split.Panel1MinSize=Math.Min(340,split.Width-300);
            split.Panel2MinSize=Math.Min(280,split.Width-360);
            int autoPanel2=DualPaneVisible()
                ?Math.Max(380,Math.Min(440,(int)(split.Width*0.30f)))
                :Math.Max(470,Math.Min(560,(int)(split.Width*0.36f)));
            int panel2=drawerWidthManual>0?drawerWidthManual:autoPanel2;
            int maxPanel2=split.Width-split.SplitterWidth-split.Panel1MinSize;
            if(panel2>maxPanel2)panel2=maxPanel2;
            if(panel2<split.Panel2MinSize)panel2=split.Panel2MinSize;
            int want=split.Width-split.SplitterWidth-panel2;
            if(want>=split.Panel1MinSize&&split.SplitterDistance!=want){
                // 程序改距离也会触发 SplitterMoved；不挡的话会把自动布局误存成
                // "用户宽度"（自检里存过 1096 px，把 IR 挤成 242 px）。
                programmaticOuter=true;
                split.SplitterDistance=want;
                programmaticOuter=false;
            }
            split.PerformLayout();
        }finally{layingOut=false;}
    }
    void LayoutInner(){
        if(layingOut||draggingOuter||draggingInner||dual==null||dual.Width<=440||dual.Panel2Collapsed)return;
        layingOut=true;
        try{
            int autoPane2=Math.Max(230,Math.Min(320,(int)(dual.Width*0.26f)));
            int pane2=paneWidthManual>0?paneWidthManual:autoPane2;
            dual.Panel1MinSize=Math.Min(260,dual.Width-220);
            dual.Panel2MinSize=Math.Min(180,dual.Width-300);
            int maxPane2=dual.Width-dual.SplitterWidth-dual.Panel1MinSize;
            if(pane2>maxPane2)pane2=maxPane2;
            if(pane2<dual.Panel2MinSize)pane2=dual.Panel2MinSize;
            int want=dual.Width-dual.SplitterWidth-pane2;
            int limit=dual.Width-dual.Panel2MinSize-dual.SplitterWidth;
            if(want<=limit&&dual.SplitterDistance!=want){
                programmaticInner=true;
                dual.SplitterDistance=want;
                programmaticInner=false;
            }
        }finally{layingOut=false;}
    }
    void LoadSplitWidths(){
        try{
            string path=Path.Combine(root,"config","split_widths.txt");
            if(!File.Exists(path))return;
            foreach(string line in File.ReadAllLines(path)){
                string[] parts=line.Split('=');
                if(parts.Length!=2)continue;
                int value;
                if(!int.TryParse(parts[1].Trim(),out value)||value<=0)continue;
                if(parts[0].Trim()=="drawer")drawerWidthManual=value;
                else if(parts[0].Trim()=="pane")paneWidthManual=value;
            }
        }catch(Exception){}
    }
    // 拖动时每帧都会触发 SplitterMoved，直接写盘太频繁；400 ms 内没有新动作才落盘。
    void SaveSplitWidthsSoon(){
        if(splitSaveTimer==null){
            splitSaveTimer=new System.Windows.Forms.Timer{Interval=400};
            splitSaveTimer.Tick+=(s,e)=>{splitSaveTimer.Stop();SaveSplitWidths();};
        }
        splitSaveTimer.Stop();splitSaveTimer.Start();
    }
    void SaveSplitWidths(){
        try{
            if(drawerWidthManual<=0&&paneWidthManual<=0)return;
            Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(Path.Combine(root,"config","split_widths.txt"),
                "drawer="+drawerWidthManual+Environment.NewLine+"pane="+paneWidthManual+Environment.NewLine);
        }catch(Exception){}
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
        item.Text=faceMode==0?"面部点位：不显示":(faceMode==2?"面部点位：总是显示":"面部点位：自动（模型带面部点时显示）");
    }
    // 自动档现在一律显示头部 5 点（鼻子/双眼/双耳）：18 点模型本来就输出这几个点，
    // 现场要"头上 5 个独立点"。不想要时用菜单切到"面部点位：不显示"。
    void ApplyFaceMode(){StationRenderer.ShowFacePoints=faceMode>=1;}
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
        // 收起/展开按钮由 BuildStatusRow 创建，事件也只在那里绑一次。
        // 这里千万不要再写 toggleDrawer.Click+=...：绑两遍时一次点击会连续切换两次
        // （收起→展开），按钮文字和抽屉都不动，看起来就是"按了没反应"。
        recordToggle=DrawerTab("● 开始录制",112);recordToggle.Location=new Point(128,31);
        tabJoint.Click+=(s,e)=>ShowDrawerTab(0);
        tabDepth.Click+=(s,e)=>ShowDrawerTab(1);
        tabSkeleton.Click+=(s,e)=>ShowDrawerTab(2);
        tabLog.Click+=(s,e)=>ShowDrawerTab(3);
        exportCsv.Click+=(s,e)=>ExportJointCsv();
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
    // 底部品牌角标：泰合 TH 标记 + 公司名。图片取 app\logo_th.png，
    // 与桌面快捷方式用的是同一张图（ico 同源），换 logo 只换文件不用改代码。
    readonly ToolStripStatusLabel brandItem=new ToolStripStatusLabel();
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
    readonly Label probeLabel=new Label();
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

    // 品牌标记：优先 app\logo_th.png，其次 exe 同级。按目标高度等比缩放，
    // 图片缺失时返回 null，状态栏只留文字，不会因为换机器少个文件就崩。
    static Image LoadBrandMark(int height){
        try{
            string[] names={"logo_th.png","logo_th.ico"};
            string[] dirs={Application.StartupPath,AppDomain.CurrentDomain.BaseDirectory};
            foreach(var dir in dirs){
                foreach(var name in names){
                    string path=Path.Combine(dir,name);
                    if(!File.Exists(path))continue;
                    using(var src=Image.FromFile(path)){
                        int w=Math.Max(1,src.Width*height/src.Height);
                        var bmp=new Bitmap(w,height);
                        using(var g=Graphics.FromImage(bmp)){
                            g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                            g.PixelOffsetMode=System.Drawing.Drawing2D.PixelOffsetMode.HighQuality;
                            g.DrawImage(src,0,0,w,height);
                        }
                        return bmp;
                    }
                }
            }
        }catch(Exception){}
        return null;
    }

    public StationForm(string basePath,string sourcePath){
        root=basePath;project=sourcePath;
        LoadDepthScale();
        Text="泰合 Taihe · TH-MS01 红外感知台";
        // 标题栏/任务栏图标也走同一个 logo 文件，换图不用重编 exe 资源
        try{
            string ico=Path.Combine(Application.StartupPath,"logo_th.ico");
            if(File.Exists(ico))Icon=new Icon(ico);
        }catch(Exception){}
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
        // 这个滑块只改 StationRenderer.MinVisibility（骨骼点画不画），不改检测。
        // 之前叫"显示阈值"，操作员当成检测阈值调，怎么看都没反应 —— 名字写全。
        displayConfLabel.Text="骨骼点显示 ≥0.50";displayConfLabel.ForeColor=Color.FromArgb(170,195,215);
        displayConfLabel.AutoSize=true;displayConfLabel.Font=new Font("Microsoft YaHei UI",8f);
        displayConf.ValueChanged+=(s,e)=>{
            StationRenderer.MinVisibility=displayConf.Value/100.0;
            displayConfLabel.Text="骨骼点显示 ≥"+(displayConf.Value/100.0).ToString("0.00");
        };
        var confTip=new ToolTip();
        confTip.SetToolTip(displayConf,"只控制骨骼点/骨线是否绘制，不改变人体检测结果。\n检测阈值在「设备」页的“检测置信度”。");
        confTip.SetToolTip(displayConfLabel,"只控制骨骼点/骨线是否绘制，不改变人体检测结果。");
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
        var trainPage=new TabPage("标注 / 训练");
        tabs.TabPages.AddRange(new TabPage[]{live,replayTab,devicePage,trainPage});
        var mainArea=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(8,13,20)};
        mainArea.Controls.Add(tabs);
        rail.Dock=DockStyle.Left;rail.Width=148;rail.BackColor=Color.FromArgb(9,15,22);
        mainArea.Controls.Add(rail);
        BuildRail();
        BuildReplayPage(replayTab);
        BuildDevicePage(devicePage);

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
        split.Resize+=(s,e)=>LayoutOuter();
        dual.Resize+=(s,e)=>LayoutInner();
        // 拖动过程中不要反过来改 SplitterDistance（会和鼠标抢），拖完再记住像素宽度。
        // 宽度必须在拖动过程中就更新：鼠标松开时还会排队一个 Resize，
        // 如果那时才记，排队的布局会拿旧值把刚拖到的位置弹回去（第二次拖动
        // 回弹就是这么来的）。Moving 里只改字段，落盘留到 Moved。
        split.SplitterMoving+=(s,e)=>{
            if(layingOut||programmaticOuter)return;
            draggingOuter=true;
            int value=split.Width-e.SplitX-split.SplitterWidth;
            int maxValue=split.Width-split.SplitterWidth-split.Panel1MinSize;
            if(value>=split.Panel2MinSize&&value<=maxValue)drawerWidthManual=Math.Max(1,value);
        };
        split.SplitterMoved+=(s,e)=>{
            bool wasDragging=draggingOuter;
            draggingOuter=false;
            if(wasDragging&&!layingOut)SaveSplitWidthsSoon();
        };
        dual.SplitterMoving+=(s,e)=>{
            if(layingOut||programmaticInner)return;
            draggingInner=true;
            int value=dual.Width-e.SplitX-dual.SplitterWidth;
            int maxValue=dual.Width-dual.SplitterWidth-dual.Panel1MinSize;
            if(value>=dual.Panel2MinSize&&value<=maxValue)paneWidthManual=Math.Max(1,value);
        };
        dual.SplitterMoved+=(s,e)=>{
            bool wasDragging=draggingInner;
            draggingInner=false;
            if(wasDragging&&!layingOut)SaveSplitWidthsSoon();
        };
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
        // 录像回看：不接相机也能看。选 mp4 或选会话目录都行 —— 现场录下来的
        // 东西有两份，一份是 "开始录制" 生成的 sessions\\session_* 目录（没有 mp4），
        // 一份是外部相机/手机拍的 mp4，操作员往往只知道其中一份。
        var openVideo=new Button{Text="打开视频回看（骨架+头部5点）",Width=250,Height=34,FlatStyle=FlatStyle.Flat,Margin=new Padding(0,0,0,6)};
        openVideo.FlatAppearance.BorderSize=0;
        openVideo.Click+=(s,e)=>OpenVideoViewer();
        var sessionHint=new Label{Text="“开始录制”的录像在 outputs\\sessions\\session_* 目录里（不是 mp4，是一帧一帧的包）。\n回看可直接选那个目录，也可以选外部拍的 mp4。",
            AutoSize=true,MaximumSize=new Size(620,0),ForeColor=Color.FromArgb(130,160,180),
            Margin=new Padding(0,0,0,10)};
        trainLayout.Controls.Add(openStudio);trainLayout.Controls.Add(openGuide);trainLayout.Controls.Add(openOutputs);
        trainLayout.Controls.Add(openVideo);trainLayout.Controls.Add(sessionHint);
        trainPage.Controls.Add(trainLayout);

        BuildDevicePanel();

        var bottom=new StatusStrip{BackColor=Color.FromArgb(12,20,28)};
        // 底部左侧品牌角标：TH 标记 + 泰合技术，和桌面快捷方式同一个 logo 源文件
        var mark=LoadBrandMark(17);
        brandItem.Image=mark;
        brandItem.AutoSize=false;
        brandItem.Width=mark==null?0:mark.Width+4;
        brandItem.ImageAlign=ContentAlignment.MiddleLeft;
        brandItem.ToolTipText="泰合技术 TAIHE TECHNOLOGY";
        brandItem.Margin=new Padding(2,0,6,0);
        bottom.Items.Add(brandItem);
        var brandText=new ToolStripStatusLabel{Text="泰合技术  TAIHE TECHNOLOGY",AutoSize=false,Width=180,
            TextAlign=ContentAlignment.MiddleLeft,ForeColor=Color.FromArgb(120,150,175),Font=new Font("微软雅黑",8.25f)};
        bottom.Items.Add(brandText);
        bottom.Items.Add(new ToolStripStatusLabel{Text="|",AutoSize=false,Width=14,
            ForeColor=Color.FromArgb(60,80,100)});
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
        // 关闭必须非阻塞：StopLegacy/StopBlocking/ReleaseSession 内部都有同步等待，
        // 放在 FormClosing 里会把 UI 线程冻住十几秒，用户看到的就是"按×没反应"。
        FormClosing+=(s,e)=>{
            if(allowClose){closing=true;return;}
            e.Cancel=true;                       // 先拦下，清理完再真正关
            if(shutdownRunning)return;           // 连点×不重复启动清理
            shutdownRunning=true;closing=true;
            try{tick.Stop();}catch(Exception){}
            // 立刻隐藏窗口：用户视角就是"关掉了"。清理在后台继续，进程稍后自行退出。
            try{Hide();}catch(Exception){}
            try{Text=Text+" - 正在关闭…";Enabled=false;}catch(Exception){}
            // 兜底：清理超过 4.5 秒直接结束进程；子进程在作业对象里，会一起被带走。
            var killer=new System.Threading.Timer(_=>{
                try{if(legacyJob!=null)legacyJob.KillAll();}catch(Exception){}
                try{Environment.Exit(0);}catch(Exception){}
            },null,4500,System.Threading.Timeout.Infinite);
            System.Threading.ThreadPool.QueueUserWorkItem(_=>{
                try{StopLegacy();}catch(Exception){}
                try{StopBlocking();}catch(Exception){}
                try{ReleaseSession();}catch(Exception){}
                try{ReleaseImage();}catch(Exception){}
                try{killer.Dispose();}catch(Exception){}
                try{BeginInvoke((Action)(()=>{allowClose=true;Close();}));}
                catch(Exception){try{Environment.Exit(0);}catch(Exception){}}
            });
        };
        FormClosed+=(s,e)=>{
            // 万一还有前台线程没退，1.2 秒后强制结束，不留看不见的进程。
            try{new System.Threading.Timer(_=>{try{Environment.Exit(0);}catch(Exception){}},null,1200,System.Threading.Timeout.Infinite);}catch(Exception){}
        };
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
    // 跑酷入口：用 ShellExecute 启动 start_runner.cmd，并记录日志便于排查。
    void OpenRunner(){
        string log=Path.Combine(Path.GetTempPath(),"ms01_runner_click.log");
        try{
            string baseDir=AppDomain.CurrentDomain.BaseDirectory;
            try{File.AppendAllText(log,"["+DateTime.Now.ToString("HH:mm:ss")+"] click base="+baseDir+"\r\n");}catch(Exception){}
            string[] candidates={
                Path.Combine(baseDir,"..","pose-runner","start_runner.cmd"),
                Path.Combine(baseDir,"..","..","pose-runner","start_runner.cmd"),
                Path.Combine(@"C:/Users/tai-he/WorkBuddy/2026-11-13-14-10-22/pose-runner-demo","start_runner.cmd"),
                Path.Combine(@"C:/Users/tai-he/Desktop/姿态跑酷","start_runner.cmd")
            };
            foreach(string candidate in candidates){
                string full;
                try{full=Path.GetFullPath(candidate);}catch(Exception){continue;}
                bool ok=File.Exists(full);
                try{File.AppendAllText(log,"  try "+full+" exists="+ok+"\r\n");}catch(Exception){}
                if(!ok)continue;
                Process.Start(new ProcessStartInfo{FileName=full,UseShellExecute=true,WorkingDirectory=Path.GetDirectoryName(full)});
                try{File.AppendAllText(log,"  started\r\n");}catch(Exception){}
                return;
            }
            try{File.AppendAllText(log,"  not found\r\n");}catch(Exception){}
            MessageBox.Show("未找到跑酷启动器。\n请把 pose-runner 文件夹放到上位机 files 目录下。","跑酷");
        }catch(Exception ex){
            try{File.AppendAllText(log,"  error "+ex.Message+"\r\n");}catch(Exception){}
            MessageBox.Show("启动跑酷失败：\n"+ex.Message,"跑酷");
        }
    }

    // 体感射击入口：启动 fps-runner 目录下的 start_fps.cmd
    void OpenFps(){
        string log=Path.Combine(Path.GetTempPath(),"ms01_fps_click.log");
        try{
            string baseDir=AppDomain.CurrentDomain.BaseDirectory;
            try{File.AppendAllText(log,"["+DateTime.Now.ToString("HH:mm:ss")+"] fps base="+baseDir+"\r\n");}catch(Exception){}
            string[] candidates={
                Path.Combine(baseDir,"..","fps-runner","start_fps.cmd"),
                Path.Combine(baseDir,"..","..","fps-runner","start_fps.cmd"),
                Path.Combine(@"C:/Users/tai-he/Desktop","FPS姿态启动.cmd")
            };
            foreach(string candidate in candidates){
                string full;
                try{full=Path.GetFullPath(candidate);}catch(Exception){continue;}
                bool ok=File.Exists(full);
                try{File.AppendAllText(log,"  try "+full+" exists="+ok+"\r\n");}catch(Exception){}
                if(!ok)continue;
                Process.Start(new ProcessStartInfo{FileName=full,UseShellExecute=true,WorkingDirectory=Path.GetDirectoryName(full)});
                try{File.AppendAllText(log,"  started\r\n");}catch(Exception){}
                return;
            }
            MessageBox.Show("未找到体感射击启动器。\n请把 fps-runner 文件夹放到上位机 files 目录下。","体感射击");
        }catch(Exception ex){
            try{File.AppendAllText(log,"  error "+ex.Message+"\r\n");}catch(Exception){}
            MessageBox.Show("启动体感射击失败：\n"+ex.Message,"体感射击");
        }
    }

    // 乒乓入口：启动 pingpong-runner 目录下的 start_pingpong.cmd
    void OpenPingpong(){
        string log=Path.Combine(Path.GetTempPath(),"ms01_pingpong_click.log");
        try{
            string baseDir=AppDomain.CurrentDomain.BaseDirectory;
            try{File.AppendAllText(log,"["+DateTime.Now.ToString("HH:mm:ss")+"] pingpong base="+baseDir+"\r\n");}catch(Exception){}
            string[] candidates={
                Path.Combine(baseDir,"..","pingpong","start_pingpong.cmd"),
                Path.Combine(baseDir,"..","..","pingpong","start_pingpong.cmd"),
                Path.Combine(@"C:/Users/tai-he/Desktop","MS01 乒乓.cmd")
            };
            foreach(string candidate in candidates){
                string full;
                try{full=Path.GetFullPath(candidate);}catch(Exception){continue;}
                bool ok=File.Exists(full);
                try{File.AppendAllText(log,"  try "+full+" exists="+ok+"\r\n");}catch(Exception){}
                if(!ok)continue;
                Process.Start(new ProcessStartInfo{FileName=full,UseShellExecute=true,WorkingDirectory=Path.GetDirectoryName(full)});
                try{File.AppendAllText(log,"  started\r\n");}catch(Exception){}
                return;
            }
            MessageBox.Show("未找到乒乓启动器。\n请把 pingpong 文件夹放到上位机 files 目录下。","乒乓");
        }catch(Exception ex){
            try{File.AppendAllText(log,"  error "+ex.Message+"\r\n");}catch(Exception){}
            MessageBox.Show("启动乒乓失败：\n"+ex.Message,"乒乓");
        }
    }

    // ---------- A-style rail / device page / calibration page ----------
    void BuildRail(){
        var nav=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,BackColor=Color.FromArgb(9,15,22)};
        var caption=new Label{Text="泰合 TH-MS01",Dock=DockStyle.Top,Height=44,ForeColor=Color.White,
            Font=new Font("Microsoft YaHei UI",10f,FontStyle.Bold),TextAlign=ContentAlignment.MiddleCenter};
        rail.Controls.Add(nav);rail.Controls.Add(caption);
        string[] names={"实时感知","回放","设备","标注 / 训练","跑酷","体感射击","乒乓"};
        railButtons=new Button[names.Length];
        for(int i=0;i<names.Length;i++){
            int index=i;
            var button=new Button{Text=names[i],Width=138,Height=40,FlatStyle=FlatStyle.Flat,
                TextAlign=ContentAlignment.MiddleLeft,Padding=new Padding(18,0,0,0),
                BackColor=Color.FromArgb(9,15,22),ForeColor=Color.FromArgb(150,176,196),
                Font=new Font("Microsoft YaHei UI",9.5f)};
            button.FlatAppearance.BorderSize=0;
            button.Click+=(s,e)=>{if(names[index]=="跑酷")OpenRunner();else if(names[index]=="体感射击")OpenFps();else if(names[index]=="乒乓")OpenPingpong();else if(index<tabs.TabPages.Count)tabs.SelectedIndex=index;};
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
        lines.Add("人数 / 骨骼   "+legacyPeople+" / "+legacyBody+"/"+poseSlots+"      手 "+legacyHands+" / "+legacyFingers+" 点");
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
    void LoadDepthScale(){
        try{
            string path=Path.Combine(root,"config","depth_scale.txt");
            if(!File.Exists(path))return;
            double value;
            if(double.TryParse(File.ReadAllText(path).Trim(),System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture,out value)&&value>0&&value<1)depthScaleM=value;
        }catch(Exception){}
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
    // 连接结果提示：无标题栏小窗，右下角，自动消失，不打断操作。
    Form toastForm;
    System.Windows.Forms.Timer toastTimer;
    bool connectToastShown;
    void Toast(string text,bool ok){
        try{
            if(toastForm!=null){toastForm.Close();toastForm.Dispose();toastForm=null;}
            if(toastTimer!=null){toastTimer.Stop();toastTimer.Dispose();toastTimer=null;}
            var form=new Form();
            form.FormBorderStyle=FormBorderStyle.None;
            form.StartPosition=FormStartPosition.Manual;
            form.ShowInTaskbar=false;
            form.TopMost=true;
            form.BackColor=ok?Color.FromArgb(24,38,30):Color.FromArgb(46,26,26);
            var bar=new Panel();
            bar.Dock=DockStyle.Left;bar.Width=4;
            bar.BackColor=ok?Theme.BadgeOk:Color.FromArgb(214,84,84);
            var label=new Label();
            label.Dock=DockStyle.Fill;label.AutoSize=false;
            label.Text=text;
            label.ForeColor=Color.FromArgb(238,242,246);
            label.Font=new Font("Microsoft YaHei UI",9f);
            label.TextAlign=ContentAlignment.MiddleLeft;
            label.Padding=new Padding(10,0,10,0);
            form.Controls.Add(label);
            form.Controls.Add(bar);
            int w=Math.Min(460,Math.Max(260,text.Length*9+60));
            form.Width=w;form.Height=54;
            var area=Screen.FromControl(this).WorkingArea;
            form.Left=area.Right-w-24;
            form.Top=area.Bottom-54-24;
            form.Click+=(s2,e2)=>{form.Close();};
            label.Click+=(s2,e2)=>{form.Close();};
            form.Show(this);
            toastForm=form;
            toastTimer=new System.Windows.Forms.Timer();
            toastTimer.Interval=ok?2600:5200;
            toastTimer.Tick+=(s2,e2)=>{
                toastTimer.Stop();
                if(toastForm!=null){toastForm.Close();toastForm.Dispose();toastForm=null;}
            };
            toastTimer.Start();
        }catch(Exception){}
    }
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
        // 0.30 是 2026-11-05 在 1200 张验证集上扫出来的 F1 最高点（见 置信度阈值报告.md）。
        // 这个值只在启动识别进程时通过 --pose-conf 传下去，改了必须重连。
        poseConf.Minimum=.20m;poseConf.Maximum=.80m;poseConf.Increment=.05m;poseConf.DecimalPlaces=2;poseConf.Value=.30m;poseConf.Width=90;
        var poseTip=new ToolTip();
        poseTip.SetToolTip(poseConf,"人体检测置信度：低于此值的人不输出。\n改动后需要重新点「本机识别」才生效。");
        body.Controls.Add(new Label{Text="检测置信度（人体 · 重连生效）",Width=350,Height=20,ForeColor=Color.FromArgb(130,160,180)});
        body.Controls.Add(poseConf);
        body.Controls.Add(new Label{Text="空场景误报多 → 0.45；远处小人漏检 → 0.20；默认 0.30",
            Width=350,Height=20,ForeColor=Color.FromArgb(120,150,170),Font=new Font(Font.FontFamily,8f)});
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
        // 交付版只保留三个人体模型：18 点（检出率高，主用）、17 点（ir_v4 红外微调）
        // 与 17 点 COCO 通用版（现场反馈骨架最稳）。其余（MediaPipe 33 点、
        // yolo_all 71 点、yolo_face 29 点、手部取自人体）全部下线。
        // 选项越多，现场越容易选错，而这几条路径都不再做验证。
        AddBodyModel("yolo","YOLO26s-pose 18 点 ONNX（红外重训，主用）",
            ModelFile("app/ir18_real_fp32.onnx"));
        AddBodyModel("yolo_ir","YOLO 红外专用 17 点 ONNX（ir_v4，点位更稳）",
            ModelFile("app/ir_v4.onnx"));
        // 原始 COCO 17 点：Ultralytics 通用预训练权重，没做过红外微调。检出率不如
        // 上面两个红外重训版，但骨架形态最接近原模型，现场对比反馈这一版最稳，
        // 所以留成第三条可选路径，不替换主用档。
        AddBodyModel("yolo_coco","YOLO26n COCO 17 点 ONNX（通用版，骨架最稳）",
            ModelFile("app/yolo26n-pose.onnx"));
        // COCO 通用权重的红外微调版：以 yolo26s-pose 为起点，在母集 + 现场视频帧上
        // 微调 10 轮，同一批 1,200 张验证图上 pose mAP50-95 从 0.72 提到 0.80。
        // 作为第四条独立路径加入，前三项与默认选择都不动。
        AddBodyModel("yolo_coco_ft","YOLO26s COCO 17 点（红外微调版，精度最高）",
            ModelFile("app/yolo26s_ir_ft.onnx"));
        AddHandModel("rtmpose","RTMPose 手部 21 点 ONNX",
            ModelFile("app/hand21-models/det/model.onnx")&&ModelFile("app/hand21-models/pose/model.onnx"));
        // 手部阶段整段关闭。采集端本来就带 --no-hands（body-only，最快），
        // 这里只是把它暴露成一个可选档位，不新增模型、不改默认值。
        // 放在列表末尾，索引 0 仍是 rtmpose，已保存的 hand_model.txt 不受影响。
        AddHandModel("off","不启用手势（只显示人体骨架，最省算力）",true);
        LoadModelChoice(bodyModel,"body_model.txt",bodyKeys,ref lastBodyChoice);
        LoadModelChoice(handModel,"hand_model.txt",handKeys,ref lastHandChoice);
        bodyModel.SelectedIndexChanged+=(s,e)=>ChooseModel(bodyModel,bodyKeys,bodyReady,"body_model.txt",ref lastBodyChoice,UpdateModelHint);
        handModel.SelectedIndexChanged+=(s,e)=>ChooseModel(handModel,handKeys,handReady,"hand_model.txt",ref lastHandChoice,UpdateModelHint);
        Field(body,"人体模型",bodyModel);
        Field(body,"手部模型",handModel);
        modelHint.Width=346;modelHint.Height=64;modelHint.AutoSize=false;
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
        // 回退值只能是列表里真实存在的 key。以前这里写的是 "mp_full"，
        // 而 mp_full 已经不在下拉框里 —— 一旦 SelectedIndex 是 -1（窗口还没
        // 建完、或配置文件写坏），识别进程就会收到一个不存在的后端名。
        return index>=0&&index<bodyKeys.Count?bodyKeys[index]:"yolo";
    }
    string HandModelKey(){
        int index=handModel.SelectedIndex;
        return index>=0&&index<handKeys.Count?handKeys[index]:"rtmpose";
    }
    void UpdateModelHint(){
        string key=BodyModelKey();string text;
        if(key=="rtmw")text="RTMW：红外面部点位实测最准（冻结帧 6/6 落在脸上）。本机 DirectML 实测 263 ms/帧 ≈ 3 次/秒，纯 CPU 约 0.85 s/帧；IR 画面仍按相机帧率刷新。";
        else if(key=="yolo")text="YOLO26s-pose 18 点：COCO-17 全部保留，第 18 点是头顶（模型内部仍输出，画面不再绘制），在 LLVIP + OpenThermalPose2 红外数据上重训。检出率比 17 点版高约 14%，适合先找到人；面部 11 点与手指留空。";
        else if(key=="yolo_ir")text="YOLO 红外专用 17 点：COCO 17 点，无头顶。同一批图实测点位比 18 点版更稳（PCK@5% 框高 0.862 vs 0.778，腕/踝差 0.15 以上），但检出率低一些。要做手部 ROI、姿态精度优先时选这个。";
        else if(key=="yolo_coco")text="YOLO26n COCO 17 点：通用预训练权重，没做红外微调。骨架最自然，现场反馈最稳；代价是检出率低于两个重训版，可能整帧无人。要稳定骨架选它，要检出率选 18 点版。";
        else if(key=="yolo_coco_ft")text="YOLO26s COCO 17 点红外微调版：从通用 COCO 权重起步，在 18,779 张红外母集 + 207 帧现场视频上微调 10 轮。同批 1,200 张验证图实测 pose mAP50-95 0.804（18 点版 0.724、ir_v4 版 0.720），有人的帧检出 97.1%，帧间抖动最小。代价是空场景误检 46.8%，比 18 点版的 22.0% 高，家具多的机位先看几帧再定。";
        else if(key=="yolo_all")text="YOLO 全身一体：71 点 = 身体 17 + 眼角 4 + 嘴角 2 + 脚 6 + 双手各 21。身体点位在红外上与 ir_v4 持平（PCK 98.9% vs 99.2%），面部偏弱，手部点位在整图模型里会塌缩，界面暂不绘制手部。";
        else if(key=="yolo_face")text="YOLO 含面部：29 点 = COCO 17 点 + 4 个眼角 + 双嘴角 + 脚。眼/耳置信度够（约 0.46），但整模型是可见光数据训练的，红外上检出明显偏低（24% 帧全空），只建议在可见光或近景下试。";

        else if(key=="mp_lite")text="MediaPipe lite：比 full 快，关节抖动更明显；红外上面部同样会偏。";
        else if(key=="mp_heavy")text="MediaPipe heavy：精度介于 full 与 RTMW 之间，模型文件默认不随包。";
        else text="MediaPipe full：默认档，本机实测约 8 fps；红外面部点位不稳，界面默认不画面部（显示菜单可改）。";
        if(HandModelKey()=="off")text+="\n手部阶段整段关闭：不加载 RTMPose 的 det/pose 两个网络，不画 21 点，也不出手指角度与手势判定。只跑人体骨架，帧率最高、显存最省；人数与姿态各项功能不受影响。";
        else if(HandModelKey()=="mp_hands")text+="\n手部用 MediaPipe（RTMPose 缺席时的后备）。";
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
            deviceWindow=new Form{Text="连接设备",ClientSize=new Size(392,620),StartPosition=FormStartPosition.CenterParent,
                FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,MinimizeBox=false,ShowIcon=false,
                BackColor=Color.FromArgb(14,22,31),ForeColor=Color.White,Font=Font};
            devicePanel.Dock=DockStyle.Fill;
            deviceWindow.Controls.Add(devicePanel);
            deviceWindow.FormClosing+=(s,e)=>{e.Cancel=true;deviceWindow.Hide();};
        }
        deviceWindow.Show(this);deviceWindow.BringToFront();
    }
}
