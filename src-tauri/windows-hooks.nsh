; Windows cannot replace a program that runs. Only programs from ADM's own folder are stopped; the app starts the worker again.
!macro StopWorker
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Get-Process python,pythonw -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.StartsWith('$INSTDIR\python\') } | Stop-Process -Force; Start-Sleep 1"`
  Pop $0
!macroend
!macro NSIS_HOOK_PREINSTALL
  !insertmacro StopWorker
!macroend
!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro StopWorker
!macroend
