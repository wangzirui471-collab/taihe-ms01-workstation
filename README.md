# TH-MS01 上位机 · RGB 摄像头版（`rgb` 分支）

这是 TH-MS01 上位机的**纯 USB RGB 摄像头版本**。与 `main` 分支（TH-MS01 红外+ToF 模组版）不同：
**不需要红外相机、不需要厂商 SDK、不需要深度/温度传感器**，用任意普通 USB 摄像头即可跑人体姿态识别。

> 本分支由 2026-11-18 交付版改造而来，所有改造已在本机 RTX 4060 + DirectML 实测：
> **640×480 彩色画面，约 27~30 fps，推理 15~17ms**。

## 和 `main`（红外版）的区别

| 项目 | main（红外版） | rgb（本分支） |
|---|---|---|
| 帧源 | TH-MS01 红外+ToF，厂商 SDK `ms01_capture_win.exe` | USB RGB 摄像头（`--camera N`），OpenCV 直接读 |
| 画面 | 16bit 红外灰度 + 深度图 + 温度 | **真彩色**（推理走灰度，显示用彩色帧） |
| 深度 / 距离 | ToF 深度、内参标定、距离标注 | **无**（RGB 拿不到物理距离，相关字段标记 `depth_not_available`） |
| 温度 | 传感器寄存器 0x33C8 | **无**（已移除轮询脚本与 UI badge） |
| 人体模型 | ir18_real(18点) / ir_v4(17点) | 同左（模型在 RGB 灰度图上仍可用；也可换 COCO17 的 yolo26n-pose） |
| 帧率 | 受限于红外采集 | 跑满摄像头 30fps（见下） |

## 关键改造点（源码对应）

1. **`files/source/ms01_detail_viewer_v4.py`**
   - `--camera N` 分支读 BGR 彩色帧 → 转灰度二维图送推理（下游要求 `(480,640)`），
     同时保留 `camera_rgb` 彩色帧，`engine.process()` 后替换 `rgb` → 画面彩色 + 骨架正确叠加
   - 红外 `if/else` 采帧分支改为 `elif args.camera is None:`，避免把摄像头帧的 `active` 重置
   - 移除 `ir_quality` / `depth_fusion` import；`ir_quality()` 换成 RGB 安全的零饱和结果
   - 手部的 `ranges21` 距离记录统一标记 `depth_not_available`；移除深度融合视图调用
   - **空场跳过手部检测**：没人时不再空转跑 20ms 的手部检测器（原厂逻辑 tracks 为空会强制检测），帧率从 ~18 回到 ~30
2. **`files/source/thview_station/portable_start.py`**
   - `viewer_options()` 默认 `--camera 0 --rotate 0 --hand-every 2`，去掉 `--fusion`
   - 环境变量：`MS01_USE_IR=1` 切回红外（仅保留兼容）、`MS01_CAMERA_INDEX=N` 换摄像头、`MS01_HAND_QUALITY=1` 切精细档
3. **`files/source/thview_station/StationShell.cs`**
   - 启动参数去掉 `--depth-preview` 与深度标定 `--depth-scale-m`
   - 移除温度轮询（原 `sensor_temp.py` 子进程）
4. **删除的纯红外文件**：`sensor_temp.py`、`calibrate_intrinsics.py`、`test_ir_depth_view.py`、`test_frame_adaptation.py`

> 界面里的「深度图」「距离标定」等页签/控件保留但不显示数据（RGB 下天然为空），
> 这样 C# WinForms 大文件不需大规模改动的就能编译通过、界面不崩。
> 功能上等同于「去除」——点开是空的，不再产生任何红外/深度数据。

## 运行

本仓库只含源码，不含编译产物、运行时和模型。完整可运行包在配套的 Windows 交付目录中，
本机路径为 `D:\TH-MS01`（双击桌面「TH-MS01 上位机 (RGB摄像头)」快捷方式即可）。

从源码自行组装：

1. 模型放到 `files/app/`：`yolo26n-pose.onnx`（或 `ir18_real_fp32.onnx` 18 点）、`hand21-models/`
2. 依赖：`files/runtime/`（Python 3.13）、`gpu-deps/`（onnxruntime-directml）、`pose-win-deps/`、`hand21-deps/`
3. 编译界面：`files/source/thview_station/一键重编界面.cmd`（需 .NET Framework 4.x 的 csc）
4. 启动：`MS01.exe`（会自动拉起 C# 界面与推理服务），或 `python files/app/thview_station/portable_start.py --headless`

## 摄像头实测参数

| 参数 | 值 |
|---|---|
| 分辨率 | 640 × 480 |
| 编码 | YUY2 |
| 色彩 | 3 通道彩色，推理转灰度、显示保留彩色 |
| 亮度/对比度 | 128 / 128（默认） |
| 物理帧率上限 | ~30 fps（DSHOW 实测 30.1） |

注意：DSHOW 后端驱动报告 fps = -1（不上报），但实际取帧 30fps；`MS01_CAMERA_INDEX` 默认 0，
本机 DSHOW 下 0 号是真摄像头、1 号黑屏，换机器时若画面全黑改设 1。

## 目录结构

同 main 分支：`files/source/thview_station/*.cs`（C# 界面）、`files/source/*.py`（推理后端）、
`files/source/thview_station/*.py`（启动器/协议/服务）、`docs/`、`licenses/`。

## 许可证与依赖

见 `licenses/` 与 `docs/ASSET-CREDITS.md`（如存在）。模型权重各有上游许可，不随源码仓库分发。
