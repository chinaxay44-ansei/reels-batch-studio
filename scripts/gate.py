"""Windows cross-process admission control for video work.
python gate.py render|light JOBID -- PROGRAM [ARGS ...]
All callers share REELS_HOME. Child stdout, stderr and exit status pass through.
Waiting timeout: exit 75. Setup or launch failure: exit 126 or 127.
"""
import ctypes as C
from ctypes import wintypes as W
import errno
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import random
import subprocess as sp
import sys
import time

api = C.WinDLL("kernel32", use_last_error=True)
for name, restype, params in [
    ("GlobalMemoryStatusEx", W.BOOL, [W.LPVOID]),
    ("CreateJobObjectW", W.HANDLE, [W.LPVOID, W.LPCWSTR]),
    ("SetInformationJobObject", W.BOOL, [W.HANDLE, C.c_int, W.LPVOID, W.DWORD]),
    ("AssignProcessToJobObject", W.BOOL, [W.HANDLE, W.HANDLE]),
    ("CloseHandle", W.BOOL, [W.HANDLE]),
]:
    fn = getattr(api, name)
    fn.restype, fn.argtypes = restype, params


class Memory(C.Structure):
    _fields_ = [("length", W.DWORD), ("load", W.DWORD), ("total", C.c_ulonglong),
                ("free", C.c_ulonglong), ("other", C.c_ulonglong * 5)]


class Limits(C.Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Only LimitFlags is changed.
    _fields_ = [("time", C.c_longlong * 2), ("flags", W.DWORD),
                ("working_set", C.c_size_t * 2), ("active", W.DWORD),
                ("affinity", C.c_size_t), ("priority", W.DWORD), ("schedule", W.DWORD),
                ("io", C.c_ulonglong * 6), ("memory", C.c_size_t * 4)]


def free_mb():
    m = Memory()
    m.length = C.sizeof(m)
    if not api.GlobalMemoryStatusEx(C.byref(m)):
        raise C.WinError(C.get_last_error())
    return m.free // 1048576


def claim(path):
    # Lock one byte even past EOF. A closed file or dead process releases it.
    f = path.open("a+b")
    f.seek(0)
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as e:
        f.close()
        if e.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return f


def admit(locks, kind, minimum):
    guard = claim(locks / "admit.lock")
    if guard is None:
        return None, None, "busy"
    slots = {}
    try:
        mb = free_mb()
        if mb < minimum:
            return None, mb, "memory"
        # Probe and reserve under a short mutex across both kinds. No sleeping
        # here. Existing jobs can finish even if free memory subsequently falls.
        for name in ("render0", "light0", "light1"):
            handle = claim(locks / (name + ".lock"))
            if handle:
                slots[name] = handle
        cap = 3 if mb >= 3072 else 2 if mb >= 2048 else 1
        if 3 - len(slots) < cap:
            for name in slots:
                if name.startswith(kind):
                    return slots.pop(name), mb, name
        return None, mb, "busy"
    finally:
        for f in slots.values():
            f.close()
        guard.close()


def execute(command, env):
    # Kill the renderer and its descendants if the wrapper is terminated.
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise C.WinError(C.get_last_error())
    try:
        limits = Limits()
        limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)):
            raise C.WinError(C.get_last_error())
        with sp.Popen(command, env=env, creationflags=sp.BELOW_NORMAL_PRIORITY_CLASS) as p:
            if not api.AssignProcessToJobObject(job, int(p._handle)):
                error = C.get_last_error()
                if p.poll() is not None:
                    return p.returncode
                p.kill()
                raise C.WinError(error)
            try:
                return p.wait()
            except BaseException:
                p.kill()
                raise
    finally:
        api.CloseHandle(job)


def main(args):
    if len(args) < 4 or args[0] not in ("light", "render") or args[2] != "--":
        print(__doc__, file=sys.stderr)
        return 2
    kind, key = args[:2]
    home = Path(os.getenv("REELS_HOME", r"D:\ReelsBatch\studio")).resolve()
    minimum = max(1, int(os.getenv("REELS_MIN_FREE_MB", "1024")))
    mem_timeout = max(0, float(os.getenv("REELS_MEMORY_TIMEOUT", "180")))
    wait_timeout = max(0, float(os.getenv("REELS_GATE_TIMEOUT", "7200")))
    locks, logs = home / "locks", home / "logs"
    tmp = home / "tmp" / hashlib.sha256(key.encode()).hexdigest()[:16]
    for folder in (locks, logs, tmp):
        folder.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    log = logs / f"gate-{time.time_ns()}-{os.getpid()}.jsonl"

    def record(event, **fields):
        row = dict(time=time.time(), job=key, kind=kind, event=event, **fields)
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    record("queued")
    low_since = None
    pause = .10
    while True:
        f, mb, status = admit(locks, kind, minimum)
        now = time.monotonic()
        if f:
            break
        if status == "memory":
            if low_since is None:
                low_since = now
                record("memory_wait", free_mb=mb)
        elif mb is not None:
            low_since = None
        left = wait_timeout - (now - started)
        if low_since is not None:
            left = min(left, mem_timeout - (now - low_since))
        if left <= 0:
            reason = "memory" if low_since is not None else "queue"
            record("timeout", reason=reason, free_mb=mb, code=75)
            print(f"gate: {reason} timeout for {key}, free memory {mb} MiB", file=sys.stderr)
            return 75
        time.sleep(min(left, pause * random.uniform(.8, 1.2)))
        pause = min(2.0, pause * 1.55)

    with f:
        env = dict(os.environ, REELS_HOME=str(home), TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp),
                   PIP_CACHE_DIR=str(home / "cache" / "pip"),
                   npm_config_cache=str(home / "cache" / "npm"),
                   OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1",
                   PYTHONDONTWRITEBYTECODE="1")
        n = "2" if kind == "render" and mb >= 2048 else "1"
        env.update(OMP_NUM_THREADS=n, RAYON_NUM_THREADS=n, VIPS_CONCURRENCY=n,
                   UV_THREADPOOL_SIZE=n, REELS_THREADS=n)
        record("start", slot=status, free_mb=mb, wait_s=round(now-started, 3))
        try:
            code = execute(args[3:], env)
        except OSError as e:
            code = 127 if isinstance(e, FileNotFoundError) else 126
            record("launch_error", errno=e.errno, code=code)
            print(f"gate: {e}", file=sys.stderr)
        record("exit", code=code, run_s=round(time.monotonic()-now, 3))
        return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

