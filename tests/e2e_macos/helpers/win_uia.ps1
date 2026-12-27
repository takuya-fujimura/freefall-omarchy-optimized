# UI Automation checks for the real-tasks set on Windows (scripts/e2e/real_words.py).
# Exit 0 when the check passes, 1 when it does not.
#
#   win_uia.ps1 -Mode window -Title Notepad -Proc notepad
#       a top-level window whose name contains Title, or that belongs to Proc
#   win_uia.ps1 -Mode front -Title Calculator -Proc CalculatorApp
#       the foreground window is that window
#   win_uia.ps1 -Mode value -Title Calculator -Proc CalculatorApp -Text "Display is 4" [-Match contains]
#       some element in that window has this value or name
param(
    [Parameter(Mandatory = $true)][ValidateSet("window", "front", "value")][string]$Mode,
    [string]$Title = "",
    [string]$Proc = "",
    [string]$Text = "",
    [ValidateSet("equals", "contains")][string]$Match = "equals"
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class E2EUser32 {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@

$pids = @()
if ($Proc) {
    $pids = @(Get-Process -Name $Proc -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
    # A Store app's frame (ApplicationFrameHost) can stay listed after the app
    # itself quit: with no process of the app, its window is not open.
    if ($pids.Count -eq 0) { exit 1 }
}

function Get-Windows {
    $root = [Windows.Automation.AutomationElement]::RootElement
    $all = $root.FindAll([Windows.Automation.TreeScope]::Children, [Windows.Automation.Condition]::TrueCondition)
    foreach ($w in $all) {
        $name = $w.Current.Name
        if (($Title -and $name -like "*$Title*") -or ($pids -contains $w.Current.ProcessId)) { $w }
    }
}

function Test-Value([string]$v) {
    if ($null -eq $v -or $v -eq "") { return $false }
    if ($Match -eq "contains") { return $v.Contains($Text) }
    return $v -eq $Text
}

$windows = @(Get-Windows)
if ($Mode -eq "window") {
    if ($windows.Count -gt 0) { exit 0 } else { exit 1 }
}
if ($Mode -eq "front") {
    $fg = [E2EUser32]::GetForegroundWindow()
    foreach ($w in $windows) {
        if ([IntPtr]$w.Current.NativeWindowHandle -eq $fg) { exit 0 }
    }
    exit 1
}
foreach ($w in $windows) {
    $els = $w.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $els) {
        if (Test-Value $e.Current.Name) { exit 0 }
        try {
            $vp = $e.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
            if (Test-Value $vp.Current.Value) { exit 0 }
        } catch { }
        try {
            $tp = $e.GetCurrentPattern([Windows.Automation.TextPattern]::Pattern)
            if (Test-Value $tp.DocumentRange.GetText(100000)) { exit 0 }
        } catch { }
    }
}
exit 1
