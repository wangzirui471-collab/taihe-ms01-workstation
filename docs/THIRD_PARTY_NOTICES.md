# Third-party notices

This portable folder contains copied, existing local installations; no new license is granted by this packaging step.

- CPython: Python Software Foundation License and bundled third-party terms. See runtime/LICENSE.txt.
- Python packages: original package metadata and license files remain under app/pose-win-deps. This includes MediaPipe, OpenCV, NumPy, Matplotlib and their dependencies. See each *.dist-info directory and package license files for the applicable terms and versions.
- MediaPipe model assets: pose_landmarker_full.task and hand_landmarker.task are included as the existing application model files. Consult the upstream MediaPipe model documentation and applicable terms before further distribution.
- RTMLib and ONNX Runtime: packages and license metadata retained under app/hand21-deps. The RTMDet nano hand detector and RTMPose Hand5 ONNX sources and SHA256 values are recorded in app/hand21-models/sources.json. RTMLib/MMPose source code is Apache-2.0; preserve the separate model/data provenance and applicable upstream terms. This is an experimental IR integration, not a claim about upstream model accuracy on MS01.
- Microsoft Visual C++ Redistributable DLLs: application-local CRT components copied from the Visual Studio 2019 x64 redistributable directory; Python's existing vcruntime DLLs are retained beside python.exe. These components remain subject to Microsoft's redistributable terms. The existing Visual Studio Redist notice, when available, is included in licenses/.
- Python-side C++ runtime support DLLs are copied from the installed Visual Studio 2022 x64 redistributable directory; the existing CPython vcruntime DLLs are preserved. Native capture remains a separate process using the SDK-matched runtime beside its executable.
- MS01 vendor SDK: th_driver_lib.dll, its matched opencv_world420.dll and config are copied from the existing SDK deployment. The vendor SDK is subject to its accompanying terms. No extra redistribution permission is asserted; the distributor is responsible for confirming the vendor's permission for the intended recipients.
- Ultralytics YOLO26n-pose: app/yolo26n-pose.onnx is an ONNX export of the official Ultralytics yolo26n-pose pretrained weight, used only as a close-range body detector. The Ultralytics open-source project is AGPL-3.0 (https://github.com/ultralytics/ultralytics); the included weight's SHA256 is recorded in SHA256SUMS.txt. Confirm the obligations that apply before redistributing this package outside the intended recipients.
- The application and capture source retain their original authorship and applicable project terms; this package does not override those terms.

The SDK's matched OpenCV 4.2 DLL and the Python OpenCV package are separate dependencies and must both remain in place.
