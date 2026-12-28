# Installs the built app as an ordinary user would, starts it, and asks its worker for its state. For a throwaway Windows, not for a computer with ADM on it.
$ErrorActionPreference = "Stop"
if (-not $env:GITHUB_ACTIONS) { throw "This check installs and removes ADM. Run it only on a throwaway Windows." }
New-Item -ItemType Directory -Force smoke | Out-Null
$setup = Get-ChildItem src-tauri/target/release/bundle/nsis/*.exe | Select-Object -First 1
Start-Process $setup.FullName -ArgumentList "/S" -Wait
$app = Join-Path $env:LOCALAPPDATA "AppDateManager"
$program = Get-ChildItem $app -Filter "*.exe" | Where-Object Name -notlike "uninstall*" | Select-Object -First 1
"installed: $($program.FullName) $([math]::Round((Get-ChildItem $app -Recurse | Measure-Object Length -Sum).Sum / 1MB)) MB"
$env:WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS = "--remote-debugging-port=9333"
$running = Start-Process $program.FullName -PassThru
$python = Join-Path $app "python/python.exe"
$env:PYTHONUTF8 = "1"
$state = Join-Path $env:APPDATA "com.underchargers.appdatemanager"
$ok = $false
foreach ($i in 1..60) {
    Start-Sleep 1
    if (Test-Path "$state/jobs.sqlite") {
        $answer = '{"action":"resources","data":{}}' | & $python "$app/worker/adm_worker.py" call
        $heartbeat = & $python -c "import sqlite3,sys; r=sqlite3.connect(sys.argv[1]).execute('SELECT value FROM settings WHERE key=?', ('worker',)).fetchone(); print(r[0] if r else 0)" "$state/jobs.sqlite"
        if ($heartbeat -match "bundle_version") { $ok = $true; break }
    }
}
"worker: $heartbeat"
"resources: $answer"
Start-Sleep 5
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$area = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$picture = New-Object System.Drawing.Bitmap $area.Width, $area.Height
[System.Drawing.Graphics]::FromImage($picture).CopyFromScreen(0, 0, 0, 0, $picture.Size)
$picture.Save((Join-Path (Resolve-Path smoke) "screen.png"))
if ($running.HasExited) { throw "The app ended with $($running.ExitCode)" }
if (-not $ok) { throw "The worker did not start" }
if ($answer -notmatch '"ok"') { throw "The worker did not answer" }
node scripts/windows-pages.mjs
if ($LASTEXITCODE) { throw "A page is broken" }
# A newer version is installed while the worker of this one still runs. The records must stay, also after removing ADM.
Stop-Process -Id $running.Id -Force
if ($heartbeat -notmatch '"bundle_version": "\d') { throw "The worker does not know its version" }
$again = Start-Process $setup.FullName -ArgumentList "/S" -Wait -PassThru
$answer = '{"action":"resources","data":{}}' | & $python "$app/worker/adm_worker.py" call
"installed again: exit $($again.ExitCode)"
if ($again.ExitCode -or $answer -notmatch '"ok"') { throw "ADM could not be installed over itself" }
Start-Process (Join-Path $app "uninstall.exe") -ArgumentList "/S" -Wait
foreach ($i in 1..30) { if (-not (Test-Path $program.FullName)) { break }; Start-Sleep 1 }
"removed: $(-not (Test-Path $program.FullName)), records kept: $(Test-Path "$state/jobs.sqlite")"
if ((Test-Path $program.FullName) -or -not (Test-Path "$state/jobs.sqlite")) { throw "Removing ADM went wrong" }
