# 泰合 TH-MS01 红外感知台 · AI 交接上下文

生成时间：2026-11-02（本文所有数字都是生成前实际跑出来的，不是计划值）
用途：把本项目交给另一个 AI 继续改。先读完这份，再读 `files/source/thview_station/工程导航.md` 和 `使用教程.md`，然后动手。

---

## 0. 接手者必读三条红线

1. **文档与界面只写可核实的东西。** 没实测过的功能不许写成"已支持"，没标定的数字不许写成米制。之前把 RTMW 的 CPU 耗时 854 ms 当成"1 次/秒"写进提示，被直接否掉重做。
2. **每次交付要本地 / GitHub / 交付包三处同版本，并给证据链**（文件数、SHA、自检通过数），不能只说"改好了"。
3. **不许外传的东西**：SAM3 权重、`data\管理员账号.json`、厂商 `th_driver_lib.dll` 本体、现场 IR 标注图片、本机 `files\config\*`。仓库里放的是源码，不是整包。

另外：把 CPU/GPU 温度说成"相机温度"是错误表述，界面显示的是 SDK 寄存器 `0x33C8`（AF0130 TEMP_DATA_CTRL）的传感器温度，读不到就显示 `--`。

---

## 1. 这是什么软件

接泰合 **TH-MS01 ToF 相机**的 Windows 上位机：在红外（IR）画面上实时输出人体 33 点骨骼 + 每只手 21 点，可切深度图 / 黑底骨骼 / 关节数据 / 日志，导出 CSV，带设备页、距离标定页、标注·训练页。

- 界面：C# WinForms，**C# 5 语法**，用 .NET Framework 的 `csc.exe` 直接编译，没有 .csproj、没有 Visual Studio 工程。
- 推理：Python 后端（MediaPipe Tasks、ONNX Runtime **DirectML**）。
- 采集：C++ 原生程序调厂商 SDK。
- 用户是独立开发者（品牌"转角"），软件要给厂商做现场演示，所以**"稳"比"多"重要**：现场崩一次比少一个功能严重得多。

---

## 2. 目录与交付物（路径已核实存在）

| 位置 | 内容 |
|---|---|
| `E:\zi\build\Taihe_work\` | **工作树（唯一可改源码的地方）**，4629 个文件 |
| `E:\zi\build\Taihe_work\files\source\` | 权威源码：C# + Python + `ms01_capture_win.cpp` + `build.ps1`；这里 29 个 `.py` 与 `files\app\*.py` 逐字节相同 |
| `E:\zi\build\Taihe_work\files\app\` | 运行副本（含模型权重、`StationUI.exe`、依赖目录） |
| `E:\zi\build\Taihe_work\使用教程.md` | 界面操作文档，20,711 字节，SHA256 `73ba004bf819f42d2588ae38638d0957b24e9ef3de4b312afb0a55ed6c583a71` |
| `E:\zi\app\Taihe_TH-MS01_20261031\` | **交付包**（解压 + 本机配置），4703 个文件 |
| `E:\zi\app\Taihe_TH-MS01_Windows_x64.zip` | 压缩包，576,877,419 字节，SHA256 `f6a426b572ed926d5bcdab3732da0e6404b2d66792ba729669db742894e5fbe5` |
| `E:\zi\app\Taihe_Annotation_20261031\` | 标注工具独立包，19 个文件 |
| `E:\zi\github\taihe-ms01-workstation\` | **Git 仓库工作副本**（源码 + 文档，82 个受控文件） |
| `C:\Users\Administrator\Documents\Qoder\2026-10-29\0201db09\` | 本轮会话脚本（打包、同步、压测、自检、清理等一次性工具都在这里） |

**GitHub**：<https://github.com/wangzirui471-collab/taihe-ms01-workstation>，私有，默认分支 `main`，首发提交 `75a2748a71d01dab348e059a9681760132699c98`（远端 82 个 blob 与本地 `git ls-tree` 逐个 SHA 相同，无任何 `.exe/.dll/.onnx/.task/.zip/.png`）。

改完源码后的同步顺序：`Taihe_work` 改 → 拷进 `E:\zi\github\taihe-ms01-workstation\files\source\...` → `git commit` → `git push` → 需要出包时再跑打包脚本重生成 zip 并核对 SHA。

---

## 3. 运行架构与关键代码坐标

```
MS01.exe / MS01_Workstation.exe（PortableLauncher.cs，Job Object 杀子进程）
   └─ StationUI.exe（StationProgram.cs → StationForm，6 个 partial 文件拼成）
        └─ files\runtime\python.exe ms01_detail_viewer_v4.py --native-capture ...
              └─ ms01_capture_win.exe（调 th_driver_lib.dll）
                    产出 1280×2880 复合帧 → 切 640×480 的 IR / 深度 / 置信度
              推理结果 + 预览 → latest_publish.json / latest_depth16.raw / 共享内存
        StationPreview.cs 读共享内存画 IR+骨骼，右侧面板画深度与黑底骨骼
```

| 要改的东西 | 文件 | 坐标 |
|---|---|---|
| 性能档位（只调速度，不换模型） | `StationShell.cs` | `PerfPreset` 第 242 行 |
| 模型下拉 → 命令行参数映射 | `StationShell.cs` | `BodyModelArgs` 第 249 行 |
| 模型选项列表与"缺模型文件"标记 | `StationLayout.cs` | `BuildModelSelectors` 第 703 行 |
| 页签样式（曾把 tab 条画回来，别再动） | `StationShell.cs` | `StyleTabs` 第 164 行 |
| 隐藏页签条的裁剪 | `StationLayout.cs` | `ClipTabStrip` 第 447 行 |
| 左导航栏 / 设备页 / 标定页 | `StationLayout.cs` | 427 / 461 / 511 行 |
| 右侧面板开合与页签 | `StationLayout.cs` | `SetDrawerOpen` 165、`ShowDrawerTab` 136 |
| 深度换算系数读写 | `StationLayout.cs` | `SaveDepthScale` 550、`ApplyCalibration` 558 |
| 关节数据表刷新与选中标注 | `StationShell.cs` | 625 / 645 行 |
| 相机在不在位（WMI 判定） | `StationShell.cs` | `CameraHint` 187、`Ms01Devices` 192 |
| 采集卡死自愈 | `ms01_detail_viewer_v4.py` | `spawn_capture` 783、`reopen_capture` 917、`CAPTURE_GIVEUP` 972 |
| IR 色调送 RTMW（关键修复） | `ms01_detail_viewer_v4.py` | `body_ir_tone` 165/179，调用点 273 |
| 同帧发布（深度原始值） | `ms01_detail_viewer_v4.py` | 1219 写 `latest_depth16.raw`，1220/1223 写 manifest |
| 面部点位开关 | `StationRenderer.cs` | `ShowFacePoints`（默认 true，可关） |
| 界面自检 66 项 | `StationDiagnostics.cs` | `RunUiAutoTest` 第 55 行 |

---

## 4. 相机与厂商 SDK 的硬事实（踩过的坑，别再试）

- 设备在系统里是 **`VID_1D6B & PID_0102`**，没有别的可辨识字符串。
- **`ms01_open()` 不接受任何参数** —— 不能枚举、不能按索引或序列号打开。所以接两台相机时程序**直接拒绝启动**（`StartLegacy` 里 `Ms01Devices()` 判定，第 375 行），而不是随机挑一台。想支持多机必须先让厂商给出枚举接口。
- 原始帧 **1280×2880 复合图**，切出 640×480 三个平面：IR / 深度 / 置信度。
- 深度是 `CV_16UC1`，厂商手册：0.2–1 m ±5 mm，1–5 m 为 1% 深度。换算按毫米约定（1 单位 = 1 mm），**没有现场标定时距离后面带 `*`**。标定页用"已知距离 + 画面中心区域中位数"求出系数并写进 `files\config\depth_scale.txt`，之后才去掉 `*`。
- SDK 导出 29 个 `ms01_*` 符号；温度只有 `ms01_read_reg16(0x33C8)` 这条路，返回值要字节交换后取低字节。SDK **没有**内参、曝光、多设备枚举接口。
- 相机经常从 USB 掉（本机一晚上 ≥5 次，PnP 里全是 Unknown）。所以做了看门狗：一段时间没包就重启采集子进程，打印 `CAPTURE_RESTART #n`，超过次数上限报 `CAPTURE_GIVEUP`，界面显示提示而不是白屏。
- 打开相机做温度探测会和识别进程抢设备 → `RefreshTemperature` 里只在识别进程为 `null` 时探测，且不并发。

---

## 5. 当前界面（2026-10-31 定的 A 版"设备软件风"）

- 左侧 148 px 导航栏 4 页：**实时感知 / 设备 / 标定 / 标注·训练**（`tabs` 的页签条被 `ClipTabStrip` 裁掉，只留导航栏）。
- 主画面 = IR + 骨骼，自绘双缓冲 `LiveImageBox`（固定插值，不闪烁）；DPI 清单已声明，125%/150% 缩放不糊。
- 右侧面板 `SplitContainer`，4 个页签：**关节数据 / 深度图 / 黑底骨骼 / 日志**，第二行"导出本帧数据"和"收起 ▶"；上次看的页签记在 `files\config\right_pane.txt`。
- **F9** 收起整个右面板 → 全屏 IR；再按恢复。收起时深度/骨骼画面的计算一起停。中间分隔条可调占比（面板最窄 280 px，主画面最窄 340 px）。
- 关节表 4 列：关节名 / 可见性 / 距离 / 状态与不可用原因；X/Y 像素坐标只在 CSV 里；点一行，主画面用黄圈标出该关节。每帧 33 身体点 + 每只手 21 点，只展开第 1 个人，其他人数量在末行提示。
- 连接时可选**人体模型**（full / lite / heavy / YOLO26n-pose / RTMW）和**手部模型**（RTMPose / MediaPipe），选择记进 `config\body_model.txt`；缺权重的选项标"缺模型文件"。
- 导出：`导出本帧数据` → `files\outputs\joint_data_<时间戳>.csv`（UTF-8 BOM）。

---

## 6. 已验证证据（2026-11-02 本轮实测）

| 项目 | 结果 | 怎么复现 |
|---|---|---|
| 界面自检 | **66 项全通过**，退出码 0，耗时 3.8 s，`passed=true` | `files\app\StationUI.exe --ui-autotest <空目录>`（cwd 设为交付包根目录） |
| Python 单测 | 6 个套件 **48 项全 OK**：test_station 19 / test_gpu_startup 7 / test_portable_start 10 / test_frame_adaptation 3 / test_gpu_body 4 / test_ir_depth_view 5 | 用 `files\runtime\python.exe -m unittest <文件>`，`PYTHONPATH` 要含 `app`、`app\pose-win-deps`、`app\hand21-deps`、`app\thview_station` |
| 干净克隆可编译界面 | csc 直接产出 **193,536 字节** `StationUI.exe`（与交付包内同名文件同大小），2 条 CS4014 warning 属已知 | README 里那条 csc 命令 |
| 进程残留 | 当前实测**无残留**（`MS01/StationUI/python/ms01_capture_win` 全为 0）；Job Object 强杀不留残是 10-31 验的（强杀后 4→0，双实例场景同样），本轮没重跑强杀 | `Get-Process StationUI,MS01,ms01_capture_win` |
| 压缩包与交付包一致 | zip `f6a426b5…`（576,877,419 B）与 `Taihe_TH-MS01_20261031` 内容一致，交付包多 2 个本机配置文件 | `verify_artifact_paths.py`、`diff_zip_folder.py` |
| 模型吞吐（2026-10-31，DirectML，画面无人） | YOLO26n-pose 58.5 ms / **11.3 FPS**；MediaPipe full 62.9 ms / 6.9；lite 73.1 ms / 7.8；RTMW 133 点 **263.0 ms / 3.0** | `bench_models.py`，原始输出在 `model_bench\bench.json` |
| 相机自愈实测 | 卡死后 `CAPTURE_RESTART #1` 恢复，94 帧、包龄 9 ms、推理 52 ms，DirectML 执行核对通过 | 看 `live_stats.json` 的 `capture_restarts` |

**注意**：`bench_models.py` 里的 `people/hands` 是结束瞬间快照（当时为 0），所以那组数字只说明吞吐，不说明有人时的准确率。

---

## 7. 待办（用户已说过"全部都做"，按依赖排序）

1. **回放页** —— 前置条件是后端先把连续帧（IR + 深度 + 关键点）落盘，现在只有 `latest_*` 单帧原子发布。先做录制，再做时间轴 UI。
2. **两点距离 + 关节角度** —— 深度系数已有（标定页），需要像素→三维反投影；注意未标定时必须带 `*`。
3. **手势识别**（静态手势分类，基于已有手 21 点，不需要新模型）。
4. **ROI 计数与事件**（画框、进出计数、事件日志）。
5. **对外 HTTP/JSON 接口**（局域网推理服务 `server.py` 已有配对码与协议，往外开放时别把配对码写进文档当示例）。
6. **点云 3D** —— **卡在缺相机内参标定**，厂商 SDK 不给内参，别承诺能做。
7. **10 FPS 目标** —— 当前最快人体模型 11.3 FPS 还是无人场景；有人时更低。别把"目标 10 FPS"写成"已达到"。
8. 局域网标注服务 / 集中数据库 / 账号体系。
9. RTMW **高精度模式有人场景**的现场复测（还没验过有人时的稳定性与延迟）。

**不建议做**：跌倒检测。演示场景误报风险高，用户现场被坑一次就很难挽回。

---

## 8. 不能破坏的既有行为（改代码前先确认这些还成立）

- **同帧配对**：关键点必须和它来自的那一帧深度对应，靠 `latest_publish.json` 里的 `sequence` 原子发布；过期（`stale=True`）要清空点位，**不许拿上一帧的坐标凑**。
- **不编造数字**：可见性低、深度面冲突、本帧无深度的点，界面写原因，不写坐标。
- **误检收紧**：手被认成人的否决、重复骨骼合并、半身/出画关节隐藏（`partial_body.py`）。
- **Job Object 两层**（launcher + UI）：正常关闭和强杀都不留子进程。
- **多相机拒绝启动**（见第 4 节）。
- **距离单位诚实**：未标定带 `*`，表头写明厂商约定；标定值来自现场确认的米制才去掉星号。
- **界面自检必须仍为 66/66**（加功能就加断言，别减）。

---

## 9. 构建 · 打包 · 验证命令

```powershell
# 1) 只编译界面（不需要 Visual Studio，也不需要模型）
cd E:\zi\github\taihe-ms01-workstation      # 或在 Taihe_work 下同样可行
& C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /platform:x64 `
  /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
  /reference:System.Web.Extensions.dll /reference:System.Management.dll `
  "/win32manifest:files\source\thview_station\StationUI.manifest" "/out:StationUI.exe" `
  files\source\thview_station\StationLayout.cs files\source\thview_station\StationShell.cs `
  files\source\thview_station\StationConnection.cs files\source\thview_station\StationPreview.cs `
  files\source\thview_station\StationDiagnostics.cs files\source\thview_station\StationProjectFiles.cs `
  files\source\thview_station\StationProgram.cs files\source\thview_station\ProcessJob.cs `
  files\source\thview_station\StationRenderer.cs files\source\thview_station\StationAnnotator.cs

# 2) 界面自检（cwd 必须是包根目录）
E:\zi\app\Taihe_TH-MS01_20261031\files\app\StationUI.exe --ui-autotest <输出目录>

# 3) 完整便携包（需要 runtime + 模型齐全，缺模型会在检查处报错停下，不产半成品）
powershell -File E:\zi\build\Taihe_work\files\source\thview_station\build.ps1

# 4) 会话工具脚本（在 0201db09 目录）
build_station_ui.ps1 / build_launchers.ps1 / sync_mirrors.py（多树同步，新者胜 + 哈希校验）
build_release.py（出 zip，排除本机配置：execution_device/annotation_project/face_points/depth_scale.txt）
verify_folder_final.py / diff_zip_folder.py（交付包与 zip 一致性）
```

C# 侧注意：**只能用 C# 5 语法**（csc 是 .NET Framework 4.0 那套）——不能上字符串插值、`?.`、表达式体成员。历史教训：`Path.Combine(root, relative.Split('/'))` 编译不过，要 `relative.Replace('/', Path.DirectorySeparatorChar)`；同名局部变量遮蔽外层会 CS0136。

---

## 10. 环境与工具坑（省时间）

- **Git Bash 里别在命令行内写中文**（文件名、grep 模式、`find -name 中文`），会 exit 127。把逻辑写进 `.py`/`.ps1` 再跑。
- PowerShell `-(Test-Path $x)` 返回 `-1`，永远为真，用 `-not`。
- `DrawToBitmap` 对原生 `ListView` 表头和 `Region` 裁剪**不可信**（截图看着不对但实际界面是对的）→ 版面类结论用断言（`tab_strip_clipped`、`joint_table_below_hint`）而不是截图。
- 本机 `HOME` 被指到 `E:\Candence\...\SPB_Data`，所以 ssh/git 找不到 `C:\Users\Administrator\.ssh`；推 GitHub 用 HTTPS + 系统凭据（已存 PAT，scopes `repo`），SSH 那把 key 只是 `huali-corner` 的**部署密钥**，建新仓库用不了。
- 没有 `gh` CLI；建仓/核对用 `curl` 打 GitHub API。
- Python 是 3.8（`files\runtime\python.exe` 是便携运行时）。
- 大目录删除时不要用**目标目录自己的** python 去删自己，会 `PermissionError`；用系统 python。

---

## 11. 用户工作方式（照这个来，少返工）

- 短指令就是授权，**直接做完再汇报**，不要来回确认；有 SDK 接口就直接调；前端/接口/功能要全链路自测，没做完的单独列出。
- **大界面改版先出几套视觉/布局草图**让他选，选定才写代码（A 版就是从几套里选的）。
- 回退只回退参数，界面自己画中文控件，不要把旧窗口搬回来；借鉴开源要落到能用的东西上。
- 写文档不许编入口、不许把规划写成已实现。
- 换电脑演示前检查：相机驱动、`gpu-deps`、模型权重齐不齐、`config` 里执行设备、DPI、可用屏幕尺寸（窗口会自动收缩到屏幕可用区域，`MinimumSize=820×520`）。
