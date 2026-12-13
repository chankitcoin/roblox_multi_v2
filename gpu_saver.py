"""โหมดประหยัด GPU: ให้แต่ละจอ Roblox ใช้ VRAM/RAM และ GPU น้อยลง

ทำ 2 อย่างก่อนเปิดจอใหม่ทุกครั้ง (Roblox อ่านค่าพวกนี้ตอนเริ่มจอ จอที่เปิดอยู่แล้วไม่เปลี่ยน):
1. ClientAppSettings.json ในทุกโฟลเดอร์ Versions\\*\\ClientSettings — ใส่ FFlag กราฟิกต่ำ
   (เท็กซ์เจอร์ต่ำสุด, ปิด MSAA/เงา/Post-FX/หญ้า, จำกัด FPS) แฟล็กที่ Roblox ไม่ยอมรับจะถูกเมินเฉยๆ ไม่ทำให้เกมพัง
   เก็บแฟล็กอื่นของผู้ใช้ไว้ตามเดิม ลบเฉพาะแฟล็กของเราเมื่อปิดโหมด
2. GlobalBasicSettings_13.xml — ตั้งคุณภาพกราฟิกเป็นระดับ 1 (ต่ำสุด) และจำค่าเดิมไว้คืนตอนปิดโหมด
"""
import glob
import json
import os
import re

ROBLOX = os.path.expandvars(r"%LOCALAPPDATA%\Roblox")
BASIC = os.path.join(ROBLOX, "GlobalBasicSettings_13.xml")
FPS_CHOICES = [5, 10, 15, 20, 30, 45, 60]


def flags(fps):
    return {
        "DFIntTaskSchedulerTargetFps": int(fps),       # จำกัด FPS
        "DFFlagTextureQualityOverrideEnabled": True,   # เท็กซ์เจอร์ต่ำสุด (ลด VRAM มากที่สุด)
        "DFIntTextureQualityOverride": 0,
        "FIntDebugForceMSAASamples": 0,                # ปิด anti-aliasing
        "DFIntDebugFRMQualityLevelOverride": 1,        # คุณภาพเรนเดอร์ระดับ 1
        "FIntRenderShadowIntensity": 0,                # ปิดเงา
        "FFlagDisablePostFx": True,                    # ปิด Bloom/Blur/SunRays
        "FIntFRMMinGrassDistance": 0,                  # ไม่วาดหญ้า
        "FIntFRMMaxGrassDistance": 0,
        "FIntTerrainArraySliceSize": 4,                # เท็กซ์เจอร์ภูมิประเทศเล็ก
    }


OUR_KEYS = set(flags(30))


def _version_dirs():
    out = []
    for root in (os.path.join(ROBLOX, "Versions"), r"C:\Program Files (x86)\Roblox\Versions", r"C:\Program Files\Roblox\Versions"):
        out += [os.path.dirname(p) for p in glob.glob(os.path.join(root, "*", "RobloxPlayerBeta.exe"))]
    return out


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def apply_flags(enabled, fps):
    """ใส่/ลบแฟล็กประหยัด GPU ในทุกเวอร์ชันของ Roblox คืนจำนวนโฟลเดอร์ที่แก้"""
    changed = 0
    for d in _version_dirs():
        path = os.path.join(d, "ClientSettings", "ClientAppSettings.json")
        try:
            with open(path, encoding="utf-8") as f:
                cur = json.load(f)
            if not isinstance(cur, dict):
                cur = {}
        except (OSError, ValueError):
            cur = {}
        new = {k: v for k, v in cur.items() if k not in OUR_KEYS}
        if enabled:
            new.update(flags(fps))
        if new == cur:
            continue
        if not new:
            if os.path.exists(path):
                os.remove(path)
        else:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _write_json(path, new)
        changed += 1
    return changed


_QUALITY = (("int", "GraphicsQualityLevel"), ("token", "SavedQualityLevel"))


def read_quality():
    try:
        with open(BASIC, encoding="utf-8", newline="") as f:
            xml = f.read()
    except OSError:
        return None
    out = {}
    for tag, name in _QUALITY:
        m = re.search(rf'<{tag} name="{name}">(-?\d+)</{tag}>', xml)
        if m:
            out[name] = int(m.group(1))
    return out


def set_quality(values):
    """values: {"GraphicsQualityLevel": n, "SavedQualityLevel": n} — Roblox อ่านตอนเริ่มจอ"""
    try:
        with open(BASIC, encoding="utf-8", newline="") as f:
            xml = f.read()
    except OSError:
        return False
    new = xml
    for tag, name in _QUALITY:
        if name in values:
            new = re.sub(rf'(<{tag} name="{name}">)-?\d+(</{tag}>)', rf"\g<1>{int(values[name])}\g<2>", new)
    if new != xml:
        tmp = BASIC + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        os.replace(tmp, BASIC)
    return True


LOW_QUALITY = {"GraphicsQualityLevel": 1, "SavedQualityLevel": 1}
