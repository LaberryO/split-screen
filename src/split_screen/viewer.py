"""사이니지 전체화면 DWM Thumbnail 다중 분할 실시간 미러링 뷰어 모듈.

HDMI로 연결된 사이니지 디스플레이 위에 테두리 없는 검정 전체화면 창을 띄우고,
Windows DWM(Desktop Window Manager) Thumbnail API를 사용해 N개(1/2/3/4/6분할)의
외부 프로그램 창을 제목 표시줄 없이(ClientAreaOnly + 선택적 상/하/좌/우 크롭)
각 슬롯별 독립 비율로 실시간 미러링합니다.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import time
import tkinter as tk
from typing import Callable

from .display import DisplayInfo
from .layout import (
    GridLayoutConfig,
    PRESET_COVER,
    Rect,
    SOURCE_TYPE_VIDEO,
    SOURCE_TYPE_WEB,
    SlotConfig,
    VIDEO_FIT_AUTO_FULLSCREEN,
    VIDEO_FIT_MODES,
    compute_cover_source_rect,
    compute_destination_rect,
    compute_grid_slots,
    compute_source_crop_rect,
)
from .webview import (
    WebView2Host,
    build_local_video_player_url,
    normalize_web_url,
    parse_video_hash,
)
from .windows import (
    get_top_level_hwnd,
    get_window_dpi_scale,
    is_window_minimized,
    is_window_valid,
    position_borderless_window,
    prevent_system_sleep,
    restore_system_sleep,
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


@dataclass(frozen=True)
class SlotBinding:
    """단일 슬롯에 바인딩할 대상 창 핸들, 표시 이름, 독립 비율/크롭/웹 설정."""

    name: str
    hwnd: int | None
    config: SlotConfig


@dataclass
class _WebSlotEntry:
    """단일 슬롯에 임베딩된 내장 WebView2 프레임과 호스트 상태."""

    frame: tk.Frame
    host: WebView2Host
    url: str
    zoom: float
    rect: Rect
    last_refresh_ts: float
    profile_name: str = "web"
    visible: bool = True
    is_raised: bool = False
    video_key: tuple[object, ...] | None = None
    error: str | None = None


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
    """DWM 썸네일 좌표계와 일치하는 원본 창의 유효 크기(width, height)를 조회합니다.

    먼저 DwmQueryThumbnailSourceSize로 DWM 물리 전체 크기를 조회하고,
    client_area_only=True일 때는 GetClientRect 크기를 검증·클램핑하여
    DPI-Unaware 앱이나 멀티 DPI 모니터 환경에서도 좌표계 어긋남을 방지합니다.
    """
    dwm_w = 0
    dwm_h = 0
    size = SIZE()
    if dwmapi.DwmQueryThumbnailSourceSize(thumb_handle, ctypes.byref(size)) == 0:
        if size.cx > 0 and size.cy > 0:
            dwm_w = int(size.cx)
            dwm_h = int(size.cy)

    if not client_area_only:
        return dwm_w, dwm_h

    rect = wintypes.RECT()
    if ctypes.windll.user32.GetClientRect(
        wintypes.HWND(source_hwnd), ctypes.byref(rect)
    ):
        client_w = int(rect.right - rect.left)
        client_h = int(rect.bottom - rect.top)
        if client_w > 0 and client_h > 0:
            # DWM 물리 크기보다 비정상적으로 크면 DWM 크기로 안전 클램핑
            if dwm_w > 0 and dwm_h > 0:
                return min(client_w, dwm_w), min(client_h, dwm_h)
            return client_w, client_h

    return dwm_w, dwm_h


class SignageViewer:
    """사이니지 디스플레이에 N분할 격자 DWM 미러링 화면을 출력하는 뷰어 클래스."""

    REFRESH_INTERVAL_MS = 300  # 원본 창 크기 변화 및 동영상 방향(가로/세로) 감지 주기 (ms)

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
        self._layout_config: GridLayoutConfig | None = None
        self._divider_color: str = "#404040"
        self._slot_bindings: list[SlotBinding] = []

        # 등록된 DWM 썸네일 핸들 (slot_index -> (source_hwnd, HTHUMBNAIL))
        self._thumbnails: dict[int, tuple[int, HTHUMBNAIL]] = {}
        # 임베딩된 내장 WebView2 슬롯 (slot_index -> _WebSlotEntry)
        self._web_slots: dict[int, _WebSlotEntry] = {}
        # [추가기능 1] 동영상 1편 종료 시 왼쪽(슬롯 0) 화면과 자리 교체 상태
        self._swap_on_video_end: bool = False
        self._slot_swap_toggled: bool = False
        self._video_ended_counts: dict[int, int] = {}

    @property
    def is_running(self) -> bool:
        """사이니지 뷰어 창이 현재 열려 있는지 반환합니다."""
        return self._window is not None and bool(self._window.winfo_exists())

    def start_or_update(
        self,
        display: DisplayInfo,
        rows: int,
        cols: int,
        slots: list[SlotBinding],
        divider_width: int = 2,
        divider_color: str = "#404040",
        topmost: bool = True,
        prevent_sleep: bool = True,
        swap_on_video_end: bool = False,
    ) -> None:
        """사이니지 뷰어를 시작하거나, 이미 실행 중이면 설정을 실시간으로 갱신합니다."""
        self._display = display
        self._slot_bindings = list(slots)
        self._divider_color = divider_color
        self._swap_on_video_end = bool(swap_on_video_end)
        if not self._swap_on_video_end:
            self._slot_swap_toggled = False
        self._layout_config = GridLayoutConfig(
            canvas_width=display.width,
            canvas_height=display.height,
            rows=rows,
            cols=cols,
            divider_width=divider_width,
        )

        # 출력 중 절전/화면 꺼짐 방지 옵션 반영 (해제 시 즉시 원복)
        if prevent_sleep:
            prevent_system_sleep()
        else:
            restore_system_sleep()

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

        self._draw_background_and_dividers()
        self._sync_thumbnails()
        self._schedule_refresh()

    def stop(self) -> None:
        """모든 DWM 썸네일 해제, 절전 방지 원상복구, 뷰어 창 종료를 보장합니다."""
        try:
            if self._refresh_job is not None and self._window is not None:
                try:
                    self._window.after_cancel(self._refresh_job)
                except tk.TclError:
                    pass
                self._refresh_job = None

            self._unregister_all_thumbnails()
            self._destroy_all_web_slots()
            self._slot_swap_toggled = False
            self._video_ended_counts.clear()

            if self._window is not None:
                try:
                    if self._window.winfo_exists():
                        self._window.destroy()
                except tk.TclError:
                    pass
                self._window = None
                self._canvas = None
                self._dest_hwnd = 0
        finally:
            # 어떤 예외가 발생하더라도 OS 절전/화면 꺼짐 설정을 반드시 원상복구
            restore_system_sleep()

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

    def _draw_background_and_dividers(self) -> None:
        """검정 배경 위에 가로/세로 분할 구분선들을 그립니다."""
        if self._canvas is None or self._layout_config is None:
            return

        self._canvas.delete("all")
        _, dividers = compute_grid_slots(self._layout_config)
        for div_rect in dividers:
            if div_rect.width > 0 and div_rect.height > 0:
                self._canvas.create_rectangle(
                    div_rect.left,
                    div_rect.top,
                    div_rect.right,
                    div_rect.bottom,
                    fill=self._divider_color,
                    outline="",
                )

    def _unregister_slot(self, slot_idx: int) -> None:
        """특정 인덱스의 기존 DWM 썸네일을 해제합니다."""
        entry = self._thumbnails.pop(slot_idx, None)
        if entry is not None:
            _, thumb_handle = entry
            if thumb_handle and thumb_handle.value:
                self._dwmapi.DwmUnregisterThumbnail(thumb_handle)

    def _unregister_all_thumbnails(self) -> None:
        """등록된 모든 DWM 썸네일을 해제합니다."""
        for idx in list(self._thumbnails.keys()):
            self._unregister_slot(idx)

    def _destroy_web_slot(self, slot_idx: int) -> None:
        """특정 인덱스의 내장 WebView2 컨트롤러와 자식 프레임을 정리합니다."""
        entry = self._web_slots.pop(slot_idx, None)
        if entry is None:
            return
        try:
            entry.host.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if entry.frame.winfo_exists():
                entry.frame.destroy()
        except tk.TclError:
            pass

    def _destroy_all_web_slots(self) -> None:
        """등록된 모든 내장 WebView2 슬롯을 정리합니다."""
        for idx in list(self._web_slots.keys()):
            self._destroy_web_slot(idx)

    def reload_web_slot(self, slot_idx: int) -> None:
        """지정한 인덱스의 웹/동영상 슬롯을 즉시 새로고침합니다."""
        entry = self._web_slots.get(slot_idx)
        if entry is not None:
            entry.host.reload()
            entry.last_refresh_ts = time.monotonic()

    def next_video_slot(self, slot_idx: int) -> bool:
        """지정한 인덱스의 로컬 동영상 슬롯을 즉시 다음 동영상으로 넘깁니다."""
        entry = self._web_slots.get(slot_idx)
        if entry is None or not entry.host.is_ready:
            return False
        return entry.host.execute_script(
            "window.__splitScreenNextVideo && window.__splitScreenNextVideo();"
        )

    def reload_all_web_slots(self) -> None:
        """현재 활성화된 모든 웹 슬롯을 즉시 새로고침합니다 (로그인 후 세션 반영용)."""
        now = time.monotonic()
        for entry in self._web_slots.values():
            entry.host.reload()
            entry.last_refresh_ts = now

    def _poll_video_states(self, slot_count: int) -> tuple[int | None, int | None]:
        """로컬 동영상 슬롯의 URL 해시를 조회해 (가로형 전체화면 슬롯, 자리교체 대상 슬롯)을 판별합니다.

        가로형 예외 처리:
        - 가로형 전체화면 영상이 끝났을 때는 JS에서 e 카운트를 올리지 않으므로,
          세로형(또는 일반 분할) 영상이 종료되었을 때만 자리 교체가 토글됩니다.
        """
        fullscreen_slot_idx: int | None = None
        swap_partner_idx: int | None = None

        # 레이아웃 축소로 사라진 슬롯의 카운트 기록 정리
        for stale in [k for k in self._video_ended_counts if k >= slot_count]:
            self._video_ended_counts.pop(stale, None)

        for idx in range(slot_count):
            if idx >= len(self._slot_bindings):
                continue
            cfg = self._slot_bindings[idx].config
            if cfg.source_type != SOURCE_TYPE_VIDEO:
                self._video_ended_counts.pop(idx, None)
                continue

            # 슬롯 0(맨 왼쪽)과 자리를 맞바꿀 파트너 슬롯 결정
            # (동영상이 오른쪽(idx > 0)에 있으면 그 슬롯, 슬롯 0에 있으면 1번 슬롯과 교체)
            if swap_partner_idx is None and slot_count >= 2:
                swap_partner_idx = idx if idx > 0 else 1

            entry = self._web_slots.get(idx)
            if entry is None or not entry.host.is_ready:
                continue

            orientation, ended_count = parse_video_hash(entry.host.get_source_url())

            if (
                fullscreen_slot_idx is None
                and cfg.video_fit == VIDEO_FIT_AUTO_FULLSCREEN
                and orientation == "landscape"
            ):
                fullscreen_slot_idx = idx

            prev_count = self._video_ended_counts.get(idx)
            if prev_count is None:
                self._video_ended_counts[idx] = ended_count
            elif ended_count > prev_count:
                self._video_ended_counts[idx] = ended_count
                if self._swap_on_video_end:
                    self._slot_swap_toggled = not self._slot_swap_toggled
            elif ended_count < prev_count:
                # 플레이어 리로드/목록 변경으로 카운트가 0으로 초기화된 경우 동기화
                self._video_ended_counts[idx] = ended_count

        return fullscreen_slot_idx, swap_partner_idx

    def _sync_thumbnails(self) -> None:
        """현재 레이아웃의 모든 슬롯에 대해 DWM 썸네일 및 내장 WebView2를 동기화합니다."""
        if not self.is_running or self._layout_config is None or not self._dest_hwnd:
            return

        slot_rects, _ = compute_grid_slots(self._layout_config)
        slot_count = len(slot_rects)

        # 레이아웃 축소로 사라진 슬롯 인덱스의 DWM 썸네일 및 웹 슬롯 정리
        for stale_idx in [idx for idx in self._thumbnails if idx >= slot_count]:
            self._unregister_slot(stale_idx)
        for stale_idx in [idx for idx in self._web_slots if idx >= slot_count]:
            self._destroy_web_slot(stale_idx)

        # 가로형 전체화면 점유 및 동영상 종료 기반 자리 교체 상태 갱신
        fullscreen_slot_idx, swap_partner_idx = self._poll_video_states(slot_count)

        effective_rects = list(slot_rects)
        is_swapped = (
            self._swap_on_video_end
            and self._slot_swap_toggled
            and swap_partner_idx is not None
            and 0 < swap_partner_idx < slot_count
        )
        if is_swapped and swap_partner_idx is not None:
            effective_rects[0], effective_rects[swap_partner_idx] = (
                effective_rects[swap_partner_idx],
                effective_rects[0],
            )

        full_canvas_rect = Rect(
            left=0,
            top=0,
            right=self._layout_config.canvas_width,
            bottom=self._layout_config.canvas_height,
        )

        warnings: list[str] = []
        for idx, slot_rect in enumerate(effective_rects):
            binding = (
                self._slot_bindings[idx]
                if idx < len(self._slot_bindings)
                else SlotBinding(name=f"화면 {idx + 1}", hwnd=None, config=SlotConfig())
            )
            if binding.config.source_type in (SOURCE_TYPE_WEB, SOURCE_TYPE_VIDEO):
                self._unregister_slot(idx)
                is_fs_owner = fullscreen_slot_idx == idx
                is_hidden = fullscreen_slot_idx is not None and not is_fs_owner
                # 가로형 전체화면 시 최우선으로 전체화면을 점유하고, 숨겨진 슬롯도
                # 스왑된 최신 좌표로 먼저 맞춰두어 세로형 복귀 시 위치 튐을 방지
                target_rect = full_canvas_rect if is_fs_owner else slot_rect
                self._update_single_web_slot(
                    slot_idx=idx,
                    binding=binding,
                    slot_rect=target_rect,
                    warnings=warnings,
                    visible=not is_hidden,
                    raise_top=is_fs_owner,
                )
            else:
                self._destroy_web_slot(idx)
                self._update_single_slot(
                    slot_idx=idx,
                    binding=binding,
                    slot_rect=slot_rect,
                    warnings=warnings,
                    visible=(fullscreen_slot_idx is None),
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
                grid_text = f"{self._layout_config.rows}x{self._layout_config.cols}"
                badges: list[str] = []
                if fullscreen_slot_idx is not None:
                    badges.append(f"슬롯 {fullscreen_slot_idx + 1} 가로형 전체화면")
                if is_swapped:
                    badges.append("좌/우 자리교체됨")
                badge_suffix = f" [{' | '.join(badges)}]" if badges else ""
                self._on_status(
                    f"출력 중 [{grid_text}]{badge_suffix}: {disp_text}  (종료: 중지 버튼 또는 디스플레이 ESC)"
                )

    def _update_single_web_slot(
        self,
        slot_idx: int,
        binding: SlotBinding,
        slot_rect: Rect,
        warnings: list[str],
        visible: bool = True,
        raise_top: bool = False,
    ) -> None:
        """단일 슬롯에 내장 Edge WebView2를 배치하고 URL·배율·자동 새로고침을 갱신합니다."""
        if self._window is None:
            return

        existing_entry = self._web_slots.get(slot_idx)
        video_key: tuple[object, ...] | None = None
        profile_name = "video" if binding.config.source_type == SOURCE_TYPE_VIDEO else "web"

        if binding.config.source_type == SOURCE_TYPE_VIDEO:
            raw_paths = (
                tuple(binding.config.video_paths)
                if binding.config.video_paths
                else ((binding.config.video_path.strip(),) if binding.config.video_path.strip() else ())
            )
            if not raw_paths:
                self._destroy_web_slot(slot_idx)
                return
            fit_css = VIDEO_FIT_MODES.get(binding.config.video_fit, "contain")
            video_key = (
                raw_paths,
                bool(binding.config.video_loop),
                bool(binding.config.video_muted),
                fit_css,
            )
            # 설정 키가 동일하면 매 300ms 틱마다 파일시스템 조회/HTML 생성을 반복하지 않고 기존 URL 재사용
            if (
                existing_entry is not None
                and existing_entry.video_key == video_key
                and existing_entry.url
            ):
                url = existing_entry.url
            else:
                url = build_local_video_player_url(
                    video_paths=raw_paths,
                    loop=binding.config.video_loop,
                    muted=binding.config.video_muted,
                    object_fit=fit_css,
                )
            if not url:
                self._destroy_web_slot(slot_idx)
                warnings.append(f"[{binding.name}] 재생 가능한 동영상 파일을 찾을 수 없습니다")
                return
            zoom = 1.0
            refresh_sec = 0
        else:
            url = normalize_web_url(binding.config.web_url)
            zoom = max(0.25, min(4.0, float(binding.config.web_zoom)))
            refresh_sec = max(0, int(binding.config.web_refresh_sec))

        if not url:
            self._destroy_web_slot(slot_idx)
            return

        entry = existing_entry
        if (
            entry is None
            or not entry.frame.winfo_exists()
            or entry.profile_name != profile_name
        ):
            self._destroy_web_slot(slot_idx)
            frame = tk.Frame(
                self._window,
                bg="black",
                highlightthickness=0,
                bd=0,
            )
            frame.place(
                x=slot_rect.left,
                y=slot_rect.top,
                width=max(1, slot_rect.width),
                height=max(1, slot_rect.height),
            )
            self._window.update_idletasks()

            def _on_web_err(msg: str, idx: int = slot_idx) -> None:
                slot_entry = self._web_slots.get(idx)
                if slot_entry is not None:
                    slot_entry.error = msg

            host = WebView2Host(
                parent_hwnd=frame.winfo_id(),
                width=max(1, slot_rect.width),
                height=max(1, slot_rect.height),
                initial_url=url,
                zoom_factor=zoom,
                profile_name=profile_name,
                on_error=_on_web_err,
            )
            entry = _WebSlotEntry(
                frame=frame,
                host=host,
                url=url,
                zoom=zoom,
                rect=slot_rect,
                last_refresh_ts=time.monotonic(),
                profile_name=profile_name,
                visible=visible,
                is_raised=raise_top and visible,
                video_key=video_key,
            )
            if not visible:
                frame.lower()
            elif raise_top:
                frame.lift()
            self._web_slots[slot_idx] = entry
        else:
            # 슬롯 좌표나 크기가 바뀌었을 때만 프레임 및 WebView2 Bounds 갱신
            if entry.rect != slot_rect:
                entry.frame.place(
                    x=slot_rect.left,
                    y=slot_rect.top,
                    width=max(1, slot_rect.width),
                    height=max(1, slot_rect.height),
                )
                entry.host.set_bounds(max(1, slot_rect.width), max(1, slot_rect.height))
                entry.host.notify_parent_position_changed()
                entry.rect = slot_rect

            if entry.url != url:
                entry.url = url
                entry.video_key = video_key
                entry.error = None
                entry.host.navigate(url)
                entry.last_refresh_ts = time.monotonic()
            else:
                entry.video_key = video_key

            if abs(entry.zoom - zoom) > 1e-4:
                entry.zoom = zoom
                entry.host.set_zoom_factor(zoom)

            if refresh_sec > 0 and (time.monotonic() - entry.last_refresh_ts) >= refresh_sec:
                entry.host.reload()
                entry.last_refresh_ts = time.monotonic()

            if entry.visible != visible:
                entry.visible = visible
                entry.host.set_visible(visible)
                if visible:
                    entry.frame.lift()
                    entry.is_raised = raise_top
                else:
                    entry.frame.lower()
                    entry.is_raised = False
            elif visible and entry.is_raised != raise_top:
                # 전체화면 진입 시 1회만 Z-order 상승 (매 300ms 반복 lift() 방지)
                if raise_top:
                    entry.frame.lift()
                entry.is_raised = raise_top

        if entry.error:
            warnings.append(f"[{binding.name}] {entry.error}")

    def _update_single_slot(
        self,
        slot_idx: int,
        binding: SlotBinding,
        slot_rect: Rect,
        warnings: list[str],
        visible: bool = True,
    ) -> None:
        """단일 슬롯의 썸네일 등록 및 위치/독립 비율/크롭을 갱신합니다."""
        source_hwnd = binding.hwnd
        slot_config = binding.config
        slot_name = binding.name

        # 대상 창이 지정되지 않았거나 닫힌 경우 정리
        if not source_hwnd or source_hwnd == self._dest_hwnd or not is_window_valid(source_hwnd):
            self._unregister_slot(slot_idx)
            if source_hwnd and not is_window_valid(source_hwnd):
                warnings.append(f"[{slot_name}] 대상 창이 닫혔습니다")
            return

        if is_window_minimized(source_hwnd):
            warnings.append(f"[{slot_name}] 창 최소화됨(화면 갱신 중지)")

        # 기존 등록된 썸네일의 대상 창이 바뀌었으면 재등록
        existing = self._thumbnails.get(slot_idx)
        if existing is None or existing[0] != source_hwnd:
            self._unregister_slot(slot_idx)
            thumb_handle = HTHUMBNAIL()
            hr = self._dwmapi.DwmRegisterThumbnail(
                wintypes.HWND(self._dest_hwnd),
                wintypes.HWND(source_hwnd),
                ctypes.byref(thumb_handle),
            )
            if hr != 0 or not thumb_handle.value:
                warnings.append(
                    f"[{slot_name}] DWM 등록 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"
                )
                return
            self._thumbnails[slot_idx] = (source_hwnd, thumb_handle)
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

        # 1. 원본 창의 DPI 배율을 조회하여 사용자 크롭(rcSource) 계산 (% 또는 DPI 보정 px)
        dpi_scale = get_window_dpi_scale(source_hwnd)
        cropped_src = compute_source_crop_rect(
            src_w,
            src_h,
            slot_config,
            dpi_scale=dpi_scale,
        )

        # Cover 모드: 원본 비율을 유지하면서 여백 없이 채우기 위해 넘치는 가장자리만 균등 크롭
        is_cover_mode = slot_config.aspect_preset == PRESET_COVER
        effective_src = (
            compute_cover_source_rect(cropped_src, slot_rect)
            if is_cover_mode
            else cropped_src
        )

        # 2. 독립 비율(Aspect Ratio)에 맞춘 출력 영역(rcDestination) 계산
        dest_rect = compute_destination_rect(slot_rect, effective_src, slot_config)

        # 3. DWM 속성 구성 및 반영
        props = DWM_THUMBNAIL_PROPERTIES()
        flags = (
            DWM_TNP_RECTDESTINATION
            | DWM_TNP_OPACITY
            | DWM_TNP_VISIBLE
            | DWM_TNP_SOURCECLIENTAREAONLY
        )

        has_crop = (
            is_cover_mode
            or slot_config.crop_top > 0.0
            or slot_config.crop_bottom > 0.0
            or slot_config.crop_left > 0.0
            or slot_config.crop_right > 0.0
        )
        if has_crop:
            flags |= DWM_TNP_RECTSOURCE
            props.rcSource = wintypes.RECT(
                effective_src.left,
                effective_src.top,
                effective_src.right,
                effective_src.bottom,
            )

        props.dwFlags = flags
        props.rcDestination = wintypes.RECT(
            dest_rect.left,
            dest_rect.top,
            dest_rect.right,
            dest_rect.bottom,
        )
        props.opacity = 255
        props.fVisible = bool(visible)
        props.fSourceClientAreaOnly = bool(slot_config.client_area_only)

        hr = self._dwmapi.DwmUpdateThumbnailProperties(
            thumb_handle, ctypes.byref(props)
        )
        if hr != 0:
            warnings.append(
                f"[{slot_name}] DWM 갱신 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"
            )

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
