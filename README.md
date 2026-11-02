# 泰合 Taihe · TH-MS01 红外感知台（源码）

接泰合 MS01 ToF 相机的 Windows 上位机：在红外（IR）画面上实时输出人体 33 点骨骼和每只手 21 点，可切换深度图 / 黑底骨骼 / 关节数据 / 日志四个右侧画面，支持关节数据 CSV 导出、设备状态页、距离标定页和标注·训练页。

技术组成：C# WinForms 界面（.NET Framework，csc 直接编译）＋ Python 推理后端（MediaPipe、ONNX Runtime DirectML）＋ C++ 原生 SDK 采集程序。

## 目录结构

| 位置 | 内容 |
|---|---|
| `files/source/thview_station/*.cs` | 界面：同一个 `StationForm` 由 6 个 partial 文件组成，另有程序入口、标注窗口、进程作业；`build.ps1` 编译其中 10 个文件 |
| `files/source/thview_station/*.py` | 进程间协议、预览共享内存、局域网推理服务、GPU 执行核对、启动器、自检与测试 |
| `files/source/*.py` | 推理与相机后端：人体、手部、跟踪、遮挡过滤、深度融合、IR 显示、帧解析 |
| `files/source/ms01_capture_win.cpp` | 调用厂商 SDK 的原生采集程序源码 |
| `files/source/thview_station/build.ps1` | C# 编译 + 便携包打包 |
| `docs/` | 使用教程、SDK 深度与 ID 记忆说明、第三方声明 |
| `licenses/` | VC 运行库声明 |

## 本仓库不包含什么

- **厂商 `th_driver_lib.dll` 与厂商文档**：由相机供应商提供，不在此发布范围。
- **编译产物**：`MS01.exe`、`MS01_Workstation.exe`、`StationUI.exe`、`ms01_capture_win.exe`，按下面的命令自行生成。
- **运行环境**：`files/runtime/`（便携 Python）、`gpu-deps/`、`pose-win-deps/`、`hand21-deps/`。
- **模型权重**：`*.task`、`yolo26n-pose.onnx`、`body-gpu-models/`、`hand21-models/`——受各自上游许可约束，需自行获取；`fetch_body_models.py` 是取人体模型的脚本入口。
- **现场数据与本机配置**：`files/outputs/`、`files/config/`、IR 标注图片与标注库。

所以干净克隆可以**编译界面**，但不能直接跑起整套软件：还需要相机 SDK、便携 Python 运行时和模型权重按上述路径补齐。

## 编译界面

只需要 .NET Framework 自带的 csc，不依赖 Visual Studio：

```powershell
$src = "files\source\thview_station"
& C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /platform:x64 `
  /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
  /reference:System.Web.Extensions.dll /reference:System.Management.dll `
  "/win32manifest:$src\StationUI.manifest" "/out:StationUI.exe" `
  "$src\StationLayout.cs" "$src\StationShell.cs" "$src\StationConnection.cs" `
  "$src\StationPreview.cs" "$src\StationDiagnostics.cs" "$src\StationProjectFiles.cs" `
  "$src\StationProgram.cs" "$src\ProcessJob.cs" "$src\StationRenderer.cs" "$src\StationAnnotator.cs"
```

## 完整打包

`files/source/thview_station/build.ps1` 编译界面、把 `files/` 下的运行环境与源码压成便携包，再用 `PortableLauncher.cs` 生成两个小启动 EXE。脚本按 `runtime/app/config/source` 四个目录收集内容，缺运行环境和模型时会在模型检查处报错停下，不会产出半成品。

## 自检与测试

- 界面自检 66 项：`StationUI.exe --ui-autotest <输出目录>`，覆盖布局尺寸、页签、右侧面板折叠与占比、关节表列数、模型下拉项与参数映射、DPI、窗口是否超出屏幕、相机提示文案等；断言写死在 `StationDiagnostics.cs`。
- Python：`test_station.py`、`test_gpu_body.py`、`test_gpu_startup.py`、`test_portable_start.py`、`test_frame_adaptation.py`、`test_ir_depth_view.py`。

## 模型与本机实测

2026-10-31 本机 DirectML、每个模型连跑约 25 秒的单帧推理均值与端到端吞吐（画面当时无人，属吞吐快照，不代表有人时的准确率）：

| 人体模型 | 单帧推理均值 | 端到端吞吐 |
|---|---|---|
| YOLO26n-pose（COCO 17 点，面部与手指留空） | 58.5 ms | 11.3 FPS |
| MediaPipe 完整版 full | 62.9 ms | 6.9 FPS |
| MediaPipe 轻量版 lite | 73.1 ms | 7.8 FPS |
| RTMW 全身 133 点（面部最准） | 263.0 ms | 3.0 FPS |

默认人体是 MediaPipe full；连接区可切换 full / lite / heavy / YOLO / RTMW，选择记在 `config/body_model.txt`，缺权重文件的选项会标出「缺模型文件」。性能档位（精细 / 均衡 / 流畅）只改分辨率缩放和手部抽帧间隔，不会偷偷换模型。

## 相机与数据的既定事实

- 设备在系统里是 `VID_1D6B & PID_0102`。厂商 `ms01_open()` 不接受任何参数，无法枚举、也无法按序列号打开，因此检测到两台相机时程序直接拒绝启动，而不是随机挑一台。
- 原始帧是 1280×2880 复合图，切出 640×480 的 IR / 深度 / 置信度三个平面；深度是 `CV_16UC1`，未做现场标定时按厂商毫米约定换算并在距离后加 `*`，标定页用已知距离取中位数换算后才能去掉 `*`。
- 界面显示的温度读 SDK 寄存器 `ms01_read_reg16(0x33C8)`，是传感器温度，不是显卡温度。
- 关闭主程序时由 Windows Job Object 杀掉采集与推理子进程，正常关闭与强杀都不留残留进程。

## 还没做

10 FPS 流畅档（有人场景实测更低）、回放页（需要后端先落连续帧）、两点距离与关节角度、手势识别、ROI 计数与事件、对外 HTTP/JSON 接口、点云 3D（缺相机内参标定）、局域网标注服务与集中数据库。
