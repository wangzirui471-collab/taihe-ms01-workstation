# RTX 5060：运行人体与手部算法

本版优先完成 GPU 运行。人体检测、人体姿态、手部检测、手部 21 点均使用 ONNX Runtime 的所选 GPU provider；相机采集、图像处理、跟踪、SDK 深度采样、网络和界面仍在 CPU 上运行。识别准确率和约 10 Hz 的目标须另行实测。

## 两台电脑怎样放文件

完整复制软件文件夹，保留 `files/`。`MS01.exe` 约 7 KB，默认打开本机骨骼识别；`MS01_Workstation.exe` 打开局域网/设备控制台。均不需要 WSL 或另外安装 Python，模型与依赖在外部文件夹，不嵌入启动 EXE。

相机直接接在独显电脑上时，GPU 包解压到 EXE 同目录后，双击 `MS01.exe` 即可。有可用 GPU 时，手部检测与 21 点手部模型走 GPU，人体骨骼仍使用 MediaPipe 33 点 CPU（旧版设置）；没有可用 GPU 时全部走 CPU，并明确显示实际设备。2026-10-30 起不再因检测到 GPU 自动把人体换成 ONNX 模型。默认画面将 IR 纹理、SDK 深度颜色与骨骼融合在一起，不再分别显示 IR 和深度。

同级 `gpu-deps` 为 DirectML 包时，可在兼容 DirectX 12 的显卡运行（包括本机 AMD 核显）。RTX 5060 电脑优先使用独立的 CUDA 运行库包；替换整套运行库目录，不要把两套 DLL 混在一起。GPU 主要减少推理延迟，识别准确率仍取决于模型和 IR 画质。

在 RTX 5060 电脑上：

1. 安装支持 RTX 5060 的 NVIDIA Windows 驱动。
2. 将 `MS01_GPU_Runtime_CUDA12.zip` 解压到 EXE 所在目录，得到与 EXE 同级的 `gpu-deps` 文件夹。不要形成 `gpu-deps/gpu-deps` 两层目录。包内含 ONNX Runtime GPU、CUDA 12.8 运行库及 cuDNN 9.10.2；程序优先加载此目录。
3. 双击 `MS01_Workstation.exe`，角色选择“GPU 服务端”，执行设备选择 `cuda`，点击启动。
4. 第一次启动需要解压模型与运行环境。等“GPU 服务已就绪”，界面应出现 `CUDAExecutionProvider` 和 GPU 模型执行检查 `True`。
5. 复制配对码，记录本机局域网 IP，例如 `192.168.1.20`。客户端填 `http://192.168.1.20:8890`。

在相机电脑上：

1. 接好 MS01 USB，双击 `MS01_Workstation.exe`，选择“相机客户端”。
2. 相机 IP 留空，GPU 地址填写独显电脑的局域网地址，填写对应配对码。
3. 点击连接设备。相机电脑只负责取流、传输与显示，模型在独显电脑运行。

## 怎样确认真的跑了 GPU

通过“文件 → 打开运行日志”，找到服务端的 `gpu_startup.json`：

- `provider` 应为 `CUDAExecutionProvider`。
- `models` 下的 `body_detector`、`body_pose`、`hand_detector`、`hand_pose` 都应有 `CUDAExecutionProvider` 节点事件，数量大于 0。
- `all_models_used_selected_provider` 应为 `true`。
- 若 `nvidia-smi` 可用，`gpu_devices` 记录实际显卡名与驱动；缺少该命令不影响已有 GPU 节点执行证据。

初始化失败或某模型没有 GPU 节点时，服务不会报告就绪。先检查运行库目录、NVIDIA 驱动和日志中的具体错误。运行库是 Windows x64 / Python 3.13 配套版本，不要混入其他 Python 的 DLL。

GPU 服务与相机电脑需处于可互访的局域网，端口 8890 按公司网络策略放行。不要填写公网地址。

## 当前验证范围

本机使用 AMD 核显，通过 DirectML 已验证四个真实模型均执行 GPU 节点，并完成三次真实 SDK 录像的 HTTP 识别，模型耗时约 334～382 ms。该结果不能代表 RTX 5060 或两台电脑的 LAN 性能。本版不宣称遮挡、复杂手势、门误检或 ID 准确率已全部修复。

默认人体使用 MediaPipe 33 点（与旧版一致）。公开预训练 RTMW 133 点模型保留为显式实验选项 `--body-backend rtmw`：本机实测 582 ms/帧（DirectML），超过界面 500 ms 的有效期，会出现"看不到骨骼"的假象，因此不作为默认。手部保持独立 21 点。输入仍为 IR，物理距离仍来自配对 SDK 深度，不能用模型相对 z 冒充实测深度。尚未完成物理距离标定。

## 模型与源码

模型来源与 SHA256 在运行目录 `app/body-gpu-models/sources.json`。上游实现：[RTMLib](https://github.com/Tau-J/rtmlib)、[MMPose](https://github.com/open-mmlab/mmpose)。使用公开预训练权重不等于已经对本项目 IR 数据重新训练。

源码入口为 [工程导航.md](工程导航.md)。`gpu_body.py` 管人体 ONNX，`rtm_hand21.py` 管手部 ONNX，`gpu_runtime.py` 管 provider 与 DLL，`gpu_proof.py` 管真实执行检查。修改后用 `build.ps1` 重建 EXE。
