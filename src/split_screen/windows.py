"""실행 중인 외부 프로그램 창 조회 및 Win32 창 제어 유틸리티 모듈.

DWM Thumbnail 미러링 대상이 될 외부 프로그램 창(HWND)을 안전하게 열거하고,
사이니지 전체화면 뷰어 창을 물리 픽셀 좌표 기준으로 정확히 배치하는 기능을 제공합니다.
"""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Win32 상수 정의
# ---------------------------------------------------------------------------
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080

DWMWA_CLOAKED = 14  # Windows 8+ 숨김(Cloaked) UWP/가상데스크톱 창 판별용
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

GA_ROOT = 2  # 최상위 부모 창(Top-level HWND) 조회용

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

SW_RESTORE = 9
MONITOR_DEFAULTTONEAREST = 2

# SetThreadExecutionState 상수 (사이니지 출력 중 절전 및 화면 꺼짐 방지용)
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

# 현재 프로세스가 절전 방지 상태를 활성화했는지 추적하는 플래그
_sleep_prevented = False


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class WindowInfo:
    """미러링 대상으로 선택 가능한 외부 프로그램 창 정보."""

    hwnd: int  # Win32 창 핸들
    title: str  # 창 제목
    pid: int  # 프로세스 ID
    process_name: str  # 실행 파일명 (예: chrome.exe)
    is_minimized: bool  # 최소화 상태 여부 (최소화 시 DWM 실시간 갱신 중단 주의)

    @property
    def label(self) -> str:
        """UI 드롭다운에 표시할 창 요약 문자열을 반환합니다."""
        prefix = "[최소화됨] " if self.is_minimized else ""
        proc = f"({self.process_name}) " if self.process_name else ""
        # 지나치게 긴 창 제목은 UI 가독성을 위해 말줄임 처리
        short_title = self.title if len(self.title) <= 60 else f"{self.title[:57]}..."
        return f"{prefix}{proc}{short_title}"


# ---------------------------------------------------------------------------
# 내부 보조 함수
# ---------------------------------------------------------------------------
def _get_process_name(pid: int) -> str:
    """PID로부터 실행 파일명(basename)을 조회합니다. 권한 부족 시 빈 문자열을 반환합니다."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf_size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            return Path(buf.value).name
    finally:
        kernel32.CloseHandle(handle)
    return ""


def _is_window_cloaked(hwnd: int) -> bool:
    """창이 Windows DWM에 의해 숨김(Cloaked) 상태인지 확인합니다.

    Windows 10/11에서는 백그라운드 UWP 앱이나 다른 가상 데스크톱의 창이
    IsWindowVisible() == True로 반환되므로 DWMWA_CLOAKED로 걸러내야 합니다.
    """
    try:
        dwmapi = ctypes.windll.dwmapi
        cloaked = ctypes.c_int(0)
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except (AttributeError, OSError):
        return False


# ---------------------------------------------------------------------------
# 공개 API
# ---------------------------------------------------------------------------
def enumerate_windows(exclude_current_process: bool = True) -> list[WindowInfo]:
    """현재 데스크톱에 표시 중인 외부 프로그램 창 목록을 조회합니다."""
    user32 = ctypes.windll.user32
    current_pid = os.getpid()
    windows: list[WindowInfo] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    # 64비트/32비트 호환을 위해 GetWindowLongPtrW 우선 사용
    get_window_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_window_long.restype = ctypes.c_ssize_t

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True

        # 제목이 없는 보조 창/오버레이 제외
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True

        # 툴바/플로팅 팔레트(WS_EX_TOOLWINDOW) 제외
        ex_style = get_window_long(hwnd, GWL_EXSTYLE)
        if ex_style & WS_EX_TOOLWINDOW:
            return True

        # 숨김(Cloaked) UWP 창 제외
        if _is_window_cloaked(hwnd):
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if exclude_current_process and pid.value == current_pid:
            return True

        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        title = title_buf.value.strip()
        if not title:
            return True

        is_minimized = bool(user32.IsIconic(hwnd))
        proc_name = _get_process_name(int(pid.value))

        windows.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                pid=int(pid.value),
                process_name=proc_name,
                is_minimized=is_minimized,
            )
        )
        return True

    callback_ptr = WNDENUMPROC(_callback)
    user32.EnumWindows(callback_ptr, 0)

    # 일반 활성 창을 최소화 창보다 먼저 보여주고, 프로세스명/제목 순으로 정렬
    windows.sort(key=lambda w: (w.is_minimized, w.process_name.lower(), w.title.lower()))
    return windows


def is_window_valid(hwnd: int) -> bool:
    """대상 창 핸들이 여전히 유효하게 존재하는지 확인합니다."""
    if not hwnd:
        return False
    return bool(ctypes.windll.user32.IsWindow(wintypes.HWND(hwnd)))


def is_window_minimized(hwnd: int) -> bool:
    """대상 창이 최소화 상태인지 확인합니다."""
    if not hwnd:
        return False
    return bool(ctypes.windll.user32.IsIconic(wintypes.HWND(hwnd)))


def get_window_dpi_scale(hwnd: int) -> float:
    """대상 창이 위치한 모니터의 DPI 배율(96 DPI = 1.0 기준)을 반환합니다.

    Windows 10 1607+ GetDpiForWindow API를 사용하며,
    지원하지 않는 환경이나 유효하지 않은 핸들에서는 안전하게 1.0을 반환합니다.
    """
    if not hwnd:
        return 1.0
    try:
        user32 = ctypes.windll.user32
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        user32.GetDpiForWindow.restype = wintypes.UINT
        dpi = int(user32.GetDpiForWindow(wintypes.HWND(hwnd)))
        if dpi > 0:
            return dpi / 96.0
    except (AttributeError, OSError):
        pass
    return 1.0


def get_top_level_hwnd(hwnd: int) -> int:
    """주어진 창 핸들의 최상위(Top-level) Win32 HWND를 반환합니다.

    Tkinter Toplevel의 winfo_id()는 내부 프레임 핸들을 반환할 수 있으므로,
    DwmRegisterThumbnail 등록 전 반드시 최상위 창 핸들을 확보해야 합니다.
    """
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    root = user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT)
    return int(root) if root else int(hwnd)


def position_borderless_window(
    hwnd: int,
    left: int,
    top: int,
    width: int,
    height: int,
    topmost: bool = True,
) -> bool:
    """Win32 SetWindowPos를 사용해 창을 정확한 물리 픽셀 좌표와 크기로 배치합니다.

    멀티모니터 환경에서 Tkinter geometry()만 사용할 경우 DPI 배율 차이로 인해
    좌표 오차가 발생할 수 있으므로, Win32 API로 물리 좌표를 직접 고정합니다.
    """
    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
    return bool(
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            insert_after,
            int(left),
            int(top),
            int(width),
            int(height),
            flags,
        )
    )


class _MONITORINFO(ctypes.Structure):
    """대상 창이 위치한 모니터의 작업 영역(rcWork)을 조회하기 위한 구조체."""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def resize_window_to_aspect_ratio(
    hwnd: int,
    target_ratio: float,
    extra_crop_width_px: int = 0,
    extra_crop_height_px: int = 0,
    client_area_only: bool = True,
) -> tuple[bool, str]:
    """원본 외부 창의 가로:세로 비율을 목표 슬롯 비율(target_ratio)에 맞게 리사이즈합니다.

    반응형 웹/대시보드 창을 사이니지 슬롯 비율(예: 8:9)에 맞춰 재구성하면,
    DWM 미러링 시 찌그러짐·잘림·검정 여백 없이 화면을 100% 꽉 채울 수 있습니다.

    Args:
        hwnd: 리사이즈할 원본 외부 창 핸들.
        target_ratio: 목표 가로/세로 비율 (slot_width / slot_height).
        extra_crop_width_px: 좌+우 추가 크롭 물리 픽셀 합.
        extra_crop_height_px: 상+하 추가 크롭 물리 픽셀 합 (예: Chrome 탭바 높이).
        client_area_only: True이면 클라이언트 영역 기준으로 비율 계산.

    반환값:
        (성공 여부, 결과 안내 메시지)
    """
    if not hwnd or not is_window_valid(hwnd):
        return False, "대상 창이 유효하지 않습니다."
    if target_ratio <= 0:
        return False, "목표 비율 값이 올바르지 않습니다."

    user32 = ctypes.windll.user32
    hwnd_c = wintypes.HWND(hwnd)

    # 최대화 또는 최소화 상태면 리사이즈가 적용되도록 일반 창으로 복원
    if user32.IsZoomed(hwnd_c) or user32.IsIconic(hwnd_c):
        user32.ShowWindow(hwnd_c, SW_RESTORE)

    # 대상 창이 속한 모니터의 작업 영역(작업표시줄 제외) 조회
    hmon = user32.MonitorFromWindow(hwnd_c, MONITOR_DEFAULTTONEAREST)
    mon_info = _MONITORINFO()
    mon_info.cbSize = ctypes.sizeof(_MONITORINFO)
    if not hmon or not user32.GetMonitorInfoW(hmon, ctypes.byref(mon_info)):
        return False, "창이 위치한 모니터 정보를 조회할 수 없습니다."

    work = mon_info.rcWork
    work_w = max(200, int(work.right - work.left))
    work_h = max(200, int(work.bottom - work.top))

    # 창 외곽과 클라이언트 영역 차이(타이틀바·테두리 크기) 계산
    win_rect = wintypes.RECT()
    client_rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd_c, ctypes.byref(win_rect)):
        return False, "원본 창 크기를 조회할 수 없습니다."

    frame_w = 0
    frame_h = 0
    if client_area_only and user32.GetClientRect(hwnd_c, ctypes.byref(client_rect)):
        win_w = int(win_rect.right - win_rect.left)
        win_h = int(win_rect.bottom - win_rect.top)
        cli_w = int(client_rect.right - client_rect.left)
        cli_h = int(client_rect.bottom - client_rect.top)
        if cli_w > 0 and cli_h > 0:
            frame_w = max(0, win_w - cli_w)
            frame_h = max(0, win_h - cli_h)

    crop_w = max(0, int(extra_crop_width_px))
    crop_h = max(0, int(extra_crop_height_px))

    # 모니터 작업 영역의 92% 안에서 실제 표시 영역(visible)이 target_ratio를 만족하는 최대 크기 계산
    avail_vis_w = max(160, int(work_w * 0.92) - frame_w - crop_w)
    avail_vis_h = max(160, int(work_h * 0.92) - frame_h - crop_h)

    if avail_vis_w / avail_vis_h >= target_ratio:
        vis_h = avail_vis_h
        vis_w = max(160, int(round(vis_h * target_ratio)))
    else:
        vis_w = avail_vis_w
        vis_h = max(160, int(round(vis_w / target_ratio)))

    new_w = min(work_w, vis_w + frame_w + crop_w)
    new_h = min(work_h, vis_h + frame_h + crop_h)

    # 현재 위치가 작업 영역 밖으로 벗어나지 않도록 좌상단 보정
    new_x = min(max(int(win_rect.left), int(work.left)), int(work.right) - new_w)
    new_y = min(max(int(win_rect.top), int(work.top)), int(work.bottom) - new_h)

    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL

    ok = bool(
        user32.SetWindowPos(
            hwnd_c,
            None,
            new_x,
            new_y,
            new_w,
            new_h,
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
    )
    if not ok:
        return False, "창 크기 조정에 실패했습니다. (관리자 권한 앱이거나 크기 고정 창일 수 있습니다)"
    return True, f"원본 창 크기를 {new_w}x{new_h} (슬롯 비율 {target_ratio:.3f})로 맞췄습니다."


def prevent_system_sleep() -> bool:
    """사이니지 출력 중 OS 절전 모드 및 화면 자동 꺼짐을 방지합니다.

    SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)를
    호출하며, 종료 시 반드시 restore_system_sleep()이 호출되도록 atexit에 등록합니다.
    """
    global _sleep_prevented
    kernel32 = ctypes.windll.kernel32
    kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    kernel32.SetThreadExecutionState.restype = wintypes.DWORD

    result = kernel32.SetThreadExecutionState(
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    )
    if result != 0:
        _sleep_prevented = True
        return True
    return False


def restore_system_sleep() -> bool:
    """OS 절전 모드 및 화면 자동 꺼짐 설정을 원래 상태(ES_CONTINUOUS)로 복구합니다.

    중복 호출되어도 안전(idempotent)하므로 stop(), finally, atexit, 시그널 핸들러 등
    모든 종료 경로에서 안심하고 호출할 수 있습니다.
    """
    global _sleep_prevented
    if not _sleep_prevented:
        return True

    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
        kernel32.SetThreadExecutionState.restype = wintypes.DWORD
        result = kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        _sleep_prevented = False
        return result != 0
    except OSError:
        _sleep_prevented = False
        return False


# 프로세스가 종료될 때 어떤 경로로 끝나든 절전 방지 상태를 자동 원상복구
atexit.register(restore_system_sleep)
