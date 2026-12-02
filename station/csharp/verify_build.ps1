# 构建后自检：确认新档位与 GPU 依赖真的进了产物
# 用法：powershell -ExecutionPolicy Bypass -File verify_build.ps1
$ErrorActionPreference = 'Stop'
$files = Split-Path $PSScriptRoot -Parent          # ...\files
$rebuilt = Join-Path $files 'rebuilt'
$problems = @()

function Check($ok, $label, $detail) {
    if ($ok) { Write-Host ('  OK   ' + $label) }
    else { Write-Host ('  FAIL ' + $label + '  ' + $detail) -ForegroundColor Red; $script:problems += $label }
}

Write-Host '== 1. 构建产物 =='
$exe = Join-Path $rebuilt 'MS01_Workstation.exe'
Check (Test-Path $exe) 'MS01_Workstation.exe 存在' $exe
if (Test-Path $exe) {
    $age = (Get-Date) - (Get-Item $exe).LastWriteTime
    Check ($age.TotalMinutes -lt 30) '产物是刚构建的（30 分钟内）' ('文件时间 ' + (Get-Item $exe).LastWriteTime)
}

Write-Host '== 2. 载荷内的新模块 =='
$payloadApp = Join-Path $rebuilt 'files\app'
foreach ($name in @('yolo_hand21.py', 'body_hands.py', 'hand_thermal.onnx', 'yolo_all.onnx')) {
    Check (Test-Path (Join-Path $payloadApp $name)) ('载荷含 ' + $name) '跑 build.ps1 前请确认 files\app 里已有该文件'
}

Write-Host '== 3. GPU 依赖 =='
$gpuDeps = Join-Path $payloadApp 'gpu-deps'
Check (Test-Path (Join-Path $gpuDeps 'onnxruntime')) 'gpu-deps\onnxruntime 存在' $gpuDeps
$rt = Join-Path $rebuilt 'files\runtime\python.exe'
if (-not (Test-Path $rt)) { $rt = Join-Path $files 'runtime\python.exe' }
if (Test-Path $rt) {
    $out = & $rt -c "import sys;sys.path.insert(0,r'$gpuDeps');import onnxruntime as o;print(','.join(o.get_available_providers()))" 2>&1
    Check ($out -match 'DmlExecutionProvider|CUDAExecutionProvider') ('GPU provider 可用：' + $out) '只有 CPUExecutionProvider'
}

Write-Host '== 4. 界面档位常量 =='
$layout = Get-Content (Join-Path $PSScriptRoot 'StationLayout.cs') -Raw
Check ($layout -match 'AddHandModel\("from_body"') '手部档含 from_body' 'StationLayout.cs 未包含'
Check ($layout -match 'AddBodyModel\("yolo_all"') '人体档含 yolo_all' 'StationLayout.cs 未包含'
$modules = Get-Content (Join-Path $PSScriptRoot 'build.ps1') -Raw
Check ($modules -match "'yolo_hand21','body_hands'") '打包清单含新模块' 'build.ps1 模块清单缺项'

Write-Host ''
if ($problems.Count -eq 0) { Write-Host '全部通过' -ForegroundColor Green }
else { Write-Host ('未通过 ' + $problems.Count + ' 项：' + ($problems -join ', ')) -ForegroundColor Red; exit 1 }
