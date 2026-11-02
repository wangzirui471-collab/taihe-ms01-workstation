param([string]$BaseExe='', [string]$Output='')
$ErrorActionPreference='Stop'
$sourceRoot=Split-Path $PSScriptRoot
if(!$Output){$Output=Join-Path (Split-Path $sourceRoot) 'rebuilt'}
$baseFolder=Split-Path $sourceRoot
$realBase=Split-Path $sourceRoot
if(!$BaseExe -and !(Test-Path (Join-Path $baseFolder 'runtime/python.exe')) -and !(Test-Path (Join-Path $realBase 'runtime/python.exe'))){$candidate=Join-Path $realBase 'MS01_Workstation.exe';if(Test-Path $candidate){$BaseExe=$candidate}else{$BaseExe=Join-Path $realBase 'outputs\performance30\MS01_FluidPreview.exe'}}
if($BaseExe){$BaseExe=[IO.Path]::GetFullPath($BaseExe)}
New-Item -ItemType Directory -Path $Output -Force | Out-Null
$Output=[IO.Path]::GetFullPath($Output)
$buildFolder=Join-Path (Split-Path $Output) ('.'+(Split-Path $Output -Leaf)+'_build')
New-Item -ItemType Directory -Path $buildFolder -Force|Out-Null
$payloadPath=Join-Path $buildFolder 'workstation_payload.zip'
$uiPath=Join-Path $buildFolder 'StationUI.build.exe'
$exePath=Join-Path $Output 'MS01_Workstation.exe'
$utf8=New-Object Text.UTF8Encoding($false)
$compiler='C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$uiNames=@('StationLayout.cs','StationConnection.cs','StationProjectFiles.cs','StationPreview.cs','StationDiagnostics.cs','StationProgram.cs','StationShell.cs','StationRoi.cs','StationReplay.cs','ProcessJob.cs','StationRenderer.cs','StationAnnotator.cs')
$uiSources=@($uiNames|ForEach-Object {Join-Path $PSScriptRoot $_})
& $compiler /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll /reference:System.Management.dll ('/win32manifest:'+(Join-Path $PSScriptRoot 'StationUI.manifest')) ('/out:'+$uiPath) @uiSources
if($LASTEXITCODE -ne 0){throw 'Front-end compilation failed'}
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
if($BaseExe){
    $assembly=[Reflection.Assembly]::Load([IO.File]::ReadAllBytes($BaseExe))
    $embedded=$assembly.GetManifestResourceStream('MS01.Payload.zip')
    if(!$embedded){throw 'Base EXE has no supported payload; use the complete portable folder'}
    $stream=[IO.File]::Create($payloadPath)
    try{$embedded.CopyTo($stream)}finally{$embedded.Dispose();$stream.Dispose()}
}else{
    $stream=[IO.File]::Create($payloadPath);$baseZip=New-Object IO.Compression.ZipArchive($stream,[IO.Compression.ZipArchiveMode]::Create)
    try{foreach($top in @('runtime','app','config','source')){
        $folder=Join-Path $baseFolder $top;if(!(Test-Path $folder)){continue}
        foreach($file in Get-ChildItem -LiteralPath $folder -File -Recurse){
            if($file.FullName -match '[\\/](__pycache__|mpl-cache|native_runtime)[\\/]'){continue}
            $relative=$file.FullName.Substring($baseFolder.Length).TrimStart('\','/').Replace('\','/')
            [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($baseZip,$file.FullName,('MS01_Windows_Portable/'+$relative),[IO.Compression.CompressionLevel]::Optimal)|Out-Null
        }
    }}finally{$baseZip.Dispose();$stream.Dispose()}
}
$zip=[IO.Compression.ZipFile]::Open($payloadPath,[IO.Compression.ZipArchiveMode]::Update)
$prefix='MS01_Windows_Portable/'
function Add-File([string]$source,[string]$target){$old=$zip.GetEntry($target);if($old){$old.Delete()};[IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,$source,$target,[IO.Compression.CompressionLevel]::Optimal)|Out-Null}
function Add-Text([string]$target,[string]$value){$old=$zip.GetEntry($target);if($old){$old.Delete()};$entry=$zip.CreateEntry($target);$s=$entry.Open();try{$bytes=$utf8.GetBytes($value);$s.Write($bytes,0,$bytes.Length)}finally{$s.Dispose()}}
$modules=@('atomic_json','body_acquisition','body_stability','camera_session','capture_status','classic_hands','classic_hands_v4','depth_fusion','detail_geometry','full_hand21','frame_adaptation','test_frame_adaptation','gpu_body','test_gpu_body','ir_depth_view','test_ir_depth_view','ir_quality','leg_refinement','live_frames','ms01_detail_viewer','ms01_detail_viewer_v4','ms01_live_v2','partial_body','performance_runtime','person_features','person_tracker','pose_ranges','rtm_hand21','roi_counter','session_recorder','gesture','pose_metrics','yolo_body')
$projectFolder=Join-Path $Output 'source';New-Item -ItemType Directory -Path (Join-Path $projectFolder 'thview_station') -Force|Out-Null
try{
    foreach($obsolete in @('app/thview_station/StationUI.cs','source/thview_station/StationUI.cs')){$entry=$zip.GetEntry($prefix+$obsolete);if($entry){$entry.Delete()}}
    foreach($name in $modules){$file=Join-Path $sourceRoot ($name+'.py');Add-File $file ($prefix+'app/'+$name+'.py');Add-File $file ($prefix+'source/'+$name+'.py');if([IO.Path]::GetFullPath($file) -ne (Join-Path $projectFolder ($name+'.py'))){Copy-Item -LiteralPath $file -Destination (Join-Path $projectFolder ($name+'.py')) -Force}}
    foreach($file in Get-ChildItem -LiteralPath $PSScriptRoot -File){if($file.Extension -notin @('.py','.cs','.ps1','.md','.json')){continue};Add-File $file.FullName ($prefix+'app/thview_station/'+$file.Name);Add-File $file.FullName ($prefix+'source/thview_station/'+$file.Name);$target=Join-Path $projectFolder ('thview_station/'+$file.Name);if([IO.Path]::GetFullPath($file.FullName) -ne [IO.Path]::GetFullPath($target)){Copy-Item -LiteralPath $file.FullName -Destination $target -Force}}
    Add-File $uiPath ($prefix+'app/StationUI.exe')
    if(Test-Path (Join-Path $sourceRoot 'body-gpu-models')){foreach($model in Get-ChildItem -LiteralPath (Join-Path $sourceRoot 'body-gpu-models') -Recurse -File){
        if($model.Extension -eq '.zip'){continue}
        $relative=$model.FullName.Substring((Join-Path $sourceRoot 'body-gpu-models').Length).TrimStart('\','/')
        Add-File $model.FullName ($prefix+'app/body-gpu-models/'+$relative.Replace('\','/'))
    }}elseif(!$zip.GetEntry($prefix+'app/body-gpu-models/person/model.onnx') -or !$zip.GetEntry($prefix+'app/body-gpu-models/wholebody/model.onnx')){throw 'GPU body weights missing from local models and base package'}
    $native=Join-Path $sourceRoot 'windows_capture/ms01_capture_win.exe'
    if(Test-Path $native){Add-File $native ($prefix+'app/windows_capture/ms01_capture_win.exe')}
    foreach($name in @('ms01_capture_win.cpp','MS01SingleFile.manifest')){$file=Join-Path $sourceRoot $name;if(Test-Path $file){Add-File $file ($prefix+'source/'+$name);if([IO.Path]::GetFullPath($file) -ne (Join-Path $projectFolder $name)){Copy-Item -LiteralPath $file -Destination (Join-Path $projectFolder $name) -Force}}}
    Add-File (Join-Path $PSScriptRoot 'README.md') ($prefix+'source/README.md')
    # 操作手册比源码 README 长得多（含标定、模型选择、验收边界、录制回放）。以前无条件
    # 用 README.md 覆盖 使用教程.md，出一次包就把手册换成薄版本，而且没人会发现。
    $manual=Join-Path $PSScriptRoot '使用教程.md'
    if(!(Test-Path $manual)){$manual=Join-Path $PSScriptRoot 'README.md'}
    Copy-Item -LiteralPath $manual -Destination (Join-Path $Output '使用教程.md') -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'GPU运行教程.md') -Destination (Join-Path $Output 'GPU运行教程.md') -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination (Join-Path $projectFolder 'README.md') -Force
    [IO.File]::WriteAllText((Join-Path $Output '工程导航.md'),"# 源码入口`n`n打开 [完整工程导航](source/thview_station/工程导航.md) 查看每个文件的职责。`n`n用 VS Code 打开同目录 MS01_Workstation.code-workspace，可以直接浏览 source 下的源码。`n",$utf8)
    [IO.File]::WriteAllText((Join-Path $projectFolder '工程导航.md'),"# 源码入口`n`n打开 [完整工程导航](thview_station/工程导航.md) 查看每个文件的职责。`n",$utf8)
    $workspace=@{folders=@(@{name='MS01 source';path='source'});settings=@{'files.exclude'=@{'**/__pycache__'=$true;'**/*.exe'=$true;'**/*.obj'=$true}}}|ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText((Join-Path $Output 'MS01_Workstation.code-workspace'),$workspace,$utf8)
    Add-Text ($prefix+'config/station.json') '{"camera_transport":"usb","camera_fps":0,"remote_url":"","temperature_capability":"not_provided","preview_target_fps":30}'
    # 双画面（A 方案核心卖点）默认开；不继承打包机上的临时开关状态。
    Add-Text ($prefix+'config/dual_pane.txt') 'on'
    $manifest=New-Object 'System.Collections.Generic.List[string]'
    foreach($entry in @($zip.Entries | Sort-Object FullName)){
        if($entry.FullName -eq $prefix+'SHA256SUMS.txt' -or $entry.FullName.EndsWith('/')){continue}
        if(!$entry.FullName.StartsWith($prefix)){throw 'Invalid archive root'}
        $s=$entry.Open();$sha=[Security.Cryptography.SHA256]::Create();try{$hash=[BitConverter]::ToString($sha.ComputeHash($s)).Replace('-','').ToLowerInvariant()}finally{$sha.Dispose();$s.Dispose()}
        $manifest.Add($hash+'  '+$entry.FullName.Substring($prefix.Length))
    }
    Add-Text ($prefix+'SHA256SUMS.txt') ($manifest -join "`n")
}finally{$zip.Dispose()}
$filesFolder=Join-Path $Output 'files'
if(Test-Path $filesFolder){throw 'Portable files folder already exists; choose a fresh output directory'}
New-Item -ItemType Directory -Path $filesFolder -Force|Out-Null
$payload=[IO.Compression.ZipFile]::OpenRead($payloadPath)
try{foreach($entry in $payload.Entries){
    if($entry.FullName.EndsWith('/')){continue}
    if(!$entry.FullName.StartsWith($prefix)){throw 'Invalid portable archive root'}
    $relative=$entry.FullName.Substring($prefix.Length)
    $target=[IO.Path]::GetFullPath((Join-Path $filesFolder $relative))
    if(!$target.StartsWith($filesFolder+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){throw 'Unsafe portable path'}
    New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($target)) -Force|Out-Null
    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$target,$false)
}}finally{$payload.Dispose()}
foreach($name in @('MS01.exe','MS01_Workstation.exe')){
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ /reference:System.Windows.Forms.dll ('/win32manifest:'+(Join-Path $sourceRoot 'MS01SingleFile.manifest')) ('/out:'+(Join-Path $Output $name)) (Join-Path $PSScriptRoot 'PortableLauncher.cs')
    if($LASTEXITCODE -ne 0){throw 'Portable launcher compilation failed'}
}
Unblock-File -LiteralPath $exePath
$externalGpu=Join-Path (Split-Path $sourceRoot) 'gpu-deps'
if(Test-Path -LiteralPath $externalGpu){Copy-Item -LiteralPath $externalGpu -Destination (Join-Path $Output 'gpu-deps') -Recurse -Force}
$record=@{exe=(Join-Path $Output 'MS01.exe');launcher_bytes=(Get-Item (Join-Path $Output 'MS01.exe')).Length;exe_sha256=(Get-FileHash -LiteralPath (Join-Path $Output 'MS01.exe')).Hash.ToLowerInvariant();single_file=$false;source=$projectFolder;remote_gpu_field_test='NOT_RUN';soc_temperature='SDK_INTERFACE_UNAVAILABLE';full_body_hand_30hz='NOT_PASSED'}
[IO.File]::WriteAllText((Join-Path $Output 'build.json'),($record|ConvertTo-Json),$utf8)
$record|ConvertTo-Json
