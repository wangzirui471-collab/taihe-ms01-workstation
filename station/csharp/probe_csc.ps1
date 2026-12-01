# 只做一件事：调用 C# 编译器并把它的真实输出落到日志里。
# 诊断用：build.ps1 只报 "Front-end compilation failed"，看不到编译器原因。
$ErrorActionPreference = 'Continue'
$here = $PSScriptRoot
$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$log = Join-Path $env:TEMP 'csc_probe.log'
$names = @('StationLayout.cs','StationConnection.cs','StationProjectFiles.cs','StationPreview.cs',
           'StationDiagnostics.cs','StationProgram.cs','StationShell.cs','StationReplay.cs',
           'ProcessJob.cs','StationRenderer.cs','StationAnnotator.cs','StationRoi.cs')
$sources = @($names | ForEach-Object { Join-Path $here $_ })
$out = Join-Path $env:TEMP 'csc_probe.exe'
$args = @('/nologo','/target:winexe','/platform:x64',
          '/reference:System.Windows.Forms.dll','/reference:System.Drawing.dll',
          '/reference:System.Web.Extensions.dll','/reference:System.Management.dll',
          ('/win32manifest:' + (Join-Path $here 'StationUI.manifest')),
          ('/out:' + $out)) + $sources
$all = & $csc @args 2>&1
$code = $LASTEXITCODE
$text = ($all | Out-String)
[IO.File]::WriteAllText($log, ("exit=" + $code + "`r`n" + $text), [Text.UTF8Encoding]::new($false))
Write-Host ("exit=" + $code)
if ($text.Length -gt 0) { Write-Host $text.Substring(0, [Math]::Min(1500, $text.Length)) }
Write-Host ("log -> " + $log)
