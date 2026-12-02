# taihe-ms01-workstation

太和 MS01 红外感知台的工作台仓库：C# 桌面界面、Python 骨骼推理服务、体感乒乓游戏的源码与交付脚本。

感知台本身是一个离线交付包，运行时（`runtime/`）、模型权重（`*.onnx`）、采集数据（`outputs/`，约 9 GB）体积过大，不入库；本仓库只保存可以直接阅读、修改、重新构建的部分。

## 目录结构

```
station/
  csharp/        C# WinForms 界面源码，StationUI.exe 由 csc 直接编译
  python/        骨骼推理主程序与配套模块（37 个 .py）
  python/service/ 感知台的服务端/客户端/打包脚本
  config/        界面与模型配置（模型选择、ROI、分栏宽度等）
pingpong/       体感乒乓：源码 + 已打包单文件 index.html + 人物模型资源
scripts/        交付时用的 cmd 脚本（界面同步、模型切换、入口注册）
docs/           交接文档、玩法报告
```

## 运行环境

| 项 | 版本 |
|---|---|
| 系统 | Windows 10/11 x64 |
| .NET Framework | 4.x（csc 位于 `C:\Windows\Microsoft.NET\Framework64\v4.0.30319`） |
| Python | 3.10，随包 `runtime/python.exe` |
| 推理 | ONNX Runtime / DirectML，CPU 可回退 |
| 显卡 | 建议 NVIDIA RTX 5060 及以上 |

## 启动

**感知台**：双击包根目录的 `start.cmd`，它拉起 `MS01.exe` → `files/app/StationUI.exe`。左侧栏依次是：实时感知、回放、设备、标注 / 训练、跑酷、体感射击、乒乓。

**体感乒乓**（两条路径，等价）：

1. 感知台左侧栏点「乒乓」；
2. 直接双击 `pingpong/start_pingpong.cmd`（部署后即 `files/pingpong/start_pingpong.cmd`），或桌面上的 `MS01 乒乓.cmd`。

启动器先检查 8770 端口，没占用就拉起 `bridge/pose_pingpong.py`，再用 `index.html#pose` 打开游戏。骨骼数据来自感知台实时页写出的 `latest_keypoints.json`；加 `mock` 参数可以无设备跑模拟数据：

```
start_pingpong.cmd mock
```

## 体感乒乓的操作映射

键鼠模式与体感模式共用一套击球语义，辅助模式下按方向键选球种，体感模式下按手的实际动作判定。

| 动作 | 判定 | 出球 |
|---|---|---|
| 手不动 | 合速度低于阈值 | 挡球 |
| 往下挥 | 竖直速度明显向下 | 切球 |
| 慢慢往上挥 | 向上但速度不快 | 拉球 |
| 大幅快速上挥 | 速度或位移超过扣杀线 | 扣杀 |
| 快速横挥 | 横向为主且够快 | 快攻 |
| 持拍侧决定正反手 | 手腕相对肩线的一侧 | 正手 / 反手 |

发球用展手方向定旋转：手往左是左侧旋，往右是右侧旋，往上是上旋，往下是下旋，斜向是对应组合旋，手不动是不转球。阈值集中在 `pingpong/input/pipeline.js` 的 `Pipeline.GESTURE` 常量块，现场觉得手感偏硬或偏软，改那一个对象即可。

完整规则、九种发球旋向的阈值、四档难度参数见 `docs/体感乒乓玩法报告.html`。

## 界面源码怎么编

`station/csharp` 里的 `.cs` 用 csc 一次性编译，不需要工程文件：

```
csc /target:winexe /platform:x64 ^
    /reference:System.Windows.Forms.dll /reference:System.Drawing.dll ^
    /reference:System.Web.Extensions.dll /reference:System.Management.dll ^
    /win32manifest:StationUI.manifest ^
    /out:StationUI.exe Station*.cs
```

`scripts/同步*.cmd` 是包装好的版本，负责关旧进程、编译到临时目录、重试替换、校验 exe 里是否含目标字符串，最后重启。改完界面源码后双击对应的脚本即可。

## 已知限制

- 界面编译需要先关掉 `StationUI.exe`，否则替换会被占用挡住。
- 辅助模式（`readAssistGesture`）与自主挥拍（`Court.classify`）是两套独立阈值，同一个动作在两种模式下可能判成不同球种。
- 乒乓的骨骼通道读文件，链路延迟约为采集 33 ms + 推理 35 ms + 桥接轮询 ≤16 ms + 渲染 ≤16 ms。JS 侧解析与判定合计约 0.016 ms，不是瓶颈。
- `station/config/*.txt` 里保存的是本机路径与模型选择，换机器后需要在「设备」页重新设置。
