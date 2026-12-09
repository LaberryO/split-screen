"""Split-Screen 패키지 진입점.

노트북 -> HDMI -> 사이니지(TV) 환경에서 Windows 디스플레이 해상도를 변경하지 않고,
외부 프로그램 창을 1/2/3/4/6분할 레이아웃 및 슬롯별 독립 비율로 실시간 미러링합니다.
"""

from __future__ import annotations

import signal

from .app import run_app
from .display import restore_all_display_modes
from .dpi import enable_dpi_awareness
from .windows import restore_system_sleep


def _install_signal_handlers() -> None:
    """Ctrl+C(SIGINT) 또는 종료 시그널(SIGTERM) 수신 시에도 절전·해상도 설정을 원상복구합니다."""

    def _handle_exit_signal(_signum: int, _frame: object) -> None:
        restore_system_sleep()
        restore_all_display_modes()
        raise SystemExit(0)

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_exit_signal)
            except (ValueError, OSError):
                pass


def main() -> None:
    """DPI 인식 모드를 활성화하고 컨트롤러 UI를 실행합니다.

    어떤 예외나 종료 경로로 프로그램이 끝나더라도 finally 블록에서
    OS 절전/화면 꺼짐 설정을 반드시 원래 상태로 복구합니다.
    """
    _install_signal_handlers()
    enable_dpi_awareness()
    try:
        run_app()
    finally:
        restore_system_sleep()
        restore_all_display_modes()
