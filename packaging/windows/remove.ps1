# Invoked by the desktop only after the user confirms uninstall.
$ErrorActionPreference = 'Stop'
$failures = [System.Collections.Generic.List[string]]::new()
$exe = $env:LB_EXE
$folder = Split-Path -Parent $exe
function Test-ManagedBinary([string]$path) {
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    $file = Get-Item -LiteralPath $path -Force
    return !($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
        $file.VersionInfo.ProductName -eq '研讯 · Lab Brief' -and $file.VersionInfo.OriginalFilename -eq 'LabBrief.exe'
}
function Remove-MatchingInstall([string]$folderPath, [string]$fileName) {
    $binary = Join-Path $folderPath $fileName
    if (!(Test-ManagedBinary $binary)) { return }
    foreach ($doc in @('Quickstart.pdf', 'Windows-Readme.txt')) {
        $path = Join-Path $folderPath $doc
        $hash = if ($doc -eq 'Quickstart.pdf') { $env:LB_GUIDE } else { $env:LB_README }
        if ((Test-Path -LiteralPath $path -PathType Leaf) -and
            !((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -and
            (Get-FileHash -LiteralPath $path).Hash -eq $hash) {
            Remove-Item -LiteralPath $path -Force
        }
    }
    Remove-Item -LiteralPath $binary -Force
    if (($folderPath -ne $folder -or $folder -eq (Join-Path $env:LOCALAPPDATA 'Programs\LabBrief')) -and
        !(Get-ChildItem -LiteralPath $folderPath -Force | Select-Object -First 1)) {
        [System.IO.Directory]::Delete($folderPath, $false)
    }
}
try {
    if ((Split-Path -Leaf $exe) -ne 'LabBrief.exe' -or !(Test-ManagedBinary $exe) -or
        (Get-FileHash -LiteralPath $exe).Hash -ne $env:LB_HASH) { throw '程序文件已变化' }
    for ($n = 0; $n -lt 60; ++$n) {
        if (!(Get-Process -Name LabBrief -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe })) { break }
        Start-Sleep -Milliseconds 500
    }
    if ($n -ge 60) { throw '程序仍在运行' }
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $entry = Get-ItemPropertyValue -LiteralPath $key -Name LabBriefPersonal -ErrorAction SilentlyContinue
    if ($entry -eq ([string][char]34 + $exe + [char]34 + ' --background')) {
        Remove-ItemProperty -LiteralPath $key -Name LabBriefPersonal
    }
    try {
        $task = Get-ScheduledTask -TaskPath '\' | Where-Object { $_.TaskName -eq 'LabBrief-Personal-Morning' }
        if ($task -and @($task.Actions).Count -eq 1 -and $task.Actions.Execute.Trim([char]34) -eq $exe -and
            $task.Actions.Arguments -eq '--background --scheduled') {
            Unregister-ScheduledTask -InputObject $task -Confirm:$false
        }
    } catch { $failures.Add('计划任务') }
    try {
        $shell = New-Object -ComObject WScript.Shell
        foreach ($location in @('DesktopDirectory','Programs','Startup')) {
            $dir = [Environment]::GetFolderPath($location)
            if (!$dir) { continue }
            foreach ($link in @('研讯.lnk','LabBrief.lnk','研讯 · Lab Brief.lnk')) {
                $path = Join-Path $dir $link
                if ((Test-Path -LiteralPath $path -PathType Leaf) -and $shell.CreateShortcut($path).TargetPath -eq $exe) {
                    Remove-Item -LiteralPath $path
                }
            }
        }
    } catch { $failures.Add('快捷方式') }
    if ($folder -eq (Join-Path $env:LOCALAPPDATA 'Programs\LabBrief')) {
        foreach ($stage in (Get-ChildItem -LiteralPath $folder -Directory -Force)) {
            if ($stage.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            if ($stage.Name -match '^staging-\d+\.\d+\.\d+(-final)?$') {
                Remove-MatchingInstall $stage.FullName 'LabBrief.exe'
            } elseif ($stage.Name -match '^\.labbrief-[a-z0-9_]+$') {
                Remove-MatchingInstall $stage.FullName 'Upgrade.exe'
            }
        }
    }
    if ((Get-FileHash -LiteralPath $exe).Hash -ne $env:LB_HASH) { throw '程序文件已变化' }
    Remove-MatchingInstall $folder 'LabBrief.exe'
} catch { $failures.Add('程序文件或启动设置') }
Add-Type -AssemblyName System.Windows.Forms
$message = if ($failures.Count) { '请手动检查未完成的清理项目。' + ($failures -join '、') }
           else { '已卸载当前研讯。其他目录中的免安装包和自行保存的文件不会被删除。' }
[void][System.Windows.Forms.MessageBox]::Show($message, '研讯')
