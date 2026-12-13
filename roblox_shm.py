"""ล้างแคชหน้าต่างที่ค้างในหน่วยความจำร่วมของ Roblox (Section "<path exe>.shm")

สาเหตุที่ Roblox ค้าง (ตรวจจริง 13/12 17:05):
  โปรเซสเบื้องหลัง (--launch-to-tray) เขียน HWND ของตัวเอง (offset 0) และ PID (offset 8) ไว้ใน
  \\Sessions\\N\\BaseNamedObjects\\C:_Program Files_Roblox_Versions_<ver>_RobloxPlayerBeta.exe.shm
  ถ้าโปรเซสนั้นถูกปิดแบบไม่ปกติ ค่าใน shm ไม่ถูกลบ จอใหม่ทุกจอจะส่งข้อความ (ID 49607) ไปหา HWND ที่ไม่มีแล้ว
  แล้วแครชทันที: "NoReload with Tray only" ... SingleInstanceGuard ... error 1400 (Invalid window handle)
  Section นี้อยู่ตราบที่ยังมีจอ Roblox เปิดอยู่สักจอ จึงต้องปิดทุกจอถึงจะหายเอง

แก้: ถ้า HWND ใน shm ไม่ใช่หน้าต่างที่มีอยู่จริง ให้ลบ HWND/PID ทิ้ง (เป็น 0 = ไม่มีโปรเซสเบื้องหลัง)
"""
import ctypes
import ctypes.wintypes as wt
import struct

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32")
k32.OpenFileMappingW.restype = wt.HANDLE
k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
k32.CloseHandle.argtypes = [wt.HANDLE]
u32.IsWindow.argtypes = [wt.HWND]

FILE_MAP_WRITE, FILE_MAP_READ = 0x2, 0x4
HEADER = 16  # HWND (8 ไบต์) + PID (4) + อื่นๆ (4)


def section_name(exe_path):
    """ชื่อ Section ที่ Roblox ใช้: path ของ exe ที่แทน \\ ด้วย _ แล้วต่อท้าย .shm"""
    return exe_path.replace("\\", "_") + ".shm"


def _open(name):
    h = k32.OpenFileMappingW(FILE_MAP_READ | FILE_MAP_WRITE, False, name)
    if not h:
        return None, None
    view = k32.MapViewOfFile(h, FILE_MAP_READ | FILE_MAP_WRITE, 0, 0, HEADER)
    if not view:
        k32.CloseHandle(h)
        return None, None
    return h, view


def read(exe_path):
    """คืน {"hwnd", "pid", "alive"} ของโปรเซสเบื้องหลังที่ Roblox จำไว้ หรือ None ถ้าไม่มี Section (ไม่มีจอเปิดอยู่)"""
    h, view = _open(section_name(exe_path))
    if not h:
        return None
    try:
        hwnd, pid = struct.unpack("<QI", ctypes.string_at(view, 12))
    finally:
        k32.UnmapViewOfFile(view)
        k32.CloseHandle(h)
    return {"hwnd": hwnd, "pid": pid, "alive": bool(hwnd) and bool(u32.IsWindow(wt.HWND(hwnd)))}


def heal(exe_paths):
    """ลบ HWND ที่ไม่มีแล้วออกจาก shm ของ Roblox ทุกเวอร์ชันใน exe_paths คืน list ของ (exe, hwnd, pid) ที่ลบ"""
    fixed = []
    for exe in {p for p in exe_paths if p}:
        h, view = _open(section_name(exe))
        if not h:
            continue
        try:
            hwnd, pid = struct.unpack("<QI", ctypes.string_at(view, 12))
            if hwnd and not u32.IsWindow(wt.HWND(hwnd)):
                ctypes.memmove(view, b"\0" * 12, 12)
                fixed.append((exe, hwnd, pid))
        finally:
            k32.UnmapViewOfFile(view)
            k32.CloseHandle(h)
    return fixed
