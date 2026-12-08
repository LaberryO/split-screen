"""세로 중앙 2분할 및 좌/우 독립 비율(Aspect Ratio)·크롭(Crop) 계산 모듈.

Windows 디스플레이 해상도를 변경하지 않은 상태에서, 사이니지 전체 캔버스를
Left / Right 두 영역으로 나누고 각 영역이 완전히 독립적인 비율과 크롭 설정을
가지도록 정확한 픽셀 사각형(rcSource, rcDestination)을 산출합니다.
"""

from __future__ import annotations

from dataclasses import dataclass

# 지원 비율 프리셋 목록 (UI 표시 키 -> (가로비, 세로비) 또는 None)
ASPECT_PRESETS: dict[str, tuple[float, float] | None] = {
    "원본 비율 유지 (Source)": None,
    "16:9": (16.0, 9.0),
    "16:10": (16.0, 10.0),
    "4:3": (4.0, 3.0),
    "9:16 (세로)": (9.0, 16.0),
    "1:1": (1.0, 1.0),
    "영역 꽉 채우기 (Fill)": None,
    "사용자 지정 (Custom)": None,
}

PRESET_SOURCE = "원본 비율 유지 (Source)"
PRESET_FILL = "영역 꽉 채우기 (Fill)"
PRESET_CUSTOM = "사용자 지정 (Custom)"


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
    """Left 또는 Right 개별 패널의 독립 비율 및 제목 표시줄 크롭 설정."""

    aspect_preset: str = PRESET_SOURCE  # ASPECT_PRESETS 키 중 하나
    custom_ratio_w: float = 16.0  # 사용자 지정 비율 가로 값
    custom_ratio_h: float = 9.0  # 사용자 지정 비율 세로 값
    client_area_only: bool = True  # True 시 OS 기본 제목 표시줄/외곽 테두리 자동 제외
    crop_top: int = 0  # 상단 추가 크롭(px) - 브라우저 탭바/주소창 등 제거용
    crop_bottom: int = 0  # 하단 추가 크롭(px)
    crop_left: int = 0  # 좌측 추가 크롭(px)
    crop_right: int = 0  # 우측 추가 크롭(px)


@dataclass(frozen=True)
class SplitLayoutConfig:
    """사이니지 전체 캔버스의 세로 분할 및 중앙선 설정."""

    canvas_width: int  # 사이니지 물리 가로 해상도 (px)
    canvas_height: int  # 사이니지 물리 세로 해상도 (px)
    split_ratio: float = 0.5  # 세로 분할 위치 (0.5 = 정중앙 Left 50% / Right 50%)
    divider_width: int = 2  # 세로 중앙선 두께 (px, 0이면 표시 안 함)


def compute_split_slots(
    config: SplitLayoutConfig,
) -> tuple[Rect, Rect, Rect | None]:
    """전체 캔버스를 세로 중앙선 기준으로 Left 슬롯, Right 슬롯, 중앙선 영역으로 분할합니다."""
    width = max(2, int(config.canvas_width))
    height = max(1, int(config.canvas_height))

    # 분할 비율을 안전한 범위(10% ~ 90%)로 제한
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
) -> Rect:
    """원본 창 크기에서 상/하/좌/우 크롭(px)을 안전하게 적용한 rcSource 사각형을 반환합니다.

    사용자가 과도한 크롭 값을 입력하더라도 최소 1x1 픽셀의 유효한 영역을 유지하여
    DwmUpdateThumbnailProperties 호출 실패를 방지합니다.
    """
    src_w = max(1, int(source_width))
    src_h = max(1, int(source_height))

    crop_l = max(0, int(slot_config.crop_left))
    crop_t = max(0, int(slot_config.crop_top))
    crop_r = max(0, int(slot_config.crop_right))
    crop_b = max(0, int(slot_config.crop_bottom))

    # 좌우 크롭 합이 원본 폭 이상이면 안전 범위로 축소
    if crop_l + crop_r >= src_w:
        crop_l = min(crop_l, src_w - 1)
        crop_r = max(0, src_w - 1 - crop_l)

    # 상하 크롭 합이 원본 높이 이상이면 안전 범위로 축소
    if crop_t + crop_b >= src_h:
        crop_t = min(crop_t, src_h - 1)
        crop_b = max(0, src_h - 1 - crop_t)

    return Rect(
        left=crop_l,
        top=crop_t,
        right=src_w - crop_r,
        bottom=src_h - crop_b,
    )


def resolve_target_aspect_ratio(
    slot_config: SlotConfig,
    cropped_source_rect: Rect,
) -> float | None:
    """슬롯 설정으로부터 목표 가로/세로 비율(float)을 계산합니다.

    '영역 꽉 채우기 (Fill)' 모드일 때는 None을 반환합니다.
    """
    preset = slot_config.aspect_preset

    if preset == PRESET_FILL:
        return None

    if preset == PRESET_CUSTOM:
        w = float(slot_config.custom_ratio_w)
        h = float(slot_config.custom_ratio_h)
        if w > 0 and h > 0:
            return w / h
        # 잘못된 커스텀 값 입력 시 원본 비율로 안전 폴백
        return max(1, cropped_source_rect.width) / max(1, cropped_source_rect.height)

    fixed_pair = ASPECT_PRESETS.get(preset)
    if fixed_pair is not None:
        return fixed_pair[0] / fixed_pair[1]

    # 기본값(PRESET_SOURCE): 크롭된 원본 창의 실제 비율 유지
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
        # Fill 모드: 슬롯 전체를 꽉 채움
        return slot_rect

    slot_ratio = slot_w / slot_h

    if target_ratio >= slot_ratio:
        # 가로 기준 맞춤 (상하 레터박스)
        dest_w = slot_w
        dest_h = max(1, int(round(slot_w / target_ratio)))
    else:
        # 세로 기준 맞춤 (좌우 필러박스)
        dest_h = slot_h
        dest_w = max(1, int(round(slot_h * target_ratio)))

    # 반올림 오차로 슬롯을 넘지 않도록 클램핑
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
