"""세로 2분할 및 좌/우 독립 비율·크롭 계산 로직 단위 테스트."""

from __future__ import annotations

import ctypes
import unittest

from split_screen.layout import (
    PRESET_CUSTOM,
    PRESET_FILL,
    PRESET_SOURCE,
    Rect,
    SlotConfig,
    SplitLayoutConfig,
    compute_destination_rect,
    compute_source_crop_rect,
    compute_split_slots,
)
from split_screen.viewer import DWM_THUMBNAIL_PROPERTIES


class TestSplitLayout(unittest.TestCase):
    """세로 중앙 분할 및 독립 비율 계산의 정확성과 경계 조건을 검증합니다."""

    def test_4k_vertical_middle_split_with_divider(self) -> None:
        """4K(3840x2160) 화면을 2px 중앙선으로 50:50 분할했을 때 좌/우 슬롯 크기를 확인합니다."""
        cfg = SplitLayoutConfig(
            canvas_width=3840,
            canvas_height=2160,
            split_ratio=0.5,
            divider_width=2,
        )
        left, right, divider = compute_split_slots(cfg)

        self.assertEqual(left, Rect(0, 0, 1919, 2160))
        self.assertEqual(divider, Rect(1919, 0, 1921, 2160))
        self.assertEqual(right, Rect(1921, 0, 3840, 2160))
        self.assertEqual(left.width, right.width)

    def test_fhd_split_without_divider(self) -> None:
        """중앙선 두께가 0일 때 좌/우가 정확히 960px씩 분할되는지 확인합니다."""
        cfg = SplitLayoutConfig(
            canvas_width=1920,
            canvas_height=1080,
            split_ratio=0.5,
            divider_width=0,
        )
        left, right, divider = compute_split_slots(cfg)

        self.assertIsNone(divider)
        self.assertEqual(left, Rect(0, 0, 960, 1080))
        self.assertEqual(right, Rect(960, 0, 1920, 1080))

    def test_independent_aspect_ratios_left_and_right(self) -> None:
        """Left(16:9)와 Right(9:16)가 서로 독립적인 비율로 중앙 정렬되는지 확인합니다."""
        left_slot = Rect(0, 0, 1920, 2160)
        right_slot = Rect(1920, 0, 3840, 2160)
        dummy_src = Rect(0, 0, 1280, 720)

        # Left: 16:9 -> 가로 1920 기준, 세로 1080, 상하 레터박스 (540px씩)
        left_dest = compute_destination_rect(
            left_slot,
            dummy_src,
            SlotConfig(aspect_preset="16:9"),
        )
        self.assertEqual(left_dest, Rect(0, 540, 1920, 1620))

        # Right: 9:16 -> 세로 2160 기준, 가로 1215, 좌우 필러박스
        right_dest = compute_destination_rect(
            right_slot,
            dummy_src,
            SlotConfig(aspect_preset="9:16 (세로)"),
        )
        self.assertEqual(right_dest.height, 2160)
        self.assertEqual(right_dest.width, 1215)
        self.assertGreater(right_dest.left, right_slot.left)
        self.assertLess(right_dest.right, right_slot.right)

    def test_fill_and_custom_ratio(self) -> None:
        """Fill 모드와 사용자 지정(Custom 1:1) 비율 계산을 확인합니다."""
        slot = Rect(100, 0, 1100, 1000)  # 1000x1000 정사각형 슬롯
        src = Rect(0, 0, 1600, 900)

        fill_dest = compute_destination_rect(slot, src, SlotConfig(aspect_preset=PRESET_FILL))
        self.assertEqual(fill_dest, slot)

        custom_dest = compute_destination_rect(
            slot,
            src,
            SlotConfig(aspect_preset=PRESET_CUSTOM, custom_ratio_w=2.0, custom_ratio_h=1.0),
        )
        self.assertEqual(custom_dest, Rect(100, 250, 1100, 750))

    def test_source_crop_clamping_prevents_invalid_rect(self) -> None:
        """과도한 크롭 값이 입력되어도 최소 1x1 유효 영역이 보장되는지 확인합니다."""
        cropped = compute_source_crop_rect(
            source_width=800,
            source_height=600,
            slot_config=SlotConfig(
                aspect_preset=PRESET_SOURCE,
                crop_top=500,
                crop_bottom=500,
                crop_left=900,
                crop_right=100,
            ),
        )
        self.assertGreaterEqual(cropped.width, 1)
        self.assertGreaterEqual(cropped.height, 1)
        self.assertLessEqual(cropped.right, 800)
        self.assertLessEqual(cropped.bottom, 600)

    def test_dwm_thumbnail_properties_pack_size(self) -> None:
        """dwmapi.h 1바이트 패킹(_pack_ = 1) 기준 구조체 크기(45바이트)를 검증합니다."""
        self.assertEqual(ctypes.sizeof(DWM_THUMBNAIL_PROPERTIES), 45)


if __name__ == "__main__":
    unittest.main()
