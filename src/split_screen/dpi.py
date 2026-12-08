"""Windows Per-Monitor DPI Awareness 초기화 모듈.

노트북 화면(예: 125%~150% 배율)과 HDMI로 연결된 사이니지/TV(예: 100%~300% 배율)의
DPI 배율이 서로 다를 때 좌표와 창 크기가 어긋나는 현상을 방지하기 위해,
GUI 창을 생성하기 전에 프로세스 DPI 인식 모드를 최우선으로 설정합니다.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# Windows 10 (1703+) Per-Monitor DPI Awareness V2 컨텍스트 핸들 값 (-4)
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

# Windows 8.1+ shcore.SetProcessDpiAwareness 상수 (Per-Monitor DPI Aware)
PROCESS_PER_MONITOR_DPI_AWARE = 2


def enable_dpi_awareness() -> str:
    """프로세스의 DPI 인식 모드를 활성화하고 적용된 단계 이름을 반환합니다.

    OS 버전에 따른 최대 호환성을 위해 다음 순서로 폴백(fallback)을 시도합니다:
    1. SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2) - Windows 10 1703+
    2. SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE) - Windows 8.1+
    3. SetProcessDPIAware() - Windows Vista+
    """
    # 1순위: Windows 10 1703 이상 권장 API (Per-Monitor V2)
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(
            DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        ):
            return "per_monitor_v2"
    except (AttributeError, OSError):
        pass

    # 2순위: Windows 8.1 이상 shcore API (Per-Monitor V1)
    try:
        shcore = ctypes.windll.shcore
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        # S_OK(0) 또는 이미 설정됨(E_ACCESSDENIED = 0x80070005)인 경우 성공으로 간주
        hr = shcore.SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE)
        if hr in (0, -2147024891):
            return "per_monitor_v1"
    except (AttributeError, OSError):
        pass

    # 3순위: 레거시 System DPI Aware 폴백
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware.restype = wintypes.BOOL
        if user32.SetProcessDPIAware():
            return "system_aware"
    except (AttributeError, OSError):
        pass

    return "unaware"
