"""다중 분할(1/2/3/4/6분할 격자) 및 슬롯별 독립 비율(Aspect Ratio)·크롭(Crop) 계산 모듈.

Windows 디스플레이 해상도를 변경하지 않은 상태에서, 사이니지 전체 캔버스를
선택된 레이아웃(행 x 열)으로 분할하고 각 슬롯이 완전히 독립적인 비율과 크롭 설정을
가지도록 정확한 픽셀 사각형(rcSource, rcDestination)을 산출합니다.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 레이아웃 드롭다운 프리셋 정의
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LayoutPreset:
    """컨트롤러 드롭다운에서 선택할 화면 분할 레이아웃 프리셋."""

    label: str  # 드롭다운 표시 이름
    rows: int  # 세로(행) 분할 수
    cols: int  # 가로(열) 분할 수
    slot_names: tuple[str, ...]  # 각 슬롯의 직관적인 탭 표시 이름

    @property
    def slot_count(self) -> int:
        return self.rows * self.cols


LAYOUT_PRESETS: tuple[LayoutPreset, ...] = (
    LayoutPreset(
        label="1분할 (전체화면)",
        rows=1,
        cols=1,
        slot_names=("1. 전체",),
    ),
    LayoutPreset(
        label="2분할 - 좌/우 (Half)",
        rows=1,
        cols=2,
        slot_names=("1. 좌 (Left)", "2. 우 (Right)"),
    ),
    LayoutPreset(
        label="2분할 - 상/하 (Half)",
        rows=2,
        cols=1,
        slot_names=("1. 상 (Top)", "2. 하 (Bottom)"),
    ),
    LayoutPreset(
        label="3분할 - 좌/중/우",
        rows=1,
        cols=3,
        slot_names=("1. 좌 (1/3)", "2. 중 (2/3)", "3. 우 (3/3)"),
    ),
    LayoutPreset(
        label="4분할 - 격자 (2x2 Grid)",
        rows=2,
        cols=2,
        slot_names=("1. 좌상", "2. 우상", "3. 좌하", "4. 우하"),
    ),
    LayoutPreset(
        label="6분할 - 격자 (2x3 Grid)",
        rows=2,
        cols=3,
        slot_names=("1. 상좌", "2. 상중", "3. 상우", "4. 하좌", "5. 하중", "6. 하우"),
    ),
)

DEFAULT_LAYOUT_LABEL = "2분할 - 좌/우 (Half)"
LAYOUT_PRESET_BY_LABEL: dict[str, LayoutPreset] = {
    preset.label: preset for preset in LAYOUT_PRESETS
}


# ---------------------------------------------------------------------------
# 독립 비율(Aspect Ratio) 프리셋 정의
# ---------------------------------------------------------------------------
PRESET_SOURCE = "원본 비율 유지 (Source)"
PRESET_COVER = "비율 유지 채우기 (Cover)"
PRESET_STRETCH = "강제 늘리기 (Stretch)"
PRESET_FILL = PRESET_STRETCH  # 하위 호환 별칭
PRESET_CUSTOM = "사용자 지정 (Custom)"

ASPECT_PRESETS: dict[str, tuple[float, float] | None] = {
    PRESET_SOURCE: None,
    PRESET_COVER: None,
    "16:9": (16.0, 9.0),
    "16:10": (16.0, 10.0),
    "4:3": (4.0, 3.0),
    "9:16 (세로)": (9.0, 16.0),
    "1:1": (1.0, 1.0),
    PRESET_STRETCH: None,
    PRESET_CUSTOM: None,
}

# 크롭(Crop) 단위 상수
CROP_UNIT_DPI_PX = "DPI 보정 px"  # 96 DPI 기준 논리 픽셀 -> 대상 창 DPI 배율 자동 적용
CROP_UNIT_PERCENT = "비율 (%)"  # 원본 창 너비/높이 대비 퍼센트(%)
CROP_UNITS: tuple[str, ...] = (CROP_UNIT_DPI_PX, CROP_UNIT_PERCENT)

# 슬롯 소스 유형 상수 (외부 창 DWM 미러링 / 내장 웹 브라우저 / 로컬 동영상)
SOURCE_TYPE_WINDOW = "외부 창 (DWM)"
SOURCE_TYPE_WEB = "웹 URL (내장 브라우저)"
SOURCE_TYPE_VIDEO = "로컬 동영상 (MP4)"
SOURCE_TYPES: tuple[str, ...] = (
    SOURCE_TYPE_WINDOW,
    SOURCE_TYPE_WEB,
    SOURCE_TYPE_VIDEO,
)

# 로컬 동영상 화면 맞춤(CSS object-fit / 자동 전체화면) 상수
VIDEO_FIT_CONTAIN = "비율 유지 맞춤 (Contain)"
VIDEO_FIT_COVER = "비율 유지 채우기 (Cover)"
VIDEO_FIT_FILL = "강제 늘리기 (Fill)"
VIDEO_FIT_AUTO_FULLSCREEN = "자동 (세로:원본 / 가로:전체화면)"
VIDEO_FIT_MODES: dict[str, str] = {
    VIDEO_FIT_CONTAIN: "contain",
    VIDEO_FIT_COVER: "cover",
    VIDEO_FIT_FILL: "fill",
    VIDEO_FIT_AUTO_FULLSCREEN: "auto_fullscreen",
}


# ---------------------------------------------------------------------------
# 데이터 모델
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Rect:
    """픽셀 단위 사각형 영역 (left, top 포함 / right, bottom 미포함)."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)


@dataclass(frozen=True)
class SlotConfig:
    """개별 분할 패널의 소스 유형(외부 창/웹 URL), 독립 비율 및 크롭 설정."""

    aspect_preset: str = PRESET_SOURCE  # ASPECT_PRESETS 키 중 하나
    custom_ratio_w: float = 16.0  # 사용자 지정 비율 가로 값
    custom_ratio_h: float = 9.0  # 사용자 지정 비율 세로 값
    client_area_only: bool = True  # True 시 OS 기본 제목 표시줄/외곽 테두리 자동 제외
    crop_unit: str = CROP_UNIT_DPI_PX  # 크롭 단위 ('DPI 보정 px' 또는 '비율 (%)')
    crop_top: float = 0.0  # 상단 추가 크롭 (단위에 따라 논리 px 또는 %)
    crop_bottom: float = 0.0  # 하단 추가 크롭
    crop_left: float = 0.0  # 좌측 추가 크롭
    crop_right: float = 0.0  # 우측 추가 크롭
    source_type: str = SOURCE_TYPE_WINDOW  # 슬롯 소스 유형 (외부 창 / 웹 URL / 로컬 동영상)
    web_url: str = ""  # 웹 URL 소스 선택 시 표시할 주소
    web_zoom: float = 1.0  # 웹 URL 배율 (0.25 ~ 4.0, 기본 1.0 = 100%)
    web_refresh_sec: int = 0  # 웹 자동 새로고침 주기(초, 0이면 사용 안 함)
    video_path: str = ""  # 단일 로컬 동영상 경로 (하위 호환용)
    video_paths: tuple[str, ...] = ()  # 로컬 동영상 재생목록 경로 튜플 (MP4/WebM 등)
    video_loop: bool = True  # 로컬 동영상 전체 반복 재생 여부
    video_muted: bool = True  # 로컬 동영상 음소거 여부 (자동 재생 보장)
    video_fit: str = VIDEO_FIT_CONTAIN  # 로컬 동영상 화면 맞춤 모드 (Contain/Cover/Fill)


@dataclass(frozen=True)
class GridLayoutConfig:
    """사이니지 전체 캔버스의 다중 격자(행 x 열) 분할 및 구분선 설정."""

    canvas_width: int  # 사이니지 물리 가로 해상도 (px)
    canvas_height: int  # 사이니지 물리 세로 해상도 (px)
    rows: int = 1  # 행 수 (1 이상)
    cols: int = 2  # 열 수 (1 이상)
    divider_width: int = 2  # 구분선 두께 (px, 0이면 표시 안 함)


@dataclass(frozen=True)
class SplitLayoutConfig:
    """세로 2분할 전용 설정 (하위 호환용)."""

    canvas_width: int
    canvas_height: int
    split_ratio: float = 0.5
    divider_width: int = 2


# ---------------------------------------------------------------------------
# 분할 좌표 계산 함수
# ---------------------------------------------------------------------------
def _partition_axis(
    total_length: int,
    count: int,
    divider_width: int,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """단일 축(가로 또는 세로)을 count개 구간과 (count - 1)개 구분선으로 균등 분할합니다.

    반환값:
        (segments, dividers)
        - segments: 각 슬롯의 (start, end) 튜플 리스트
        - dividers: 각 구분선의 (start, end) 튜플 리스트
    """
    n = max(1, int(count))
    total = max(n, int(total_length))

    # 구분선이 전체 길이를 초과하지 않도록 안전 클램핑
    max_div = max(0, (total - n) // (n - 1)) if n > 1 else 0
    div_w = max(0, min(int(divider_width), max_div))

    usable = total - div_w * (n - 1)
    base_size = usable // n
    remainder = usable % n

    segments: list[tuple[int, int]] = []
    dividers: list[tuple[int, int]] = []
    cursor = 0

    for idx in range(n):
        # 남는 픽셀은 앞쪽 슬롯에 1px씩 분배하여 마지막 끝점이 total과 정확히 일치하게 함
        seg_len = base_size + (1 if idx < remainder else 0)
        segments.append((cursor, cursor + seg_len))
        cursor += seg_len

        if idx < n - 1:
            if div_w > 0:
                dividers.append((cursor, cursor + div_w))
            cursor += div_w

    return segments, dividers


def compute_grid_slots(
    config: GridLayoutConfig,
) -> tuple[list[Rect], list[Rect]]:
    """전체 캔버스를 rows x cols 격자 슬롯과 구분선 사각형 리스트로 분할합니다.

    슬롯 순서는 좌->우, 상->하(행 우선: row-major)입니다.
    """
    rows = max(1, int(config.rows))
    cols = max(1, int(config.cols))
    width = max(cols, int(config.canvas_width))
    height = max(rows, int(config.canvas_height))

    col_segments, col_dividers = _partition_axis(width, cols, config.divider_width)
    row_segments, row_dividers = _partition_axis(height, rows, config.divider_width)

    slots: list[Rect] = []
    for top, bottom in row_segments:
        for left, right in col_segments:
            slots.append(Rect(left=left, top=top, right=right, bottom=bottom))

    dividers: list[Rect] = []
    # 세로 구분선 (전체 높이 관통)
    for d_left, d_right in col_dividers:
        dividers.append(Rect(left=d_left, top=0, right=d_right, bottom=height))
    # 가로 구분선 (전체 너비 관통)
    for d_top, d_bottom in row_dividers:
        dividers.append(Rect(left=0, top=d_top, right=width, bottom=d_bottom))

    return slots, dividers


def compute_split_slots(
    config: SplitLayoutConfig,
) -> tuple[Rect, Rect, Rect | None]:
    """전체 캔버스를 세로 중앙선 기준으로 Left 슬롯, Right 슬롯, 중앙선 영역으로 분할합니다."""
    width = max(2, int(config.canvas_width))
    height = max(1, int(config.canvas_height))

    ratio = min(0.9, max(0.1, float(config.split_ratio)))
    divider_w = max(0, min(int(config.divider_width), width - 2))

    usable_w = width - divider_w
    left_w = max(1, int(round(usable_w * ratio)))
    left_w = min(left_w, usable_w - 1)

    left_slot = Rect(left=0, top=0, right=left_w, bottom=height)
    divider_rect = (
        Rect(left=left_w, top=0, right=left_w + divider_w, bottom=height)
        if divider_w > 0
        else None
    )
    right_slot = Rect(left=left_w + divider_w, top=0, right=width, bottom=height)
    return left_slot, right_slot, divider_rect


def compute_source_crop_rect(
    source_width: int,
    source_height: int,
    slot_config: SlotConfig,
    dpi_scale: float = 1.0,
) -> Rect:
    """원본 창 크기에서 상/하/좌/우 크롭을 안전하게 적용한 rcSource 사각형을 반환합니다.

    크롭 단위에 따라 다음 방식으로 물리 픽셀 크롭량을 계산합니다:
    - 비율 (%): 원본 창 너비/높이에 비례해 잘라 해상도 변화에 무관하게 일정 비율 유지
    - DPI 보정 px: 96 DPI 논리 픽셀에 대상 창의 DPI 배율(dpi_scale)을 자동 곱해
      100%/125%/150%/200% 등 배율이 달라도 UI(Chrome 탭바 등)와 동일한 위치에서 크롭

    과도한 크롭 값이 입력되더라도 최소 1x1 픽셀의 유효 영역을 유지해 DWM 오류를 방지합니다.
    """
    src_w = max(1, int(source_width))
    src_h = max(1, int(source_height))

    raw_l = max(0.0, float(slot_config.crop_left))
    raw_t = max(0.0, float(slot_config.crop_top))
    raw_r = max(0.0, float(slot_config.crop_right))
    raw_b = max(0.0, float(slot_config.crop_bottom))

    if slot_config.crop_unit == CROP_UNIT_PERCENT:
        crop_l = int(round(src_w * (raw_l / 100.0)))
        crop_r = int(round(src_w * (raw_r / 100.0)))
        crop_t = int(round(src_h * (raw_t / 100.0)))
        crop_b = int(round(src_h * (raw_b / 100.0)))
    else:
        scale = max(0.25, float(dpi_scale))
        crop_l = int(round(raw_l * scale))
        crop_r = int(round(raw_r * scale))
        crop_t = int(round(raw_t * scale))
        crop_b = int(round(raw_b * scale))

    if crop_l + crop_r >= src_w:
        crop_l = min(crop_l, src_w - 1)
        crop_r = max(0, src_w - 1 - crop_l)

    if crop_t + crop_b >= src_h:
        crop_t = min(crop_t, src_h - 1)
        crop_b = max(0, src_h - 1 - crop_t)

    return Rect(
        left=crop_l,
        top=crop_t,
        right=src_w - crop_r,
        bottom=src_h - crop_b,
    )


def compute_cover_source_rect(
    cropped_source_rect: Rect,
    slot_rect: Rect,
) -> Rect:
    """Cover 모드(CSS object-fit: cover)용 rcSource 영역을 계산합니다.

    원본 비율을 100% 유지하면서 슬롯을 여백 없이 채우기 위해,
    슬롯 비율과 차이 나는 좌우(또는 상하) 가장자리만 중앙 기준으로 균등 크롭합니다.
    """
    src_w = cropped_source_rect.width
    src_h = cropped_source_rect.height
    slot_w = slot_rect.width
    slot_h = slot_rect.height
    if src_w <= 0 or src_h <= 0 or slot_w <= 0 or slot_h <= 0:
        return cropped_source_rect

    src_ratio = src_w / src_h
    slot_ratio = slot_w / slot_h

    if src_ratio > slot_ratio:
        # 원본이 슬롯보다 가로로 더 넓음 -> 세로 유지, 좌우 가장자리 균등 크롭
        target_w = max(1, min(src_w, int(round(src_h * slot_ratio))))
        trim_x = (src_w - target_w) // 2
        return Rect(
            left=cropped_source_rect.left + trim_x,
            top=cropped_source_rect.top,
            right=cropped_source_rect.left + trim_x + target_w,
            bottom=cropped_source_rect.bottom,
        )

    if src_ratio < slot_ratio:
        # 원본이 슬롯보다 세로로 더 길음 -> 가로 유지, 상하 가장자리 균등 크롭
        target_h = max(1, min(src_h, int(round(src_w / slot_ratio))))
        trim_y = (src_h - target_h) // 2
        return Rect(
            left=cropped_source_rect.left,
            top=cropped_source_rect.top + trim_y,
            right=cropped_source_rect.right,
            bottom=cropped_source_rect.top + trim_y + target_h,
        )

    return cropped_source_rect


def resolve_target_aspect_ratio(
    slot_config: SlotConfig,
    cropped_source_rect: Rect,
) -> float | None:
    """슬롯 설정으로부터 목표 가로/세로 비율(float)을 계산합니다.

    '비율 유지 채우기 (Cover)' 및 '강제 늘리기 (Stretch)' 모드에서는
    슬롯 전체를 채우므로 None을 반환합니다.
    """
    preset = slot_config.aspect_preset

    if preset in (PRESET_COVER, PRESET_STRETCH):
        return None

    if preset == PRESET_CUSTOM:
        w = float(slot_config.custom_ratio_w)
        h = float(slot_config.custom_ratio_h)
        if w > 0 and h > 0:
            return w / h
        return max(1, cropped_source_rect.width) / max(1, cropped_source_rect.height)

    fixed_pair = ASPECT_PRESETS.get(preset)
    if fixed_pair is not None:
        return fixed_pair[0] / fixed_pair[1]

    return max(1, cropped_source_rect.width) / max(1, cropped_source_rect.height)


def compute_destination_rect(
    slot_rect: Rect,
    cropped_source_rect: Rect,
    slot_config: SlotConfig,
) -> Rect:
    """할당된 슬롯 영역 내부에서 독립 목표 비율에 맞게 중앙 정렬된 rcDestination을 산출합니다.

    목표 비율이 슬롯보다 가로로 길면 상하 여백(레터박스),
    세로로 길면 좌우 여백(필러박스)이 생기도록 최대 크기로 맞춤(Fit)합니다.
    """
    slot_w = slot_rect.width
    slot_h = slot_rect.height
    if slot_w <= 0 or slot_h <= 0:
        return slot_rect

    target_ratio = resolve_target_aspect_ratio(slot_config, cropped_source_rect)
    if target_ratio is None:
        return slot_rect

    slot_ratio = slot_w / slot_h

    if target_ratio >= slot_ratio:
        dest_w = slot_w
        dest_h = max(1, int(round(slot_w / target_ratio)))
    else:
        dest_h = slot_h
        dest_w = max(1, int(round(slot_h * target_ratio)))

    dest_w = min(dest_w, slot_w)
    dest_h = min(dest_h, slot_h)

    offset_x = slot_rect.left + (slot_w - dest_w) // 2
    offset_y = slot_rect.top + (slot_h - dest_h) // 2

    return Rect(
        left=offset_x,
        top=offset_y,
        right=offset_x + dest_w,
        bottom=offset_y + dest_h,
    )
