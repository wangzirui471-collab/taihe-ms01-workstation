$ErrorActionPreference = 'Stop'
$dir = 'D:\MS01_Workstation_20261029'
$exe = Join-Path $dir 'MS01_Workstation.exe'
$loose = Join-Path $dir 'workstation_payload.zip'
$record = Get-Content -LiteralPath (Join-Path $dir 'build.json') -Raw | ConvertFrom-Json
$assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($exe))
$stream = $assembly.GetManifestResourceStream('MS01.Payload.zip')
$temp = Join-Path $dir 'embedded_payload.check.zip'
$file = [IO.File]::Create($temp)
$stream.CopyTo($file)
$file.Dispose(); $stream.Dispose()
$embedded = (Get-FileHash -LiteralPath $temp -Algorithm SHA256).Hash.ToLowerInvariant()
$onDisk = (Get-FileHash -LiteralPath $loose -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Output ("embedded=" + $embedded)
Write-Output ("loose_on_disk=" + $onDisk)
Write-Output ("build_json=" + $record.payload_sha256)
if ($embedded -ne $onDisk) {
    Copy-Item -LiteralPath $temp -Destination $loose -Force
    Write-Output 'ACTION=loose payload replaced with the copy actually embedded in the EXE'
} else {
    Write-Output 'ACTION=none'
}
Remove-Item -LiteralPath $temp -Force
Write-Output ("after_refresh=" + (Get-FileHash -LiteralPath $loose -Algorithm SHA256).Hash.ToLowerInvariant())
