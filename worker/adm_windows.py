"""The parts of a Mac that ADM's worker relies on, made from what Windows has. Loaded by adm_platform, on Windows only.

Python on Windows has no file locks, process groups, pseudo terminals, local sockets or folders opened as files. This module adds them
under their usual names, so the worker itself stays the same on both systems.
"""
import contextlib
import ctypes
import ctypes.wintypes as w
import errno
import json
import msvcrt
import os
import pathlib
import re
import secrets
import select
import selectors
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import types

import pywintypes
import win32api
import win32con
import win32crypt
import win32event
import win32file
import win32job
import win32pipe

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
NO_WINDOW = 0x08000000

# ---- signals and processes ----

signal.SIGKILL = signal.SIGHUP = signal.SIGQUIT = signal.SIGTERM  # Windows can only end a program.
real_kill = os.kill


def handle_of(pid, access=win32con.PROCESS_QUERY_LIMITED_INFORMATION | win32con.SYNCHRONIZE):
    return win32api.OpenProcess(access, False, pid)


def alive(pid):
    try:
        handle = handle_of(pid)
    except pywintypes.error as error:
        return error.winerror == 5  # Access denied: it runs, as somebody else.
    with contextlib.closing(handle):
        return win32event.WaitForSingleObject(handle, 0) == win32con.WAIT_TIMEOUT


def kill(pid, sig):
    if sig == 0:  # On Windows Python would send Ctrl-C here.
        if not alive(pid):
            raise ProcessLookupError(errno.ESRCH, "No such process")
        return
    real_kill(pid, sig)


def killpg(pid, sig):
    """End a program and everything it started."""
    if not alive(pid):
        raise ProcessLookupError(errno.ESRCH, "No such process")
    subprocess.run([system("taskkill.exe"), "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=20, creationflags=NO_WINDOW)


def basics():
    """What a program on Windows needs around it to start, and nothing private."""
    return {name: os.environ[name] for name in ("PATH", "PATHEXT", "SystemRoot", "SystemDrive", "ComSpec", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                                                "ProgramData", "ProgramFiles") if name in os.environ}


def stay_awake(on):
    """Only for the thread that asks, and only until its program ends."""
    kernel.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def own_input():
    """The input of this program, moved to a number that no program it starts can get. Windows lets one thread at a time use a pipe,
    so a program that inherits an input which is being read hangs as soon as it starts."""
    mine = os.dup(0)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    return mine


def start_with(argv, handles, **extra):
    """Starts a program that also gets the open files with these numbers, and nothing else of this program."""
    raw = [msvcrt.get_osfhandle(number) for number in handles]
    info = subprocess.STARTUPINFO()
    info.lpAttributeList = {"handle_list": raw}
    for handle in raw:
        os.set_handle_inheritable(handle, True)
    try:
        return subprocess.Popen(argv, startupinfo=info, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, **extra)
    finally:
        for handle in raw:
            os.set_handle_inheritable(handle, False)


def chrome():
    places = (os.environ.get(name) for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"))
    return next((path for place in places if place and os.path.isfile(path := os.path.join(place, r"Google\Chrome\Application\chrome.exe"))), None)


def choose_files(multiple):
    """The file dialog of Windows. An empty list means the owner cancelled."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Windows.Forms; $d=New-Object System.Windows.Forms.OpenFileDialog; "
              f"$d.Title='Choose what to upload'; $d.Multiselect=${str(bool(multiple)).lower()}; "
              "if($d.ShowDialog((New-Object System.Windows.Forms.Form -Property @{TopMost=$true})) -eq 'OK'){$d.FileNames}")
    done = subprocess.run([system(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-STA", "-Command", script], stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=600, creationflags=NO_WINDOW)
    return done.stdout.decode("utf-8-sig").splitlines() if done.returncode == 0 else []


def system(name):
    return str(pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / name)


class Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]


ntdll = ctypes.WinDLL("ntdll")
ntdll.NtQueryInformationProcess.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.ULONG, ctypes.POINTER(w.ULONG)]
kernel.CreateToolhelp32Snapshot.argtypes, kernel.CreateToolhelp32Snapshot.restype = [w.DWORD, w.DWORD], w.HANDLE
kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
kernel.CloseHandle.argtypes = [w.HANDLE]


def command_line(pid):
    """Empty for programs of others."""
    try:
        process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    except pywintypes.error:
        return ""
    with contextlib.closing(process):
        size = w.ULONG()
        ntdll.NtQueryInformationProcess(int(process), 60, None, 0, ctypes.byref(size))  # 60: ProcessCommandLineInformation, a UNICODE_STRING with its text.
        found = ctypes.create_string_buffer(size.value + 16)
        if ntdll.NtQueryInformationProcess(int(process), 60, found, len(found), ctypes.byref(size)):
            return ""
        length, text = ctypes.c_ushort.from_buffer(found).value, ctypes.c_void_p.from_buffer(found, 8).value
        return ctypes.wstring_at(text, length // 2) if text and length else ""


def processes():
    """{pid: (parent, command)} of the running programs. Without another program: PowerShell hangs when an AI app starts ADM."""
    listed = kernel.CreateToolhelp32Snapshot(2, 0)
    if listed == w.HANDLE(-1).value:
        raise OSError("Windows did not list the running programs")
    try:
        entry, found = Entry(), {}
        entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(listed, ctypes.byref(entry))
        while more:
            found[entry.pid] = (entry.parent, command_line(entry.pid) or entry.name)
            more = kernel.Process32NextW(listed, ctypes.byref(entry))
        return found
    finally:
        kernel.CloseHandle(listed)


def new_job():
    """Everything started inside ends with the last handle of it, so with the program that made it."""
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    return job


def supervise(parent, argv):
    """What adm_process.guard does on a Mac: run one program, and end it with everything it started when the parent is gone."""
    job = new_job()
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    job.Detach()  # Windows closes it after this program has given its exit code. Python would do that before, and lose the code.
    try:
        watched, child = handle_of(parent), subprocess.Popen(program(argv))
    except (OSError, ValueError, pywintypes.error) as error:
        print(str(error) if type(error) is ValueError else f"Cannot start {pathlib.Path(argv[0]).name}", file=sys.stderr, flush=True)
        return 127
    while child.poll() is None:
        if win32event.WaitForSingleObject(watched, 100) != win32con.WAIT_TIMEOUT:
            os._exit(1)
    return child.returncode


def program(argv, cwd=None, path=None):
    """Windows finds only .exe files by their short name. npm, gradlew and many others are scripts."""
    name, folder = str(argv[0]), pathlib.Path(cwd or os.getcwd())
    found = shutil.which(name, path=path)
    if name.startswith(("./", ".\\")) or not found and not pathlib.Path(name).is_absolute() and ("/" in name or "\\" in name):
        place = folder / name
        found = next((str(p) for p in (place.with_name(place.name + ".bat"), place.with_name(place.name + ".cmd"), place.with_name(place.name + ".exe"), place)
                      if p.is_file()), None)
    if not found:
        return list(argv)
    if found.lower().endswith((".bat", ".cmd")) and any(set(str(word)) & set('"%!&|<>^\r\n') for word in argv[1:]):
        raise ValueError(f"{pathlib.Path(found).name} cannot safely receive these characters on Windows")  # cmd.exe would read them as commands.
    return [found, *argv[1:]]


# ---- file locks ----

def flock(file, flags):
    handle = msvcrt.get_osfhandle(file if isinstance(file, int) else file.fileno())
    place = pywintypes.OVERLAPPED()
    place.OffsetHigh = 0x7FFFFFF0  # Far behind the content: a lock on Windows also keeps others from reading that part.
    with contextlib.suppress(pywintypes.error):
        win32file.UnlockFileEx(handle, 1, 0, place)
    if flags & fcntl.LOCK_UN:
        return
    how = (win32con.LOCKFILE_EXCLUSIVE_LOCK if flags & fcntl.LOCK_EX else 0) | (win32con.LOCKFILE_FAIL_IMMEDIATELY if flags & fcntl.LOCK_NB else 0)
    try:
        win32file.LockFileEx(handle, how, 1, 0, place)
    except pywintypes.error as error:
        if error.winerror in (33, 997):
            raise BlockingIOError(errno.EWOULDBLOCK, "Locked") from None
        raise OSError(errno.EIO, error.strerror) from None


def ioctl(fd, request, value=None, *_):
    if request == termios.TIOCSWINSZ and fd in consoles:
        rows, columns = (int.from_bytes(value[i:i + 2], "little") for i in (0, 2))
        consoles[fd].resize(rows, columns)


fcntl = types.ModuleType("fcntl")
fcntl.LOCK_SH, fcntl.LOCK_EX, fcntl.LOCK_NB, fcntl.LOCK_UN, fcntl.flock, fcntl.ioctl = 1, 2, 4, 8, flock, ioctl
termios = types.ModuleType("termios")
termios.TIOCSWINSZ, termios.TIOCSCTTY, termios.ECHO, termios.ECHONL, termios.TCSANOW = 1, 2, 8, 64, 0
termios.tcgetattr = lambda fd: [0, 0, 0, termios.ECHO, 0, 0, []]  # Windows does not say whether a program hides what is typed.
sys.modules.update(fcntl=fcntl, termios=termios, pty=types.ModuleType("pty"), resource=types.ModuleType("resource"))


# ---- waiting for pipes ----

class Selector(selectors.SelectSelector):
    """Windows can wait only for network connections. Pipes are looked at a hundred times a second."""

    def register(self, fileobj, events, data=None):
        return selectors._BaseSelectorImpl.register(self, fileobj, events, data)

    def unregister(self, fileobj):
        return selectors._BaseSelectorImpl.unregister(self, fileobj)

    def select(self, timeout=None):
        end = None if timeout is None else time.monotonic() + max(0, timeout)
        while True:
            keys = list(self.get_map().values())
            nets = {key.fd: key for key in keys if isinstance(key.fileobj, socket.socket)}
            ready = [(key, found) for key in keys if key.fd not in nets
                     and (found := key.events & selectors.EVENT_WRITE | (selectors.EVENT_READ if key.events & selectors.EVENT_READ and has_data(key.fd) else 0))]
            pause = 0 if ready else .01 if end is None else max(0, min(.01, end - time.monotonic()))
            if nets:
                reading, writing, _ = select.select([f for f, k in nets.items() if k.events & selectors.EVENT_READ],
                                                    [f for f, k in nets.items() if k.events & selectors.EVENT_WRITE], [], pause)
                ready += [(nets[f], (selectors.EVENT_READ if f in reading else 0) | (selectors.EVENT_WRITE if f in writing else 0)) for f in {*reading, *writing}]
            elif pause:
                time.sleep(pause)
            if ready or end is not None and time.monotonic() >= end:
                return ready


def has_data(fd):
    try:
        return win32pipe.PeekNamedPipe(msvcrt.get_osfhandle(fd), 0)[1] > 0
    except (pywintypes.error, OSError):
        return True  # The other side is gone, so a read ends at once.


selectors.DefaultSelector = Selector


# ---- connections inside this computer ----

class LocalSocket(socket.socket):
    """A connection over 127.0.0.1. The file at the given path holds its port and a key. Only this user can read the ADM folder."""

    def __init__(self, *args, **kwargs):
        super().__init__(*(args or (socket.AF_INET, socket.SOCK_STREAM)), **kwargs)
        self.key = None

    def bind(self, path):
        super().bind(("127.0.0.1", 0))
        self.key = secrets.token_bytes(32)
        fresh = pathlib.Path(f"{path}.{os.getpid()}")
        fresh.write_text(json.dumps([self.getsockname()[1], self.key.hex()]))
        os.replace(fresh, path)

    def connect(self, path):
        try:
            port, key = json.loads(pathlib.Path(path).read_text())
        except (ValueError, PermissionError):
            raise ConnectionRefusedError(errno.ECONNREFUSED, "Not ready") from None
        super().connect(("127.0.0.1", port))
        self.sendall(bytes.fromhex(key))

    def accept(self):
        client, address = super().accept()
        given = b""
        client.settimeout(1)
        with contextlib.suppress(OSError):
            while len(given) < 32 and (more := client.recv(32 - len(given))):
                given += more
        if not secrets.compare_digest(given, self.key):
            client.close()
            client, other = socket.socketpair()  # The caller meets a visitor who says nothing.
            other.close()
        client.settimeout(None)
        return client, address


# ---- terminals ----

consoles = {}


class Startup(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR), ("x", w.DWORD), ("y", w.DWORD), ("width", w.DWORD),
                ("height", w.DWORD), ("columns", w.DWORD), ("rows", w.DWORD), ("fill", w.DWORD), ("flags", w.DWORD), ("show", w.WORD), ("more", w.WORD),
                ("bytes", ctypes.c_void_p), ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE), ("attributes", ctypes.c_void_p)]


class Started(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


kernel.CreatePseudoConsole.argtypes = [w._COORD, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(ctypes.c_void_p)]
kernel.CreatePseudoConsole.restype = ctypes.HRESULT
kernel.ResizePseudoConsole.argtypes, kernel.ResizePseudoConsole.restype = [ctypes.c_void_p, w._COORD], ctypes.HRESULT
kernel.ClosePseudoConsole.argtypes, kernel.ClosePseudoConsole.restype = [ctypes.c_void_p], None
kernel.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
kernel.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
kernel.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]


class Console:
    """One program in its own hidden terminal. Its number works with os.read, os.write and os.close, and it behaves like a Popen."""

    def __init__(self, argv, cwd, env, rows, columns):
        argv = program(argv, cwd, env.get("PATH"))
        ours, theirs = [], []
        for mine in (1, 0):  # The terminal reads the first pipe and writes the second.
            ends = win32pipe.CreatePipe(None, 0)
            ours.append(ends[mine])
            theirs.append(ends[1 - mine])
        self.screen, self.returncode, self.lock = ctypes.c_void_p(), None, threading.Lock()
        kernel.CreatePseudoConsole(w._COORD(columns, rows), int(theirs[0]), int(theirs[1]), 0, ctypes.byref(self.screen))
        for end in theirs:
            end.Close()
        size = ctypes.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        start, made = Startup(), Started()
        start.cb, start.flags, start.attributes = ctypes.sizeof(start), 0x100, ctypes.addressof(attributes)  # 0x100: not the parent's own input and output.
        block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda item: item[0].upper())) + "\0")
        if not (kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size))
                and kernel.UpdateProcThreadAttribute(attributes, 0, 0x20016, self.screen, ctypes.sizeof(self.screen), None, None)
                and kernel.CreateProcessW(None, ctypes.create_unicode_buffer(subprocess.list2cmdline(map(str, argv))), None, None, False,
                                          0x80000 | 0x400 | 0x4, block, str(cwd), ctypes.byref(start), ctypes.byref(made))):
            problem = ctypes.get_last_error()
            kernel.ClosePseudoConsole(self.screen)
            for end in ours:
                end.Close()
            raise OSError(errno.ENOENT, f"Cannot start {pathlib.Path(str(argv[0])).name} (Windows error {problem})")
        self.pid, self.handle, self.job = made.pid, pywintypes.HANDLE(made.process), new_job()
        win32job.AssignProcessToJobObject(self.job, self.handle)  # Before its first instruction, so nothing it starts can stay behind.
        kernel.ResumeThread(w.HANDLE(made.thread))
        kernel.CloseHandle(w.HANDLE(made.thread))
        self.input = msvcrt.open_osfhandle(ours[0].Detach(), os.O_BINARY)
        self.master = msvcrt.open_osfhandle(ours[1].Detach(), os.O_RDONLY | os.O_BINARY)
        consoles[self.master] = self
        threading.Thread(target=self.finish, daemon=True).start()

    def finish(self):
        """The output of a Windows terminal never ends by itself."""
        win32event.WaitForSingleObject(self.handle, win32event.INFINITE)
        time.sleep(.2)
        self.close_screen()

    def close_screen(self):
        with self.lock:
            screen, self.screen = self.screen, None
        if screen:
            kernel.ClosePseudoConsole(screen)

    def resize(self, rows, columns):
        with self.lock:
            if self.screen:
                kernel.ResizePseudoConsole(self.screen, w._COORD(columns, rows))

    def poll(self):
        if self.returncode is None and win32event.WaitForSingleObject(self.handle, 0) != win32con.WAIT_TIMEOUT:
            self.returncode = ctypes.c_int32(win32api.GetExitCodeProcess(self.handle) if hasattr(win32api, "GetExitCodeProcess") else exit_code(self.handle)).value
        return self.returncode

    def wait(self, timeout=None):
        end = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if end is not None and time.monotonic() > end:
                raise subprocess.TimeoutExpired("terminal", timeout)
            time.sleep(.02)
        return self.returncode

    def kill(self):
        with contextlib.suppress(pywintypes.error):
            win32job.TerminateJobObject(self.job, 1)

    def close(self):
        consoles.pop(self.master, None)
        real_close(self.input)
        threading.Thread(target=self.close_screen, daemon=True).start()  # It waits until its output is read or closed.
        real_close(self.master)


def exit_code(handle):
    code = w.DWORD()
    kernel.GetExitCodeProcess(w.HANDLE(int(handle)), ctypes.byref(code))
    return code.value


# ---- folders opened as files ----

folders = {}
numbers = iter(range(1 << 24, 1 << 30))
real_open, real_close, real_write, real_stat, real_fstat, real_fsync = os.open, os.close, os.write, os.stat, os.fstat, os.fsync
os.O_DIRECTORY, os.O_NOFOLLOW, os.O_NONBLOCK, os.O_CLOEXEC = 1 << 26, 1 << 27, 1 << 28, 1 << 29
MARKS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def plain(name):
    """Windows opens one file under many names: key.pem, key.pem. and key.pem::$DATA, or KEY~1.PEM. ADM judges files by name, so it takes only the first."""
    if re.search(r'[\\/:*?"<>|]|[. ]$|~\d', name):
        raise ValueError("Windows can read this name in more than one way. Use the file's ordinary, full name.")
    return name


def place(path, dir_fd=None):
    if isinstance(path, int):
        return folders[path][0] if path in folders else path
    if dir_fd is None:
        return path
    if path == ".":  # The folder itself.
        return folders[dir_fd][0]
    for part in os.fspath(path).split("/"):
        plain(part)
    return os.path.join(folders[dir_fd][0], os.fspath(path))


def linked(path):
    """A link, or a junction, which is the same for a folder."""
    with contextlib.suppress(OSError):
        return bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return False


def open_file(path, flags, mode=0o777, *, dir_fd=None):
    path = place(path, dir_fd)
    if flags & os.O_NOFOLLOW and linked(path):
        raise OSError(errno.ELOOP, "This is a link", str(path))
    if flags & os.O_DIRECTORY or not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT) and os.path.isdir(path):
        if not os.path.isdir(path):
            raise (NotADirectoryError(errno.ENOTDIR, "Not a folder", str(path)) if os.path.exists(path) else FileNotFoundError(errno.ENOENT, "No such folder", str(path)))
        try:  # 0x00200000: the link itself, not where it leads. Nobody can move or replace the folder while this stays open, so its path keeps meaning the same folder.
            handle = win32file.CreateFile(os.path.abspath(path), win32con.GENERIC_READ, win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE, None, win32con.OPEN_EXISTING,
                                          win32con.FILE_FLAG_BACKUP_SEMANTICS | 0x00200000, None)
        except pywintypes.error as error:
            raise PermissionError(errno.EACCES, error.strerror, str(path)) from None
        if flags & os.O_NOFOLLOW and linked(path):
            handle.Close()
            raise OSError(errno.ELOOP, "This is a link", str(path))
        number = next(numbers)
        folders[number] = (os.path.abspath(path), handle)
        return number
    return real_open(path, flags & ~MARKS | os.O_BINARY | os.O_NOINHERIT, mode)


def close(fd):
    if fd in folders:
        folders.pop(fd)[1].Close()
    elif fd in consoles:
        consoles[fd].close()
    else:
        real_close(fd)


def private(info):
    """Windows keeps access in lists that Python does not read, and reports every file as open to all. The folders of a user are closed to other users."""
    parts = list(info.__reduce__()[1][0])
    parts[0] &= ~0o077
    return os.stat_result(parts, info.__reduce__()[1][1])


def file_status(path, *, dir_fd=None, follow_symlinks=True):
    return private(real_stat(place(path, dir_fd), follow_symlinks=follow_symlinks))


def fwalk(top=".", topdown=True, onerror=None, *, follow_symlinks=False, dir_fd=None):
    for base, names, files in os.walk(place(top, dir_fd), topdown, onerror, follow_symlinks):
        fd = open_file(base, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            inner = os.path.relpath(base, place(top, dir_fd))
            yield top if inner == "." else os.path.join(top, inner), names, files, fd
        finally:
            close(fd)
        names[:] = [name for name in names if follow_symlinks or not linked(os.path.join(base, name))]


def inside(function, *names):
    """The same function, but with folders given by number."""
    def call(*args, **kwargs):
        found = [kwargs.pop(name, None) for name in names]
        kwargs.pop("follow_symlinks", None)
        return function(*(place(path, fd) for path, fd in zip(args, found)), *args[len(names):], **kwargs)
    return call


for name, ends in (("mkdir", 1), ("unlink", 1), ("rmdir", 1), ("readlink", 1), ("rename", 2), ("replace", 2), ("link", 2)):
    setattr(os, name, inside(getattr(os, name), *(("dir_fd",) if ends == 1 else ("src_dir_fd", "dst_dir_fd"))))
for name in ("scandir", "listdir"):
    setattr(os, name, (lambda real: lambda path=".": real(place(path)))(getattr(os, name)))
os.open, os.close, os.stat, os.fwalk, os.kill, os.killpg = open_file, close, file_status, fwalk, kill, killpg
os.fstat = lambda fd: private(real_stat(folders[fd][0]) if fd in folders else real_fstat(fd))
os.fsync = lambda fd: None if fd in folders else real_fsync(fd)
os.write = lambda fd, data: real_write(consoles[fd].input if fd in consoles else fd, data)
os.getuid = os.geteuid = lambda: 0  # Python reports 0 as the owner of every file on Windows.
os.getpgid = lambda pid: pid
os.getpgrp = os.getpid
os.set_blocking = lambda fd, blocking: None  # Nothing here is read before it is ready.
if not hasattr(os, "fchmod"):
    os.fchmod = lambda fd, mode: None


# ---- what this computer is doing ----

def busy_time():
    idle, core, user = (w.FILETIME() for _ in range(3))
    kernel.GetSystemTimes(*map(ctypes.byref, (idle, core, user)))
    idle, core, user = (t.dwHighDateTime << 32 | t.dwLowDateTime for t in (idle, core, user))
    return core + user - idle, core + user


def getloadavg():
    """Busy processors at this moment. Windows keeps no average."""
    busy, total = busy_time()
    time.sleep(.1)
    later, end = busy_time()
    return (round((later - busy) / max(1, end - total) * (os.cpu_count() or 1), 2),) * 3


os.getloadavg = getloadavg


def memory():
    """Total and available bytes."""
    found = win32api.GlobalMemoryStatusEx()
    return found["TotalPhys"], found["AvailPhys"]


# ---- keys ----

def protect(text):
    """Readable again only by this Windows user on this computer."""
    return win32crypt.CryptProtectData(text.encode(), "AppDateManager", None, None, None, 1)


def reveal(data):
    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1].decode()


# ---- start with Windows ----

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def login_command(name):
    import winreg
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        return winreg.QueryValueEx(key, name)[0]
    return None


def at_login(name, command):
    """None takes it out again."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if command:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, name)


if __name__ == "__main__":  # Started by Windows at login, with pythonw: run the rest in a console that nobody sees.
    subprocess.Popen([str(pathlib.Path(sys.executable).with_name("python.exe")), *sys.argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
