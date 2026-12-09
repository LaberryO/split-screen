"""HDMI 디스플레이 감지 및 EDID 기반 모니터 정보 조회 모듈.

Windows 디스플레이 해상도를 직접 변경하지 않고, 연결된 모니터의
물리 좌표, 연결 인터페이스(HDMI 여부), 그리고 EDID 기반 네이티브 해상도 및
비율을 안전하게 조회합니다.
"""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from math import gcd
import winreg

# ---------------------------------------------------------------------------
# Win32 상수 정의
# ---------------------------------------------------------------------------
MONITORINFOF_PRIMARY = 0x00000001
QDC_ONLY_ACTIVE_PATHS = 0x00000002

# DISPLAYCONFIG_DEVICE_INFO_TYPE 열거형
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_PREFERRED_MODE = 9

# DISPLAYCONFIG_MODE_INFO_TYPE 열거형
DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
DISPLAYCONFIG_MODE_INFO_TYPE_TARGET = 2

# 주요 출력 기술(연결 단자) 코드 매핑
OUTPUT_TECH_NAMES: dict[int, str] = {
    0: "HD15 (VGA)",
    1: "S-Video",
    2: "Composite",
    3: "Component",
    4: "DVI",
    5: "HDMI",
    6: "LVDS (Internal)",
    8: "D-Jpn",
    9: "SDI",
    10: "DisplayPort (External)",
    11: "DisplayPort (Internal)",
    12: "UDI (External)",
    13: "UDI (Internal)",
    14: "SDTV Dongle",
    15: "Miracast",
    16: "Indirect Wired",
    0x80000000: "Internal",
}
OUTPUT_TECH_HDMI = 5


# ---------------------------------------------------------------------------
# Win32 ctypes 구조체 정의 (Windows SDK wingdi.h / winuser.h 기준)
# ---------------------------------------------------------------------------
class LUID(ctypes.Structure):
    _fields_ = [
        ("LowPart", wintypes.DWORD),
        ("HighPart", wintypes.LONG),
    ]


class POINTL(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    """EnumDisplayMonitors 콜백에서 모니터 물리 좌표와 GDI 장치명을 받기 위한 구조체."""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [
        ("Numerator", ctypes.c_uint32),
        ("Denominator", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_2DREGION(ctypes.Structure):
    _fields_ = [
        ("cx", ctypes.c_uint32),
        ("cy", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("statusFlags", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
        ("modeInfoIdx", ctypes.c_uint32),
        ("outputTechnology", ctypes.c_uint32),
        ("rotation", ctypes.c_uint32),
        ("scaling", ctypes.c_uint32),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", ctypes.c_uint32),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_VIDEO_SIGNAL_INFO(ctypes.Structure):
    _fields_ = [
        ("pixelRate", ctypes.c_uint64),
        ("hSyncFreq", DISPLAYCONFIG_RATIONAL),
        ("vSyncFreq", DISPLAYCONFIG_RATIONAL),
        ("activeSize", DISPLAYCONFIG_2DREGION),
        ("totalSize", DISPLAYCONFIG_2DREGION),
        ("videoStandard", ctypes.c_uint32),
        ("scanLineOrdering", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_TARGET_MODE(ctypes.Structure):
    _fields_ = [
        ("targetVideoSignalInfo", DISPLAYCONFIG_VIDEO_SIGNAL_INFO),
    ]


class DISPLAYCONFIG_SOURCE_MODE(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("pixelFormat", ctypes.c_uint32),
        ("position", POINTL),
    ]


class _DISPLAYCONFIG_MODE_UNION(ctypes.Union):
    _fields_ = [
        ("targetMode", DISPLAYCONFIG_TARGET_MODE),
        ("sourceMode", DISPLAYCONFIG_SOURCE_MODE),
        # desktopImageInfo는 최대 40바이트이므로 targetMode(48바이트) 내에 포함됨
        ("raw", ctypes.c_byte * 48),
    ]


class DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", ctypes.c_uint32),
        ("id", ctypes.c_uint32),
        ("adapterId", LUID),
        ("u", _DISPLAYCONFIG_MODE_UNION),
    ]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("adapterId", LUID),
        ("id", ctypes.c_uint32),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wintypes.WCHAR * 32),
    ]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", ctypes.c_uint32),
        ("outputTechnology", ctypes.c_uint32),
        ("edidManufactureId", ctypes.c_uint16),
        ("edidProductCodeId", ctypes.c_uint16),
        ("connectorInstance", ctypes.c_uint32),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class DISPLAYCONFIG_TARGET_PREFERRED_MODE(ctypes.Structure):
    """EDID 기반 모니터 선호(네이티브) 해상도를 조회하기 위한 구조체."""

    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("width", ctypes.c_uint32),
        ("height", ctypes.c_uint32),
        ("targetMode", DISPLAYCONFIG_TARGET_MODE),
    ]


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DisplayInfo:
    """연결된 단일 디스플레이의 물리 좌표 및 EDID 메타데이터."""

    device_name: str  # GDI 장치명 (예: \\.\DISPLAY2)
    friendly_name: str  # EDID 친화 이름 (예: LG SIGNAGE)
    left: int  # 가상 데스크톱 기준 좌측 물리 좌표 (px)
    top: int  # 가상 데스크톱 기준 상단 물리 좌표 (px)
    width: int  # 현재 활성 가로 해상도 (px)
    height: int  # 현재 활성 세로 해상도 (px)
    is_primary: bool  # 주 모니터 여부
    connection_type: str  # 연결 단자 이름 (HDMI, Internal 등)
    is_hdmi: bool  # HDMI 연결 여부
    edid_native_width: int  # EDID 선호(네이티브) 가로 해상도 (px)
    edid_native_height: int  # EDID 선호(네이티브) 세로 해상도 (px)
    physical_width_cm: int | None = None  # EDID 물리 가로 크기 (cm, 선택)
    physical_height_cm: int | None = None  # EDID 물리 세로 크기 (cm, 선택)

    @property
    def aspect_ratio_text(self) -> str:
        """EDID 네이티브 해상도 기준의 간략화된 종횡비 문자열을 반환합니다."""
        w = self.edid_native_width or self.width
        h = self.edid_native_height or self.height
        if w <= 0 or h <= 0:
            return "Unknown"
        divisor = gcd(w, h)
        return f"{w // divisor}:{h // divisor}"

    @property
    def label(self) -> str:
        """컨트롤러 UI 드롭다운에 표시할 요약 라벨을 생성합니다."""
        tags: list[str] = []
        if self.is_hdmi:
            tags.append("HDMI")
        elif self.connection_type:
            tags.append(self.connection_type)
        if self.is_primary:
            tags.append("주 모니터")

        tag_str = f"[{' / '.join(tags)}] " if tags else ""
        name = self.friendly_name or self.device_name
        edid_str = (
            f"EDID {self.edid_native_width}x{self.edid_native_height}"
            if self.edid_native_width and self.edid_native_height
            else f"{self.width}x{self.height}"
        )
        return (
            f"{tag_str}{name} ({self.width}x{self.height}, "
            f"{edid_str}, {self.aspect_ratio_text})"
        )


# ---------------------------------------------------------------------------
# 내부 보조 함수: 레지스트리 EDID 파싱 및 QueryDisplayConfig 조회
# ---------------------------------------------------------------------------
def _read_edid_physical_size_cm(monitor_device_path: str) -> tuple[int | None, int | None]:
    """모니터 장치 경로로부터 레지스트리 EDID 바이트를 읽어 물리 크기(cm)를 추출합니다.

    EDID 표준(VESA E-EDID 1.3/1.4):
    - Byte 21 (0x15): 최대 수평 이미지 크기 (cm)
    - Byte 22 (0x16): 최대 수직 이미지 크기 (cm)
    접근 권한이 없거나 경로가 일치하지 않으면 안전하게 (None, None)을 반환합니다.
    """
    if not monitor_device_path:
        return (None, None)

    # 장치 경로 예시: \\?\DISPLAY#GSM5B55#5&1234abcd&0&UID4352#{e6f07b5f-...}
    cleaned = monitor_device_path.removeprefix("\\\\?\\")
    parts = cleaned.split("#")
    if len(parts) < 3 or parts[0].upper() != "DISPLAY":
        return (None, None)

    hardware_id = parts[1]
    instance_id = parts[2]
    reg_path = rf"SYSTEM\CurrentControlSet\Enum\DISPLAY\{hardware_id}\{instance_id}\Device Parameters"

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as key:
            edid_bytes, _ = winreg.QueryValueEx(key, "EDID")
            if isinstance(edid_bytes, (bytes, bytearray)) and len(edid_bytes) >= 23:
                # EDID 헤더(00 FF FF FF FF FF FF 00) 검증
                if edid_bytes[:8] == b"\x00\xff\xff\xff\xff\xff\xff\x00":
                    w_cm = edid_bytes[21]
                    h_cm = edid_bytes[22]
                    if w_cm > 0 and h_cm > 0:
                        return (int(w_cm), int(h_cm))
    except OSError:
        # 레지스트리 권한 제한 또는 가상 모니터 등 EDID 미존재 시 무시
        pass

    return (None, None)


def _query_display_config_metadata() -> dict[str, dict[str, object]]:
    """Win32 QueryDisplayConfig를 호출해 GDI 장치명별 HDMI/EDID 메타데이터를 수집합니다."""
    user32 = ctypes.windll.user32
    path_count = ctypes.c_uint32(0)
    mode_count = ctypes.c_uint32(0)

    # 1단계: 필요한 버퍼 크기 조회
    res = user32.GetDisplayConfigBufferSizes(
        QDC_ONLY_ACTIVE_PATHS,
        ctypes.byref(path_count),
        ctypes.byref(mode_count),
    )
    if res != 0 or path_count.value == 0:
        return {}

    paths = (DISPLAYCONFIG_PATH_INFO * path_count.value)()
    modes = (DISPLAYCONFIG_MODE_INFO * mode_count.value)()

    # 2단계: 활성 디스플레이 경로 및 모드 정보 조회
    res = user32.QueryDisplayConfig(
        QDC_ONLY_ACTIVE_PATHS,
        ctypes.byref(path_count),
        paths,
        ctypes.byref(mode_count),
        modes,
        None,
    )
    if res != 0:
        return {}

    metadata_by_gdi: dict[str, dict[str, object]] = {}

    for i in range(path_count.value):
        path = paths[i]

        # 소스 정보로부터 GDI 장치명(\\.\DISPLAY1 등) 조회
        src_name = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
        src_name.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
        src_name.header.size = ctypes.sizeof(src_name)
        src_name.header.adapterId = path.sourceInfo.adapterId
        src_name.header.id = path.sourceInfo.id
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(src_name)) != 0:
            continue

        gdi_name = src_name.viewGdiDeviceName
        if not gdi_name:
            continue

        # 타겟 정보로부터 모니터 이름, 단자 종류(HDMI 여부), 장치 경로 조회
        tgt_name = DISPLAYCONFIG_TARGET_DEVICE_NAME()
        tgt_name.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
        tgt_name.header.size = ctypes.sizeof(tgt_name)
        tgt_name.header.adapterId = path.targetInfo.adapterId
        tgt_name.header.id = path.targetInfo.id

        friendly_name = ""
        device_path = ""
        output_tech = int(path.targetInfo.outputTechnology)
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(tgt_name)) == 0:
            friendly_name = tgt_name.monitorFriendlyDeviceName.strip()
            device_path = tgt_name.monitorDevicePath.strip()
            output_tech = int(tgt_name.outputTechnology)

        # EDID 기반 선호(네이티브) 해상도 조회
        pref_mode = DISPLAYCONFIG_TARGET_PREFERRED_MODE()
        pref_mode.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_PREFERRED_MODE
        pref_mode.header.size = ctypes.sizeof(pref_mode)
        pref_mode.header.adapterId = path.targetInfo.adapterId
        pref_mode.header.id = path.targetInfo.id

        edid_w = 0
        edid_h = 0
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(pref_mode)) == 0:
            edid_w = int(pref_mode.width)
            edid_h = int(pref_mode.height)

        phys_w_cm, phys_h_cm = _read_edid_physical_size_cm(device_path)
        conn_name = OUTPUT_TECH_NAMES.get(output_tech, f"Other({output_tech})")

        # 복제 모드 등으로 동일 GDI 장치명이 여러 경로에 매핑될 수 있으므로,
        # HDMI 경로가 발견되면 우선 덮어씁니다.
        existing = metadata_by_gdi.get(gdi_name)
        is_hdmi = output_tech == OUTPUT_TECH_HDMI
        if existing is None or (is_hdmi and not existing.get("is_hdmi", False)):
            metadata_by_gdi[gdi_name] = {
                "friendly_name": friendly_name,
                "connection_type": conn_name,
                "is_hdmi": is_hdmi,
                "edid_native_width": edid_w,
                "edid_native_height": edid_h,
                "physical_width_cm": phys_w_cm,
                "physical_height_cm": phys_h_cm,
            }

    return metadata_by_gdi


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------
def enumerate_displays() -> list[DisplayInfo]:
    """현재 시스템에 연결된 모든 활성 디스플레이 목록을 조회합니다.

    반환 목록은 사이니지(HDMI 외부 모니터) 선택 편의를 위해 다음 우선순위로 정렬됩니다:
    1. HDMI 연결 & 보조(비-주) 모니터
    2. 기타 보조(비-주) 모니터
    3. 주 모니터 (노트북 내장 화면 등)
    """
    user32 = ctypes.windll.user32
    config_meta = _query_display_config_metadata()
    displays: list[DisplayInfo] = []

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def _callback(
        hmonitor: int,
        _hdc: int,
        _lprect: ctypes.POINTER(wintypes.RECT),
        _lparam: int,
    ) -> bool:
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            rect = info.rcMonitor
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            device_name = info.szDevice
            is_primary = bool(info.dwFlags & MONITORINFOF_PRIMARY)

            meta = config_meta.get(device_name, {})
            edid_w = int(meta.get("edid_native_width") or 0) or width
            edid_h = int(meta.get("edid_native_height") or 0) or height

            displays.append(
                DisplayInfo(
                    device_name=device_name,
                    friendly_name=str(meta.get("friendly_name") or ""),
                    left=int(rect.left),
                    top=int(rect.top),
                    width=int(width),
                    height=int(height),
                    is_primary=is_primary,
                    connection_type=str(meta.get("connection_type") or ""),
                    is_hdmi=bool(meta.get("is_hdmi", False)),
                    edid_native_width=edid_w,
                    edid_native_height=edid_h,
                    physical_width_cm=meta.get("physical_width_cm"),  # type: ignore[arg-type]
                    physical_height_cm=meta.get("physical_height_cm"),  # type: ignore[arg-type]
                )
            )
        return True

    callback_ptr = MONITORENUMPROC(_callback)
    user32.EnumDisplayMonitors(None, None, callback_ptr, 0)

    # HDMI 보조 모니터가 목록 최상단에 오도록 정렬
    displays.sort(key=lambda d: (d.is_primary, not d.is_hdmi, d.left, d.top))
    return displays


# ---------------------------------------------------------------------------
# 디스플레이 지원 해상도 열거 및 안전한 임시 해상도 변경 / 자동 원상복구
# ---------------------------------------------------------------------------
ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
DM_BITSPERPEL = 0x00040000
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
CDS_TEST = 0x00000002
DISP_CHANGE_SUCCESSFUL = 0


class DEVMODEW(ctypes.Structure):
    """EnumDisplaySettingsW / ChangeDisplaySettingsExW 호출용 Win32 DEVMODEW 구조체 (220 bytes)."""

    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPosition", POINTL),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class DisplayMode:
    """디스플레이가 지원하는 단일 해상도 및 주사율 정보."""

    width: int
    height: int
    refresh_hz: int
    bits_per_pel: int = 32

    @property
    def aspect_text(self) -> str:
        if self.width <= 0 or self.height <= 0:
            return "-"
        g = gcd(self.width, self.height)
        return f"{self.width // g}:{self.height // g}"

    @property
    def label(self) -> str:
        return f"{self.width}x{self.height} @ {self.refresh_hz}Hz ({self.aspect_text})"


# 앱 실행 중 해상도를 변경한 디스플레이의 최초 원래 해상도 백업 (device_name -> DisplayMode)
_original_display_modes: dict[str, DisplayMode] = {}
_auto_restore_display_on_exit: bool = True


def set_auto_restore_display_on_exit(enabled: bool) -> None:
    """프로그램 종료 시 변경된 해상도를 원래대로 자동 복구할지 설정합니다."""
    global _auto_restore_display_on_exit
    _auto_restore_display_on_exit = bool(enabled)


def has_modified_display_mode(device_name: str | None = None) -> bool:
    """지정 장치(또는 전체)에 대해 앱이 변경한 해상도 백업이 존재하는지 반환합니다."""
    if device_name is None:
        return bool(_original_display_modes)
    return device_name in _original_display_modes


def get_current_display_mode(device_name: str) -> DisplayMode | None:
    """특정 디스플레이 장치의 현재 적용 중인 해상도와 주사율을 조회합니다."""
    user32 = ctypes.windll.user32
    user32.EnumDisplaySettingsW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(DEVMODEW),
    ]
    user32.EnumDisplaySettingsW.restype = wintypes.BOOL

    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if not user32.EnumDisplaySettingsW(device_name, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
        return None
    if dm.dmPelsWidth <= 0 or dm.dmPelsHeight <= 0:
        return None
    return DisplayMode(
        width=int(dm.dmPelsWidth),
        height=int(dm.dmPelsHeight),
        refresh_hz=int(dm.dmDisplayFrequency),
        bits_per_pel=int(dm.dmBitsPerPel or 32),
    )


def enumerate_display_modes(device_name: str) -> list[DisplayMode]:
    """디스플레이가 공식 지원하는 32-bit 해상도 목록을 고해상도 순으로 반환합니다.

    동일 (width, height)에 주사율이 여러 개 있으면 가장 높은 주사율(60Hz 등)을 우선 선택하고,
    현재 적용 중인 해상도와 같은 항목은 우선 보존합니다.
    """
    user32 = ctypes.windll.user32
    user32.EnumDisplaySettingsW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(DEVMODEW),
    ]
    user32.EnumDisplaySettingsW.restype = wintypes.BOOL

    current = get_current_display_mode(device_name)
    best_by_res: dict[tuple[int, int], DisplayMode] = {}

    idx = 0
    while True:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        if not user32.EnumDisplaySettingsW(device_name, idx, ctypes.byref(dm)):
            break
        idx += 1

        bpp = int(dm.dmBitsPerPel)
        w = int(dm.dmPelsWidth)
        h = int(dm.dmPelsHeight)
        hz = int(dm.dmDisplayFrequency)
        if bpp < 32 or w < 640 or h < 480:
            continue

        key = (w, h)
        candidate = DisplayMode(width=w, height=h, refresh_hz=hz, bits_per_pel=bpp)
        prev = best_by_res.get(key)
        # 현재 활성 모드와 동일한 주사율이거나, 기존보다 높은 주사율이면 채택
        if prev is None:
            best_by_res[key] = candidate
        elif current is not None and candidate == current:
            best_by_res[key] = candidate
        elif (current is None or prev != current) and candidate.refresh_hz > prev.refresh_hz:
            best_by_res[key] = candidate

    if current is not None:
        best_by_res.setdefault((current.width, current.height), current)

    modes = list(best_by_res.values())
    # 해상도(가로 x 세로) 내림차순, 주사율 내림차순 정렬
    modes.sort(key=lambda m: (m.width * m.height, m.width, m.refresh_hz), reverse=True)
    return modes


def _apply_devmode(device_name: str, mode: DisplayMode) -> tuple[bool, str]:
    """ChangeDisplaySettingsExW로 지정 해상도를 임시 적용(flags=0, 레지스트리 미기록)합니다."""
    user32 = ctypes.windll.user32
    user32.ChangeDisplaySettingsExW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(DEVMODEW),
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    user32.ChangeDisplaySettingsExW.restype = wintypes.LONG

    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    dm.dmFields = DM_BITSPERPEL | DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    dm.dmBitsPerPel = mode.bits_per_pel
    dm.dmPelsWidth = mode.width
    dm.dmPelsHeight = mode.height
    dm.dmDisplayFrequency = mode.refresh_hz

    # 1단계: CDS_TEST로 실제 적용 가능 여부 사전 검증
    test_res = user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None, CDS_TEST, None)
    if test_res != DISP_CHANGE_SUCCESSFUL:
        return False, f"해당 해상도는 이 디스플레이에서 적용할 수 없습니다 (code={test_res})."

    # 2단계: flags=0(임시 적용)으로 변경하여 재부팅/비정상 종료 시에도 원래 설정 보호
    apply_res = user32.ChangeDisplaySettingsExW(device_name, ctypes.byref(dm), None, 0, None)
    if apply_res != DISP_CHANGE_SUCCESSFUL:
        return False, f"해상도 변경에 실패했습니다 (code={apply_res})."

    return True, f"{device_name} 해상도를 {mode.label}(으)로 임시 변경했습니다."


def change_display_mode(device_name: str, target_mode: DisplayMode) -> tuple[bool, str]:
    """디스플레이 해상도를 안전하게 임시 변경하고, 최초 변경 전 원래 해상도를 백업합니다."""
    current = get_current_display_mode(device_name)
    if current is not None and current == target_mode:
        return True, f"이미 현재 해상도({target_mode.label})와 동일합니다."

    # 최초 변경 시 원래 해상도를 기록해 두고, 원래 해상도로 되돌린 경우 백업 정리
    if device_name not in _original_display_modes and current is not None:
        _original_display_modes[device_name] = current

    ok, msg = _apply_devmode(device_name, target_mode)
    if ok:
        orig = _original_display_modes.get(device_name)
        if orig is not None and orig == target_mode:
            _original_display_modes.pop(device_name, None)
    return ok, msg


def restore_display_mode(device_name: str) -> tuple[bool, str]:
    """지정 디스플레이를 앱 실행 전 원래 해상도로 복구합니다."""
    orig = _original_display_modes.get(device_name)
    if orig is None:
        return True, "복구할 해상도 변경 이력이 없습니다."

    ok, msg = _apply_devmode(device_name, orig)
    if ok:
        _original_display_modes.pop(device_name, None)
        return True, f"{device_name} 원래 해상도({orig.label})로 복구했습니다."
    return False, msg


def restore_all_display_modes(force: bool = False) -> None:
    """앱이 변경한 모든 디스플레이 해상도를 원래대로 일괄 복구합니다."""
    if not force and not _auto_restore_display_on_exit:
        return
    for dev_name in list(_original_display_modes.keys()):
        try:
            restore_display_mode(dev_name)
        except Exception:  # noqa: BLE001
            pass


# 프로세스 종료 시(정상 종료/예외) 변경된 디스플레이 해상도 자동 복구 보장
atexit.register(restore_all_display_modes)
