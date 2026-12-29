# File Explorer settings for the real-tasks set on Windows (scripts/e2e/real_words.py).
# Exit 0 when File Explorer shows the setting, 1 when it does not.
#
#   win_shell.ps1 -Mode show-ext -Show 0|1
#       "File name extensions" off (0) or on (1). A plain HideFileExt registry
#       write leaves explorer's cached setting as it was, so a run that showed
#       extensions left the next real-037 run starting with them shown while
#       the registry said hidden. This sets it through the shell (the way
#       Folder Options does), tells running windows, then opens a probe folder
#       in a new Explorer window and reads the probe file's name there
#       ("probe" hidden, "probe.txt" shown). When the window still shows the
#       old setting, explorer is restarted once (it reads the registry when it
#       starts) and the window is read again.
param(
    [Parameter(Mandatory = $true)][ValidateSet("show-ext")][string]$Mode,
    [Parameter(Mandatory = $true)][ValidateSet(0, 1)][int]$Show
)
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class E2EShell {
    [DllImport("shell32.dll")] public static extern void SHGetSetSettings(byte[] state, uint mask, [MarshalAs(UnmanagedType.Bool)] bool set);
    [DllImport("shell32.dll")] public static extern void SHChangeNotify(int eventId, uint flags, IntPtr item1, IntPtr item2);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageTimeout(
        IntPtr hWnd, uint msg, UIntPtr wParam, string lParam, uint flags, uint timeout, out UIntPtr result);
}
"@

$SSF_SHOWEXTENSIONS = 0x2  # SHELLSTATE's fShowExtensions: bit 1 of its first DWORD
$Advanced = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
$ProbeName = "e2e-ext-probe"
$Probe = Join-Path $env:TEMP $ProbeName
$Want = if ($Show -eq 1) { "probe.txt" } else { "probe" }

function Set-ShowExt {
    $state = New-Object byte[] 64
    if ($Show -eq 1) { $state[0] = 0x2 }
    [E2EShell]::SHGetSetSettings($state, $SSF_SHOWEXTENSIONS, $true)
    Set-ItemProperty -Path $Advanced -Name HideFileExt -Value (1 - $Show) -Type DWord
    $r = [UIntPtr]::Zero
    # WM_SETTINGCHANGE "ShellState" to every top-level window, then SHCNE_ASSOCCHANGED.
    [void][E2EShell]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero, "ShellState", 0x2, 5000, [ref]$r)
    [E2EShell]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero)
}

function Close-Probe {
    $s = New-Object -ComObject Shell.Application
    @($s.Windows()) | Where-Object { $_.LocationName -eq $ProbeName } | ForEach-Object { try { $_.Quit() } catch { } }
}

# The probe file's name as a new Explorer window shows it, or "" when none showed in time.
function Read-Probe {
    Close-Probe
    Start-Process explorer.exe $Probe
    $root = [Windows.Automation.AutomationElement]::RootElement
    $items = New-Object Windows.Automation.PropertyCondition(
        [Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::ListItem)
    $name = ""
    for ($i = 0; $i -lt 40 -and -not $name; $i++) {
        Start-Sleep -Milliseconds 250
        $wins = $root.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)
        foreach ($w in $wins) {
            if ($w.Current.Name -notlike "$ProbeName*") { continue }
            foreach ($e in $w.FindAll([Windows.Automation.TreeScope]::Descendants, $items)) {
                if ($e.Current.Name -like "probe*") { $name = $e.Current.Name; break }
            }
        }
    }
    Close-Probe
    return $name
}

New-Item -ItemType Directory -Force -Path $Probe | Out-Null
[IO.File]::WriteAllText((Join-Path $Probe "probe.txt"), "probe")
Set-ShowExt
$seen = Read-Probe
$how = "the shell setting"
if ($seen -ne $Want) {
    Stop-Process -Name explorer -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 4
    if (-not (Get-Process explorer -ErrorAction SilentlyContinue)) { Start-Process explorer.exe }
    Start-Sleep -Seconds 4
    $seen = Read-Probe
    $how = "an explorer restart"
}
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue -Path $Probe
if ($seen -ne $Want) {
    Write-Output "File Explorer shows the probe file as '$seen', want '$Want' (HideFileExt $(1 - $Show))"
    exit 1
}
Write-Output "File Explorer shows '$seen' after $how"
exit 0
