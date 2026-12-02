# 生成可发给客户的软件包：不含源码，Python 只保留 .pyc
#
# 用法（先跑 build.ps1 得到 files\rebuilt）：
#   .\make_customer_package.ps1
#   .\make_customer_package.ps1 -Source "D:\...\rebuilt" -Output "D:\...\customer" -SkipZip
#
# 为什么保留 entry.py / portable_start.py：启动器用 `python 某文件.py` 直接调用，
# 删掉这两个就跑不起来。它们只含参数解析与启动顺序，不含算法。
param(
    [string]$Source = '',
    [string]$Output = '',
    [switch]$SkipZip
)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$filesRoot = Split-Path (Split-Path $here -Parent) -Parent
if (!$Source) { $Source = Join-Path $filesRoot 'rebuilt' }
if (!(Test-Path $Source)) { throw "找不到构建产物：$Source`n请先运行 build.ps1。" }
if (!(Test-Path (Join-Path $Source 'files'))) { throw "$Source 下没有 files 目录，不是 build.ps1 的产物。" }
if (!$Output) { $Output = Join-Path $filesRoot 'customer' }

$python = Join-Path $Source 'files\runtime\python.exe'
if (!(Test-Path $python)) { throw "缺少 $python，无法编译 .pyc。" }

# 复制时就跳过这些，不要先拷几百 MB 再删
$skipNames = @('source', 'outputs', '__pycache__', 'mpl-cache', 'native_runtime', '.git')
function Copy-Tree([string]$From, [string]$To) {
    New-Item -ItemType Directory -Path $To -Force | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $From -Force) {
        if ($skipNames -contains $item.Name) { continue }
        # 编辑过程中留下的源码备份不能进客户包
        if ($item.Name -like '*.bak*' -or $item.Name -like '*.orig') { continue }
        $dest = Join-Path $To $item.Name
        if ($item.PSIsContainer) { Copy-Tree $item.FullName $dest }
        else { Copy-Item -LiteralPath $item.FullName -Destination $dest -Force }
    }
}

Write-Host "== 复制到 $Output（跳过 source / outputs / 缓存）" -ForegroundColor Cyan
if (Test-Path $Output) { Remove-Item $Output -Recurse -Force }
Copy-Tree $Source $Output
$filesOut = Join-Path $Output 'files'

# 以脚本方式被调用的文件必须留 .py：启动器用 `python 某文件.py` 直接调它们，
# 编成 .pyc 后调用方找不到入口（客户版曾因此报“找不到本机识别入口”）。
$keep = @('entry.py', 'portable_start.py', 'gpu_selfcheck.py')

# build.ps1 会把 C# 界面源码、构建脚本和文档一起塞进 app\thview_station，
# 这些在客户包里没有任何用处，但会泄露实现。复制完立刻清掉。
$uiSrc = Join-Path $filesOut 'app\thview_station'
if (Test-Path $uiSrc) {
    $leaked = @(Get-ChildItem $uiSrc -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.cs', '.ps1', '.md', '.cpp') })
    foreach ($f in $leaked) { Remove-Item -LiteralPath $f.FullName -Force }
    if ($leaked.Count) { Write-Host "  清除 $($leaked.Count) 个界面源码/构建脚本" }
}

Write-Host "== 编译 .py 为 .pyc" -ForegroundColor Cyan
$targets = @((Join-Path $filesOut 'app'), (Join-Path $filesOut 'app\thview_station'))
$pyCount = 0
foreach ($t in $targets) {
    if (!(Test-Path $t)) { continue }
    # 只编译本目录的 .py；递归会把 pose-win-deps 里第三方测试文件也编进来（语法错误导致整批失败）
    $pyFiles=@(Get-ChildItem $t -Filter *.py -File | Where-Object { $keep -notcontains $_.Name } | Select-Object -ExpandProperty FullName)
    if($pyFiles.Count -gt 0){& $python -m compileall -b -q @pyFiles 2>&1 | Out-Null}
    else{$global:LASTEXITCODE=0}
    if ($LASTEXITCODE -ne 0) { throw "compileall 失败：$t" }
    $pyCount += $pyFiles.Count
}
Write-Host "  已编译 $pyCount 个 .py"

# 其余 .py 移出包外（不删，误操作可回退），只留 .pyc
$quarantine = Join-Path (Split-Path $Output -Parent) ((Split-Path $Output -Leaf) + "_sources")
$removed = 0
foreach ($t in $targets) {
    if (!(Test-Path $t)) { continue }
    foreach ($f in Get-ChildItem $t -Filter *.py -File) {
        if ($keep -contains $f.Name) { continue }
        New-Item -ItemType Directory -Path $quarantine -Force | Out-Null
        $rel = $f.FullName.Substring($filesOut.Length).TrimStart("\")
        $dest = Join-Path $quarantine $rel
        New-Item -ItemType Directory -Path (Split-Path $dest -Parent) -Force | Out-Null
        Move-Item -LiteralPath $f.FullName -Destination $dest -Force
        $removed++
    }
}

# 主程序单独处理：字节码改名为 *_impl.pyc，再放一个不含逻辑的转交入口。
# 这样包内既没有算法源码，启动器又能按 `.py` 文件名找到入口。
$appDir = Join-Path $filesOut 'app'
$viewPyc = Join-Path $appDir 'ms01_detail_viewer_v4.pyc'
$viewImpl = Join-Path $appDir 'ms01_viewer_impl.pyc'
if (Test-Path $viewPyc) {
    if (Test-Path $viewImpl) { Remove-Item $viewImpl -Force }
    Move-Item $viewPyc $viewImpl -Force
    $stub = @'
"""客户版入口：实现已编译为同目录的 ms01_viewer_impl.pyc，这里只做转交。

启动器用 `python 某文件.py` 的形式调用，所以必须存在同名 .py；源码不外发，
这里不含任何业务逻辑。

必须用 importlib 以「模块」方式加载，**不能** runpy.run_path(run_name="__main__")。
用 __main__ 时 pyc 末尾的 `if __name__ == "__main__": main()` 会立刻执行，于是
entry.py 里一句 `from ms01_detail_viewer_v4 import DetailEngine` 就会去解析宿主
进程的 sys.argv（收到 server / --provider / --body-backend 等参数），argparse
报 unrecognized arguments 后 SystemExit(2)，客户版双击即闪退。
"""
import importlib.util
import os
import sys


def _patch_cv_unicode() -> None:
    """让 cv2 能读写中文路径。

    Windows 版 OpenCV 的文件接口走 ANSI，路径里带中文时 imwrite 会静默返回
    False：预览图、深度图、手部截图全部写不出来，界面就只剩黑屏。
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return
    if getattr(cv2, "_ms01_unicode_patched", False):
        return

    original_imwrite = cv2.imwrite
    original_imread = cv2.imread

    def imwrite(filename, img, params=None):
        path = os.fspath(filename)
        if all(ord(ch) < 128 for ch in path):
            return original_imwrite(filename, img, params or [])
        extension = os.path.splitext(path)[1] or ".png"
        try:
            ok, buffer = cv2.imencode(extension, img, params or [])
        except Exception:
            return False
        if not ok:
            return False
        try:
            folder = os.path.dirname(path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(buffer.tobytes())
            return True
        except OSError:
            return False

    def imread(filename, flags=cv2.IMREAD_COLOR):
        path = os.fspath(filename)
        if all(ord(ch) < 128 for ch in path):
            return original_imread(filename, flags)
        try:
            data = np.fromfile(path, dtype=np.uint8)
        except OSError:
            return None
        if data.size == 0:
            return None
        return cv2.imdecode(data, flags)

    cv2.imwrite = imwrite
    cv2.imread = imread
    cv2._ms01_unicode_patched = True


_patch_cv_unicode()

_here = os.path.dirname(os.path.abspath(__file__))
_IMPL = os.path.join(_here, "ms01_viewer_impl.pyc")

_spec = importlib.util.spec_from_file_location("ms01_viewer_impl", _IMPL)
_impl = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("ms01_viewer_impl", _impl)
_spec.loader.exec_module(_impl)

# 转发全部公开符号，让 `import ms01_detail_viewer_v4` 与直接跑 pyc 等价，
# entry.py / server.py 取的 DetailEngine、attach_heads 等都能拿到。
globals().update({_name: _value for _name, _value in vars(_impl).items()
                  if not _name.startswith("__")})

if __name__ == "__main__":
    _impl.main()
'@
    [IO.File]::WriteAllText((Join-Path $appDir 'ms01_detail_viewer_v4.py'), $stub, (New-Object Text.UTF8Encoding($false)))
}
Write-Host "  移出 $removed 个 .py，主程序改为转交入口"
Write-Host "  删除 $removed 个 .py，保留 $($keep -join ', ')"

Write-Host "== 校验" -ForegroundColor Cyan
$problems = @()
foreach ($name in @('hand_assoc', 'yolo_hand21', 'body_hands', 'yolo_body')) {
    if (!(Test-Path (Join-Path $filesOut "app\$name.pyc"))) { $problems += "缺 $name.pyc" }
    if (Test-Path (Join-Path $filesOut "app\$name.py")) { $problems += "$name.py 未删除" }
}
# 主程序：字节码在 _impl.pyc，入口是转交用的 .py
if (!(Test-Path (Join-Path $filesOut 'app\ms01_viewer_impl.pyc'))) { $problems += '缺 ms01_viewer_impl.pyc' }
$stubPath = Join-Path $filesOut 'app\ms01_detail_viewer_v4.py'
if (!(Test-Path $stubPath)) { $problems += '缺转交入口 ms01_detail_viewer_v4.py' }
elseif ((Get-Content $stubPath -Raw).Length -gt 800) { $problems += '转交入口被源码覆盖' }
# 编辑期的源码备份不能残留
$bak = @(Get-ChildItem (Join-Path $filesOut 'app') -Recurse -File -Include *.bak_*, *.orig -ErrorAction SilentlyContinue)
if ($bak.Count) { $problems += "有 $($bak.Count) 个源码备份残留" }
$leftSrc = @()
foreach ($t in $targets) { if (Test-Path $t) { $leftSrc += @(Get-ChildItem $t -Filter *.py -File | Where-Object { $keep -notcontains $_.Name -and $_.Name -ne 'ms01_detail_viewer_v4.py' }) } }
if ($leftSrc) { $problems += "仍有 $($leftSrc.Count) 个 .py 未清" }
if (Test-Path (Join-Path $filesOut 'source')) { $problems += 'source 目录仍在' }
# 第三方依赖目录（pose-win-deps / gpu-deps）自带 .cpp/.ps1 属正常，只看自家目录
$leakFiles = @(Get-ChildItem (Join-Path $filesOut 'app') -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in @('.cs', '.cpp') -and $_.FullName -notmatch '\\(pose-win-deps|gpu-deps|hand21-deps)\\' })
if ($leakFiles.Count) { $problems += "客户包含 $($leakFiles.Count) 个源码文件" }
foreach ($exe in @('MS01.exe', 'MS01_Workstation.exe')) {
    if (!(Test-Path (Join-Path $Output $exe))) { $problems += "缺 $exe" }
}
if ($problems.Count) {
    Write-Host ('  未通过：' + ($problems -join '; ')) -ForegroundColor Red
    exit 1
}

Write-Host '  校验通过' -ForegroundColor Green

if (!$SkipZip) {
    $zip = Join-Path (Split-Path $Output -Parent) ((Split-Path $Output -Leaf) + '.zip')
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path (Join-Path $Output '*') -DestinationPath $zip -CompressionLevel Optimal
    Write-Host ("== 打包完成：" + $zip + "  " + [math]::Round((Get-Item $zip).Length / 1MB, 1) + " MB") -ForegroundColor Green
}
Write-Host ''
Write-Host '把这个目录（或 zip）发给客户：双击 MS01.exe 即可，无需安装，也不含源码。'