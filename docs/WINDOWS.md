# ADM on Windows

A separate ADM on the PC, with its own projects, records and keys. It shares nothing with the ADM on the Mac.

## How it is made

- `worker/adm_windows.py` gives Python on Windows what the worker uses on a Mac: file locks, ending a program with everything it started, waiting for pipes, terminals (ConPTY), local connections, and folders opened by number. `worker/adm_platform.py` loads it, and does nothing on a Mac.
- `src-tauri/tauri.windows.conf.json` and `scripts/windows-python.ps1` make the installer. It brings its own Python 3.12 with the MCP package.
- `.github/workflows/windows.yml` runs `worker/tests/test_windows.py` on Windows, runs every other worker test as a survey, builds the installer, installs it, and starts the app.

## What is different

| On a Mac | On Windows |
|---|---|
| Keychain | One file for each key in ADM's folder, encrypted by Windows (DPAPI) for this Windows user |
| Login service (launchd) | An entry in the user's Run list |
| zsh in the Terminal page | PowerShell |
| Commands and builds by AI, inside macOS's sandbox | **Refused.** Windows has no such wall yet, and without it an AI's command could read ADM's records and keys |
| Claude and ChatGPT are recognised by their signature | Every connection is "unknown", which gets the fewest rights |
| iPhone simulators, iOS builds, signing on the Mac | Not possible: they need Xcode |
| Terminal.app windows, ADM updating itself from source, the tunnel to ChatGPT | Not on Windows yet. A new installer replaces the old version and keeps the records |

## What was checked, on GitHub's Windows

- `worker/tests/test_windows.py`: a build from a commit to its kept output, a signed Android app, PowerShell in the Terminal page, an AI connection, keys, file locks, protected features, other names of key files, and that an AI gets no command and no build.
- ADM's own browser with the real Chrome (`worker/tests/test_web_browser.py`).
- The installer: installed, all ten pages opened, installed again while ADM was running, removed. The records stayed.

Not checked: a real PC, emulators and phones, signing in to GitHub or Supabase, uploads through the file dialog, starting after a sign-in to Windows.

The survey of the other worker tests is a list to read. Most of what fails there uses stand-in programs written for a Mac, or needs the commands that are refused on Windows.

## Known limits

- The buttons for iPhones are still shown. They say that Xcode is missing.
- ADM's Chrome extension, and with it ChatGPT in the owner's Chrome, works only on a Mac for now. The owner's Chrome windows open.
- Names such as `key.pem::$DATA`, `key.pem.` and `KEY~1.PEM` are refused, because Windows opens the same file under all of them.

- The installer is not signed, so Windows SmartScreen warns before it starts.
- Arguments with `" % ! & | < > ^` are refused for `.bat` and `.cmd` programs, because cmd.exe would read them as commands.
- Python does not read Windows access lists. ADM relies on the user's folders being closed to other users.
