#Requires -Version 7.0
# Explicit Windows integration test for a trusted portable build and build-module-fixtures.mjs output.
param(
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][string]$Sha256,
    [Parameter(Mandatory)][string]$Fixtures
)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This test requires Windows.' }
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$exe = (Resolve-Path -LiteralPath $Executable).Path
$packages = (Resolve-Path -LiteralPath $Fixtures).Path
if ((Get-FileHash -LiteralPath $exe).Hash -ne $Sha256) { throw 'Unexpected portable executable.' }
$manifest = Get-Content -Raw -LiteralPath "$(Split-Path $exe)/bundled-modules/app-manifest.json" | ConvertFrom-Json
if ($manifest.modules.Count -ne 0) { throw 'Use an empty portable distribution.' }
$index = Get-Content -Raw -LiteralPath "$packages/fixtures.json" | ConvertFrom-Json
if (-not $index.testFixtures -or $index.packages.Count -ne 5) { throw 'Expected the five desktop fixtures.' }

$data = (New-Item -ItemType Directory -Path "$repo/.cache/desktop-crash-$([guid]::NewGuid().ToString('N').Substring(0, 12))").FullName
Write-Host "Isolated directory: $data"
$config = New-Item -ItemType Directory -Path "$data/config/framework"
$settings = Get-Content -Raw -LiteralPath "$repo/config/framework/defaults.json" | ConvertFrom-Json
$settings.packageUpdates.autoPrompt = $false
$settings.packageUpdates.remoteCheckEnabled = $false
$settings | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath "$config/settings.json" -Encoding utf8NoBOM
$log = "$data/logs/framework.jsonl"
$registry = "$data/module-packages/registry.json"

function Start-PortableTest([string]$Mode) {
    # Use the same direct child-process model as smoke.mjs. Keep overrides local to this process.
    $info = [Diagnostics.ProcessStartInfo]::new($exe, $Mode)
    $info.WorkingDirectory = $data
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.WindowStyle = 'Hidden'
    $info.Environment['OPENDESK_DATA_DIR'] = $data
    $info.Environment['OPENDESK_MODULE_FIXTURES'] = $packages
    $info.Environment['WEBVIEW2_USER_DATA_FOLDER'] = "$data/webview"
    $info.Environment['TEMP'] = $data
    $info.Environment['TMP'] = $data
    foreach ($name in 'OPENDESK_WORKER_SOURCE', 'OPENDESK_PYTHON', 'PYTHONHOME', 'PYTHONPATH') {
        [void]$info.Environment.Remove($name)
    }
    [Diagnostics.Process]::Start($info)
}

function Test-Selection([string]$Group, [string]$Id, [string]$Version) {
    $item = $state.$Group.$Id
    $fixture = $index.packages | Where-Object { $_.id -eq $Id -and $_.version -eq $Version }
    if (-not $item.enabled -or $item.version -ne $Version -or $item.digest -ne $fixture.sha256) {
        throw "Unexpected $Group for $Id. Expected $Version."
    }
}

$markers = @{}
$workers = @()
$desktop = Start-PortableTest '--module-smoke'
try {
    # The worker starts before the selection is committed. Wait for the latter.
    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    do {
        if ($desktop.HasExited) { throw "Desktop exited before the interruption point: $($desktop.ExitCode)" }
        if ([DateTime]::UtcNow -gt $deadline) { throw 'Timed out waiting for the unconfirmed selection.' }
        Start-Sleep -Milliseconds 100
    } until ((Test-Path -LiteralPath $log) -and
        (Select-String -LiteralPath $log -Pattern 'moduleId=test-lab version=1\.2\.0 digest=.*"event":"module\.selected"' -Quiet))

    $state = Get-Content -LiteralPath $registry -Raw | ConvertFrom-Json
    Test-Selection 'selections' 'test-lab' '1.2.0'
    Test-Selection 'confirmed' 'test-lab' '1.0.0'
    Test-Selection 'selections' 'test-extra' '1.0.0'
    # test-extra has served worker requests, but its iframe has not been opened yet.
    if ($state.confirmed.'test-extra') { throw 'Worker readiness must not confirm an unopened iframe.' }
    if ($state.imports.Count -ne 5 -or $state.versions.Count -ne 4) { throw 'Unexpected receipt or version count.' }
    $before = (Get-FileHash -LiteralPath $registry).Hash
    $children = @(Get-Process -Name module-worker -ErrorAction SilentlyContinue | Where-Object { $_.Parent.Id -eq $desktop.Id })
    foreach ($id in 'test-lab', 'test-extra') {
        $choice = $state.selections.$id
        $binary = [IO.Path]::GetFullPath("$data/module-packages/store/$id/$($choice.version)/$($choice.digest)/worker/module-worker.exe")
        $matchesByPath = @($children | Where-Object { $_.Path -eq $binary })
        if ($matchesByPath.Count -ne 1) { throw "Expected one live child for $id with the selected digest." }
        $worker = $matchesByPath[0]
        # Keep these handles across termination. Never stop workers by name or PID.
        if ($worker.SafeHandle.IsInvalid -or $worker.HasExited) { throw "Lost worker for $id." }
        $workers += $worker
        $marker = "$data/modules/$id/data/recovery.marker"
        $markers[$marker] = [guid]::NewGuid().ToString()
        [IO.File]::WriteAllText($marker, $markers[$marker])
        Write-Host "Owned $id $($choice.version) worker PID $($worker.Id)"
    }

    if ($desktop.HasExited -or ($workers.HasExited -contains $true) -or
        (Get-FileHash -LiteralPath $registry).Hash -ne $before) { throw 'Lost the interruption point.' }
    $desktop.Kill()
    if (-not $desktop.WaitForExit(5000) -or $desktop.ExitCode -eq 0) { throw 'Expected an abrupt desktop exit.' }
    foreach ($worker in $workers) {
        if (-not $worker.WaitForExit(5000)) { throw "Worker $($worker.Id) survived desktop termination." }
    }
    Write-Host "Interrupted host PID $($desktop.Id). Both workers exited."
} finally {
    if (-not $desktop.HasExited) { $desktop.Kill() }
    $desktop.Dispose()
    foreach ($worker in $workers) { $worker.Dispose() }
}

# Restart normally through the core smoke path. Re-running --module-smoke would re-import the fixtures.
$restarted = Start-PortableTest '--smoke-test'
try {
    if (-not $restarted.WaitForExit(65000)) { throw 'Restart timed out.' }
    if ($restarted.ExitCode -ne 0) { throw "Restart failed: $($restarted.ExitCode)" }
} finally {
    if (-not $restarted.HasExited) { $restarted.Kill() }
    $restarted.Dispose()
}
$report = Get-Content -LiteralPath "$data/smoke-result.json" -Raw | ConvertFrom-Json
if ($report.status -ne 'passed' -or -not $report.frontendMounted -or -not $report.ipc -or
    $report.workerStopped -ne 'stopped' -or (Select-String -LiteralPath $log -SimpleMatch '"modules.initialize"' -Quiet)) {
    throw 'Desktop, core worker or module registry failed to restart.'
}
if ((Get-FileHash -LiteralPath $registry).Hash -ne $before) { throw 'Restart changed the module registry.' }
foreach ($marker in $markers.Keys) {
    if ([IO.File]::ReadAllText($marker) -ne $markers[$marker]) { throw "Changed marker: $marker" }
}
foreach ($fixture in $index.packages) {
    $receipt = @($state.imports | Where-Object { $_.digest -eq $fixture.sha256 })
    $expected = if ($fixture.purpose -eq 'incompatible') { 'rejected' } else { 'installed' }
    if ($receipt.Count -ne 1 -or $receipt[0].status -ne $expected) { throw "Unexpected receipt for $($fixture.file)" }
    $stored = "$data/module-packages/imports/$($receipt[0].id)/original.ndpkg"
    if ((Get-FileHash -LiteralPath $stored).Hash -ne $fixture.sha256) { throw "Lost package $($fixture.file)" }
}
Write-Host "PASS: 1.2.0 selected, 1.0.0 confirmed, 5 receipts and both data markers preserved. Registry SHA256 $before"
