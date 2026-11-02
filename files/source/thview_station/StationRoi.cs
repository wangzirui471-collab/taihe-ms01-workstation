// 泰合 Taihe · TH-MS01 红外感知台：StationRoi 模块（规范 V2.0：文件头 + 说明"为什么"）。
// 待办4 收尾：ROI 画框 / 拖拽界面。
// 为什么放在 C# 侧：工作站模式（方案A）下 Python 以 --headless 跑，画面由本程序的
// LiveImageBox 显示，鼠标坐标经 TryImagePoint 已是归一化 0..1；而 roi_counter 的
// Region 也用归一化存储，所以这里画完直接写 config/roi.json，Python 主循环热重载即可
// 让计数生效，无需任何跨进程通信。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text;
using System.Windows.Forms;

public class RoiRegion {
    public string Name="ROI";
    public List<PointF> Points=new List<PointF>();   // 归一化 0..1，与 roi_counter.Region 一致
    public bool Closed=true;                          // 是否闭合（多边形/矩形画完即闭合）
}

public partial class StationForm {
    // ---------- ROI 编辑状态 ----------
    bool roiEditing;
    RoiRegion roiDraft;            // 正在画的草稿（矩形拖拽 / 多边形点选）
    RoiRegion roiSelected;         // 当前选中（用于删除/高亮）
    string roiDrawMode="rect";     // "rect"=拖拽矩形；"poly"=点选多边形
    RoiRegion roiDragRegion;       // 正在拖拽的顶点所属区域 / 整体移动的区域
    int roiDragVertex=-1;          // >=0 拖拽某个顶点；-1 不拖顶点
    bool roiDragWhole;             // 拖拽整个区域
    bool roiRectDragging;          // 矩形拖拽中
    PointF roiRectStart;           // 矩形起点（归一化）
    PointF roiDragStart;           // 整体移动起点（归一化）
    List<PointF> roiDragOrig;      // 整体移动前的原始点快照
    Button roiEditToggle; Panel roiPanel; ComboBox roiMode;
    Button roiSave,roiClear,roiDelete,roiExit; NumericUpDown roiMinFrames,roiGrace; Label roiHint;

    string RoiConfigPath(){return Path.Combine(root,"config","roi.json");}
    int RoiCount(){var l=picture.GetRoiRegions();return l==null?0:l.Count;}
    static PointF RoiClamp(PointF p){return new PointF(Math.Max(0f,Math.Min(1f,p.X)),Math.Max(0f,Math.Min(1f,p.Y)));}

    void BuildRoiEditor(){
        // 进入/退出开关常驻顶部状态行（与"双画面 开/关"同一行），不依赖任何页签。
        roiEditToggle=new Button{Text="ROI 编辑",Width=92,Height=24,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),
            Font=new Font("Microsoft YaHei UI",8.5f),Margin=new Padding(0,0,8,0)};
        roiEditToggle.FlatAppearance.BorderSize=0;
        roiEditToggle.Click+=(s,e)=>ToggleRoiEdit();
        if(statusRow!=null)statusRow.Controls.Add(roiEditToggle);

        // 编辑面板浮在实时画面底部（infoBar 上方），仅编辑态可见。
        roiPanel=new Panel{Dock=DockStyle.None,Visible=false,BackColor=Color.FromArgb(14,24,36),BorderStyle=BorderStyle.FixedSingle};
        roiPanel.Width=430;roiPanel.Height=58;
        var top=new FlowLayoutPanel{FlowDirection=FlowDirection.LeftToRight,Dock=DockStyle.Top,Height=26,BackColor=Color.FromArgb(14,24,36)};
        top.Controls.Add(new Label{Text="ROI 编辑",ForeColor=Color.FromArgb(198,220,236),
            Font=new Font("Microsoft YaHei UI",8.5f),AutoSize=true,Margin=new Padding(4,5,4,0)});
        roiMode=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=92,Margin=new Padding(2,2,2,0)};
        roiMode.Items.AddRange(new object[]{"矩形拖拽","多边形点选"});roiMode.SelectedIndex=0;
        roiMode.SelectedIndexChanged+=(s,e)=>{roiDrawMode=roiMode.SelectedIndex==1?"poly":"rect";
            roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);};
        top.Controls.Add(roiMode);
        roiSave=new Button{Text="保存",Width=50,Height=22,FlatStyle=FlatStyle.Flat,BackColor=Theme.Accent,
            ForeColor=Color.FromArgb(6,12,18),Margin=new Padding(2,1,2,0)};
        roiSave.FlatAppearance.BorderSize=0;roiSave.Click+=(s,e)=>RoiSave();
        top.Controls.Add(roiSave);
        roiDelete=new Button{Text="删除选中",Width=72,Height=22,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),Margin=new Padding(2,1,2,0)};
        roiDelete.FlatAppearance.BorderSize=0;roiDelete.Click+=(s,e)=>RoiDeleteSelected();
        top.Controls.Add(roiDelete);
        roiClear=new Button{Text="清空",Width=50,Height=22,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),Margin=new Padding(2,1,2,0)};
        roiClear.FlatAppearance.BorderSize=0;roiClear.Click+=(s,e)=>RoiClear();
        top.Controls.Add(roiClear);
        roiExit=new Button{Text="退出",Width=50,Height=22,FlatStyle=FlatStyle.Flat,
            BackColor=Color.FromArgb(24,40,57),ForeColor=Color.FromArgb(206,224,238),Margin=new Padding(2,1,2,0)};
        roiExit.FlatAppearance.BorderSize=0;roiExit.Click+=(s,e)=>ToggleRoiEdit();
        top.Controls.Add(roiExit);
        var bottom=new FlowLayoutPanel{FlowDirection=FlowDirection.LeftToRight,Dock=DockStyle.Top,Height=28,BackColor=Color.FromArgb(14,24,36)};
        bottom.Controls.Add(new Label{Text="进入帧",ForeColor=Color.FromArgb(150,176,196),Font=new Font("Microsoft YaHei UI",8f),AutoSize=true,Margin=new Padding(4,6,2,0)});
        roiMinFrames=new NumericUpDown{Minimum=1,Maximum=10,Value=2,Width=42,Height=22,Margin=new Padding(0,2,2,0)};
        bottom.Controls.Add(roiMinFrames);
        bottom.Controls.Add(new Label{Text="宽限秒",ForeColor=Color.FromArgb(150,176,196),Font=new Font("Microsoft YaHei UI",8f),AutoSize=true,Margin=new Padding(4,6,2,0)});
        roiGrace=new NumericUpDown{Minimum=0,Maximum=5,DecimalPlaces=1,Value=1.5m,Width=48,Height=22,Margin=new Padding(0,2,2,0)};
        bottom.Controls.Add(roiGrace);
        roiHint=new Label{ForeColor=Color.FromArgb(150,190,215),Font=new Font("Consolas",8f),AutoSize=true,Margin=new Padding(6,6,0,0)};
        bottom.Controls.Add(roiHint);
        roiPanel.Controls.Add(bottom);roiPanel.Controls.Add(top);
        viewport.Controls.Add(roiPanel);roiPanel.BringToFront();

        // 鼠标交互只在 picture 上：进入编辑态由 RoiMouse* 接管，其余仍走深度探针。
        picture.MouseDown+=(s,e)=>RoiMouseDown(e);
        picture.MouseUp+=(s,e)=>RoiMouseUp(e);
        picture.MouseDoubleClick+=(s,e)=>RoiMouseDoubleClick(e);
    }

    void ToggleRoiEdit(){
        roiEditing=!roiEditing;
        picture.SetRoiEditMode(roiEditing);
        if(roiPanel!=null)roiPanel.Visible=roiEditing;
        if(roiEditToggle!=null){
            roiEditToggle.Text=roiEditing?"ROI 编辑中":"ROI 编辑";
            roiEditToggle.BackColor=roiEditing?Theme.Warn:Color.FromArgb(24,40,57);
        }
        if(roiEditing){RoiLoad();roiDrawMode=roiMode!=null&&roiMode.SelectedIndex==1?"poly":"rect";}
        else{roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);
            roiSelected=null;picture.SetRoiSelected(null);roiDragRegion=null;roiRectDragging=false;}
        PositionHud();
    }

    void RoiMouseDown(MouseEventArgs e){
        if(!roiEditing)return;
        if(e.Button==MouseButtons.Right){            // 右键取消当前草稿
            roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);return;
        }
        PointF n;if(!picture.TryRoiNormalized(e.Location,out n))return;
        // 1) 顶点优先：点中已画区域的顶点 → 拖拽该顶点
        RoiRegion hitRegion;int hitIndex;
        if(picture.RoiVertexAt(e.Location,7,out hitRegion,out hitIndex)){
            roiDragRegion=hitRegion;roiDragVertex=hitIndex;roiDragWhole=false;
            roiSelected=hitRegion;picture.SetRoiSelected(hitRegion);return;
        }
        // 2) 点中区域内部 → 整体平移
        RoiRegion inside;
        if(picture.RoiRegionAt(e.Location,out inside)){
            roiDragRegion=inside;roiDragWhole=true;roiDragVertex=-1;
            roiDragStart=n;roiDragOrig=inside.Points.ConvertAll(p=>new PointF(p.X,p.Y));
            roiSelected=inside;picture.SetRoiSelected(inside);return;
        }
        // 3) 空白：开始新图形
        if(roiDrawMode=="rect"){
            roiRectDragging=true;roiRectStart=n;
            roiDraft=new RoiRegion{Name="ROI "+(RoiCount()+1),Closed=false,
                Points=new List<PointF>{n,n,n,n}};
            picture.SetRoiDraft(roiDraft);
        }else{
            if(roiDraft==null)roiDraft=new RoiRegion{Name="ROI "+(RoiCount()+1),Closed=false,Points=new List<PointF>()};
            roiDraft.Points.Add(RoiClamp(n));
            picture.SetRoiDraft(roiDraft);picture.SetRoiRubber(null);
        }
    }

    void RoiMouseMove(MouseEventArgs e){
        if(!roiEditing)return;
        PointF n;if(!picture.TryRoiNormalized(e.Location,out n))return;
        if(roiDragRegion!=null&&roiDragVertex>=0){            // 拖拽顶点
            roiDragRegion.Points[roiDragVertex]=RoiClamp(n);picture.Invalidate();return;
        }
        if(roiDragWhole&&roiDragRegion!=null){                  // 整体平移
            float dx=n.X-roiDragStart.X,dy=n.Y-roiDragStart.Y;
            for(int i=0;i<roiDragRegion.Points.Count;i++)
                roiDragRegion.Points[i]=RoiClamp(new PointF(roiDragOrig[i].X+dx,roiDragOrig[i].Y+dy));
            picture.Invalidate();return;
        }
        if(roiRectDragging&&roiDraft!=null){                   // 矩形拖拽
            float x0=Math.Min(roiRectStart.X,n.X),y0=Math.Min(roiRectStart.Y,n.Y);
            float x1=Math.Max(roiRectStart.X,n.X),y1=Math.Max(roiRectStart.Y,n.Y);
            roiDraft.Points[0]=new PointF(x0,y0);roiDraft.Points[1]=new PointF(x1,y0);
            roiDraft.Points[2]=new PointF(x1,y1);roiDraft.Points[3]=new PointF(x0,y1);
            picture.SetRoiDraft(roiDraft);return;
        }
        if(roiDrawMode=="poly"&&roiDraft!=null&&roiDraft.Points.Count>0){ // 多边形橡皮筋
            picture.SetRoiRubber(RoiClamp(n));
        }
    }

    void RoiMouseUp(MouseEventArgs e){
        if(!roiEditing)return;
        if(roiDragRegion!=null&&roiDragVertex>=0){roiDragRegion=null;roiDragVertex=-1;return;}
        if(roiDragWhole){roiDragRegion=null;roiDragWhole=false;return;}
        if(roiRectDragging){                                    // 矩形松手 → 提交
            roiRectDragging=false;
            if(roiDraft!=null){
                float w=Math.Abs(roiDraft.Points[2].X-roiDraft.Points[0].X);
                float h=Math.Abs(roiDraft.Points[2].Y-roiDraft.Points[0].Y);
                if(w>0.01f&&h>0.01f)CommitDraft();
                else{roiDraft=null;picture.SetRoiDraft(null);}
            }
        }
    }

    void RoiMouseDoubleClick(MouseEventArgs e){
        if(!roiEditing||roiDrawMode!="poly"||roiDraft==null)return;
        if(roiDraft.Points.Count>=3)CommitDraft();            // 双击闭合多边形
        else{roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);}
    }

    void CommitDraft(){
        if(roiDraft==null)return;
        if(roiDraft.Points.Count<3){roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);return;}
        roiDraft.Closed=true;
        var list=picture.GetRoiRegions()??new List<RoiRegion>();
        list.Add(roiDraft);
        picture.SetRoiRegions(list);
        roiSelected=roiDraft;picture.SetRoiSelected(roiDraft);
        Log("ROI 新增区域："+roiDraft.Name);
        roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);
    }

    void RoiDeleteSelected(){
        if(roiSelected==null){Log("未选中区域：在画面上点一下某个区域，再点「删除选中」");return;}
        var list=picture.GetRoiRegions();if(list==null)return;
        list.Remove(roiSelected);picture.SetRoiRegions(list);
        Log("ROI 删除："+roiSelected.Name);
        roiSelected=null;picture.SetRoiSelected(null);
    }

    // 写 config/roi.json，格式与 roi_counter.RoiCounter.to_dict() 完全一致，
    // 这样 Python 热重载后无需任何适配即可解析。
    void RoiSave(){
        try{
            var regions=picture.GetRoiRegions()??new List<RoiRegion>();
            var data=new Dictionary<string,object>{
                {"regions",regions.ConvertAll(r=>(object)new Dictionary<string,object>{
                    {"name",r.Name},
                    {"points",r.Points.ConvertAll(p=>(object)new object[]{
                        Math.Round((double)p.X,4),Math.Round((double)p.Y,4)})}})},
                {"min_frames",(int)roiMinFrames.Value},
                {"grace_seconds",(double)roiGrace.Value}};
            Directory.CreateDirectory(Path.Combine(root,"config"));
            File.WriteAllText(RoiConfigPath(),json.Serialize(data),new UTF8Encoding(false));
            Log("ROI 已保存 "+regions.Count+" 个区域 → config/roi.json（Python 热重载生效）");
            UiLog("ROI save: "+regions.Count+" regions -> "+RoiConfigPath());
        }catch(Exception ex){Log("ROI 保存失败："+ex.Message);}
    }

    // 读取 config/roi.json（若存在），还原到画面。启动时没有文件也不报错。
    void RoiLoad(){
        try{
            string path=RoiConfigPath();
            var outList=new List<RoiRegion>();
            if(File.Exists(path)){
                var data=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(path,Encoding.UTF8));
                if(data!=null){
                    object regionsVal;
                    if(data.TryGetValue("regions",out regionsVal)&&regionsVal is System.Collections.IEnumerable){
                        int idx=0;
                        foreach(var item in (System.Collections.IEnumerable)regionsVal){
                            var r=item as Dictionary<string,object>;if(r==null)continue;
                            string name=r.ContainsKey("name")?Convert.ToString(r["name"]):("ROI "+(++idx));
                            var pts=new List<PointF>();
                            object ptsVal;
                            if(r.TryGetValue("points",out ptsVal)&&ptsVal is System.Collections.IEnumerable){
                                foreach(var p in (System.Collections.IEnumerable)ptsVal){
                                    var arr=p as System.Collections.IEnumerable;if(arr==null)continue;
                                    var v=new List<double>();foreach(var q in arr)v.Add(Convert.ToDouble(q));
                                    if(v.Count>=2)pts.Add(new PointF((float)v[0],(float)v[1]));
                                }
                            }
                            if(pts.Count>=3)outList.Add(new RoiRegion{Name=name,Points=pts,Closed=true});
                        }
                    }
                    if(data.ContainsKey("min_frames")){int mv;if(int.TryParse(Convert.ToString(data["min_frames"]),out mv))roiMinFrames.Value=Math.Max(1,Math.Min(10,mv));}
                    if(data.ContainsKey("grace_seconds")){double gv;if(double.TryParse(Convert.ToString(data["grace_seconds"]),NumberStyles.Float,CultureInfo.InvariantCulture,out gv))roiGrace.Value=(decimal)Math.Max(0,Math.Min(5,gv));}
                }
            }
            picture.SetRoiRegions(outList);
            roiSelected=null;picture.SetRoiSelected(null);
        }catch(Exception ex){Log("ROI 读取失败："+ex.Message);picture.SetRoiRegions(new List<RoiRegion>());}
    }

    void RoiClear(){
        picture.SetRoiRegions(new List<RoiRegion>());
        roiSelected=null;picture.SetRoiSelected(null);
        roiDraft=null;picture.SetRoiDraft(null);picture.SetRoiRubber(null);
        try{                                                   // 写空配置：Python 热重载后停止计数
            Directory.CreateDirectory(Path.Combine(root,"config"));
            var empty=new Dictionary<string,object>{{"regions",new object[0]},
                {"min_frames",(int)roiMinFrames.Value},{"grace_seconds",(double)roiGrace.Value}};
            File.WriteAllText(RoiConfigPath(),json.Serialize(empty),new UTF8Encoding(false));
            Log("ROI 已清空并写入空配置");
        }catch(Exception ex){Log("ROI 清空写入失败："+ex.Message);}
    }

    // 编辑态下每帧把实时计数回显到提示条（数据来自 Python 发布的 keypoints.roi.text）。
    void RefreshRoiEditor(){
        if(!roiEditing||roiHint==null)return;
        string live="";
        if(lastKeypoints!=null){
            object rv;
            if(lastKeypoints.TryGetValue("roi",out rv)&&rv is Dictionary<string,object>){
                var ro=(Dictionary<string,object>)rv;
                object t;
                if(ro.TryGetValue("text",out t)&&t!=null){
                    string s=Convert.ToString(t);if(s.Length>0&&s!="无 ROI")live=s;
                }
            }
        }
        int n=RoiCount();
        roiHint.Text="区域 "+n+" 个"+(live.Length>0?(" · 当前 "+live):"")
            +" · "+(roiDrawMode=="rect"?"拖拽画矩形":"点选顶点·双击闭合")
            +(roiSelected!=null?(" · 已选 "+roiSelected.Name):"");
    }
}
