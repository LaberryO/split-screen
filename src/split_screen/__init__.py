"""Split-Screen 패키지 진입점.

노트북 -> HDMI -> 사이니지(TV) 환경에서 Windows 디스플레이 해상도를 변경하지 않고,
외부 프로그램 창 2개를 세로 중앙선 기준 Left / Right 독립 비율로 실시간 미러링합니다.
"""

from __future__ import annotations

from .app import run_app
from .dpi import enable_dpi_awareness


def main() -> None:
    """DPI 인식 모드를 최우선으로 활성화한 뒤 노트북 컨트롤러 UI를 실행합니다."""
    enable_dpi_awareness()
    run_app()
