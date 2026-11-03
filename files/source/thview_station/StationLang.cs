// 泰合 Taihe · TH-MS01 红外感知台：StationLang 模块（规范 V2.0：文件头 + 说明"为什么"）。
// 界面语言：中文 / English 一键切换，且切换后**所有**可见文字都要跟着换。
//
// 为什么做成"词表 + 整树重刷"，而不是逐个控件写 if：
//   1. 界面文字散在 6 个文件、几百处，逐处写双语分支漏一处就是一处英文界面里冒中文；
//   2. 静态文字（按钮/菜单/页签/表头/关节名）由 Apply() 沿控件树翻译，一次覆盖；
//   3. 动态拼接（设备页那几行、状态胶囊、录制按钮）在拼的地方用 T()/T(fmt,args)，
//      数字与路径保持原样，只有文字骨架换语言。
//   4. 反向（英→中）靠 ToZh 反表：切换时把当前文字整体换回中文，不需要缓存原值。
//
// 判定"全部换干净了"靠自检 lang_english_complete：切到英文后遍历整棵树数汉字，
// 必须为 0（语言菜单里的"中文"二字是故意保留的），漏一个字自检就失败。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Text.RegularExpressions;
using System.Windows.Forms;

static class Lang {
    // Zh 走属性：切换语种时顺带清掉翻译缓存，避免旧语种的译文被复用。
    static bool zh=true;
    public static bool Zh{
        get{return zh;}
        set{if(zh!=value){zh=value;cache.Clear();}}
    }
    // 翻译缓存：界面每 33 ms 重刷一次，关节表上百个单元格如果每次都走
    // 最长匹配切分，CPU 会白白烧掉一截。切语种时清空。
    static readonly Dictionary<string,string> cache=new Dictionary<string,string>(StringComparer.Ordinal);
    // 日志专用缓存：日志恒为英文，不能和双向 cache 混用（否则中文态下会被污染）。
    static readonly Dictionary<string,string> enCache=new Dictionary<string,string>(StringComparer.Ordinal);

    // 中文 → English。键必须与源码里的字面量逐字一致（含全角标点与空格）。
    static readonly Dictionary<string, string> ToEn = new Dictionary<string, string>(StringComparer.Ordinal);
    static readonly Dictionary<string, string> ToZh = new Dictionary<string, string>(StringComparer.Ordinal);
    // 前缀替换：设备页/日志里"标签：值"这类拼接行，只换标签部分，值保持原样。
    static readonly List<KeyValuePair<string, string>> Prefix = new List<KeyValuePair<string, string>>();
    // 正则规则：带数字的动态句式（"已处理 12 帧"）。
    static readonly List<KeyValuePair<Regex, string>> Rules = new List<KeyValuePair<Regex, string>>();
    // 不参与翻译的控件（日志文本框里是运行日志/Python 输出，不改写）。
    static readonly HashSet<Control> Skip = new HashSet<Control>();
    public static void SkipControl(Control c){ if(c!=null)Skip.Add(c); }

    static void A(string zh, string en){ ToEn[zh]=en; ToZh[en]=zh; }
    static void P(string zhPrefix, string enPrefix){ Prefix.Add(new KeyValuePair<string,string>(zhPrefix,enPrefix)); }
    static void R(string pattern, string en){ Rules.Add(new KeyValuePair<Regex,string>(new Regex(pattern,RegexOptions.Compiled),en)); }

    static Lang(){ Build(); }

    static void Build(){
        // ---------- 窗口 / 菜单 ----------
        A("泰合 Taihe · TH-MS01 红外感知台","Taihe · TH-MS01 IR Perception Station");
        A("TH-MS01 · 骨骼与指尖距离","TH-MS01 · Skeleton & fingertip range");
        A("文件","File"); A("显示","View"); A("语言 / Language","Language"); A("关于","About");
        A("泰合 Taihe","Taihe"); A("泰合 TH-MS01","Taihe TH-MS01"); A("运行日志","Runtime log");
        A("深度","Depth"); A("骨骼","Skeleton"); A("3D 骨骼","3D Skeleton");
        A("背景替换（抹掉人）","Background removal (hide person)");
        A("OSC 输出（UDP）","OSC output (UDP)");
        A("聚焦下一人","Focus next person");
        A("拖动旋转 · 右键复位 · 正交投影","Drag to rotate · double-click resets · orthographic");
        A(" · Z 未标定(按 2m)"," · Z uncalibrated (2m assumed)");
        A(" · Z=ToF 测距"," · Z = ToF range");
        A("等待骨骼数据…","Waiting for skeleton data...");
        // ---- 隐私档位（显示菜单）----
        A("隐私档位","Privacy"); A("全部","Full"); A("只露身体","Body only");
        A("只露手","Hands only"); A("仅骨架","Skeleton only");
        A("隐私档位：全部","Privacy: Full"); A("隐私档位：只露身体","Privacy: Body only");
        A("隐私档位：只露手","Privacy: Hands only"); A("隐私档位：仅骨架","Privacy: Skeleton only");
        // ---- 高级参数（阈值面板）----
        A("高级参数…","Advanced parameters...");
        A("高级参数（阈值）","Advanced parameters (thresholds)");
        A("保存","Save"); A("取消","Cancel"); A("恢复默认","Reset to defaults");
        A("改动下次「本机识别」时生效；删掉 config\\advanced_args.txt 即恢复默认。",
          "Changes apply on the next \"Local recognition\"; delete config\\advanced_args.txt to restore defaults.");
        A("跟踪阈值","Tracking threshold");
        A("手部置信度","Hand confidence");
        A("手部连续命中","Hand hits required");
        A("每帧手数上限","Hands per frame");
        A("手部刷新间隔","Hand refresh interval");
        A("姿态缩放","Pose scale");
        A("ID 保持秒数","ID keep seconds");
        A("保持显示毫秒","Hold display (ms)");
        A("重复框 IoU","Duplicate box IoU");
        A("人数上限","Max people");
        A("面部刷新间隔","Face refresh interval");
        A("同一个人连续帧的判定门限。调低→ID 更容易保住但换人时易认错；调高→ID 更严但人一动就换号。",
          "Gate for \"same person across frames\". Lower keeps IDs through occlusion but may swap people; higher is stricter but re-IDs on movement.");
        A("红外下手本来难检。调高→手经常不出；调低→手乱闪出幽灵点。建议 0.25–0.35。",
          "Hands are hard to see on IR. Higher hides them; lower flashes ghosts. 0.25-0.35 recommended.");
        A("连续 N 帧检到手才上报。1=立即显示但抖；2=折中；3=最稳但慢半拍。红外建议 2。",
          "Require N consecutive detections. 1=immediate but jittery; 2=balanced; 3=stable but delayed. Use 2 on IR.");
        A("0=完全不做手（最快）；1=只做一只；≥2 才能双手。直接决定手部耗时。",
          "0=skip hands (fastest); 1=one hand; >=2 for both. Drives hand cost.");
        A("每 N 帧跑一次手部模型。手不需要每帧刷新时设 2–3 可省算力。",
          "Run the hand model every N frames. 2-3 saves compute when hands need not refresh every frame.");
        A("速度/精度主开关。0.5 大约快一倍，但远处/小目标的人会丢。演示建议 1.0。",
          "Speed/accuracy switch. 0.5 is about 2x faster but loses distant/small people. Use 1.0 for demos.");
        A("人出画后 ID 保留多久。太短→一遮挡就换号；太长→换人时认错成上一个人。",
          "How long an ID survives out of view. Too short re-IDs on occlusion; too long confuses the next person.");
        A("人刚丢时把最后一帧骨架再画多久（标 HOLD，不导出）。给画面缓冲，避免闪断。",
          "Keep drawing the last skeleton this long after loss (marked HOLD, never exported). Prevents flicker.");
        A("两个人体重叠度超过它就合并。太低→同一个人被算成两个；太高→两个人被当成一个。",
          "Merge boxes above this overlap. Too low splits one person; too high merges two people.");
        A("一帧最多处理几人。直接决定最坏情况耗时；单人场景设 1 最快。",
          "Max people per frame. Sets worst-case cost; 1 is fastest for single-person scenes.");
        A("每 N 帧跑一次 FaceLandmarker（478 点较贵）。1=每帧（更跟手但更耗）。",
          "Run FaceLandmarker every N frames (478 pts is costly). 1=every frame (smoother, costlier).");
        A("连接设备…","Connect device…"); A("连接设备","Connect device");
        A("本机识别","Local recognition"); A("断开","Disconnect");
        A("查看日志（程序内）","View log (in app)"); A("打开日志目录","Open log folder");
        A("保存当前结果（JSON）","Save current result (JSON)");
        A("诊断信息","Diagnostics"); A("标注与训练…","Annotate & train…"); A("退出","Exit");
        A("保存当前画面","Save current frame"); A("旋转 180°","Rotate 180°"); A("水平镜像","Mirror horizontally");
        A("使用教程","User guide"); A("关于本软件","About this app");
        A("面部点位：不显示","Face points: off");
        A("面部点位：总是显示","Face points: always");
        A("面部点位：自动（仅高精度档显示）","Face points: auto (high-accuracy only)");

        // ---------- 顶部状态行 / 胶囊 ----------
        A("收起 ▶","Collapse ▶"); A("展开 ◀","Expand ◀");
        A("● 开始录制","● Start recording"); A("● 录制中","● Recording");
        A("● 正在开始…","● Starting…"); A("● 正在停止…","● Stopping…");
        A("● 等待画面…","● Waiting for frames…"); A("■ 停止录","■ Stop rec");
        A("视图 ▾","View ▾"); A("导出本帧数据","Export frame data");
        A("显示阈值 ","Threshold "); A("显示阈值 0.50","Threshold 0.50");
        A("后端 未连接","Backend: none"); A("后端 本机","Backend: local");
        A("后端 本机识别","Backend: local"); A("骨骼 --/33","Skeleton --/33");
        A("手指 --","Fingers --"); A("手指 0","Fingers 0"); A("帧 --","FPS --");
        A("相机 未连接","Camera: none"); A("相机 已连接","Camera: ok");
        A("执行 未定","Exec undecided"); A("未定","Undecided");
        A("距离·内参 未标定","Range: raw*"); A("距离·内参 已标定","Range: metric");
        A("未录制","Not recording"); A("录制中 ","Recording "); A("未连接 | 传感器温度 ","Not connected | temp ");
        A("温度 --","Temp --"); A("温度 ","Temp ");

        // ---------- 抽屉 / 视图 ----------
        A("关节数据","Joint data"); A("深度图","Depth map"); A("黑底骨骼","Skeleton (black)"); A("日志","Log");
        A("关节","Joint"); A("状态","Status"); A("距离","Range"); A("角度","Angle");
        A("角度 / 手势","Angle / gesture"); A("状态 / 原因","Status / reason"); A("状态/原因","Status/reason");
        A("可见性","Visibility"); A("无数据","No data"); A("无 ROI","No ROI");
        A("深度图 / 骨骼（黑底）","Depth map / Skeleton (black)");
        A("深度图（SDK 原始值）","Depth map (SDK raw)");
        A("IR 骨骼（黑底，旧版视图）","IR skeleton (black, legacy view)");
        A("骨骼（黑底）","Skeleton (black)"); A("骨骼（黑底，同帧）","Skeleton (black, same frame)");
        A("骨骼（黑底，同","Skeleton (black, same");
        A("SDK 深度（近=红/远=蓝）","SDK depth (near=red / far=blue)");
        A("深度 ","Depth "); A("深度图/骨骼","Depth/skeleton"); A("深度：无效点","Depth: invalid points");
        A("视图","View");
        A("距离列前一个数是 SDK 原始单位，带 * 为厂商毫米约定换算、未现场标定；角度带“平”是图像平面角。点一行高亮该关节。",
          "Range column: first number is SDK raw units, * = vendor mm convention (not field-calibrated); angle marked flat is the image-plane angle. Click a row to highlight that joint.");
        A("距离列前数为 SDK 原始单位，* 为毫米换算；角度“平”为平面角。点一行高亮。",
          "Range: first number is SDK raw units, * = mm conversion; angle flat = image-plane angle. Click a row to highlight.");
        A("平","flat");

        // ---------- 左侧导航 ----------
        A("实时感知","Live"); A("回放","Replay"); A("设备","Device"); A("标注 / 训练","Annotate / Train");
        A("标注","Annotate"); A("标注与训练","Annotate & train"); A("标注与训练…","Annotate & train…");

        // ---------- 设备页 ----------
        A("设备与运行状态","Device & runtime status"); A("刷新","Refresh");
        A("复制诊断信息","Copy diagnostics"); A("读取中…","Loading…");
        A("诊断信息已复制到剪贴板","Diagnostics copied to clipboard"); A("复制失败：","Copy failed: ");
        A("程序目录      ","Program dir   "); A("相机枚举      ","Camera enum   ");
        A("采集          ","Capture       "); A("输出目录      ","Output dir    ");
        A("已处理帧      ","Frames        "); A("结果年龄      ","Result age    ");
        A("人数 / 骨骼   ","People/skel   "); A("采集重开      ","Capture resets");
        A("会话录制      ","Session rec   "); A("执行设备      ","Exec device   ");
        A("人体模型      ","Body model    "); A("手部模型      ","Hand model    ");
        A("性能档位      ","Perf preset   "); A("传感器温度    ","Sensor temp   ");
        A("距离标定      ","Range calib   ");
        A("已枚举 VID_1D6B&PID_0102","Enumerated VID_1D6B&PID_0102");
        A("未枚举（检查 USB / 驱动）","Not enumerated (check USB / driver)");
        A("未枚举（检查 USB/驱动）","Not enumerated (check USB/driver)");
        A("未运行","Not running"); A("运行中 pid=","Running pid=");
        A("已标定，1 单位 = ","Calibrated: 1 unit = ");
        A(" mm（米制生效）"," mm (metric active)");
        A("未标定（关节距离显示为“原始 → 按毫米推算*”）","Uncalibrated (joint range shows raw → mm-estimate*)");
        A("未标定","Uncalibrated"); A("已标定","Calibrated");

        // ---------- 人体/手部模型下拉 ----------
        A("MediaPipe 完整版 full（33 点，默认）","MediaPipe full (33 pts, default)");
        A("MediaPipe 轻量版 lite（33 点，更快更抖）","MediaPipe lite (33 pts, faster, shakier)");
        A("YOLO26n-pose ONNX（COCO 17 点：无脚趾/脚跟、脸部只有鼻眼耳）","YOLO26n-pose ONNX (COCO 17 pts: no toes/heels, face = nose/eyes/ears only)");
        A("CIGPose 全身 133 点（最准，Apache-2.0，较慢）","CIGPose whole-body 133 pts (most accurate, Apache-2.0, slower)");
        A("RTMW 全身 133 点 ONNX（有脚跟/脚趾 + 面部 11 点，最全）","RTMW whole-body 133 pts ONNX (heels/toes + 11 face pts, most complete)");
        A("RTMPose 手部 21 点 ONNX（推荐）","RTMPose hand 21 pts ONNX (recommended)");
        A("MediaPipe 手部（无 ONNX 时用）","MediaPipe Hands (fallback without ONNX)");
        A("缺模型文件","Model file missing"); A("（缺模型文件）"," (model file missing)");
        A("CPU（默认，稳定）","CPU (default, stable)");
        A("GPU（CUDA 优先，DirectML 回退）","GPU (CUDA first, DirectML fallback)");
        A("GPU 需要目录里有 gpu-deps；缺了会弹窗让你选「先用 CPU」或「取消启动」",
          "GPU needs gpu-deps in the install folder; if missing a dialog asks to use CPU or cancel");
        A("人体模型","Body model"); A("手部模型","Hand model"); A("执行设备（本机识别）","Execution device (local)");
        A("CIGPose：COCO-WholeBody 67.5 AP（当前公开最高），133 点含脚跟/脚趾/面部 11/双手 21。两段式（YOLOX 找人 + CIGPose 出点），比 RTMW 慢，显存/内存占用更大。",
          "CIGPose: COCO-WholeBody 67.5 AP (best public), 133 pts incl. heels/toes/11 face/21 per hand. Two-stage (YOLOX detect + CIGPose), slower than RTMW, larger memory footprint.");
        A("RTMW：红外面部点位实测最准（冻结帧 6/6 落在脸上）。本机 DirectML 实测 263 ms/帧 ≈ 3 次/秒，纯 CPU 约 0.85 s/帧；IR 画面仍按相机帧率刷新。",
          "RTMW: most accurate face points on IR in our tests (6/6 on a frozen frame). DirectML 263 ms/frame ~ 3 Hz here; CPU about 0.85 s/frame. The IR image still refreshes at camera rate.");
        A("YOLO-pose：COCO 17 点，没有脚趾/脚跟，脸部只有鼻/双眼/双耳 5 个点——要脚部和完整面部请选 RTMW 全身 133 点（GPU 上也跑得动）。",
          "YOLO-pose: COCO 17 pts, no toes/heels, face has only nose/eyes/ears (5 pts). For feet and a full face pick RTMW whole-body 133 pts (runs on GPU too).");
        A("MediaPipe lite：比 full 快，关节抖动更明显；红外上面部同样会偏。",
          "MediaPipe lite: faster than full, joints shake more; face points drift on IR as well.");
        A("MediaPipe heavy：精度介于 full 与 RTMW 之间，模型文件默认不随包。",
          "MediaPipe heavy: accuracy between full and RTMW; the model file is not shipped with the package.");
        A("MediaPipe full：默认档，本机实测约 8 fps；33 点里含脚跟/脚趾与面部 11 点。红外面部点位不稳，可用显示菜单关掉。",
          "MediaPipe full: default preset, about 8 fps here; 33 pts incl. heels/toes and 11 face pts. Face points are unstable on IR and can be turned off in the View menu.");
        A("\\n手部用 MediaPipe（RTMPose 缺席时的后备）。","\\nHands fall back to MediaPipe when RTMPose is absent.");
        A("性能档位（只影响速度）","Performance preset (speed only)");
        A("检测置信度（人体）","Detection confidence (body)");
        A("外部标注工作台（可选）：","External annotation workbench (optional):");
        A("打开外部标注工作台","Open annotation workbench");
        A("打开标注/训练教程","Open annotation tutorial");
        A("打开标注与训练（人工点选）","Open annotation & training (manual)");
        A("打开采集/导出目录","Open capture/export folder");
        A("抓取当前画面到标注项目","Grab current frame to annotation project");
        A("选择项目文件夹后可直接插入图片、人工点选 33/21 点或 AI 预标注；每张保存到项目内 annotations.sqlite，并导出 YOLO-pose 训练集。",
          "Pick a project folder to insert images, click 33/21 points manually or run AI pre-annotation; each image is saved to annotations.sqlite and exported as a YOLO-pose training set.");
        A("未找到标注工作台：\n","Annotation workbench not found:\n");
        A("未找到教程：","Tutorial not found: ");
        A("教程.md","教程.md");
        A("这个模型的文件不在包里，选不了。\n换用列表里其他模型，或把对应模型文件放进 files\\app 后重开。",
          "This model's file is not in the package, so it cannot be selected.\nPick another model in the list, or copy the model file into files\\app and restart.");
        A("本机 MS01 相机（多于 1 台时不会自动连）","Local MS01 camera (auto-connect only when exactly one)");
        A("未发现 MS01（VID_1D6B&PID_0102）","No MS01 found (VID_1D6B&PID_0102)");
        A("已枚举","Enumerated");
        A("刷新设备列表","Refresh device list");

        // ---------- 连接/启动 ----------
        A("等待连接","Waiting for connection"); A("已断开","Disconnected");
        A("本机识别：开始","Local recognition: start");
        A("本机识别：进程已启动 pid=","Local recognition: process started pid=");
        A("旧版后端启动中……\n相机取流后显示骨骼与手指。","Legacy backend starting…\nSkeleton and fingers appear once the camera streams.");
        A("旧版后端运行中：检测到 ","Legacy backend running: detected ");
        A("旧版后端运行中：等待人体","Legacy backend running: waiting for a person");
        A("找不到本机识别入口：\n","Local recognition entry not found:\n");
        A("本机识别失败","Local recognition failed"); A("本机识别失败：","Local recognition failed: ");
        A("本机识别退出，代码 ","Local recognition exited, code ");
        A("需要选择相机","Camera must be selected"); A("启动失败：","Start failed: ");
        A("后台进程已加入作业对象，关闭页面会一并结束。","Background processes are in a job object; closing the window ends them together.");
        A("GPU 运行库缺失，本次改用 CPU 启动","GPU runtime missing; started on CPU this time");
        A("已取消启动：GPU 运行库缺失","Start cancelled: GPU runtime missing");
        A("已取消启动：GPU 运行库缺失。","Start cancelled: GPU runtime missing.");
        A("没有找到 GPU 运行库：gpu-deps\\onnxruntime\\capi 里缺少 DirectML.dll。\n\n","GPU runtime not found: DirectML.dll missing in gpu-deps\\onnxruntime\\capi.\n\n");
        A("是：这次先用 CPU 启动\n否：取消启动，先装 GPU 运行库","Yes: start on CPU this time\nNo: cancel and install the GPU runtime first");
        A("GPU 检查","GPU check"); A("没有 GPU","No GPU");
        A("GPU 未生效","GPU not active"); A("GPU CUDA · 启动校验","GPU CUDA · startup check");
        A("GPU DirectML · 启动校验","GPU DirectML · startup check");
        A("GPU 模式下不跑 CPU 模型：人体已切到 YOLO26n-pose","GPU mode runs no CPU model: body switched to YOLO26n-pose");
        A("GPU 模式：人体模型由 ","GPU mode: body model switched from ");
        A(" 换成 YOLO26n-pose（MediaPipe 只有 CPU 实现）"," to YOLO26n-pose (MediaPipe is CPU-only)");
        A("GPU 模式：手部模型换成 RTMPose（MediaPipe Hands 只有 CPU 实现）","GPU mode: hand model switched to RTMPose (MediaPipe Hands is CPU-only)");
        A("请确认 files 完整。","Please make sure the files folder is complete.");
        A("当前 MS01 SDK 未提供相机重启接口，不能伪造","The MS01 SDK exposes no camera reboot interface; not faked");
        A("（系统没有枚举到 MS01 USB 设备：换数据线/USB 口，或在演示机先装厂商 MS01 驱动）",
          "(no MS01 USB device enumerated: change cable/port, or install the vendor MS01 driver first)");
        A("（系统能看到 MS01，但打不开：多半被其他程序占用，或该接口未绑定 WinUSB 驱动）",
          "(MS01 is visible but cannot be opened: likely held by another app, or the interface is not bound to the WinUSB driver)");
        A(" 台 MS01 相机：\n"," MS01 camera(s):\n");
        A(" 台 MS01，已拒绝自动连接："," MS01 cameras found, auto-connect refused: ");
        A("人未列出","people not listed");
        A("\n序列号：","\nSerial: "); A("\n相机：","\nCamera: "); A("\n结果年龄：","\nResult age: ");
        A("\n采集通道重开：","\nCapture reopens: "); A("\n手部帧：","\nHand frames: ");
        A("  序列号 ","  serial ");
        A("名字匹配 + 路径必须落在 root 之下","name matches AND path must be under root");
        A("这个可执行文件是不是本项目的","whether this executable belongs to this project");
        A("兜底清扫：已结束残留进程 pid=","Sweep: terminated leftover process pid=");
        A("清扫进程失败（已忽略）：","Process sweep failed (ignored): ");
        A("关闭时清理残留子进程 ","Cleaned leftover child processes on exit: ");
        A("清理残留进程 ","Cleaning leftover processes: ");

        // ---------- 画面 / HUD / 信息条 ----------
        A("等待骨骼数据…","Waiting for skeleton data…");
        A("本机识别 | 人体 ","Local recognition | people ");
        A("人数 ","People "); A("人数：","People: "); A("人","people"); A("个",""); A("台",""); A("次","x"); A("点","pts"); A("帧","frames");
        A("帧 / "," frames / "); A("帧 --","FPS --");
        A("已处理帧：","Frames: "); A("推理：","Inference: "); A("ms · 推理"," ms · infer"); A(" ms      推理 "," ms      infer ");
        A("显示：","display: "); A(" fps  显示："," fps  display: "); A(" fps · 显示 "," fps · display ");
        A("检测置信度：","Detection confidence: ");
        A("三维距离可用","3D range available"); A("仅轴向差","axial only"); A("不可用","unavailable");
        A("不可用 · 该点可见性低","unavailable · low visibility");
        A("该点可见性低","low point visibility"); A("深度面冲突","competing depth surfaces");
        A("本帧无深度","no depth this frame"); A("有效采样","valid sample");
        A("深度带*","range with *"); A("深度已标定 · 内参缺","range calibrated · intrinsics missing");
        A("内参已标定 · 距离缺","intrinsics calibrated · range missing"); A("内参缺","intrinsics missing");
        A("距离已标定 · 内参缺","range calibrated · intrinsics missing");
        A("未上报（所选=","not reported (selected=");
        A("参数无效","invalid parameters");
        A("叠加绘制失败：","overlay draw failed: ");
        A("刷新异常：","refresh failed: ");
        A("定时器异常：","timer error: ");
        A("界面刷新异常（已忽略）：","UI refresh failed (ignored): ");
        A("当前没有可保存的画面","no frame to save"); A("当前没有可导出的结果","no result to export");
        A("已保存画面：","frame saved: "); A("已导出结果：","result exported: ");
        A("已导出本帧关节数据：","frame joints exported: ");
        A("已抓取当前画面：","current frame grabbed: ");
        A("抓取失败：","grab failed: "); A("导出失败：","export failed: ");
        A("录制控制写入失败：","recording control write failed: ");
        A("录制状态刷新异常：","recording status refresh failed: ");
        A("请求开始录制会话","session recording start requested");
        A("请求停止录制会话","session recording stop requested");
        A("会话录制：","session recording: ");
        A("先点“本机识别”，有画面之后才能录制会话","start Local recognition first; a session can be recorded once frames arrive");
        A("先点“本机识别”，有画面后才能抓取当前帧","start Local recognition first; a frame can be grabbed once frames arrive");
        A("本帧还没有关节数据可导出","no joint data to export for this frame");
        A("日志：files\\outputs\\station_ui.log  崩溃：files\\outputs\\ui_crash.log","logs: files\\outputs\\station_ui.log  crashes: files\\outputs\\ui_crash.log");
        A("模型：pose_landmarker_full.task / yolo26n-pose.onnx / RTMDet+RTMPose hand5","models: pose_landmarker_full.task / yolo26n-pose.onnx / RTMDet+RTMPose hand5");
        A("\\n手部用 MediaPipe（RTMPose 缺席时的后备）。","\nHands fall back to MediaPipe when RTMPose is absent.");
        A("人体模型：","body model: "); A("手部模型：","hand model: "); A("骨骼：","skeleton: ");
        A("人体模型=","body model="); A("手部模型=","hand model="); A("执行设备=","exec device="); A("性能档位=","perf preset=");
        A("执行设备：","exec device: "); A("性能档位：","perf preset: "); A("执行 ","exec ");
        A("相机：","camera: "); A("程序目录：","program dir: "); A("输出目录：","output dir: ");
        A("传感器温度：","sensor temp: "); A("传感器温度    ","sensor temp   "); A("传感器温度 ","sensor temp ");
        A("  ·  手指 ","  ·  fingers "); A("  ·  骨骼 ","  ·  skeleton ");
        A("  ·  手部 ","  ·  hand "); A(" · 人体 "," · body "); A(" · 手部 "," · hand "); A(" · 骨骼"," · skeleton");
        A("/33      手 ","/33      hand "); A("/33  ·  置信度 ","/33  ·  conf "); A("/33  手指：","/33  fingers: ");
        A("手/","hand/"); A("手 / "," hand / "); A("手指 ","fingers ");
        A(" 手指 "," fingers "); A(" 骨骼 "," skeleton "); A(" 骨骼 "," skeleton ");
        A("手 ","hand "); A("骨骼 ","skeleton ");
        A("均衡（0.75 缩放，手部每 2 帧）","Balanced (0.75 scale, hands every 2 frames)");
        A("流畅（0.75 缩放，手部每 3 帧）","Fast (0.75 scale, hands every 3 frames)");
        A("精细（全分辨率，手部每帧）","Fine (full resolution, hands every frame)");
        A("均衡","Balanced"); A("流畅","Fast"); A("精细","Fine");
        A(" 换成 "," → "); A("（缩放 "," (scale "); A("，手部每 ",", hands every "); A(" 帧）"," frames)");

        // ---------- 关节名（33 点）----------
        A("鼻尖","Nose tip"); A("左眼内角","Left eye inner"); A("左眼中","Left eye center"); A("左眼外角","Left eye outer");
        A("右眼内角","Right eye inner"); A("右眼中","Right eye center"); A("右眼外角","Right eye outer");
        A("左耳","Left ear"); A("右耳","Right ear"); A("左嘴角","Left mouth"); A("右嘴角","Right mouth");
        A("左肩","Left shoulder"); A("右肩","Right shoulder"); A("左肘","Left elbow"); A("右肘","Right elbow");
        A("左腕","Left wrist"); A("右腕","Right wrist"); A("左小指","Left pinky"); A("左拇指","Left thumb");
        A("右小指","Right pinky"); A("右拇指","Right thumb"); A("左食指","Left index"); A("右食指","Right index");
        A("左髋","Left hip"); A("右髋","Right hip"); A("左膝","Left knee"); A("右膝","Right knee");
        A("左踝","Left ankle"); A("右踝","Right ankle"); A("左脚跟","Left heel"); A("左脚尖","Left toe");
        A("右脚跟","Right heel"); A("右脚尖","Right toe");
        A("左手","Left hand"); A("右手","Right hand"); A("未分配","Unassigned");
        A("左","L"); A("右","R");
        A("编号 {0} · 关节 {1}/33 · 置信度 {2:0.00}","ID {0} · joints {1}/33 · conf {2:0.00}");
        A("手 ","hand ");
        // 手部 21 点（表里按"左 N 点"给出，这里补全名）
        A("左 点","L pt"); A("右 点","R pt"); A(" 点"," pt");
        // 手势
        A("握拳","Fist"); A("张开","Open"); A("比一","Point"); A("比二","Victory"); A("比三","Three");
        A("比四","Four"); A("捏取","Pinch"); A("不确定","Uncertain"); A("（不确定）"," (uncertain)");
        A("OK","OK");

        // ---------- 回放页 ----------
        A("刷新列表","Refresh list"); A("打开目录","Open folder"); A("打开回放：","Open replay: ");
        A("播放 ▶","Play ▶"); A("暂停 ⏸","Pause ⏸"); A("叠加骨骼","Overlay skeleton");
        A("导出动捕数据","Export mocap data");
        A("还没有选择会话","No session selected yet");
        A("还没有会话：先在实时页点“● 开始录制”，停止后会出现在这里","No sessions yet: press ● Start recording on the Live page; it appears here after you stop");
        A("录制在“实时感知”右侧面板：点“● 开始录制”，停止即生成一个会话。","Recording lives on the Live page's right panel: press ● Start recording; stopping creates a session.");
        A("先在列表里选一个会话，再导出动捕数据","Select a session in the list first, then export mocap data");
        A("会话目录不存在：","Session folder missing: ");
        A("不是会话目录（没有 session.json）：","Not a session folder (no session.json): ");
        A("打不开这个会话：","Cannot open this session: ");
        A("这个会话没有完整落盘的帧（可能刚开始录就停了）","This session has no fully written frames (recording may have stopped immediately)");
        A("这一帧解码失败：","This frame failed to decode: ");
        A("回放打开失败：","Replay open failed: ");
        A("动捕导出失败：","Mocap export failed: "); A("动捕导出异常：","Mocap export error: ");
        A("动捕数据已导出：","Mocap data exported: "); A("已导出到：\n","Exported to:\n");
        A("导出失败：\n","Export failed:\n");
        A("\n\n含 mocap_pose33.npy / .csv / meta 与导入说明。","\n\nContains mocap_pose33.npy / .csv / meta and import notes.");
        A("缺少导出脚本或 python","Export script or python missing");
        A("会话","Session"); A("会话录制","Session recording"); A("时长","Duration"); A("大小","Size");
        A("帧数 ","frames "); A("时长 ","duration "); A("· 序列 "," · serial "); A("· 模型 "," · model ");
        A("· 忽略未写完整 "," · ignored incomplete ");
        A("· 距离未标定，深度按 SDK 原始单位"," · range uncalibrated, depth in SDK raw units");
        A(" 单位（SDK 原始，未标定）"," units (SDK raw, uncalibrated)");
        A(" m/单位"," m/unit"); A("深度 uint16 已标定 ","depth uint16 calibrated ");
        A("深度 uint16 未标定（SDK 原始单位）","depth uint16 uncalibrated (SDK raw units)");
        A("IR jpeg 8 位 · ","IR jpeg 8-bit · "); A("未记录","not recorded");
        A("（录制中）","(recording)"); A("指向文件末尾之外","past end of file");
        A("每 tick 加一","incremented per tick");
        A("刚才那一段到底发生了什么","what exactly just happened");

        // ---------- ROI ----------
        A("ROI 编辑","ROI editor"); A("ROI 编辑中","ROI editing");
        A("矩形拖拽","Drag rectangle"); A("拖拽画矩形","Drag to draw a rect");
        A("多边形点选","Polygon points"); A("点选顶点·双击闭合","Click vertices · double-click to close");
        A("删除选中","Delete selected"); A("清空","Clear"); A("保存","Save");
        A("宽限秒","Grace seconds"); A("进入帧","Enter frame"); A("退出","Exit");
        A("双画面 开/关","Dual pane on/off");
        A("未选中区域：在画面上点一下某个区域，再点「删除选中」","No region selected: click a region on the image, then click Delete selected");
        A("ROI 已保存 ","ROI saved "); A("ROI 已清空并写入空配置","ROI cleared and empty config written");
        A("ROI 新增区域：","ROI region added: "); A("ROI 删除：","ROI deleted: ");
        A("ROI 保存失败：","ROI save failed: "); A("ROI 清空写入失败：","ROI clear write failed: ");
        A("ROI 读取失败：","ROI read failed: ");
        A(" · 已选 "," · selected "); A(" · 当前 "," · current ");
        A(" 个区域 → config/roi.json（Python 热重载生效）"," regions → config/roi.json (hot-reloaded by Python)");
        A("区域 ","Region ");

        // ---------- 标注 / 训练窗口 ----------
        A("标注与训练 · 泰合 Taihe","Annotation & training · Taihe");
        A("选择项目文件夹","Choose project folder"); A("选择项目文件夹开始标注","Choose a project folder to start");
        A("选择项目文件夹，插入图片后开始标注","Choose a project folder, insert images, then annotate");
        A("先选择项目文件夹","Choose a project folder first");
        A("打开项目文件夹","Open project folder"); A("插入图片…","Insert images…");
        A("新建人体 33 点","New body 33 pts"); A("新建手部 21 点","New hand 21 pts");
        A("AI 预标注","AI pre-annotate"); A("AI 预标注中（","AI pre-annotating (");
        A("AI 预标注完成：","AI pre-annotation done: ");
        A("AI 未检测到人体或手部，可手工新建实例","AI found no body or hand; create an instance manually");
        A("保存本张","Save this one"); A("导出","Export"); A("撤销","Undo"); A("重做","Redo");
        A("适应窗口","Fit window"); A("删除选中实例","Delete selected instance");
        A("先新建或选中一个实例","Create or select an instance first"); A("先选中实例","Select an instance first");
        A("先选择图片","Select an image first"); A("未选中实例","No instance selected"); A("未选中点","No point selected");
        A("实例（人体 / 手部）","Instances (body / hand)"); A("人体 33 点","Body 33 pts"); A("手部 21 点","Hand 21 pts");
        A("人体 33","Body 33"); A("手部 21","Hand 21"); A("人体 ","Body "); A("手部 ","Hand ");
        A("图片 ","Image "); A("实例 ","Instance "); A("项目：","Project: ");
        A("标注数据库","Annotation database"); A("数据库统计","Database stats");
        A("数据库不可用：","Database unavailable: "); A("数据库工具不可用","Database tool unavailable");
        A("数据库操作失败","Database operation failed");
        A("数据库与 JSON 都没有可导出的标注","Neither database nor JSON has annotations to export");
        A("没有可导出的完整实例：每个实例需完整 33/21 点（不可见点写 0）","No complete instance to export: each instance needs all 33/21 points (invisible points written as 0)");
        A("没有可撤销的操作","Nothing to undo"); A("没有可重做的操作","Nothing to redo");
        A("撤销失败：","Undo failed: "); A("无法读取图片：","Cannot read image: ");
        A("找不到 ","Not found: "); A("找不到后端程序（files/app）","Backend program not found (files/app)");
        A("已保存 ","Saved "); A("已加点 ","Points added "); A("已导出 ","Exported ");
        A("已插入 ","Inserted "); A("已新建","Created"); A("已添加项","Item added");
        A("已设为不可见","Marked invisible"); A("已设为不可见（Ctrl+Z 可撤销）","Marked invisible (Ctrl+Z to undo)");
        A("将用 AI 结果替换当前 ","AI result will replace current ");
        A("该实例已满 ","This instance is full ");
        A("还没有实例；先新建人体/手部或 AI 预标注","No instances yet: create a body/hand instance or run AI pre-annotation");
        A("还没有已保存的标注","No saved annotations yet");
        A("没有可见关键点，未保存","No visible keypoints; not saved");
        A("不支持的导出格式：","Unsupported export format: ");
        A("JSON 已保存；数据库失败：","JSON saved; database failed: ");
        A("annotation_db.py 退出码 ","annotation_db.py exit code ");
        A(" 个 · 滚轮缩放 / 左键加点"," · wheel to zoom / left-click to add points");
        A(" 个实例到 "," instances to "); A(" 个实例（可见点 "," instances (visible points ");
        A(" 个实例（图片 "," instances (image "); A(" 个实例，继续？"," instances, continue?");
        A(" 个实例，请人工核对后保存"," instances; review manually before saving");
        A(" 张"," images"); A(" 张  数据库 "," images  db "); A(" 张到 images/；共 "," images into images/; total ");
        A(" 张，格式 "," images, formats "); A(" 张；数据库不可用："," images; database unavailable: ");
        A(" 张）"," images)"); A(" 条"," rows"); A(" 点；可拖动或右键设为不可见"," points; drag, or right-click to mark invisible");
        A(" 超时（180 秒）"," timed out (180 s)");
        A("或 ","or "); A("无结果","no result");
        A("实例；左键按顺序点选","Instances; left-click points in order");
        A("图片|*.png;*.jpg;*.jpeg;*.bmp;*.tif;*.tiff","Images|*.png;*.jpg;*.jpeg;*.bmp;*.tif;*.tiff");
        A("\n\n图片目录：images\\\nJSON 副本：annotations\\","\n\nImages: images\\\nJSON copy: annotations\\");
        A("\n\n标注实例：","\n\nAnnotation instances: "); A("\n\n训练示例：yolo pose train data=data.yaml model=yolo26n-pose.pt epochs=150 imgsz=640",
            "\n\nTraining example: yolo pose train data=data.yaml model=yolo26n-pose.pt epochs=150 imgsz=640");
        A("\n人体 33 点：","\nBody 33 pts: "); A("\n手部 21 点：","\nHand 21 pts: ");
        A("\n数据库：","\nDatabase: "); A("\n点数 ","\npoints "); A("\n缩放 ","\nzoom ");
        A("；继续点选，或保存","; keep clicking points, or save");
        A("，没有输出 JSON",", no JSON written"); A("）到数据库 ",") to database ");
        A("训练比例","Train split");
        A("左键加点 / 拖动已有点\r\n右键点：设为不可见\r\n删除键：清除选中点\r\n滚轮缩放，空格或中键平移\r\n方向键微调，Shift 加速\r\nCtrl+Z / Ctrl+Y 撤销重做\r\nF 适应窗口\r\n\r\n保存要求每个实例完整 33/21 点，缺失点自动不可见。",
          "Left-click to add / drag existing points\r\nRight-click: mark invisible\r\nDelete: clear selected point\r\nWheel to zoom, space/middle-drag to pan\r\nArrow keys nudge, Shift accelerates\r\nCtrl+Z / Ctrl+Y undo/redo\r\nF to fit\r\n\r\nSaving requires a complete 33/21-point instance; missing points are marked invisible automatically.");

        // ---------- 其它 ----------
        A("为什么","Why"); A("当前显示的这段","the section currently shown");
        A("当前真正值得看","what is really worth looking at");
        A("想要的状态","the desired state"); A("放得下","it fits");
        A("数据表只展开第 1 人","the table only expands person 1");
        A("收起/双画面","Collapse/dual pane"); A("双画面 开","Dual pane on"); A("双画面 关","Dual pane off");
        A("第二块画面：开关在右上角（双画面），视图切换用右边的下拉框",
          "Second pane: toggle at top-right (dual pane), switch views with the dropdown on the right");
        A("相机在不在、跑在什么设备、标没标、录没录","whether the camera is connected, what device runs, whether calibrated, whether recording");
        A("把窗口拉大/最大化以后，整个\n        // 页面只剩左上角一小块","after maximizing the window the page collapsed into the top-left corner");
        A("窗口变化后标题没换回全称/短名","the caption did not switch back after the window changed size");
        A("点收起没反应","clicking collapse did nothing");
        A("叉掉窗口杀不死进程","closing the window leaves processes alive");
        A("未做现场标定…点一行高亮","not field-calibrated… click a row to highlight");
        A("状态...","Status..."); A("角...","Angle..."); A("左…","Left…");
        A("浮","float"); A("开","on"); A("显示 ","show ");
        A(" 已选 "," selected "); A("当前 MS01 SDK 未提供相机重启接口，不能伪造","The MS01 SDK exposes no camera reboot interface; not faked");
        A("---- 日志窗口 ","---- log window ");
        A("（寄存器 0x33C8）"," (register 0x33C8)");
        A("（寄存器 0x33C8 原值，无标定曲线）"," (register 0x33C8 raw, no calibration curve)");
        A("；在标注窗口选这张后点“AI 预标注”","; select this image in the annotation window and press AI pre-annotate");

        // ---------- 前缀（"标签：值" 拼接行）----------
        P("程序目录：","Program dir: "); P("输出目录：","Output dir: "); P("相机枚举：","Camera enum: ");
        P("已处理帧：","Frames: "); P("结果年龄：","Result age: "); P("人数：","People: ");
        P("推理：","Inference: "); P("检测置信度：","Detection conf: ");
        P("执行设备：","Exec device: "); P("人体模型：","Body model: "); P("手部模型：","Hand model: ");
        P("性能档位：","Perf preset: "); P("传感器温度：","Sensor temp: "); P("会话录制：","Session rec: ");
        P("已导出画面","Frame saved: "); P("已保存画面：","Frame saved: "); P("已导出结果：","Result exported: ");
        P("已抓取当前画面：","Frame grabbed: "); P("已导出本帧关节数据：","Frame joints exported: ");
        P("抓取失败：","Grab failed: "); P("导出失败：","Export failed: "); P("复制失败：","Copy failed: ");
        P("启动失败：","Start failed: "); P("刷新异常：","Refresh failed: "); P("定时器异常：","Timer error: ");
        P("叠加绘制失败：","Overlay draw failed: "); P("录制控制写入失败：","Rec control write failed: ");
        P("录制状态刷新异常：","Rec status refresh failed: "); P("清扫进程失败（已忽略）：","Process sweep failed (ignored): ");
        P("兜底清扫：已结束残留进程 pid=","Sweep: terminated leftover pid=");
        P("动捕导出失败：","Mocap export failed: "); P("动捕导出异常：","Mocap export error: ");
        P("动捕数据已导出：","Mocap exported: "); P("会话目录不存在：","Session folder missing: ");
        P("打不开这个会话：","Cannot open session: "); P("回放打开失败：","Replay open failed: ");
        P("这一帧解码失败：","Frame decode failed: "); P("打开回放：","Open replay: ");
        P("未找到教程：","Tutorial not found: "); P("未找到标注工作台：","Workbench not found: ");
        P("ROI 保存失败：","ROI save failed: "); P("ROI 删除：","ROI deleted: "); P("ROI 新增区域：","ROI region added: ");
        P("ROI 读取失败：","ROI read failed: "); P("ROI 清空写入失败：","ROI clear failed: ");
        P("本机识别失败：","Local recognition failed: "); P("找不到本机识别入口：","Entry not found: ");
        P("本机识别：进程已启动 pid=","Local recognition: started pid=");
        P("GPU 模式：人体模型由 ","GPU mode: body model from ");
        P("GPU 模式：手部模型换成 RTMPose","GPU mode: hand model switched to RTMPose");
        P("GPU 模式下不跑 CPU 模型：","GPU mode runs no CPU model: ");
        P("界面刷新异常（已忽略）：","UI refresh failed (ignored): ");
        P("请求开始录制会话","session recording start requested");
        P("请求停止录制会话","session recording stop requested");
        P("已导出：","Exported: "); P("已停止（","Stopped (");
        P("缺少导出脚本或 python","export script or python missing");
        P("先在列表里选一个会话","select a session in the list first");
        P("不支持的导出格式：","Unsupported export format: ");
        P("JSON 已保存；数据库失败：","JSON saved; database failed: ");
        P("数据库不可用：","Database unavailable: "); P("撤销失败：","Undo failed: ");
        P("无法读取图片：","Cannot read image: "); P("找不到 ","Not found: ");
        P("annotation_db.py 退出码 ","annotation_db.py exit code ");
        P("启动旧版后端：","Starting legacy backend: ");
        P("相机未就绪，2 秒后自动重试（第 ","Camera not ready, retrying in 2 s (attempt ");
        P("相机流未就绪，已自动重新打开采集通道（累计 ","Camera stream not ready, capture channel reopened (total ");
        P("相机已恢复，重试计数清零","Camera recovered, retry counter reset");
        P("相机未连接：请检查 USB/驱动","Camera not connected: check USB/driver");
        P("相机未就绪","Camera not ready");
        P("相机已连接（未开始识别）","Camera connected (recognition not started)");
        P("未检测到 MS01（VID_1D6B&PID_0102）：按 2 秒重试，插上即自动恢复","No MS01 detected (VID_1D6B&PID_0102): retrying every 2 s, recovers when plugged in");
        P("未连接 | 传感器温度 ","Not connected | temp ");
        P("已取消启动：GPU 运行库缺失","Start cancelled: GPU runtime missing");
        P("GPU 运行库缺失，本次改用 CPU 启动","GPU runtime missing, started on CPU");
        P("GPU 检查","GPU check"); P("GPU 未生效","GPU not active");
        P("当前没有可保存的画面","no frame to save"); P("当前没有可导出的结果","no result to export");
        P("本帧还没有关节数据可导出","no joint data to export for this frame");
        P("先点“本机识别”","start Local recognition first");
        P("已处理帧：","Frames: ");

        // ---------- 正则（带数字的动态句式）----------
        R(@"^显示阈值 ([\d.]+)$","Threshold $1");
        R(@"^左 (\d+) 点$","L $1 pt");
        R(@"^右 (\d+) 点$","R $1 pt");
        R(@"^(.*)°平$","$1°flat");
        R(@"^([\d.]+)°$","$1°");
        R(@"^已处理帧：(\d+)\s+显示 ([\d.]+) fps$","Frames: $1        display $2 fps");
        R(@"^结果年龄：?(\d+) ms\s+推理 (\d+) ms$","Result age $1 ms      infer $2 ms");
        R(@"^人数 / 骨骼\s+(\d+) / (\d+)/33\s+手 (\d+) / (\d+) 点$","People/skel   $1 / $2/33      hand $3 / $4 pts");
        R(@"^采集重开\s+(\d+) 次$","Capture resets$1 x");
        R(@"^骨骼 (\d+)/33$","Skeleton $1/33");
        R(@"^手指 (\d+)$","Fingers $1");
        R(@"^帧 (\d+)$","FPS $1");
        R(@"^人数 (\d+)$","People $1");
        R(@"^本机识别 \| 人体 (\d+)  ·  骨骼 (\d+)/33  ·  置信度 ([\d.]+)$","Local recognition | people $1  ·  skeleton $2/33  ·  conf $3");
        R(@"^(\d+) 个 · 滚轮缩放 / 左键加点$","$1 · wheel to zoom / left-click to add points");
        R(@"^ROI 已保存 (\d+) 个区域 → config/roi\.json（Python 热重载生效）$","ROI saved: $1 regions → config/roi.json (hot-reloaded by Python)");
    }

    // 译到**当前**语言：中文态只做英→中，英文态只做中→英。
    // 切换语种时必须两向都能走，否则切到英文后再切回中文会留下英文残字。
    public static string T(string s){return X(s);}
    public static string T(string fmt, params object[] args){
        try{return string.Format(X(fmt),args);}catch(Exception){return X(fmt);}
    }
    // 日志固定英文：操作员看日志时界面可能是中文，但日志只出一份（英文），
    // 方便直接贴给支持人员/翻译工具，也避免"日志语言跟着界面切"导致对照不上。
    public static string LogText(string s){
        if(string.IsNullOrEmpty(s))return s;
        string hit;
        if(enCache.TryGetValue(s,out hit))return hit;
        var outp=ToEnMulti(s);
        enCache[s]=outp;
        return outp;
    }
    static string ToEnMulti(string s){
        if(s.IndexOf('\n')>=0||s.IndexOf('\r')>=0){
            var lines=s.Split(new[]{"\r\n","\r","\n"},StringSplitOptions.None);
            for(int i=0;i<lines.Length;i++)lines[i]=ToEnLine(lines[i]);
            return string.Join("\n",lines);
        }
        return ToEnLine(s);
    }
    // 朝当前语言翻译。多行文本（设备页那几行、提示段落）逐行处理，
    // 因为词表按"单行字面量"收录，整块多行文本永远匹配不上。
    static string X(string s){
        if(string.IsNullOrEmpty(s))return s;
        if(s.IndexOf('\n')>=0||s.IndexOf('\r')>=0){
            var lines=s.Split(new[]{"\r\n","\r","\n"},StringSplitOptions.None);
            for(int i=0;i<lines.Length;i++)lines[i]=XLine(lines[i]);
            return string.Join("\n",lines);
        }
        return XLine(s);
    }
    static string XLine(string s){
        if(string.IsNullOrEmpty(s))return s;
        // 缓存必须连"没命中"也存：关节表每帧几百个单元格，若每次都跑一遍
        // 正则规则表，33 ms 的 tick 会被吃掉一大截 CPU。
        string hit;
        if(cache.TryGetValue(s,out hit))return hit;
        var outp=Zh?BackLine(s):ToEnLine(s);
        cache[s]=outp;
        return outp;
    }
    static string ToEnLine(string s){
        string hit;
        if(ToEn.TryGetValue(s,out hit))return hit;
        // 前缀替换："标签：值" 只换标签，值（路径/数字）原样保留。
        for(int i=0;i<Prefix.Count;i++){
            var p=Prefix[i].Key;
            if(s.StartsWith(p,StringComparison.Ordinal))
                return Prefix[i].Value+ToEnLine(s.Substring(p.Length));
        }
        for(int i=0;i<Rules.Count;i++){
            var m=Rules[i].Key.Match(s);
            if(!m.Success)continue;
            var outp=Rules[i].Value;
            for(int g=1;g<=m.Groups.Count-1;g++)outp=outp.Replace("$"+g,m.Groups[g].Value);
            return outp;
        }
        // 整行没命中：按已知短语做最长匹配切分，避免整句漏译。
        return Segment(s);
    }
    static string BackLine(string s){
        string hit;
        if(ToZh.TryGetValue(s,out hit))return hit;
        for(int i=0;i<Prefix.Count;i++){
            var p=Prefix[i].Value;
            if(s.StartsWith(p,StringComparison.Ordinal))
                return Prefix[i].Key+BackLine(s.Substring(p.Length));
        }
        // 英文一侧同样按已知短语切分（Back 用的键是 ToZh 的键 = 英文）。
        if(!ContainsCjk(s))return SegmentBack(s);
        return s;
    }
    public static string Back(string s){return s==null||Zh?s:X(s);}

    static bool ContainsCjk(string s){
        for(int i=0;i<s.Length;i++)if(s[i]>=0x4E00&&s[i]<=0x9FFF)return true;
        return false;
    }
    // 未命中的句子：把里面的已知中文片段替换掉，其余（数字/路径）保持原样。
    // 只认长度≥2 的短语：单字（点/帧/次/人/个）切进句子里会造出"红外面部pts位"
    // 这种半中半英的垃圾文本 —— 宁可整句留中文。
    static string Segment(string s){
        if(!ContainsCjk(s))return s;
        var best="";
        foreach(var kv in ToEn)if(kv.Key.Length>=2&&s.Contains(kv.Key)&&kv.Key.Length>best.Length)best=kv.Key;
        if(best.Length==0)return s;
        var parts=s.Split(new[]{best},StringSplitOptions.None);
        var outp=new System.Text.StringBuilder();
        for(int i=0;i<parts.Length;i++){
            if(i>0)outp.Append(ToEn[best]);
            outp.Append(Segment(parts[i]));
        }
        return outp.ToString();
    }
    // 反向切分：英文句子回到中文（切回中文语言时用）。
    static string SegmentBack(string s){
        if(ContainsCjk(s))return s;
        var best="";
        foreach(var kv in ToZh)if(kv.Key.Length>=2&&s.Contains(kv.Key)&&kv.Key.Length>best.Length)best=kv.Key;
        if(best.Length==0)return s;
        var parts=s.Split(new[]{best},StringSplitOptions.None);
        var outp=new System.Text.StringBuilder();
        for(int i=0;i<parts.Length;i++){
            if(i>0)outp.Append(ToZh[best]);
            outp.Append(SegmentBack(parts[i]));
        }
        return outp.ToString();
    }

    // ---- 控件树翻译 ----
    // deep=false（每帧调用）：只改 Text，且只在译文变化时才赋值。
    //   绝不能碰 ComboBox.Items —— 赋值会触发 SelectedIndexChanged，进而弹出
    //   "缺模型文件"模态框或改写 config，把 33 ms 的 tick 直接卡死。
    // deep=true（切语言时调用一次）：额外翻译下拉项与表头，并保住 SelectedIndex。
    public static void Apply(Control root){Apply(root,false);}
    public static void Apply(Control root,bool deep){
        if(root==null)return;
        ApplyOne(root,deep);
        foreach(Control c in root.Controls)Apply(c,deep);
        var form=root as Form;
        if(form!=null&&form.MainMenuStrip!=null)ApplyMenu(form.MainMenuStrip.Items);
        var strip=root as ToolStrip;
        if(strip!=null)ApplyMenu(strip.Items);
        var status=root as StatusStrip;
        if(status!=null)ApplyMenu(status.Items);
    }
    static void ApplyMenu(ToolStripItemCollection items){
        if(items==null)return;
        foreach(ToolStripItem item in items){
            var mi=item as ToolStripMenuItem;
            if(mi!=null&&mi.Text.Length>0&&mi.Text!="中文"&&mi.Text!="English"){
                var t=X(mi.Text);
                if(t!=mi.Text)mi.Text=t;
            }
            if(mi!=null)ApplyMenu(mi.DropDownItems);
        }
    }
    static void ApplyOne(Control c,bool deep){
        if(c==null||Skip.Contains(c))return;
        if(c is TextBoxBase||c is NumericUpDown||c is TrackBar)return;
        if(c.Text.Length>0&&c.Text!="中文"&&c.Text!="English"){
            var t=X(c.Text);
            if(t!=c.Text)c.Text=t;
        }
        // ListView 每帧都会被 RefreshJointTable 用中文重写，这里必须跟着译；
        // 改单元格文字不触发任何会写配置/弹窗的事件，安全。
        var list=c as ListView;
        if(list!=null){
            foreach(ColumnHeader col in list.Columns){
                var t=X(col.Text);
                if(t!=col.Text)col.Text=t;
            }
            foreach(ListViewItem item in list.Items){
                var t=X(item.Text);
                if(t!=item.Text)item.Text=t;
                for(int i=1;i<item.SubItems.Count;i++){
                    var st=X(item.SubItems[i].Text);
                    if(st!=item.SubItems[i].Text)item.SubItems[i].Text=st;
                }
            }
        }
        // ComboBox 只在切语言时译一次：每帧赋值会触发 SelectedIndexChanged，
        // 进而弹"缺模型文件"模态框或改写 config，把 tick 卡死（实测会挂住）。
        if(!deep)return;
        var combo=c as ComboBox;
        if(combo!=null){
            int keep=combo.SelectedIndex;
            for(int i=0;i<combo.Items.Count;i++){
                var s=combo.Items[i] as string;
                if(string.IsNullOrEmpty(s))continue;
                var t=X(s);
                if(t!=s)combo.Items[i]=t;
            }
            if(keep>=0&&keep<combo.Items.Count)combo.SelectedIndex=keep;
        }
    }

    // 自检用：统计控件树里还剩多少汉字（语言菜单里的"中文"故意保留）。
    public static int ScanChinese(Control root, List<string> sample){
        int n=0;
        if(root==null)return 0;
        if(!Skip.Contains(root)&&!(root is TextBoxBase)&&root.Text!="中文"&&ContainsCjk(root.Text)){
            n++;
            if(sample!=null&&sample.Count<12){string where=root.Name;for(Control p2=root.Parent;p2!=null&&where.Length<40;p2=p2.Parent)where=p2.Name+"/"+where;sample.Add(where+" ["+root.Text.Length+"]: "+root.Text.Replace("\n","\\n"));}
        }
        foreach(Control c in root.Controls)n+=ScanChinese(c,sample);
        var form=root as Form;
        if(form!=null&&form.MainMenuStrip!=null)n+=ScanMenu(form.MainMenuStrip.Items,sample);
        return n;
    }
    static int ScanMenu(ToolStripItemCollection items,List<string> sample){
        int n=0;
        if(items==null)return 0;
        foreach(ToolStripItem item in items){
            var mi=item as ToolStripMenuItem;
            if(mi!=null&&mi.Text!="中文"&&ContainsCjk(mi.Text)){
                n++;
                if(sample!=null&&sample.Count<12)sample.Add("menu: "+mi.Text);
            }
            if(mi!=null)n+=ScanMenu(mi.DropDownItems,sample);
        }
        return n;
    }
    // 自检用（反向）：中文态下统计还残留多少**英文译文**。
    // 判定方式：文字里出现词表中某个英文短语（长度≥4，避免误伤 "FPS"、"ID"）。
    public static int CountEnglish(Control root, List<string> sample){
        int n=0;
        if(root==null)return 0;
        if(!Skip.Contains(root)&&!(root is TextBoxBase)&&root.Text!="English"&&LooksTranslated(root.Text)){
            n++;
            if(sample!=null&&sample.Count<12)sample.Add(root.GetType().Name+": "+root.Text.Replace("\n","\\n").Substring(0,Math.Min(48,root.Text.Length)));
        }
        foreach(Control c in root.Controls)n+=CountEnglish(c,sample);
        var form=root as Form;
        if(form!=null&&form.MainMenuStrip!=null)n+=CountEnglishMenu(form.MainMenuStrip.Items,sample);
        return n;
    }
    static int CountEnglishMenu(ToolStripItemCollection items,List<string> sample){
        int n=0;
        if(items==null)return 0;
        foreach(ToolStripItem item in items){
            var mi=item as ToolStripMenuItem;
            if(mi!=null&&mi.Text!="English"&&LooksTranslated(mi.Text)){
                n++;
                if(sample!=null&&sample.Count<12)sample.Add("menu: "+mi.Text);
            }
            if(mi!=null)n+=CountEnglishMenu(mi.DropDownItems,sample);
        }
        return n;
    }
    static bool LooksTranslated(string s){
        if(string.IsNullOrEmpty(s)||ContainsCjk(s))return false;
        foreach(var kv in ToZh){
            if(kv.Key.Length>=4&&s.IndexOf(kv.Key,StringComparison.Ordinal)>=0)return true;
        }
        return false;
    }
}
