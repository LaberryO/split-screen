"""다중 격자 분할(1/2/3/4/6분할), 독립 비율·크롭 및 절전 복구 단위 테스트."""

from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from split_screen.display import DEVMODEW
from split_screen.layout import (
    CROP_UNIT_DPI_PX,
    CROP_UNIT_PERCENT,
    GridLayoutConfig,
    LAYOUT_PRESETS,
    PRESET_COVER,
    PRESET_CUSTOM,
    PRESET_FILL,
    PRESET_SOURCE,
    Rect,
    SlotConfig,
    SplitLayoutConfig,
    compute_cover_source_rect,
    compute_destination_rect,
    compute_grid_slots,
    compute_source_crop_rect,
    compute_split_slots,
)
from split_screen.viewer import DWM_THUMBNAIL_PROPERTIES
from split_screen.webview import (
    build_local_video_player_url,
    normalize_web_url,
    parse_video_hash,
)
from split_screen.windows import prevent_system_sleep, restore_system_sleep


class TestSplitLayout(unittest.TestCase):
    """다중 격자 분할 및 독립 비율 계산의 정확성과 경계 조건을 검증합니다."""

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

    def test_grid_2x2_four_way_split(self) -> None:
        """4분할(2x2 격자)에서 4개 슬롯과 가로·세로 구분선 2개가 정확히 계산되는지 확인합니다."""
        cfg = GridLayoutConfig(
            canvas_width=3840,
            canvas_height=2160,
            rows=2,
            cols=2,
            divider_width=2,
        )
        slots, dividers = compute_grid_slots(cfg)

        self.assertEqual(len(slots), 4)
        self.assertEqual(len(dividers), 2)
        # 좌상 / 우상 / 좌하 / 우하 좌표 검증
        self.assertEqual(slots[0], Rect(0, 0, 1919, 1079))
        self.assertEqual(slots[1], Rect(1921, 0, 3840, 1079))
        self.assertEqual(slots[2], Rect(0, 1081, 1919, 2160))
        self.assertEqual(slots[3], Rect(1921, 1081, 3840, 2160))
        # 세로선 + 가로선 검증
        self.assertEqual(dividers[0], Rect(1919, 0, 1921, 2160))
        self.assertEqual(dividers[1], Rect(0, 1079, 3840, 1081))

    def test_grid_1x3_and_2x3_presets(self) -> None:
        """3분할(1x3) 및 6분할(2x3) 프리셋의 슬롯 개수와 전체 커버리지를 확인합니다."""
        for preset in LAYOUT_PRESETS:
            cfg = GridLayoutConfig(
                canvas_width=1920,
                canvas_height=1080,
                rows=preset.rows,
                cols=preset.cols,
                divider_width=2,
            )
            slots, dividers = compute_grid_slots(cfg)
            self.assertEqual(len(slots), preset.slot_count)
            self.assertEqual(len(preset.slot_names), preset.slot_count)
            self.assertEqual(len(dividers), (preset.cols - 1) + (preset.rows - 1))
            # 첫 슬롯은 (0, 0)에서 시작, 마지막 슬롯은 (1920, 1080)에서 끝나야 함
            self.assertEqual((slots[0].left, slots[0].top), (0, 0))
            self.assertEqual((slots[-1].right, slots[-1].bottom), (1920, 1080))

    def test_independent_aspect_ratios_left_and_right(self) -> None:
        """Left(16:9)와 Right(9:16)가 서로 독립적인 비율로 중앙 정렬되는지 확인합니다."""
        left_slot = Rect(0, 0, 1920, 2160)
        right_slot = Rect(1920, 0, 3840, 2160)
        dummy_src = Rect(0, 0, 1280, 720)

        left_dest = compute_destination_rect(
            left_slot,
            dummy_src,
            SlotConfig(aspect_preset="16:9"),
        )
        self.assertEqual(left_dest, Rect(0, 540, 1920, 1620))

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
        """Fill 모드와 사용자 지정(Custom 2:1) 비율 계산을 확인합니다."""
        slot = Rect(100, 0, 1100, 1000)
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
                crop_unit=CROP_UNIT_DPI_PX,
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

    def test_source_crop_dpi_scaled_px(self) -> None:
        """DPI 보정 px 모드에서 배율(100%/150%/200%)에 따라 물리 크롭 픽셀이 정확히 비례하는지 확인합니다."""
        cfg = SlotConfig(crop_unit=CROP_UNIT_DPI_PX, crop_top=88)

        rect_100 = compute_source_crop_rect(1920, 1080, cfg, dpi_scale=1.0)
        rect_150 = compute_source_crop_rect(2880, 1620, cfg, dpi_scale=1.5)
        rect_200 = compute_source_crop_rect(3840, 2160, cfg, dpi_scale=2.0)

        self.assertEqual(rect_100.top, 88)
        self.assertEqual(rect_150.top, 132)
        self.assertEqual(rect_200.top, 176)

    def test_source_crop_percent_is_resolution_independent(self) -> None:
        """비율(%) 모드에서 해상도가 달라져도 동일한 비율 영역이 잘리는지 확인합니다."""
        cfg = SlotConfig(
            crop_unit=CROP_UNIT_PERCENT,
            crop_top=10.0,
            crop_bottom=10.0,
            crop_left=5.0,
            crop_right=5.0,
        )

        fhd = compute_source_crop_rect(1920, 1080, cfg)
        uhd = compute_source_crop_rect(3840, 2160, cfg)

        self.assertEqual(fhd, Rect(96, 108, 1824, 972))
        self.assertEqual(uhd, Rect(192, 216, 3648, 1944))

    def test_cover_mode_preserves_aspect_without_stretch(self) -> None:
        """Cover 모드에서 16:9 원본을 세로형 슬롯(8:9)에 넣을 때 좌우만 균등 크롭되고 뭉개지지 않는지 확인합니다."""
        src = Rect(0, 0, 1920, 1080)  # 16:9
        half_slot = Rect(0, 0, 960, 1080)  # 8:9

        cover_src = compute_cover_source_rect(src, half_slot)
        dest = compute_destination_rect(
            half_slot,
            cover_src,
            SlotConfig(aspect_preset=PRESET_COVER),
        )

        # 세로는 1080 유지, 가로는 960으로 좌우 각 480px씩 균등 크롭 -> 원본 비율과 슬롯 비율 완벽 일치
        self.assertEqual(cover_src, Rect(480, 0, 1440, 1080))
        self.assertEqual(dest, half_slot)

    def test_dwm_thumbnail_properties_pack_size(self) -> None:
        """dwmapi.h 1바이트 패킹(_pack_ = 1) 기준 구조체 크기(45바이트)를 검증합니다."""
        self.assertEqual(ctypes.sizeof(DWM_THUMBNAIL_PROPERTIES), 45)

    def test_devmodew_struct_size(self) -> None:
        """Windows SDK wingdi.h 기준 DEVMODEW 구조체 크기(220바이트)를 검증합니다."""
        self.assertEqual(ctypes.sizeof(DEVMODEW), 220)

    def test_sleep_prevention_and_restore_roundtrip(self) -> None:
        """절전 방지 활성화 및 원상복구가 오류 없이 동작하고 중복 복구도 안전한지 확인합니다."""
        try:
            self.assertTrue(prevent_system_sleep())
            self.assertTrue(restore_system_sleep())
            # 중복 복구 호출도 예외 없이 True를 반환해야 함
            self.assertTrue(restore_system_sleep())
        finally:
            restore_system_sleep()

    def test_normalize_web_url(self) -> None:
        """사용자 입력 URL의 스킴 자동 보정(http/https/빈 문자열)을 검증합니다."""
        self.assertEqual(normalize_web_url(""), "")
        self.assertEqual(normalize_web_url("  "), "")
        self.assertEqual(normalize_web_url("example.com/dash"), "https://example.com/dash")
        self.assertEqual(normalize_web_url("https://grafana.local"), "https://grafana.local")
        self.assertEqual(normalize_web_url("localhost:3000"), "http://localhost:3000")
        self.assertEqual(normalize_web_url("192.168.0.10:8080"), "http://192.168.0.10:8080")

    def test_build_local_video_player_url(self) -> None:
        """로컬 MP4 단일 파일 및 다중 재생목록의 HTML 플레이어 생성 결과를 검증합니다."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            mp4_1 = tmp_dir / "01_intro.mp4"
            mp4_2 = tmp_dir / "02_promo 영상.mp4"
            mp4_1.write_bytes(b"")
            mp4_2.write_bytes(b"")
            fake_profile = tmp_dir / "webview2_profile"

            with patch(
                "split_screen.webview.get_default_user_data_folder",
                return_value=fake_profile,
            ):
                # 1. 단일 파일: loop 속성 포함, controls 미포함
                uri_single = build_local_video_player_url(
                    str(mp4_1),
                    loop=True,
                    muted=True,
                    object_fit="cover",
                )
                self.assertTrue(uri_single.startswith("file:///"))
                # 존재하지 않는 경로는 빈 문자열 반환
                self.assertEqual(build_local_video_player_url(str(tmp_dir / "none.mp4")), "")

                # 2. 다중 재생목록: 순서대로 playlist 배열에 들어가고 단일 loop 속성은 제외
                uri_multi = build_local_video_player_url(
                    [str(mp4_1), str(mp4_2)],
                    loop=True,
                    muted=True,
                    object_fit="contain",
                )
                self.assertTrue(uri_multi.startswith("file:///"))
                self.assertNotEqual(uri_single, uri_multi)

                html_files = sorted((tmp_dir / "video_players").glob("player_*.html"))
                self.assertEqual(len(html_files), 2)
                multi_html = next(
                    f.read_text(encoding="utf-8")
                    for f in html_files
                    if f.resolve().as_uri() == uri_multi
                )
                self.assertIn("01_intro.mp4", multi_html)
                self.assertIn("02_promo", multi_html)
                self.assertIn("addEventListener('ended'", multi_html)
                self.assertNotIn("controls", multi_html)
                self.assertNotIn("playsinline loop", multi_html)

                # 3. 자동 전체화면 모드(세로:원본 / 가로:전체화면): #landscape/#portrait 보고 스크립트 포함
                uri_auto = build_local_video_player_url(
                    [str(mp4_1), str(mp4_2)],
                    loop=True,
                    muted=True,
                    object_fit="auto_fullscreen",
                )
                self.assertTrue(uri_auto.startswith("file:///"))
                auto_html = next(
                    f.read_text(encoding="utf-8")
                    for f in (tmp_dir / "video_players").glob("player_*.html")
                    if f.resolve().as_uri() == uri_auto
                )
                self.assertIn("const autoFullscreen = true;", auto_html)
                self.assertIn("wasLandscapeFullscreen", auto_html)
                self.assertIn("swapEndedCount", auto_html)
                self.assertIn("object-fit: contain;", auto_html)
                self.assertIn("visibilitychange", auto_html)
                self.assertIn("scheduleStallRecovery", auto_html)
                self.assertIn("recoverFromFreeze", auto_html)
                self.assertIn("frozenSeconds", auto_html)
                self.assertIn("__splitScreenNextVideo", auto_html)

                # 4. 동일 설정 재호출 시 기존 파일 mtime을 유지하며 디스크 쓰기를 건너뛰는지 확인
                auto_file = next(
                    f
                    for f in (tmp_dir / "video_players").glob("player_*.html")
                    if f.resolve().as_uri() == uri_auto
                )
                mtime_before = auto_file.stat().st_mtime_ns
                uri_auto_again = build_local_video_player_url(
                    [str(mp4_1), str(mp4_2)],
                    loop=True,
                    muted=True,
                    object_fit="auto_fullscreen",
                )
                self.assertEqual(uri_auto_again, uri_auto)
                self.assertEqual(auto_file.stat().st_mtime_ns, mtime_before)

    def test_parse_video_hash(self) -> None:
        """동영상 플레이어 URL 해시(방향 및 종료 카운트) 파싱을 검증합니다."""
        self.assertEqual(parse_video_hash("file:///a.html"), ("", 0))
        self.assertEqual(parse_video_hash("file:///a.html#landscape"), ("landscape", 0))
        self.assertEqual(parse_video_hash("file:///a.html#portrait"), ("portrait", 0))
        self.assertEqual(parse_video_hash("file:///a.html#o=landscape&e=3"), ("landscape", 3))
        self.assertEqual(parse_video_hash("file:///a.html#o=portrait&e=5"), ("portrait", 5))
        self.assertEqual(parse_video_hash("file:///a.html#o=pending&e=2"), ("", 2))


if __name__ == "__main__":
    unittest.main()
