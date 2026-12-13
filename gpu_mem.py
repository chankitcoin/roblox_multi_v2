"""อ่านหน่วยความจำการ์ดจอ (VRAM) ที่แต่ละโปรเซสใช้ จาก Performance Counter "GPU Process Memory"
(ตัวเลขเดียวกับคอลัมน์ Dedicated GPU memory ใน Task Manager)

อ่านด้วยเธรดเบื้องหลังทุก INTERVAL วินาที แล้วเก็บไว้ หน้าเว็บที่ refresh ทุก 2 วินาทีจะได้ไม่ช้า
"""
import ctypes
import ctypes.wintypes as wt
import re
import threading
import time

pdh = ctypes.WinDLL("pdh")
INTERVAL = 2.0
PDH_FMT_LARGE = 0x00000400
PDH_MORE_DATA = 0x800007D2


class PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("largeValue", ctypes.c_longlong)]


class PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [("szName", wt.LPWSTR), ("FmtValue", PDH_FMT_COUNTERVALUE)]


pdh.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
pdh.PdhAddEnglishCounterW.argtypes = [wt.HANDLE, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
pdh.PdhCollectQueryData.argtypes = [wt.HANDLE]
pdh.PdhGetFormattedCounterArrayW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                             ctypes.POINTER(wt.DWORD), ctypes.c_void_p]

_PID = re.compile(r"pid_(\d+)_")
_cache = {"dedicated": {}, "shared": {}, "at": 0.0, "error": None}


def _read(counter):
    """{pid: ไบต์} รวมทุก adapter ของ counter (instance ชื่อแบบ pid_1234_luid_..._phys_0)"""
    size, count = wt.DWORD(0), wt.DWORD(0)
    st = pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), None)
    if st & 0xFFFFFFFF != PDH_MORE_DATA:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    st = pdh.PdhGetFormattedCounterArrayW(counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), buf)
    if st != 0:
        return {}
    items = ctypes.cast(buf, ctypes.POINTER(PDH_FMT_COUNTERVALUE_ITEM_W))
    out = {}
    for i in range(count.value):
        it = items[i]
        m = _PID.match(it.szName or "")
        if m and it.FmtValue.CStatus in (0, 1):  # PDH_CSTATUS_VALID_DATA / NEW_DATA
            pid = int(m.group(1))
            out[pid] = out.get(pid, 0) + it.FmtValue.largeValue
    return out


def _loop():
    q = wt.HANDLE()
    ded, sh = wt.HANDLE(), wt.HANDLE()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0 \
            or pdh.PdhAddEnglishCounterW(q, r"\GPU Process Memory(*)\Dedicated Usage", 0, ctypes.byref(ded)) != 0 \
            or pdh.PdhAddEnglishCounterW(q, r"\GPU Process Memory(*)\Shared Usage", 0, ctypes.byref(sh)) != 0:
        _cache["error"] = "เครื่องนี้ไม่มี counter GPU Process Memory (ต้องใช้ Windows 10 1709 ขึ้นไป)"
        return
    while True:
        try:
            if pdh.PdhCollectQueryData(q) == 0:
                _cache["dedicated"], _cache["shared"] = _read(ded), _read(sh)
                _cache["at"] = time.time()
        except Exception as ex:
            _cache["error"] = str(ex)
        time.sleep(INTERVAL)


def start():
    threading.Thread(target=_loop, name="gpu-mem", daemon=True).start()


def usage_mb(pid):
    """(dedicated MB, shared MB) ของ pid หรือ (None, None) ถ้ายังไม่มีข้อมูล"""
    if not _cache["at"]:
        return None, None
    d, s = _cache["dedicated"].get(pid), _cache["shared"].get(pid)
    mb = lambda v: None if v is None else round(v / (1024 * 1024))
    return mb(d), mb(s)


if __name__ == "__main__":
    start()
    time.sleep(3)
    for pid, v in sorted(_cache["dedicated"].items(), key=lambda x: -x[1])[:10]:
        print(pid, usage_mb(pid))
    print(_cache["error"])
