"""ลด RAM ของจอ Roblox และจำกัด RAM ต่อจอ

- เคลียร์ RAM (trim): EmptyWorkingSet ย้ายหน้าหน่วยความจำที่ไม่ได้ใช้ออกจาก RAM จริง
  ไปไว้ใน standby/pagefile จอยังเล่นต่อได้ปกติ หน้าที่ต้องใช้จะถูกดึงกลับเองทีละส่วน
- จำกัด RAM (hard limit): SetProcessWorkingSetSizeEx + QUOTA_LIMITS_HARDWS_MAX_ENABLE
  บังคับให้โปรเซสใช้ RAM จริงไม่เกินค่าที่ตั้ง ส่วนเกินถูกย้ายไป pagefile แทน (เกมไม่แครช
  แต่ถ้าตั้งต่ำเกินไปจอจะกระตุก/ช้า เพราะต้องดึงข้อมูลจากดิสก์บ่อย)
- จอที่ไม่ได้เล่นอยู่ตั้ง Memory Priority ต่ำ ให้ Windows เลือกเอา RAM จากจอพวกนี้ก่อน
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)

PROCESS_SET_QUOTA = 0x0100
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
QUOTA_LIMITS_HARDWS_MIN_DISABLE = 0x2
QUOTA_LIMITS_HARDWS_MAX_ENABLE = 0x4
QUOTA_LIMITS_HARDWS_MAX_DISABLE = 0x8
ProcessMemoryPriority = 0
MEMORY_PRIORITY_LOW, MEMORY_PRIORITY_NORMAL = 2, 5
MIN_WS = 16 * 1024 * 1024  # working set ขั้นต่ำเมื่อจำกัด (16 MB)
SIZE_T = ctypes.c_size_t

k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.OpenProcess.restype = wt.HANDLE
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.K32EmptyWorkingSet.argtypes = [wt.HANDLE]
k32.SetProcessWorkingSetSizeEx.argtypes = [wt.HANDLE, SIZE_T, SIZE_T, wt.DWORD]
k32.SetProcessInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
k32.GetCurrentProcess.restype = wt.HANDLE


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", SIZE_T),
                ("WorkingSetSize", SIZE_T), ("QuotaPeakPagedPoolUsage", SIZE_T), ("QuotaPagedPoolUsage", SIZE_T),
                ("QuotaPeakNonPagedPoolUsage", SIZE_T), ("QuotaNonPagedPoolUsage", SIZE_T),
                ("PagefileUsage", SIZE_T), ("PeakPagefileUsage", SIZE_T)]


k32.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wt.DWORD]


# ---- สิทธิ์ SeIncreaseWorkingSetPrivilege (ผู้ใช้ปกติมีอยู่แล้ว แค่ต้องเปิดใช้) ----
class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD), ("Luid", LUID), ("Attributes", wt.DWORD)]


adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
adv.LookupPrivilegeValueW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.POINTER(LUID)]
adv.AdjustTokenPrivileges.argtypes = [wt.HANDLE, wt.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES), wt.DWORD, ctypes.c_void_p, ctypes.c_void_p]


def _enable_privilege(name):
    tok = wt.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(tok)):  # ADJUST | QUERY
        return False
    try:
        luid = LUID()
        if not adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = TOKEN_PRIVILEGES(1, luid, 0x2)  # SE_PRIVILEGE_ENABLED
        adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
        return ctypes.get_last_error() == 0
    finally:
        k32.CloseHandle(tok)


for _p in ("SeIncreaseWorkingSetPrivilege", "SeIncreaseQuotaPrivilege"):
    _enable_privilege(_p)


def _open(pid, access):
    h = k32.OpenProcess(access, False, pid)
    if not h:
        raise OSError(ctypes.get_last_error(), f"เปิดโปรเซส {pid} ไม่ได้")
    return h


def working_set(pid):
    """RAM จริงที่ pid ใช้อยู่ (ไบต์) หรือ None ถ้าอ่านไม่ได้"""
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        c = PROCESS_MEMORY_COUNTERS()
        c.cb = ctypes.sizeof(c)
        return c.WorkingSetSize if k32.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb) else None
    finally:
        k32.CloseHandle(h)


def trim(pid):
    """เคลียร์ RAM ของ pid คืนจำนวนไบต์ที่ลดลง (ประมาณ)"""
    before = working_set(pid) or 0
    h = _open(pid, PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION)
    try:
        if not k32.K32EmptyWorkingSet(h):
            raise OSError(ctypes.get_last_error(), f"เคลียร์ RAM PID {pid} ไม่ได้")
    finally:
        k32.CloseHandle(h)
    return max(0, before - (working_set(pid) or 0))


def set_limit(pid, mb):
    """จำกัด RAM จริงของ pid ไม่เกิน mb เมกะไบต์ (mb ว่าง/0 = ยกเลิกการจำกัด)"""
    h = _open(pid, PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION)
    try:
        if mb:
            mx = int(mb) * 1024 * 1024
            ok = k32.SetProcessWorkingSetSizeEx(h, MIN_WS, mx, QUOTA_LIMITS_HARDWS_MIN_DISABLE | QUOTA_LIMITS_HARDWS_MAX_ENABLE)
        else:
            # (-1, -1) = คืนค่าเริ่มต้นของ Windows และปิด hard limit
            ok = k32.SetProcessWorkingSetSizeEx(h, SIZE_T(-1).value, SIZE_T(-1).value,
                                                QUOTA_LIMITS_HARDWS_MIN_DISABLE | QUOTA_LIMITS_HARDWS_MAX_DISABLE)
        if not ok:
            raise OSError(ctypes.get_last_error(), f"จำกัด RAM PID {pid} ไม่ได้")
    finally:
        k32.CloseHandle(h)


def set_memory_priority(pid, low):
    """จอที่ไม่ได้เล่น: Memory Priority ต่ำ ให้ Windows ดึง RAM จากจอนี้ก่อนเมื่อ RAM ใกล้เต็ม"""
    h = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False
    try:
        v = wt.ULONG(MEMORY_PRIORITY_LOW if low else MEMORY_PRIORITY_NORMAL)
        return bool(k32.SetProcessInformation(h, ProcessMemoryPriority, ctypes.byref(v), ctypes.sizeof(v)))
    finally:
        k32.CloseHandle(h)


def foreground_pid():
    u32.GetForegroundWindow.restype = wt.HWND
    hwnd = u32.GetForegroundWindow()
    p = wt.DWORD()
    if hwnd:
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
    return p.value


# ---- ทำงานอัตโนมัติ ----
INTERVALS = [1, 2, 5, 10, 15, 30]       # นาที
LIMITS = [0, 128, 256, 512, 768, 1024, 1536, 2048, 3072]  # MB (0 = ไม่จำกัด)

state = {"autoTrim": False, "interval": 5, "skipActive": True, "defaultLimit": 0,
         "lastRun": None, "lastFreed": 0, "lastCount": 0, "nextDue": None}
_lock = threading.Lock()
_run_now = threading.Event()
_applied = {}  # {pid: mb ที่ตั้งไปล่าสุด} ไม่ต้องตั้งซ้ำทุกรอบ


def configure(autoTrim=None, interval=None, skipActive=None, defaultLimit=None):
    with _lock:
        if autoTrim is not None:
            state["autoTrim"] = bool(autoTrim)
        if interval is not None and int(interval) in INTERVALS:
            state["interval"] = int(interval)
        if skipActive is not None:
            state["skipActive"] = bool(skipActive)
        if defaultLimit is not None and int(defaultLimit) in LIMITS:
            state["defaultLimit"] = int(defaultLimit)
        state["nextDue"] = time.time() + state["interval"] * 60
    _run_now.set()  # ใช้ค่าจำกัดใหม่ทันที (ไม่ trim ถ้าไม่ได้สั่ง)


def settings():
    return {k: state[k] for k in ("autoTrim", "interval", "skipActive", "defaultLimit")}


def public_state():
    s = dict(state)
    s["nextIn"] = max(0, int(s["nextDue"] - time.time())) if s["nextDue"] and s["autoTrim"] else None
    s["intervals"], s["limits"] = INTERVALS, LIMITS
    return s


_trim_request = [False]


def wake():
    """ใช้ค่าจำกัด RAM ที่เพิ่งเปลี่ยนทันที (ไม่ต้องรอรอบถัดไป)"""
    _run_now.set()


def trim_now():
    _trim_request[0] = True
    _run_now.set()


def apply_limits(windows, limit_for, log):
    """windows: {pid: userId หรือ None} ตั้งค่าจำกัด RAM ให้ทุกจอตามบัญชี (ตั้งเฉพาะที่เปลี่ยน)"""
    for pid in list(_applied):
        if pid not in windows:
            _applied.pop(pid)
    for pid, uid in windows.items():
        mb = limit_for(uid)
        if _applied.get(pid, 0 if mb else None) == mb:
            continue
        try:
            set_limit(pid, mb)
            _applied[pid] = mb
            log(f"PID {pid}: {'จำกัด RAM ' + str(mb) + ' MB' if mb else 'ยกเลิกจำกัด RAM'}")
        except OSError as ex:
            _applied[pid] = mb  # ไม่ลองซ้ำทุกรอบ
            log(f"PID {pid}: ตั้งจำกัด RAM ไม่ได้ ({ex})")


def trim_all(pids, skip_pid=None):
    freed, count = 0, 0
    for pid in pids:
        if pid == skip_pid:
            continue
        try:
            freed += trim(pid)
            count += 1
        except OSError:
            pass
    return freed, count


def _loop(get_windows, limit_for, is_busy, log):
    last_fg = None
    while True:
        _run_now.wait(5)
        _run_now.clear()
        try:
            windows = get_windows()  # {pid: userId|None} ของจอที่มีหน้าต่าง
            apply_limits(windows, limit_for, log)
            fg = foreground_pid()
            if fg != last_fg:  # จอที่เล่นอยู่ใช้ priority ปกติ จอที่เหลือ priority ต่ำ
                for pid in windows:
                    set_memory_priority(pid, pid != fg)
                last_fg = fg
            manual = _trim_request[0]
            due = state["autoTrim"] and state["nextDue"] and time.time() >= state["nextDue"]
            if not (manual or due) or (due and not manual and is_busy()):
                continue
            _trim_request[0] = False
            skip = fg if state["skipActive"] and not manual else None
            freed, count = trim_all(list(windows), skip)
            state["lastRun"] = time.strftime("%H:%M:%S")
            state["lastFreed"], state["lastCount"] = freed, count
            log(f"เคลียร์ RAM {count} จอ คืน RAM ได้ ~{freed // (1024 * 1024)} MB")
        except Exception as ex:
            log(f"เคลียร์ RAM ผิดพลาด: {ex}")
        finally:
            with _lock:
                if state["nextDue"] is None or time.time() >= state["nextDue"]:
                    state["nextDue"] = time.time() + state["interval"] * 60


def start(get_windows, limit_for, is_busy, log, saved=None):
    if saved:
        configure(saved.get("autoTrim"), saved.get("interval"), saved.get("skipActive"), saved.get("defaultLimit"))
    with _lock:
        state["nextDue"] = time.time() + state["interval"] * 60
    threading.Thread(target=_loop, args=(get_windows, limit_for, is_busy, log), name="ram", daemon=True).start()


if __name__ == "__main__":
    import sys
    pid = int(sys.argv[1])
    print("ws MB", (working_set(pid) or 0) // 2**20)
    print("trimmed MB", trim(pid) // 2**20)
    print("ws MB", (working_set(pid) or 0) // 2**20)
    if len(sys.argv) > 2:
        set_limit(pid, int(sys.argv[2]))
        time.sleep(3)
        print("after limit ws MB", (working_set(pid) or 0) // 2**20)
        set_limit(pid, 0)
        print("limit removed")
