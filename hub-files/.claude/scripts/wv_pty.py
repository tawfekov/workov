"""wv_pty: a real Windows pseudo console (ConPTY) driven with ctypes only. No third-party package, no native build.
Installed as .claude/scripts/wv_pty.py next to wv_workspace.py by patches/tmzm-workspace.cjs.

What it gives the Workspace terminal: the child process (Git Bash, else PowerShell/cmd) sees a real TTY, so Ctrl+C interrupts,
Tab completes, history and line editing are done by the shell itself, colours work, and full-screen programs (vim, less, top,
`claude`, `opencode`) draw their UI with the alternate screen and cursor movement.

How it works
  CreatePipe x2 -> CreatePseudoConsole(size, inRead, outWrite) -> STARTUPINFOEX with PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE ->
  CreateProcessW (suspended) -> assigned to a Job Object (KILL_ON_JOB_CLOSE) -> resumed. A reader thread drains the output pipe
  into a ring buffer addressed by absolute byte offsets (so a client can reattach with scrollback and resume at an offset). Input
  is raw keystroke bytes written to the input pipe (Ctrl+C = 0x03 goes through ConPTY and becomes the console interrupt).
  Output is kept as RAW bytes; the browser decodes UTF-8 (xterm.js keeps its own incremental decoder, so a multibyte character
  split between two chunks is never garbled). Offsets are re-aligned to a character boundary when the ring drops old bytes.

Cleanup: close() terminates the whole job (shell plus every child it started, e.g. node, claude), then closes the pseudo console and
the pipes. The job also dies with this process (KILL_ON_JOB_CLOSE), so a crashed or stopped server leaves no orphan shell or
conhost. The owner of this module (wv_workspace.py) closes terminals on request, when the shell exits, and after an idle timeout
with no browser attached.

Requires Windows 10 1809 (build 17763) or newer (CreatePseudoConsole). On other systems available() is False and the caller
falls back to a plain pipe shell.

Scope note: the shell is a real shell. The starting folder is confined to the registered project/worktree/extra-root by the
caller, but the shell itself can `cd` anywhere the owner's account can reach, exactly like the Claude chat's Bash tool.
"""
import ctypes
import os
import re
import shutil
import threading
import time

IS_WIN = os.name == "nt"
RING_BYTES = 2_000_000

if IS_WIN:
    from ctypes import wintypes as wt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", wt.LPVOID), ("bInheritHandle", wt.BOOL)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                    ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                    ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.POINTER(ctypes.c_byte)), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                    ("hStdError", wt.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", wt.LPVOID)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wt.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    HPCON = wt.LPVOID
    k32.CreatePipe.argtypes = [ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE), ctypes.POINTER(SECURITY_ATTRIBUTES), wt.DWORD]
    k32.CreatePipe.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    k32.ReadFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
    k32.ReadFile.restype = wt.BOOL
    k32.WriteFile.argtypes = [wt.HANDLE, wt.LPCVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
    k32.WriteFile.restype = wt.BOOL
    k32.InitializeProcThreadAttributeList.argtypes = [wt.LPVOID, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k32.InitializeProcThreadAttributeList.restype = wt.BOOL
    k32.UpdateProcThreadAttribute.argtypes = [wt.LPVOID, wt.DWORD, ctypes.c_size_t, wt.LPVOID, ctypes.c_size_t, wt.LPVOID, wt.LPVOID]
    k32.UpdateProcThreadAttribute.restype = wt.BOOL
    k32.DeleteProcThreadAttributeList.argtypes = [wt.LPVOID]
    k32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.LPVOID, wt.LPVOID, wt.BOOL, wt.DWORD, wt.LPVOID, wt.LPCWSTR,
                                   ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION)]
    k32.CreateProcessW.restype = wt.BOOL
    k32.ResumeThread.argtypes = [wt.HANDLE]
    k32.ResumeThread.restype = wt.DWORD
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.WaitForSingleObject.restype = wt.DWORD
    k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k32.GetExitCodeProcess.restype = wt.BOOL
    k32.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
    k32.SetInformationJobObject.restype = wt.BOOL
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.AssignProcessToJobObject.restype = wt.BOOL
    k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    k32.TerminateJobObject.restype = wt.BOOL
    k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
    k32.TerminateProcess.restype = wt.BOOL
    try:
        k32.CreatePseudoConsole.argtypes = [COORD, wt.HANDLE, wt.HANDLE, wt.DWORD, ctypes.POINTER(HPCON)]
        k32.CreatePseudoConsole.restype = ctypes.HRESULT
        k32.ResizePseudoConsole.argtypes = [HPCON, COORD]
        k32.ResizePseudoConsole.restype = ctypes.HRESULT
        k32.ClosePseudoConsole.argtypes = [HPCON]
        k32.ClosePseudoConsole.restype = None
        _HAVE_CONPTY = True
    except AttributeError:
        _HAVE_CONPTY = False

_PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_CREATE_SUSPENDED = 0x00000004
_JOB_KILL_ON_CLOSE = 0x2000
_JOB_BREAKAWAY_OK = 0x0800


def available():
    return IS_WIN and _HAVE_CONPTY


# ---------------------------------------------------------------- shell + environment

_SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|API_?KEY)", re.I)


def _git_roots():
    cands = []
    g = shutil.which("git")
    if g:
        cands.append(os.path.dirname(os.path.dirname(os.path.realpath(g))))  # ...\Git\cmd\git.exe -> ...\Git
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        v = os.environ.get(var)
        if v:
            cands.append(os.path.join(v, "Git"))
            cands.append(os.path.join(v, "Programs", "Git"))
    seen, out = set(), []
    for c in cands:
        k = os.path.normcase(c)
        if k not in seen and os.path.isfile(os.path.join(c, "bin", "bash.exe")):
            seen.add(k)
            out.append(c)
    return out


def find_shell():
    """-> (argv, kind, extra_path_dirs). Git Bash first, then PowerShell, then cmd."""
    if IS_WIN:
        bash = shutil.which("bash")
        if bash and "system32" in bash.lower().replace("/", "\\"):
            bash = None  # the WSL launcher is not Git Bash
        roots = _git_roots()
        if not bash and roots:
            bash = os.path.join(roots[0], "bin", "bash.exe")
        if bash:
            extra = []
            for r in roots[:1]:
                extra += [os.path.join(r, "usr", "bin"), os.path.join(r, "mingw64", "bin"), os.path.join(r, "cmd")]
            return [bash, "--login", "-i"], "bash", extra
        ps = shutil.which("powershell") or shutil.which("pwsh")
        if ps:
            return [ps, "-NoLogo"], "powershell", []
        return [os.environ.get("COMSPEC", "cmd.exe")], "cmd", []
    return [shutil.which("bash") or "/bin/sh", "-i"], "sh", []


def build_env(extra_path=()):
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    env.update(TERM="xterm-256color", COLORTERM="truecolor", LANG="C.UTF-8" if not IS_WIN else "en_US.UTF-8", LC_ALL="C.UTF-8" if not IS_WIN else "en_US.UTF-8",
               CHERE_INVOKING="1", PYTHONIOENCODING="utf-8", GIT_PAGER=env.get("GIT_PAGER", "less -FRX"))
    env.setdefault("MSYSTEM", "MINGW64")
    env.pop("PS1", None)
    if IS_WIN:
        pk = next((k for k in env if k.upper() == "PATH"), "PATH")
        parts = [p for p in env.get(pk, "").split(";") if p]
        low = {os.path.normcase(p) for p in parts}
        home = os.path.expanduser("~")
        # common user-level install places of node/npm/claude/opencode: appended only when they exist and are not on PATH yet
        for d in list(extra_path) + [os.path.join(home, ".local", "bin"), os.path.join(os.environ.get("APPDATA", ""), "npm"),
                                    os.path.join(os.environ.get("LOCALAPPDATA", ""), "pnpm"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "pnpm", "bin"),
                                    os.path.join(home, ".bun", "bin"), os.path.join(home, ".opencode", "bin"), r"C:\Program Files\nodejs"]:
            if d and os.path.isdir(d) and os.path.normcase(d) not in low:
                parts.append(d)
                low.add(os.path.normcase(d))
        env[pk] = ";".join(parts)
    return env


def _env_block(env):
    items = sorted(env.items(), key=lambda kv: kv[0].upper())
    return ("\0".join("%s=%s" % (k, v) for k, v in items) + "\0\0")


def _cmdline(argv):
    out = []
    for a in argv:
        if not a or re.search(r'[\s"]', a):
            a = '"' + re.sub(r'(\\*)"', lambda m: m.group(1) * 2 + '\\"', a) + '"'
        out.append(a)
    return " ".join(out)


def _align_start(buf, i):
    """Move i forward past UTF-8 continuation bytes so a dropped ring prefix never starts mid-character."""
    n = len(buf)
    j = i
    while j < n and j < i + 4 and (buf[j] & 0xC0) == 0x80:
        j += 1
    return j


# ---------------------------------------------------------------- the pseudo console session

class PtyError(Exception):
    pass


class ConPty:
    def __init__(self, argv, cwd, env, cols=120, rows=30):
        if not available():
            raise PtyError("This Windows version has no pseudo console (needs Windows 10 build 17763 or newer).")
        self.cols, self.rows = int(cols), int(rows)
        self.cond = threading.Condition()
        self.buf = bytearray()
        self.base = 0
        self.alive = True
        self.exit_code = None
        self.closed = False
        self._lock = threading.Lock()
        self._hPC = HPCON()
        self._in_w = wt.HANDLE()
        self._out_r = wt.HANDLE()
        self._job = None
        self._hProc = None
        self.pid = 0
        self._start(argv, cwd, env)
        threading.Thread(target=self._read_loop, name="wv-pty-read", daemon=True).start()
        threading.Thread(target=self._wait_loop, name="wv-pty-wait", daemon=True).start()

    # -- startup
    def _start(self, argv, cwd, env):
        in_r, out_w = wt.HANDLE(), wt.HANDLE()
        if not k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(self._in_w), None, 65536) or \
           not k32.CreatePipe(ctypes.byref(self._out_r), ctypes.byref(out_w), None, 1048576):
            raise PtyError("CreatePipe failed (%d)" % ctypes.get_last_error())
        try:
            hr = k32.CreatePseudoConsole(COORD(self.cols, self.rows), in_r, out_w, 0, ctypes.byref(self._hPC))
        except OSError as e:
            raise PtyError("CreatePseudoConsole failed: %s" % e)
        # attribute list
        size = ctypes.c_size_t(0)
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attr = ctypes.create_string_buffer(size.value)
        if not k32.InitializeProcThreadAttributeList(attr, 1, 0, ctypes.byref(size)):
            raise PtyError("InitializeProcThreadAttributeList failed (%d)" % ctypes.get_last_error())
        if not k32.UpdateProcThreadAttribute(attr, 0, _PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, self._hPC, ctypes.sizeof(HPCON), None, None):
            raise PtyError("UpdateProcThreadAttribute failed (%d)" % ctypes.get_last_error())
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.lpAttributeList = ctypes.cast(attr, wt.LPVOID)
        # STARTF_USESTDHANDLES with null handles: without it a parent whose own stdio is redirected (a service, a pipe) leaks those
        # handles into the child and its output bypasses the pseudo console.
        si.StartupInfo.dwFlags = 0x100
        pi = PROCESS_INFORMATION()
        cmd = ctypes.create_unicode_buffer(_cmdline(argv))
        envb = ctypes.create_unicode_buffer(_env_block(env), len(_env_block(env)))
        ok = k32.CreateProcessW(None, cmd, None, None, False, _EXTENDED_STARTUPINFO_PRESENT | _CREATE_UNICODE_ENVIRONMENT | _CREATE_SUSPENDED,
                                ctypes.cast(envb, wt.LPVOID), cwd, ctypes.byref(si), ctypes.byref(pi))
        err = ctypes.get_last_error()
        k32.DeleteProcThreadAttributeList(attr)
        k32.CloseHandle(in_r)   # the pseudo console owns its ends now
        k32.CloseHandle(out_w)
        if not ok:
            self._teardown_handles()
            raise PtyError("Could not start the shell (CreateProcess error %d)." % err)
        self._hProc, self.pid = pi.hProcess, pi.dwProcessId
        # kill-with-everything job
        job = k32.CreateJobObjectW(None, None)
        if job:
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_KILL_ON_CLOSE
            if k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) and k32.AssignProcessToJobObject(job, pi.hProcess):
                self._job = job
            else:
                k32.CloseHandle(job)
        k32.ResumeThread(pi.hThread)
        k32.CloseHandle(pi.hThread)

    # -- threads
    def _read_loop(self):
        chunk = ctypes.create_string_buffer(65536)
        n = wt.DWORD(0)
        while True:
            if not k32.ReadFile(self._out_r, chunk, 65536, ctypes.byref(n), None) or n.value == 0:
                break
            data = chunk.raw[:n.value]
            with self.cond:
                self.buf += data
                if len(self.buf) > RING_BYTES:
                    drop = _align_start(self.buf, len(self.buf) - RING_BYTES)
                    del self.buf[:drop]
                    self.base += drop
                self.cond.notify_all()
        with self.cond:
            self.alive = False
            self.cond.notify_all()

    def _wait_loop(self):
        k32.WaitForSingleObject(self._hProc, 0xFFFFFFFF)
        code = wt.DWORD(0)
        k32.GetExitCodeProcess(self._hProc, ctypes.byref(code))
        self.exit_code = code.value
        time.sleep(0.15)  # let the last output through before the console is torn down
        self.close()

    # -- API
    def read(self, since, timeout=0.0):
        """Block up to timeout for data after absolute offset `since`. Returns (bytes, next_offset, alive, reset)."""
        end_t = time.time() + timeout
        with self.cond:
            while True:
                end = self.base + len(self.buf)
                if since < end or not self.alive or self.closed:
                    break
                left = end_t - time.time()
                if left <= 0:
                    break
                self.cond.wait(left)
            reset = since < self.base
            start = max(since, self.base)
            end = self.base + len(self.buf)
            return bytes(self.buf[start - self.base:end - self.base]), end, (self.alive and not self.closed), reset

    def write(self, data: bytes):
        if self.closed or not self.alive:
            raise PtyError("closed")
        view = memoryview(data)
        n = wt.DWORD(0)
        with self._lock:
            while len(view):
                piece = bytes(view[:16384])
                if not k32.WriteFile(self._in_w, piece, len(piece), ctypes.byref(n), None):
                    raise PtyError("write failed (%d)" % ctypes.get_last_error())
                view = view[n.value or len(piece):]

    def resize(self, cols, rows):
        cols, rows = max(2, min(int(cols), 500)), max(1, min(int(rows), 200))
        if self.closed:
            return
        self.cols, self.rows = cols, rows
        with self._lock:
            if self._hPC and not self.closed:
                k32.ResizePseudoConsole(self._hPC, COORD(cols, rows))

    def _teardown_handles(self):
        for h in (self._in_w, self._out_r):
            if h and h.value:
                k32.CloseHandle(h)
        self._in_w, self._out_r = wt.HANDLE(), wt.HANDLE()

    def close(self):
        with self._lock:
            if self.closed:
                return
            self.closed = True
        # 1. kill the whole tree (shell + children), 2. close the pseudo console (ends conhost and the output pipe),
        # 3. close our handles once the reader has finished
        if self._job:
            k32.TerminateJobObject(self._job, 1)
        elif self._hProc:
            k32.TerminateProcess(self._hProc, 1)
        with self.cond:
            self.alive = False
            self.cond.notify_all()

        def _finish():
            try:
                if self._hPC and self._hPC.value:
                    k32.ClosePseudoConsole(self._hPC)
                    self._hPC = HPCON()
                time.sleep(0.2)
                if self._in_w and self._in_w.value:
                    k32.CloseHandle(self._in_w)
                    self._in_w = wt.HANDLE()
                # the reader exits on the broken pipe; give it a moment before its handle is closed
                time.sleep(0.3)
                if self._out_r and self._out_r.value:
                    k32.CloseHandle(self._out_r)
                    self._out_r = wt.HANDLE()
                if self._job:
                    k32.CloseHandle(self._job)
                    self._job = None
                if self._hProc:
                    k32.CloseHandle(self._hProc)
                    self._hProc = None
            except Exception:
                pass
        threading.Thread(target=_finish, name="wv-pty-close", daemon=True).start()
