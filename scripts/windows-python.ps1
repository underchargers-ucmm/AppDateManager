# Puts a complete Python with ADM's MCP package into src-tauri/python, for the Windows installer.
$ErrorActionPreference = "Stop"
$version = "3.12.10"
$expected = "bbda4dcf688a94211b62d50968a91b38f305d0b8d1ecd90269f74a86f8a0a4fcebb7ca162a0753a47691eb3df0c964009bd3d8194c6fd19afae8d5fd01e1cc0f"
$root = Split-Path $PSScriptRoot
$work = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid())
New-Item -ItemType Directory $work | Out-Null
try {
    Invoke-WebRequest "https://www.nuget.org/api/v2/package/python/$version" -OutFile "$work/python.zip"
    if ((Get-FileHash "$work/python.zip" -Algorithm SHA512).Hash -ne $expected) { throw "The Python package is not the expected one" }
    Expand-Archive "$work/python.zip" "$work/python"
    $target = Join-Path $root "src-tauri/python"
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    Copy-Item "$work/python/tools" $target -Recurse
    & "$target/python.exe" -m pip install --disable-pip-version-check --no-warn-script-location -r (Join-Path $root "worker/requirements-mcp.txt")
    if ($LASTEXITCODE) { throw "pip failed" }
    foreach ($extra in "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/ensurepip", "Lib/turtledemo", "libs", "include", "tcl") {
        if (Test-Path "$target/$extra") { Remove-Item "$target/$extra" -Recurse -Force }
    }
    & "$target/python.exe" -c "import mcp, win32job, win32crypt; print('Python ready')"
    if ($LASTEXITCODE) { throw "The packed Python does not start" }
    Get-ChildItem $target -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
} finally { Remove-Item $work -Recurse -Force }
