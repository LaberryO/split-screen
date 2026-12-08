"""사이니지 전체화면 DWM Thumbnail 실시간 미러링 뷰어 모듈.

HDMI로 연결된 사이니지 디스플레이 위에 테두리 없는 검정 전체화면 창을 띄우고,
Windows DWM(Desktop Window Manager) Thumbnail API를 사용해 외부 프로그램 창 2개를
제목 표시줄 없이(ClientAreaOnly + 선택적 상/하/좌/우 크롭) 좌/우 독립 비율로
실시간 미러링합니다.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import tkinter as tk
from typing import Callable

from .display import DisplayInfo
from .layout import (
    Rect,
    SlotConfig,
    SplitLayoutConfig,
    compute_destination_rect,
    compute_source_crop_rect,
    compute_split_slots,
)
from .windows import (
    get_top_level_hwnd,
    is_window_minimized,
    is_window_valid,
    position_borderless_window,
)

# ---------------------------------------------------------------------------
# DWM Thumbnail API 상수 및 구조체 (Windows SDK dwmapi.h 기준)
# ---------------------------------------------------------------------------
DWM_TNP_RECTDESTINATION = 0x00000001
DWM_TNP_RECTSOURCE = 0x00000002
DWM_TNP_OPACITY = 0x00000004
DWM_TNP_VISIBLE = 0x00000008
DWM_TNP_SOURCECLIENTAREAONLY = 0x00000010

HTHUMBNAIL = ctypes.c_void_p


class SIZE(ctypes.Structure):
    _fields_ = [
        ("cx", wintypes.LONG),
        ("cy", wintypes.LONG),
    ]


class DWM_THUMBNAIL_PROPERTIES(ctypes.Structure):
    """DwmUpdateThumbnailProperties 호출용 구조체.

    중요: Windows SDK의 dwmapi.h는 `#include <pshpack1.h>`로 1바이트 패킹을 사용합니다.
    `_pack_ = 1`을 지정하지 않으면 opacity(1B) 뒤에 3B 패딩이 들어가
    fVisible / fSourceClientAreaOnly 오프셋이 어긋납니다.
    """

    _pack_ = 1
    _fields_ = [
        ("dwFlags", wintypes.DWORD),
        ("rcDestination", wintypes.RECT),
        ("rcSource", wintypes.RECT),
        ("opacity", ctypes.c_ubyte),
        ("fVisible", wintypes.BOOL),
        ("fSourceClientAreaOnly", wintypes.BOOL),
    ]


def _setup_dwm_functions() -> ctypes.WinDLL:
    """dwmapi.dll의 Thumbnail 관련 함수 시그니처를 64비트 안전하게 바인딩합니다."""
    dwmapi = ctypes.windll.dwmapi

    dwmapi.DwmRegisterThumbnail.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.POINTER(HTHUMBNAIL),
    ]
    dwmapi.DwmRegisterThumbnail.restype = ctypes.c_long

    dwmapi.DwmUnregisterThumbnail.argtypes = [HTHUMBNAIL]
    dwmapi.DwmUnregisterThumbnail.restype = ctypes.c_long

    dwmapi.DwmUpdateThumbnailProperties.argtypes = [
        HTHUMBNAIL,
        ctypes.POINTER(DWM_THUMBNAIL_PROPERTIES),
    ]
    dwmapi.DwmUpdateThumbnailProperties.restype = ctypes.c_long

    dwmapi.DwmQueryThumbnailSourceSize.argtypes = [
        HTHUMBNAIL,
        ctypes.POINTER(SIZE),
    ]
    dwmapi.DwmQueryThumbnailSourceSize.restype = ctypes.c_long

    return dwmapi


def _get_source_dimensions(
    dwmapi: ctypes.WinDLL,
    thumb_handle: HTHUMBNAIL,
    source_hwnd: int,
    client_area_only: bool,
) -> tuple[int, int]:
    """원본 창의 유효 크기(width, height)를 조회합니다.

    client_area_only가 True인 경우 GetClientRect를 우선 사용하여
    제목 표시줄을 제외한 실제 클라이언트 영역 크기를 정확히 얻습니다.
    """
    if client_area_only:
        rect = wintypes.RECT()
        if ctypes.windll.user32.GetClientRect(
            wintypes.HWND(source_hwnd), ctypes.byref(rect)
        ):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 0 and h > 0:
                return int(w), int(h)

    size = SIZE()
    if dwmapi.DwmQueryThumbnailSourceSize(thumb_handle, ctypes.byref(size)) == 0:
        if size.cx > 0 and size.cy > 0:
            return int(size.cx), int(size.cy)

    return 0, 0


class SignageViewer:
    """사이니지 디스플레이에 세로 2분할 DWM 미러링 화면을 출력하는 뷰어 클래스."""

    REFRESH_INTERVAL_MS = 500  # 원본 창 크기 변화 추적 주기 (ms)

    def __init__(
        self,
        parent: tk.Misc,
        on_close: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self._parent = parent
        self._on_close = on_close
        self._on_status = on_status
        self._dwmapi = _setup_dwm_functions()

        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._dest_hwnd: int = 0
        self._refresh_job: str | None = None

        # 현재 적용 중인 출력 설정 상태
        self._display: DisplayInfo | None = None
        self._layout_config: SplitLayoutConfig | None = None
        self._divider_color: str = "#404040"
        self._left_hwnd: int | None = None
        self._right_hwnd: int | None = None
        self._left_config: SlotConfig = SlotConfig()
        self._right_config: SlotConfig = SlotConfig()

        # 등록된 DWM 썸네일 핸들 (slot_key -> (source_hwnd, HTHUMBNAIL))
        self._thumbnails: dict[str, tuple[int, HTHUMBNAIL]] = {}

    @property
    def is_running(self) -> bool:
        """사이니지 뷰어 창이 현재 열려 있는지 반환합니다."""
        return self._window is not None and bool(self._window.winfo_exists())

    def start_or_update(
        self,
        display: DisplayInfo,
        left_hwnd: int | None,
        right_hwnd: int | None,
        left_config: SlotConfig,
        right_config: SlotConfig,
        divider_width: int = 2,
        divider_color: str = "#404040",
        split_ratio: float = 0.5,
        topmost: bool = True,
    ) -> None:
        """사이니지 뷰어를 시작하거나, 이미 실행 중이면 설정을 실시간으로 갱신합니다."""
        self._display = display
        self._left_hwnd = left_hwnd
        self._right_hwnd = right_hwnd
        self._left_config = left_config
        self._right_config = right_config
        self._divider_color = divider_color
        self._layout_config = SplitLayoutConfig(
            canvas_width=display.width,
            canvas_height=display.height,
            split_ratio=split_ratio,
            divider_width=divider_width,
        )

        # 뷰어 창이 없으면 새로 생성
        if not self.is_running:
            self._create_viewer_window(display, topmost=topmost)
        else:
            # 디스플레이가 바뀌었을 수 있으므로 Win32 물리 좌표 재고정
            position_borderless_window(
                self._dest_hwnd,
                display.left,
                display.top,
                display.width,
                display.height,
                topmost=topmost,
            )

        self._draw_background_and_divider()
        self._sync_thumbnails()
        self._schedule_refresh()

    def stop(self) -> None:
        """모든 DWM 썸네일 등록을 해제하고 사이니지 뷰어 창을 안전하게 닫습니다."""
        if self._refresh_job is not None and self._window is not None:
            try:
                self._window.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
            self._refresh_job = None

        self._unregister_all_thumbnails()

        if self._window is not None:
            try:
                if self._window.winfo_exists():
                    self._window.destroy()
            except tk.TclError:
                pass
            self._window = None
            self._canvas = None
            self._dest_hwnd = 0

        if self._on_close is not None:
            self._on_close()

    # ------------------------------------------------------------------
    # 내부 구현 메서드
    # ------------------------------------------------------------------
    def _create_viewer_window(self, display: DisplayInfo, topmost: bool) -> None:
        """사이니지 모니터에 테두리 없는 검정 전체화면 Toplevel 창을 생성합니다."""
        win = tk.Toplevel(self._parent)
        win.title("Split-Screen Signage Output")
        win.configure(bg="black")
        # OS 타이틀바 및 창 테두리 완전 제거
        win.overrideredirect(True)
        # ESC 키로 언제든 사이니지 출력 종료 가능
        win.bind("<Escape>", lambda _event: self.stop())

        canvas = tk.Canvas(
            win,
            bg="black",
            highlightthickness=0,
            bd=0,
        )
        canvas.pack(fill=tk.BOTH, expand=True)

        # 초기 배치 후 실제 Win32 HWND 생성을 보장하기 위해 update_idletasks 호출
        win.geometry(f"{display.width}x{display.height}+{display.left}+{display.top}")
        win.update_idletasks()

        dest_hwnd = get_top_level_hwnd(win.winfo_id())
        position_borderless_window(
            dest_hwnd,
            display.left,
            display.top,
            display.width,
            display.height,
            topmost=topmost,
        )

        self._window = win
        self._canvas = canvas
        self._dest_hwnd = dest_hwnd

    def _draw_background_and_divider(self) -> None:
        """검정 배경 위에 세로 중앙선(divider)을 그립니다."""
        if self._canvas is None or self._layout_config is None:
            return

        self._canvas.delete("all")
        _, _, divider_rect = compute_split_slots(self._layout_config)
        if divider_rect is not None and divider_rect.width > 0:
            self._canvas.create_rectangle(
                divider_rect.left,
                divider_rect.top,
                divider_rect.right,
                divider_rect.bottom,
                fill=self._divider_color,
                outline="",
            )

    def _unregister_slot(self, slot_key: str) -> None:
        """특정 슬롯(left 또는 right)의 기존 DWM 썸네일을 해제합니다."""
        entry = self._thumbnails.pop(slot_key, None)
        if entry is not None:
            _, thumb_handle = entry
            if thumb_handle and thumb_handle.value:
                self._dwmapi.DwmUnregisterThumbnail(thumb_handle)

    def _unregister_all_thumbnails(self) -> None:
        """등록된 모든 DWM 썸네일을 해제합니다."""
        for key in list(self._thumbnails.keys()):
            self._unregister_slot(key)

    def _sync_thumbnails(self) -> None:
        """Left/Right 슬롯의 DWM 썸네일을 등록·갱신합니다."""
        if not self.is_running or self._layout_config is None or not self._dest_hwnd:
            return

        left_slot, right_slot, _ = compute_split_slots(self._layout_config)
        warnings: list[str] = []

        self._update_single_slot(
            slot_key="left",
            source_hwnd=self._left_hwnd,
            slot_rect=left_slot,
            slot_config=self._left_config,
            warnings=warnings,
        )
        self._update_single_slot(
            slot_key="right",
            source_hwnd=self._right_hwnd,
            slot_rect=right_slot,
            slot_config=self._right_config,
            warnings=warnings,
        )

        if self._on_status is not None:
            if warnings:
                self._on_status(" / ".join(warnings))
            else:
                disp = self._display
                disp_text = (
                    f"{disp.friendly_name or disp.device_name} ({disp.width}x{disp.height})"
                    if disp
                    else ""
                )
                self._on_status(f"출력 중: {disp_text}  (종료: 중지 버튼 또는 사이니지 ESC)")

    def _update_single_slot(
        self,
        slot_key: str,
        source_hwnd: int | None,
        slot_rect: Rect,
        slot_config: SlotConfig,
        warnings: list[str],
    ) -> None:
        """단일 슬롯(Left 또는 Right)의 썸네일 등록 및 위치/비율/크롭을 갱신합니다."""
        slot_name = "Left" if slot_key == "left" else "Right"

        # 대상 창이 지정되지 않았거나 닫힌 경우 정리
        if not source_hwnd or source_hwnd == self._dest_hwnd or not is_window_valid(source_hwnd):
            self._unregister_slot(slot_key)
            if source_hwnd and not is_window_valid(source_hwnd):
                warnings.append(f"{slot_name} 대상 창이 닫혔습니다")
            return

        if is_window_minimized(source_hwnd):
            warnings.append(f"{slot_name} 창이 최소화 상태입니다(복원 필요)")

        # 기존 등록된 썸네일의 대상 창이 바뀌었으면 재등록
        existing = self._thumbnails.get(slot_key)
        if existing is None or existing[0] != source_hwnd:
            self._unregister_slot(slot_key)
            thumb_handle = HTHUMBNAIL()
            hr = self._dwmapi.DwmRegisterThumbnail(
                wintypes.HWND(self._dest_hwnd),
                wintypes.HWND(source_hwnd),
                ctypes.byref(thumb_handle),
            )
            if hr != 0 or not thumb_handle.value:
                warnings.append(f"{slot_name} DWM 등록 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})")
                return
            self._thumbnails[slot_key] = (source_hwnd, thumb_handle)
        else:
            thumb_handle = existing[1]

        src_w, src_h = _get_source_dimensions(
            self._dwmapi,
            thumb_handle,
            source_hwnd,
            slot_config.client_area_only,
        )
        if src_w <= 0 or src_h <= 0:
            return

        # 1. 크롭(rcSource) 계산 (상/하/좌/우 px 제외)
        cropped_src = compute_source_crop_rect(src_w, src_h, slot_config)

        # 2. 독립 비율(Aspect Ratio)에 맞춘 출력 영역(rcDestination) 계산
        dest_rect = compute_destination_rect(slot_rect, cropped_src, slot_config)

        # 3. DWM 속성 구성 및 반영
        props = DWM_THUMBNAIL_PROPERTIES()
        flags = (
            DWM_TNP_RECTDESTINATION
            | DWM_TNP_OPACITY
            | DWM_TNP_VISIBLE
            | DWM_TNP_SOURCECLIENTAREAONLY
        )

        has_crop = (
            slot_config.crop_top > 0
            or slot_config.crop_bottom > 0
            or slot_config.crop_left > 0
            or slot_config.crop_right > 0
        )
        if has_crop:
            flags |= DWM_TNP_RECTSOURCE
            props.rcSource = wintypes.RECT(
                cropped_src.left,
                cropped_src.top,
                cropped_src.right,
                cropped_src.bottom,
            )

        props.dwFlags = flags
        props.rcDestination = wintypes.RECT(
            dest_rect.left,
            dest_rect.top,
            dest_rect.right,
            dest_rect.bottom,
        )
        props.opacity = 255
        props.fVisible = True
        props.fSourceClientAreaOnly = bool(slot_config.client_area_only)

        hr = self._dwmapi.DwmUpdateThumbnailProperties(
            thumb_handle, ctypes.byref(props)
        )
        if hr != 0:
            warnings.append(f"{slot_name} DWM 갱신 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})")

    def _schedule_refresh(self) -> None:
        """원본 창 크기 변경이나 종료를 감지하기 위해 주기적 갱신 타이머를 예약합니다."""
        if self._window is None or not self.is_running:
            return
        if self._refresh_job is not None:
            try:
                self._window.after_cancel(self._refresh_job)
            except tk.TclError:
                pass
        self._refresh_job = self._window.after(
            self.REFRESH_INTERVAL_MS, self._on_refresh_tick
        )

    def _on_refresh_tick(self) -> None:
        """주기적 타이머 콜백: 썸네일 상태를 최신 원본 창 크기에 맞춰 재계산합니다."""
        self._refresh_job = None
        if not self.is_running:
            return
        self._sync_thumbnails()
        self._schedule_refresh()
