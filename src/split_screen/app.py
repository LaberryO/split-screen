"""노트북 화면용 Split-Screen 컨트롤러 GUI 모듈.

노트북(주 모니터)에 표시되는 설정 창을 통해:
- HDMI로 연결된 디스플레이 및 EDID 정보 확인/선택
- 분할 레이아웃 드롭다운 선택 (1분할 / 2분할 좌우·상하 / 3분할 / 4분할 2x2 / 6분할 2x3)
- 각 분할 탭별 독립 대상 창, 독립 비율(Aspect Ratio), 제목 표시줄 숨김 및 Chrome 크롭 조절
- 출력 중 절전/화면 꺼짐 방지(종료 시 무조건 원복) 및 실시간 반영 제어
를 직관적으로 수행할 수 있습니다.
"""

from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from .display import (
    DisplayInfo,
    DisplayMode,
    change_display_mode,
    enumerate_display_modes,
    enumerate_displays,
    get_current_display_mode,
    has_modified_display_mode,
    restore_all_display_modes,
    restore_display_mode,
    set_auto_restore_display_on_exit,
)
from .layout import (
    ASPECT_PRESETS,
    CROP_UNITS,
    CROP_UNIT_DPI_PX,
    CROP_UNIT_PERCENT,
    DEFAULT_LAYOUT_LABEL,
    GridLayoutConfig,
    LAYOUT_PRESETS,
    LAYOUT_PRESET_BY_LABEL,
    LayoutPreset,
    PRESET_CUSTOM,
    PRESET_SOURCE,
    SOURCE_TYPES,
    SOURCE_TYPE_VIDEO,
    SOURCE_TYPE_WEB,
    SOURCE_TYPE_WINDOW,
    SlotConfig,
    VIDEO_FIT_CONTAIN,
    VIDEO_FIT_MODES,
    compute_grid_slots,
)
from .viewer import SignageViewer, SlotBinding
from .webview import WebLoginPopup, is_webview2_available, normalize_web_url
from .windows import (
    WindowInfo,
    enumerate_windows,
    get_window_dpi_scale,
    resize_window_to_aspect_ratio,
    restore_system_sleep,
)


class SlotControlTab(ttk.Frame):
    """개별 분할 패널(화면 1..N)의 소스 유형(외부 창/웹 URL)·비율·크롭 설정 탭 위젯."""

    def __init__(
        self,
        parent: tk.Misc,
        on_change: Callable[[], None] | None = None,
        on_fit_window: Callable[[SlotControlTab], None] | None = None,
        on_open_web_login: Callable[[SlotControlTab], None] | None = None,
        on_reload_web: Callable[[SlotControlTab], None] | None = None,
        on_next_video: Callable[[SlotControlTab], None] | None = None,
    ) -> None:
        super().__init__(parent, padding=10)
        self._windows: list[WindowInfo] = []
        self._on_change = on_change
        self._on_fit_window = on_fit_window
        self._on_open_web_login = on_open_web_login
        self._on_reload_web = on_reload_web
        self._on_next_video = on_next_video

        # 소스 유형 선택 변수 (외부 창 DWM / 웹 URL 내장 브라우저)
        self.source_type_var = tk.StringVar(value=SOURCE_TYPE_WINDOW)

        # 대상 창 선택 변수
        self.window_var = tk.StringVar()

        # 독립 비율(Ratio) 관련 변수
        self.aspect_var = tk.StringVar(value=PRESET_SOURCE)
        self.custom_w_var = tk.StringVar(value="16")
        self.custom_h_var = tk.StringVar(value="9")

        # 제목 표시줄 숨김 및 크롭 단위/값 관련 변수
        self.client_only_var = tk.BooleanVar(value=True)
        self.crop_unit_var = tk.StringVar(value=CROP_UNIT_DPI_PX)
        self.crop_top_var = tk.StringVar(value="0")
        self.crop_bottom_var = tk.StringVar(value="0")
        self.crop_left_var = tk.StringVar(value="0")
        self.crop_right_var = tk.StringVar(value="0")
        self._crop_spinboxes: list[ttk.Spinbox] = []

        # 내장 웹 브라우저(WebView2) 관련 변수
        self.web_url_var = tk.StringVar(value="")
        self.web_zoom_pct_var = tk.StringVar(value="100")
        self.web_refresh_sec_var = tk.StringVar(value="0")

        # 로컬 동영상(MP4/WebM) 재생목록 관련 변수
        self._video_paths: list[str] = []
        self.video_loop_var = tk.BooleanVar(value=True)
        self.video_muted_var = tk.BooleanVar(value=True)
        self.video_fit_var = tk.StringVar(value=VIDEO_FIT_CONTAIN)

        self._build_ui()

    def _build_ui(self) -> None:
        """개별 슬롯 컨트롤 위젯을 배치합니다."""
        self.columnconfigure(1, weight=1)

        # 0. 소스 유형 선택 (외부 창 DWM vs 웹 URL 내장 브라우저)
        ttk.Label(self, text="소스 유형:").grid(row=0, column=0, sticky="w", pady=(0, 8))
        src_row = ttk.Frame(self)
        src_row.grid(row=0, column=1, columnspan=3, sticky="w", pady=(0, 8))
        for src_type in SOURCE_TYPES:
            ttk.Radiobutton(
                src_row,
                text=src_type,
                value=src_type,
                variable=self.source_type_var,
                command=self._on_source_type_changed,
            ).pack(side=tk.LEFT, padx=(0, 14))

        # ------------------------------------------------------------------
        # A. 외부 창 (DWM 미러링) 전용 패널
        # ------------------------------------------------------------------
        self._window_panel = ttk.Frame(self)
        self._window_panel.grid(row=1, column=0, columnspan=4, sticky="nsew")
        self._window_panel.columnconfigure(1, weight=1)

        # 1. 외부 프로그램 창 선택 + 슬롯 비율에 원본 창 맞추기 버튼
        ttk.Label(self._window_panel, text="대상 창:").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        win_row = ttk.Frame(self._window_panel)
        win_row.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 8))
        win_row.columnconfigure(0, weight=1)

        self.window_combo = ttk.Combobox(
            win_row,
            textvariable=self.window_var,
            state="readonly",
            width=36,
        )
        self.window_combo.grid(row=0, column=0, sticky="ew")
        self.window_combo.bind("<<ComboboxSelected>>", self._notify_change)

        self.fit_window_btn = ttk.Button(
            win_row,
            text="창 비율을 슬롯에 맞추기",
            command=self._on_fit_window_clicked,
        )
        self.fit_window_btn.grid(row=0, column=1, sticky="e", padx=(6, 0))

        # 2. 독립 화면 비율(Aspect Ratio) 선택
        ttk.Label(self._window_panel, text="독립 비율:").grid(
            row=1, column=0, sticky="w", pady=(0, 8)
        )
        self.aspect_combo = ttk.Combobox(
            self._window_panel,
            textvariable=self.aspect_var,
            values=list(ASPECT_PRESETS.keys()),
            state="readonly",
            width=24,
        )
        self.aspect_combo.grid(row=1, column=1, sticky="w", pady=(0, 8))
        self.aspect_combo.bind("<<ComboboxSelected>>", self._on_aspect_changed)

        # 사용자 지정 비율 입력 (Custom 선택 시 활성화)
        custom_frame = ttk.Frame(self._window_panel)
        custom_frame.grid(row=1, column=2, columnspan=2, sticky="w", padx=(8, 0), pady=(0, 8))
        self.custom_w_entry = ttk.Entry(custom_frame, textvariable=self.custom_w_var, width=5)
        self.custom_w_entry.pack(side=tk.LEFT)
        ttk.Label(custom_frame, text=" : ").pack(side=tk.LEFT)
        self.custom_h_entry = ttk.Entry(custom_frame, textvariable=self.custom_h_var, width=5)
        self.custom_h_entry.pack(side=tk.LEFT)
        self.custom_w_entry.bind("<Return>", self._notify_change)
        self.custom_h_entry.bind("<Return>", self._notify_change)

        # 3. 제목 표시줄 숨김 옵션 (Win32 Client Area Only)
        self.client_check = ttk.Checkbutton(
            self._window_panel,
            text="제목 표시줄/테두리 자동 숨김 (Client Area Only)",
            variable=self.client_only_var,
            command=self._notify_change,
        )
        self.client_check.grid(row=2, column=0, columnspan=4, sticky="w", pady=(0, 8))

        # 4. 추가 여백 크롭 — 단위(DPI 보정 px / 비율 %) 선택 + Spinbox 실시간 반영
        ttk.Label(self._window_panel, text="추가 크롭:").grid(
            row=3, column=0, sticky="w", pady=(0, 6)
        )
        crop_frame = ttk.Frame(self._window_panel)
        crop_frame.grid(row=3, column=1, columnspan=3, sticky="w", pady=(0, 6))

        self.crop_unit_combo = ttk.Combobox(
            crop_frame,
            textvariable=self.crop_unit_var,
            values=list(CROP_UNITS),
            state="readonly",
            width=12,
        )
        self.crop_unit_combo.pack(side=tk.LEFT, padx=(0, 8))
        self.crop_unit_combo.bind("<<ComboboxSelected>>", self._on_crop_unit_changed)

        self._crop_spinboxes = []
        for label_text, var in (
            ("상", self.crop_top_var),
            ("하", self.crop_bottom_var),
            ("좌", self.crop_left_var),
            ("우", self.crop_right_var),
        ):
            ttk.Label(crop_frame, text=f"{label_text}:").pack(side=tk.LEFT, padx=(0, 2))
            spin = ttk.Spinbox(
                crop_frame,
                from_=0,
                to=1000,
                increment=4,
                textvariable=var,
                width=5,
                command=self._notify_change,
            )
            spin.pack(side=tk.LEFT, padx=(0, 8))
            spin.bind("<Return>", self._notify_change)
            spin.bind("<FocusOut>", self._notify_change)
            self._crop_spinboxes.append(spin)

        # 5. Chrome/Edge 등 커스텀 상단 바용 빠른 상단 크롭 프리셋 버튼 (DPI 자동 보정 기준)
        ttk.Label(self._window_panel, text="상단 크롭 프리셋:").grid(
            row=4, column=0, sticky="w"
        )
        preset_frame = ttk.Frame(self._window_panel)
        preset_frame.grid(row=4, column=1, columnspan=3, sticky="w")

        for btn_text, top_px in (
            ("초기화 (0)", 0),
            ("Chrome 탭+주소창 (88)", 88),
            ("Chrome + 북마크 (120)", 120),
        ):
            ttk.Button(
                preset_frame,
                text=btn_text,
                command=lambda px=top_px: self._apply_top_crop_preset(px),
            ).pack(side=tk.LEFT, padx=(0, 6))

        # ------------------------------------------------------------------
        # B. 웹 URL (내장 Edge WebView2) 전용 패널
        # ------------------------------------------------------------------
        self._web_panel = ttk.Frame(self)
        self._web_panel.grid(row=1, column=0, columnspan=4, sticky="nsew")
        self._web_panel.columnconfigure(1, weight=1)

        ttk.Label(self._web_panel, text="웹 URL:").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        url_row = ttk.Frame(self._web_panel)
        url_row.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 8))
        url_row.columnconfigure(0, weight=1)

        self.web_url_entry = ttk.Entry(url_row, textvariable=self.web_url_var, width=44)
        self.web_url_entry.grid(row=0, column=0, sticky="ew")
        self.web_url_entry.bind("<Return>", self._notify_change)

        ttk.Button(url_row, text="적용", command=self._notify_change).grid(
            row=0, column=1, sticky="e", padx=(6, 0)
        )

        # 배율(%) 및 자동 새로고침(초) 옵션
        ttk.Label(self._web_panel, text="표시 옵션:").grid(
            row=1, column=0, sticky="w", pady=(0, 8)
        )
        web_opt_row = ttk.Frame(self._web_panel)
        web_opt_row.grid(row=1, column=1, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(web_opt_row, text="배율(%):").pack(side=tk.LEFT, padx=(0, 4))
        zoom_spin = ttk.Spinbox(
            web_opt_row,
            from_=50,
            to=200,
            increment=10,
            textvariable=self.web_zoom_pct_var,
            width=5,
            command=self._notify_change,
        )
        zoom_spin.pack(side=tk.LEFT, padx=(0, 14))
        zoom_spin.bind("<Return>", self._notify_change)
        zoom_spin.bind("<FocusOut>", self._notify_change)

        ttk.Label(web_opt_row, text="자동 새로고침(초, 0=끔):").pack(
            side=tk.LEFT, padx=(0, 4)
        )
        refresh_spin = ttk.Spinbox(
            web_opt_row,
            from_=0,
            to=3600,
            increment=10,
            textvariable=self.web_refresh_sec_var,
            width=6,
            command=self._notify_change,
        )
        refresh_spin.pack(side=tk.LEFT)
        refresh_spin.bind("<Return>", self._notify_change)
        refresh_spin.bind("<FocusOut>", self._notify_change)

        # 로그인 팝업 및 수동 새로고침 버튼
        ttk.Label(self._web_panel, text="로그인/제어:").grid(
            row=2, column=0, sticky="w", pady=(0, 8)
        )
        web_btn_row = ttk.Frame(self._web_panel)
        web_btn_row.grid(row=2, column=1, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Button(
            web_btn_row,
            text="노트북에서 열기 (로그인/조작)",
            command=self._on_open_web_login_clicked,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(
            web_btn_row,
            text="지금 새로고침",
            command=self._on_reload_web_clicked,
        ).pack(side=tk.LEFT)

        ttk.Label(
            self._web_panel,
            text="※ 노트북에 별도 브라우저 창 없이 슬롯 크기에 맞춰 직접 표시되며, 로그인 쿠키가 저장·공유됩니다.",
            foreground="#555555",
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(2, 0))

        # ------------------------------------------------------------------
        # C. 로컬 동영상 (MP4/WebM 재생목록, 재생바 없음) 전용 패널
        # ------------------------------------------------------------------
        self._video_panel = ttk.Frame(self)
        self._video_panel.grid(row=1, column=0, columnspan=4, sticky="nsew")
        self._video_panel.columnconfigure(1, weight=1)

        # 재생목록 제어 버튼 행
        ttk.Label(self._video_panel, text="재생목록:").grid(
            row=0, column=0, sticky="nw", pady=(2, 6)
        )
        video_btn_row = ttk.Frame(self._video_panel)
        video_btn_row.grid(row=0, column=1, columnspan=3, sticky="ew", pady=(0, 6))

        ttk.Button(
            video_btn_row,
            text="파일 추가...",
            command=self._add_video_files,
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            video_btn_row,
            text="폴더 추가...",
            command=self._add_video_folder,
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            video_btn_row,
            text="▲",
            width=3,
            command=lambda: self._move_video_item(-1),
        ).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(
            video_btn_row,
            text="▼",
            width=3,
            command=lambda: self._move_video_item(1),
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            video_btn_row,
            text="삭제",
            command=self._remove_selected_video,
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            video_btn_row,
            text="비우기",
            command=self._clear_video_list,
        ).pack(side=tk.LEFT)

        # 재생목록 리스트박스 + 스크롤바
        list_frame = ttk.Frame(self._video_panel)
        list_frame.grid(row=1, column=1, columnspan=3, sticky="ew", pady=(0, 6))
        list_frame.columnconfigure(0, weight=1)

        self.video_listbox = tk.Listbox(
            list_frame,
            height=4,
            selectmode=tk.SINGLE,
            exportselection=False,
        )
        self.video_listbox.grid(row=0, column=0, sticky="ew")
        list_scroll = ttk.Scrollbar(
            list_frame,
            orient=tk.VERTICAL,
            command=self.video_listbox.yview,
        )
        list_scroll.grid(row=0, column=1, sticky="ns")
        self.video_listbox.configure(yscrollcommand=list_scroll.set)

        # 화면 맞춤 + 반복/음소거/다시 재생 옵션
        ttk.Label(self._video_panel, text="재생 옵션:").grid(
            row=2, column=0, sticky="w", pady=(0, 4)
        )
        video_opt_row = ttk.Frame(self._video_panel)
        video_opt_row.grid(row=2, column=1, columnspan=3, sticky="w", pady=(0, 4))

        video_fit_combo = ttk.Combobox(
            video_opt_row,
            textvariable=self.video_fit_var,
            values=list(VIDEO_FIT_MODES.keys()),
            state="readonly",
            width=28,
        )
        video_fit_combo.pack(side=tk.LEFT, padx=(0, 10))
        video_fit_combo.bind("<<ComboboxSelected>>", self._notify_change)

        ttk.Checkbutton(
            video_opt_row,
            text="전체 반복 (Loop)",
            variable=self.video_loop_var,
            command=self._notify_change,
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Checkbutton(
            video_opt_row,
            text="음소거 (Mute)",
            variable=self.video_muted_var,
            command=self._notify_change,
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Button(
            video_opt_row,
            text="다음 동영상",
            command=self._on_next_video_clicked,
        ).pack(side=tk.LEFT, padx=(0, 4))

        ttk.Button(
            video_opt_row,
            text="처음부터 재생",
            command=self._on_reload_web_clicked,
        ).pack(side=tk.LEFT)

        ttk.Label(
            self._video_panel,
            text="※ 재생바 없이 목록 순서대로 자동 재생됩니다. (MP4 / WebM 지원)",
            foreground="#555555",
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(2, 0))

        self._update_custom_entry_state()
        self._update_crop_spinbox_range()
        self._update_source_panel_visibility()

    def _notify_change(self, _event: object = None) -> None:
        """출력 중일 때 값 변경을 디스플레이에 즉시 반영하기 위한 콜백 호출."""
        if self._on_change is not None:
            self._on_change()

    def _on_fit_window_clicked(self) -> None:
        """선택한 원본 창을 현재 분할 슬롯의 가로:세로 비율에 맞게 리사이즈 요청합니다."""
        if self._on_fit_window is not None:
            self._on_fit_window(self)

    def _on_source_type_changed(self) -> None:
        """소스 유형(외부 창 <-> 웹 URL) 전환 시 전용 패널을 교체하고 즉시 반영합니다."""
        self._update_source_panel_visibility()
        self._notify_change()

    def _update_source_panel_visibility(self) -> None:
        """선택된 소스 유형에 해당하는 설정 패널만 표시합니다."""
        src_type = self.source_type_var.get()
        self._window_panel.grid_remove()
        self._web_panel.grid_remove()
        self._video_panel.grid_remove()

        if src_type == SOURCE_TYPE_WEB:
            self._web_panel.grid()
        elif src_type == SOURCE_TYPE_VIDEO:
            self._video_panel.grid()
        else:
            self._window_panel.grid()

    def _refresh_video_listbox(self, select_idx: int | None = None) -> None:
        """내부 재생목록(_video_paths)을 Listbox에 순번과 파일명으로 갱신합니다."""
        self.video_listbox.delete(0, tk.END)
        for idx, path_str in enumerate(self._video_paths, start=1):
            p = Path(path_str)
            self.video_listbox.insert(tk.END, f"{idx}. {p.name}  ({p.parent})")
        if select_idx is not None and 0 <= select_idx < len(self._video_paths):
            self.video_listbox.selection_set(select_idx)
            self.video_listbox.see(select_idx)

    def _add_video_files(self) -> None:
        """하나 이상의 로컬 동영상 파일을 선택하여 재생목록 끝에 추가합니다."""
        selected = filedialog.askopenfilenames(
            title="재생목록에 추가할 동영상 파일 선택",
            filetypes=[
                ("동영상 파일", "*.mp4;*.webm;*.m4v;*.mov"),
                ("모든 파일", "*.*"),
            ],
        )
        if not selected:
            return
        self._video_paths.extend(str(p) for p in selected)
        self._refresh_video_listbox(select_idx=len(self._video_paths) - 1)
        self._notify_change()

    def _add_video_folder(self) -> None:
        """선택한 폴더 내의 MP4/WebM 동영상 파일을 이름순으로 일괄 추가합니다."""
        folder = filedialog.askdirectory(title="동영상 파일이 있는 폴더 선택")
        if not folder:
            return
        exts = {".mp4", ".webm", ".m4v", ".mov"}
        found = sorted(
            p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in exts
        )
        if not found:
            messagebox.showinfo(
                "동영상 없음",
                "선택한 폴더에 지원되는 동영상 파일(.mp4, .webm, .m4v, .mov)이 없습니다.",
            )
            return
        self._video_paths.extend(str(p) for p in found)
        self._refresh_video_listbox(select_idx=len(self._video_paths) - 1)
        self._notify_change()

    def _move_video_item(self, delta: int) -> None:
        """선택한 재생목록 항목의 순서를 위(-1) 또는 아래(+1)로 이동합니다."""
        sel = self.video_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        new_idx = idx + delta
        if not (0 <= new_idx < len(self._video_paths)):
            return
        self._video_paths[idx], self._video_paths[new_idx] = (
            self._video_paths[new_idx],
            self._video_paths[idx],
        )
        self._refresh_video_listbox(select_idx=new_idx)
        self._notify_change()

    def _remove_selected_video(self) -> None:
        """선택한 항목을 재생목록에서 제거합니다."""
        sel = self.video_listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self._video_paths):
            self._video_paths.pop(idx)
            next_sel = min(idx, len(self._video_paths) - 1) if self._video_paths else None
            self._refresh_video_listbox(select_idx=next_sel)
            self._notify_change()

    def _clear_video_list(self) -> None:
        """재생목록을 모두 비웁니다."""
        if not self._video_paths:
            return
        self._video_paths.clear()
        self._refresh_video_listbox()
        self._notify_change()

    def _on_open_web_login_clicked(self) -> None:
        if self._on_open_web_login is not None:
            self._on_open_web_login(self)

    def _on_reload_web_clicked(self) -> None:
        if self._on_reload_web is not None:
            self._on_reload_web(self)

    def _on_next_video_clicked(self) -> None:
        if self._on_next_video is not None:
            self._on_next_video(self)

    def set_web_url(self, url: str) -> None:
        """웹 URL 입력칸 값을 갱신합니다."""
        self.web_url_var.set(normalize_web_url(url))

    def _on_aspect_changed(self, _event: object = None) -> None:
        self._update_custom_entry_state()
        self._notify_change()

    def _on_crop_unit_changed(self, _event: object = None) -> None:
        """크롭 단위(DPI 보정 px <-> 비율 %) 변경 시 Spinbox 범위를 맞추고 즉시 반영합니다."""
        self._update_crop_spinbox_range()
        self._notify_change()

    def _update_crop_spinbox_range(self) -> None:
        """선택된 크롭 단위에 맞게 Spinbox 최대값과 증감 폭을 조정합니다."""
        if self.crop_unit_var.get() == CROP_UNIT_PERCENT:
            for spin in self._crop_spinboxes:
                spin.configure(from_=0.0, to=90.0, increment=0.5)
        else:
            for spin in self._crop_spinboxes:
                spin.configure(from_=0, to=1000, increment=4)

    def _apply_top_crop_preset(self, top_px: int) -> None:
        """Chrome 상단 크롭 프리셋(96 DPI 기준 논리 px)을 적용하고 즉시 반영합니다."""
        self.crop_unit_var.set(CROP_UNIT_DPI_PX)
        self._update_crop_spinbox_range()
        self.crop_top_var.set(str(top_px))
        self._notify_change()

    def _update_custom_entry_state(self) -> None:
        """'사용자 지정 (Custom)' 비율 선택 시에만 W:H 입력칸을 활성화합니다."""
        state = "normal" if self.aspect_var.get() == PRESET_CUSTOM else "disabled"
        self.custom_w_entry.configure(state=state)
        self.custom_h_entry.configure(state=state)

    def set_windows(self, windows: list[WindowInfo]) -> None:
        """실행 중인 외부 창 목록을 콤보박스에 반영하고 기존 선택을 가능한 유지합니다."""
        prev_hwnd = self.get_selected_hwnd()
        self._windows = windows

        labels = ["(선택 안 함)"] + [w.label for w in windows]
        self.window_combo["values"] = labels

        if prev_hwnd is not None:
            for idx, win in enumerate(windows):
                if win.hwnd == prev_hwnd:
                    self.window_combo.current(idx + 1)
                    return

        self.window_combo.current(0)

    def get_selected_hwnd(self) -> int | None:
        """현재 선택된 외부 프로그램 창의 HWND를 반환합니다."""
        idx = self.window_combo.current()
        if idx <= 0 or idx - 1 >= len(self._windows):
            return None
        return self._windows[idx - 1].hwnd

    def get_slot_config(self) -> SlotConfig:
        """현재 UI 입력값을 검증·파싱하여 SlotConfig 객체로 반환합니다."""
        zoom_pct = self._parse_positive_float(self.web_zoom_pct_var.get(), 100.0)
        zoom_factor = max(0.25, min(4.0, zoom_pct / 100.0))
        refresh_sec = int(self._parse_non_negative_float(self.web_refresh_sec_var.get(), 0.0))
        return SlotConfig(
            aspect_preset=self.aspect_var.get(),
            custom_ratio_w=self._parse_positive_float(self.custom_w_var.get(), 16.0),
            custom_ratio_h=self._parse_positive_float(self.custom_h_var.get(), 9.0),
            client_area_only=bool(self.client_only_var.get()),
            crop_unit=self.crop_unit_var.get(),
            crop_top=self._parse_non_negative_float(self.crop_top_var.get(), 0.0),
            crop_bottom=self._parse_non_negative_float(self.crop_bottom_var.get(), 0.0),
            crop_left=self._parse_non_negative_float(self.crop_left_var.get(), 0.0),
            crop_right=self._parse_non_negative_float(self.crop_right_var.get(), 0.0),
            source_type=self.source_type_var.get(),
            web_url=normalize_web_url(self.web_url_var.get()),
            web_zoom=zoom_factor,
            web_refresh_sec=refresh_sec,
            video_path=self._video_paths[0] if self._video_paths else "",
            video_paths=tuple(self._video_paths),
            video_loop=bool(self.video_loop_var.get()),
            video_muted=bool(self.video_muted_var.get()),
            video_fit=self.video_fit_var.get(),
        )

    @staticmethod
    def _parse_non_negative_float(raw: str, default: float) -> float:
        try:
            return max(0.0, float(raw.strip()))
        except ValueError:
            return default

    @staticmethod
    def _parse_positive_float(raw: str, default: float) -> float:
        try:
            val = float(raw.strip())
            return val if val > 0 else default
        except ValueError:
            return default


class SplitScreenControllerApp:
    """노트북 화면에서 실행되는 메인 컨트롤러 애플리케이션."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Split-Screen Controller (HDMI Signage)")
        self.root.resizable(False, False)

        self._displays: list[DisplayInfo] = []
        self._display_modes: list[DisplayMode] = []
        self._windows: list[WindowInfo] = []
        self._slot_tabs: list[SlotControlTab] = []
        self._login_popups: list[WebLoginPopup] = []

        self._viewer = SignageViewer(
            parent=self.root,
            on_close=self._on_viewer_closed,
            on_status=self._set_status,
        )

        # 디스플레이 및 공통 레이아웃 변수
        self.display_var = tk.StringVar()
        self.resolution_var = tk.StringVar()
        self.auto_restore_res_var = tk.BooleanVar(value=True)
        self.edid_detail_var = tk.StringVar(value="디스플레이 정보를 불러오는 중...")
        self.layout_var = tk.StringVar(value=DEFAULT_LAYOUT_LABEL)
        self.divider_width_var = tk.StringVar(value="2")
        self.divider_color_var = tk.StringVar(value="#404040")
        self.topmost_var = tk.BooleanVar(value=True)
        # 기본값은 False로 두어 필요한 경우에만 사용자가 체크해 SetThreadExecutionState를 적용
        self.prevent_sleep_var = tk.BooleanVar(value=False)
        # [추가기능 1] 동영상 1편 종료 시 왼쪽 화면(슬롯 1)과 자리 교체 (기본 해제)
        self.swap_on_video_end_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="대기 중 (노트북에서 설정 후 출력을 시작하세요)")

        self._build_ui()
        self._rebuild_slot_tabs(self._get_selected_layout())
        self.refresh_all()
        self.root.protocol("WM_DELETE_WINDOW", self._on_app_close)

    def _build_ui(self) -> None:
        """메인 컨트롤러 UI를 구성합니다."""
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        # --------------------------------------------------------------
        # 1. 출력 디스플레이(HDMI / EDID) 영역
        # --------------------------------------------------------------
        disp_frame = ttk.LabelFrame(container, text="1. 출력 디스플레이 (HDMI / EDID)", padding=10)
        disp_frame.pack(fill=tk.X, pady=(0, 8))
        disp_frame.columnconfigure(1, weight=1)

        ttk.Label(disp_frame, text="대상 화면:").grid(row=0, column=0, sticky="w")
        self.display_combo = ttk.Combobox(
            disp_frame,
            textvariable=self.display_var,
            state="readonly",
            width=54,
        )
        self.display_combo.grid(row=0, column=1, sticky="ew", padx=(6, 6))
        self.display_combo.bind("<<ComboboxSelected>>", self._on_display_selected)

        ttk.Button(disp_frame, text="새로고침", command=self.refresh_all).grid(
            row=0, column=2, sticky="e"
        )

        # 지원 해상도 드롭다운 + 임시 적용/원복 + 종료 시 자동 복구
        ttk.Label(disp_frame, text="지원 해상도:").grid(
            row=1, column=0, sticky="w", pady=(6, 0)
        )
        res_row = ttk.Frame(disp_frame)
        res_row.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(6, 0), pady=(6, 0))
        res_row.columnconfigure(0, weight=1)

        self.resolution_combo = ttk.Combobox(
            res_row,
            textvariable=self.resolution_var,
            state="readonly",
            width=30,
        )
        self.resolution_combo.grid(row=0, column=0, sticky="ew")

        ttk.Button(
            res_row,
            text="해상도 적용",
            command=self._apply_selected_resolution,
        ).grid(row=0, column=1, padx=(6, 4))

        self.restore_res_btn = ttk.Button(
            res_row,
            text="원래 해상도 복구",
            command=self._restore_selected_resolution,
            state="disabled",
        )
        self.restore_res_btn.grid(row=0, column=2, padx=(0, 8))

        ttk.Checkbutton(
            res_row,
            text="종료 시 원복",
            variable=self.auto_restore_res_var,
            command=self._on_auto_restore_res_toggled,
        ).grid(row=0, column=3, sticky="e")

        ttk.Label(
            disp_frame,
            textvariable=self.edid_detail_var,
            foreground="#444444",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # --------------------------------------------------------------
        # 2. 분할 레이아웃 선택 드롭다운 영역
        # --------------------------------------------------------------
        layout_frame = ttk.LabelFrame(container, text="2. 분할 레이아웃 선택", padding=10)
        layout_frame.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(layout_frame, text="분할 방식:").pack(side=tk.LEFT)
        self.layout_combo = ttk.Combobox(
            layout_frame,
            textvariable=self.layout_var,
            values=[p.label for p in LAYOUT_PRESETS],
            state="readonly",
            width=28,
        )
        self.layout_combo.pack(side=tk.LEFT, padx=(6, 14))
        self.layout_combo.bind("<<ComboboxSelected>>", self._on_layout_changed)

        ttk.Label(layout_frame, text="구분선(px):").pack(side=tk.LEFT)
        div_spin = ttk.Spinbox(
            layout_frame,
            from_=0,
            to=40,
            increment=1,
            textvariable=self.divider_width_var,
            width=4,
            command=self._live_update_if_running,
        )
        div_spin.pack(side=tk.LEFT, padx=(4, 12))
        div_spin.bind("<Return>", lambda _e: self._live_update_if_running())

        ttk.Label(layout_frame, text="색상:").pack(side=tk.LEFT)
        color_combo = ttk.Combobox(
            layout_frame,
            textvariable=self.divider_color_var,
            values=["#404040", "#FFFFFF", "#000000", "#00A8FF", "#FF4040"],
            width=9,
        )
        color_combo.pack(side=tk.LEFT, padx=(4, 0))
        color_combo.bind("<<ComboboxSelected>>", lambda _e: self._live_update_if_running())

        # --------------------------------------------------------------
        # 3. 동적 분할 패널 탭 (Notebook) 영역
        # --------------------------------------------------------------
        slots_frame = ttk.LabelFrame(container, text="3. 분할 화면별 독립 설정", padding=8)
        slots_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        self.notebook = ttk.Notebook(slots_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # --------------------------------------------------------------
        # 4. 공통 출력 옵션 (Topmost, 절전 방지)
        # --------------------------------------------------------------
        opt_frame = ttk.Frame(container)
        opt_frame.pack(fill=tk.X, pady=(0, 10))

        ttk.Checkbutton(
            opt_frame,
            text="디스플레이 창 항상 위 (Topmost)",
            variable=self.topmost_var,
            command=self._live_update_if_running,
        ).pack(side=tk.LEFT, padx=(0, 16))

        ttk.Checkbutton(
            opt_frame,
            text="출력 중 절전/화면 꺼짐 방지 (종료 시 자동 원복)",
            variable=self.prevent_sleep_var,
            command=self._live_update_if_running,
        ).pack(side=tk.LEFT)

        # 추가 기능 옵션 행
        extra_opt_frame = ttk.Frame(container)
        extra_opt_frame.pack(fill=tk.X, pady=(0, 10))
        ttk.Checkbutton(
            extra_opt_frame,
            text="[추가기능 1] 동영상 1편 종료 시 왼쪽 화면과 자리 교체 (가로형 전체화면은 제외)",
            variable=self.swap_on_video_end_var,
            command=self._live_update_if_running,
        ).pack(side=tk.LEFT)

        # --------------------------------------------------------------
        # 5. 실행 제어 버튼 영역
        # --------------------------------------------------------------
        btn_frame = ttk.Frame(container)
        btn_frame.pack(fill=tk.X, pady=(0, 6))

        self.start_btn = ttk.Button(
            btn_frame,
            text="디스플레이 출력 시작 / 적용",
            command=self.apply_output,
        )
        self.start_btn.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))

        self.stop_btn = ttk.Button(
            btn_frame,
            text="출력 중지",
            command=self.stop_output,
            state="disabled",
        )
        self.stop_btn.pack(side=tk.LEFT, expand=True, fill=tk.X)

        # 상태 표시줄
        status_label = ttk.Label(
            container,
            textvariable=self.status_var,
            relief=tk.SUNKEN,
            anchor="w",
            padding=(6, 4),
        )
        status_label.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # 동적 탭 관리 및 이벤트 핸들러
    # ------------------------------------------------------------------
    def _get_selected_layout(self) -> LayoutPreset:
        return LAYOUT_PRESET_BY_LABEL.get(
            self.layout_var.get(),
            LAYOUT_PRESET_BY_LABEL[DEFAULT_LAYOUT_LABEL],
        )

    def _rebuild_slot_tabs(self, preset: LayoutPreset) -> None:
        """선택된 레이아웃의 슬롯 수에 맞춰 Notebook 탭을 동적으로 조정합니다.

        기존 탭 객체를 최대한 재사용하므로, 2분할 <-> 4분할 전환 시
        이미 선택한 1·2번 창과 비율/크롭 설정이 그대로 유지됩니다.
        """
        target_count = preset.slot_count

        # 부족한 탭 새로 생성
        while len(self._slot_tabs) < target_count:
            tab = SlotControlTab(
                self.notebook,
                on_change=self._live_update_if_running,
                on_fit_window=self._fit_source_window_to_slot,
                on_open_web_login=self._open_web_login_popup,
                on_reload_web=self._reload_web_slot,
                on_next_video=self._next_video_slot,
            )
            tab.set_windows(self._windows)
            self._slot_tabs.append(tab)

        # Notebook에 현재 표시된 모든 탭을 일단 분리한 뒤, 필요한 개수만 새 이름으로 재부착
        for tab_id in self.notebook.tabs():
            self.notebook.forget(tab_id)

        for idx in range(target_count):
            tab_label = (
                preset.slot_names[idx]
                if idx < len(preset.slot_names)
                else f"{idx + 1}. 화면 {idx + 1}"
            )
            self.notebook.add(self._slot_tabs[idx], text=tab_label)

    def _on_layout_changed(self, _event: object = None) -> None:
        """분할 레이아웃 드롭다운 변경 시 탭을 재구성하고 출력 중이면 즉시 반영합니다."""
        self._rebuild_slot_tabs(self._get_selected_layout())
        self._live_update_if_running()

    def _live_update_if_running(self) -> None:
        """디스플레이 뷰어가 이미 실행 중이면 변경된 설정(크롭/비율/레이아웃 등)을 즉시 반영합니다."""
        if self._viewer.is_running:
            self.apply_output(silent_if_empty=True)

    def _open_web_login_popup(self, tab: SlotControlTab) -> None:
        """노트북 화면에 공유 프로필 기반 WebView2 로그인/조작 팝업을 엽니다."""
        if not is_webview2_available():
            messagebox.showerror(
                "WebView2 런타임 없음",
                "Microsoft Edge WebView2 런타임이 설치되어 있지 않아 내장 브라우저를 열 수 없습니다.",
            )
            return

        initial_url = normalize_web_url(tab.web_url_var.get()) or "https://www.google.com"
        popup_holder: list[WebLoginPopup] = []

        def _on_apply(url: str) -> None:
            tab.set_web_url(url)
            self._live_update_if_running()

        def _on_closed() -> None:
            if popup_holder and popup_holder[0] in self._login_popups:
                self._login_popups.remove(popup_holder[0])
            # 로그인 팝업 종료 시 외부 디스플레이의 웹 슬롯들을 자동 새로고침하여 쿠키 반영
            if self._viewer.is_running:
                self._viewer.reload_all_web_slots()
                self._set_status("로그인 팝업 종료 — 외부 디스플레이 웹 슬롯을 새로고침했습니다.")

        popup = WebLoginPopup(
            parent=self.root,
            initial_url=initial_url,
            on_apply_url=_on_apply,
            on_closed=_on_closed,
        )
        popup_holder.append(popup)
        self._login_popups.append(popup)

    def _reload_web_slot(self, tab: SlotControlTab) -> None:
        """선택된 탭에 대응하는 외부 디스플레이 웹/동영상 슬롯을 즉시 새로고침합니다."""
        if not self._viewer.is_running:
            messagebox.showinfo("출력 중 아님", "먼저 디스플레이 출력을 시작해 주세요.")
            return
        try:
            idx = self._slot_tabs.index(tab)
        except ValueError:
            return
        self._viewer.reload_web_slot(idx)
        self._set_status(f"슬롯 {idx + 1} 화면을 새로고침했습니다.")

    def _next_video_slot(self, tab: SlotControlTab) -> None:
        """선택된 탭의 로컬 동영상 재생목록을 즉시 다음 동영상으로 넘깁니다."""
        if not self._viewer.is_running:
            messagebox.showinfo("출력 중 아님", "먼저 디스플레이 출력을 시작해 주세요.")
            return
        try:
            idx = self._slot_tabs.index(tab)
        except ValueError:
            return
        if self._viewer.next_video_slot(idx):
            self._set_status(f"슬롯 {idx + 1} 다음 동영상으로 전환했습니다.")
        else:
            self._set_status(f"슬롯 {idx + 1} 동영상 플레이어가 아직 준비 중입니다.")

    def _fit_source_window_to_slot(self, tab: SlotControlTab) -> None:
        """원본 창의 가로:세로 비율을 현재 디스플레이·레이아웃 슬롯 비율에 맞게 리사이즈합니다."""
        display = self._get_selected_display()
        if display is None:
            messagebox.showwarning("디스플레이 없음", "먼저 출력할 디스플레이를 선택해 주세요.")
            return

        hwnd = tab.get_selected_hwnd()
        if hwnd is None:
            messagebox.showinfo("창 미선택", "비율을 맞출 대상 외부 창을 먼저 선택해 주세요.")
            return

        try:
            tab_idx = self._slot_tabs.index(tab)
        except ValueError:
            return

        preset = self._get_selected_layout()
        try:
            divider_w = max(0, int(self.divider_width_var.get().strip()))
        except ValueError:
            divider_w = 2

        slots, _ = compute_grid_slots(
            GridLayoutConfig(
                canvas_width=display.width,
                canvas_height=display.height,
                rows=preset.rows,
                cols=preset.cols,
                divider_width=divider_w,
            )
        )
        if tab_idx >= len(slots):
            return

        slot_rect = slots[tab_idx]
        if slot_rect.height <= 0:
            return
        slot_ratio = slot_rect.width / slot_rect.height

        slot_cfg = tab.get_slot_config()
        dpi_scale = get_window_dpi_scale(hwnd)
        # DPI 보정 px 크롭이 설정된 경우 크롭 후 실제 보이는 영역이 슬롯 비율에 맞도록 보정
        extra_crop_w = 0
        extra_crop_h = 0
        if slot_cfg.crop_unit == CROP_UNIT_DPI_PX:
            extra_crop_w = int(round((slot_cfg.crop_left + slot_cfg.crop_right) * dpi_scale))
            extra_crop_h = int(round((slot_cfg.crop_top + slot_cfg.crop_bottom) * dpi_scale))

        ok, msg = resize_window_to_aspect_ratio(
            hwnd=hwnd,
            target_ratio=slot_ratio,
            extra_crop_width_px=extra_crop_w,
            extra_crop_height_px=extra_crop_h,
            client_area_only=slot_cfg.client_area_only,
        )
        self._set_status(msg)
        if ok:
            # 리사이즈 직후 출력 중이라면 DWM 썸네일을 즉시 재계산
            self.root.after(120, self._live_update_if_running)
        else:
            messagebox.showwarning("창 비율 맞춤 실패", msg)

    def refresh_all(self) -> None:
        """연결된 디스플레이(HDMI/EDID)와 실행 중인 외부 창 목록을 최신화합니다."""
        prev_device = self._get_selected_display_device()
        self._displays = enumerate_displays()

        labels = [d.label for d in self._displays]
        self.display_combo["values"] = labels

        if self._displays:
            selected_idx = 0
            if prev_device:
                for idx, disp in enumerate(self._displays):
                    if disp.device_name == prev_device:
                        selected_idx = idx
                        break
            self.display_combo.current(selected_idx)
            self._on_display_selected()
        else:
            self.display_var.set("")
            self.edid_detail_var.set("감지된 디스플레이가 없습니다.")

        self._windows = enumerate_windows(exclude_current_process=True)
        for tab in self._slot_tabs:
            tab.set_windows(self._windows)

    def _get_selected_display_device(self) -> str | None:
        idx = self.display_combo.current()
        if 0 <= idx < len(self._displays):
            return self._displays[idx].device_name
        return None

    def _get_selected_display(self) -> DisplayInfo | None:
        idx = self.display_combo.current()
        if 0 <= idx < len(self._displays):
            return self._displays[idx]
        return None

    def _on_display_selected(self, _event: object = None) -> None:
        """선택된 디스플레이의 EDID 네이티브 해상도·물리 크기 정보 및 지원 해상도 목록을 표시합니다."""
        disp = self._get_selected_display()
        if disp is None:
            return

        phys_text = (
            f"{disp.physical_width_cm}x{disp.physical_height_cm}cm"
            if disp.physical_width_cm and disp.physical_height_cm
            else "미제공"
        )
        self.edid_detail_var.set(
            f"장치: {disp.device_name} | 연결: {disp.connection_type or '알 수 없음'} | "
            f"좌표: ({disp.left}, {disp.top}) | 현재: {disp.width}x{disp.height} | "
            f"EDID 네이티브: {disp.edid_native_width}x{disp.edid_native_height} "
            f"({disp.aspect_ratio_text}) | 물리 크기: {phys_text}"
        )
        self._refresh_resolution_dropdown(disp)

    def _refresh_resolution_dropdown(self, disp: DisplayInfo) -> None:
        """선택된 디스플레이가 공식 지원하는 32-bit 해상도 목록을 드롭다운에 채웁니다."""
        modes = enumerate_display_modes(disp.device_name)
        current = get_current_display_mode(disp.device_name)
        self._display_modes = modes

        labels: list[str] = []
        current_idx = 0
        for idx, mode in enumerate(modes):
            if current is not None and mode == current:
                labels.append(f"{mode.label} [현재]")
                current_idx = idx
            else:
                labels.append(mode.label)

        self.resolution_combo["values"] = labels
        if labels:
            self.resolution_combo.current(current_idx)
        else:
            self.resolution_var.set("")

        self.restore_res_btn.configure(
            state="normal" if has_modified_display_mode(disp.device_name) else "disabled"
        )

    def _on_auto_restore_res_toggled(self) -> None:
        set_auto_restore_display_on_exit(bool(self.auto_restore_res_var.get()))

    def _apply_selected_resolution(self) -> None:
        """드롭다운에서 선택한 해상도를 디스플레이에 임시 적용(flags=0)하고 뷰어를 갱신합니다."""
        disp = self._get_selected_display()
        if disp is None:
            return
        idx = self.resolution_combo.current()
        if not (0 <= idx < len(self._display_modes)):
            return

        target_mode = self._display_modes[idx]
        ok, msg = change_display_mode(disp.device_name, target_mode)
        self._set_status(msg)
        if not ok:
            messagebox.showwarning("해상도 변경 실패", msg)
            return

        # 해상도 변경 후 디스플레이 좌표/크기 재조회 및 실행 중인 뷰어 즉시 반영
        self.root.after(200, self._sync_after_resolution_change)

    def _restore_selected_resolution(self) -> None:
        """앱이 변경한 선택 디스플레이의 해상도를 원래 해상도로 복구합니다."""
        disp = self._get_selected_display()
        if disp is None:
            return
        ok, msg = restore_display_mode(disp.device_name)
        self._set_status(msg)
        if not ok:
            messagebox.showwarning("해상도 복구 실패", msg)
            return
        self.root.after(200, self._sync_after_resolution_change)

    def _sync_after_resolution_change(self) -> None:
        """해상도 변경/복구 직후 디스플레이 목록과 실행 중인 분할 뷰어를 최신 좌표로 동기화합니다."""
        self.refresh_all()
        self._live_update_if_running()

    def apply_output(self, silent_if_empty: bool = False) -> None:
        """현재 UI 설정으로 디스플레이 출력을 시작하거나 실시간 갱신합니다."""
        display = self._get_selected_display()
        if display is None:
            if not silent_if_empty:
                messagebox.showwarning("디스플레이 없음", "출력할 디스플레이를 선택해 주세요.")
            return

        preset = self._get_selected_layout()
        bindings: list[SlotBinding] = []
        for idx in range(preset.slot_count):
            tab = self._slot_tabs[idx]
            slot_name = (
                preset.slot_names[idx]
                if idx < len(preset.slot_names)
                else f"화면 {idx + 1}"
            )
            bindings.append(
                SlotBinding(
                    name=slot_name,
                    hwnd=tab.get_selected_hwnd(),
                    config=tab.get_slot_config(),
                )
            )

        has_any_source = any(
            (b.config.source_type == SOURCE_TYPE_WEB and bool(b.config.web_url.strip()))
            or (
                b.config.source_type == SOURCE_TYPE_VIDEO
                and (bool(b.config.video_paths) or bool(b.config.video_path.strip()))
            )
            or (
                b.config.source_type == SOURCE_TYPE_WINDOW
                and b.hwnd is not None
            )
            for b in bindings
        )
        if not has_any_source:
            if not silent_if_empty:
                messagebox.showinfo(
                    "출력 대상 없음",
                    "최소 1개 이상의 분할 탭에서 외부 창, 웹 URL 또는 동영상 파일을 지정해 주세요.",
                )
            return

        try:
            divider_w = max(0, int(self.divider_width_var.get().strip()))
        except ValueError:
            divider_w = 2

        divider_color = self.divider_color_var.get().strip() or "#404040"

        self._viewer.start_or_update(
            display=display,
            rows=preset.rows,
            cols=preset.cols,
            slots=bindings,
            divider_width=divider_w,
            divider_color=divider_color,
            topmost=bool(self.topmost_var.get()),
            prevent_sleep=bool(self.prevent_sleep_var.get()),
            swap_on_video_end=bool(self.swap_on_video_end_var.get()),
        )
        self.stop_btn.configure(state="normal")

    def stop_output(self) -> None:
        """디스플레이 출력을 중지하고 절전 방지 상태를 원상복구합니다."""
        self._viewer.stop()

    def _on_viewer_closed(self) -> None:
        self.stop_btn.configure(state="disabled")
        self._set_status("출력이 중지되었습니다. (절전 설정 원복 완료)")

    def _set_status(self, message: str) -> None:
        self.status_var.set(message)

    def _on_app_close(self) -> None:
        """컨트롤러 종료 시 디스플레이 뷰어, WebView2 팝업, 해상도·절전 설정을 확실히 정리합니다."""
        try:
            for popup in list(self._login_popups):
                popup.close()
            self._login_popups.clear()
            self._viewer.stop()
        finally:
            restore_system_sleep()
            restore_all_display_modes()
            self.root.destroy()


def run_app() -> None:
    """컨트롤러 GUI 메인 루프를 실행합니다."""
    root = tk.Tk()
    try:
        SplitScreenControllerApp(root)
        root.mainloop()
    finally:
        # 예외나 비정상 종료 시에도 절전 설정 및 임시 변경 해상도 원상복구 보장
        restore_system_sleep()
        restore_all_display_modes()
