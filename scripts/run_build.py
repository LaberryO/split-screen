"""Nuitka를 이용해 split-screen Windows 실행 파일(.exe)을 빌드하는 스크립트.

기본 동작:
- 빌드 모드: standalone (dist/split_screen.dist/split-screen.exe 생성)
- tkinter 플러그인 포함 및 콘솔 창 숨김(--windows-console-mode=disable)

사용 예시:
    uv run python scripts/run_build.py                      # 기본 standalone 빌드
    uv run python scripts/run_build.py --mode onefile       # 단일 exe 빌드
    uv run python scripts/run_build.py --package            # 빌드 후 git 최신 태그 버전(--current)으로 ZIP 압축
    uv run python scripts/run_build.py --package --old      # 빌드 후 ./.build 최신 버전으로 덮어쓰기 압축
    uv run python scripts/run_build.py --package --new      # 빌드 후 git 최신 태그 다음 버전으로 압축
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

# 프로젝트 루트 및 기본 경로 설정
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGET_PACKAGE = PROJECT_ROOT / "src" / "split_screen"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "dist"
DEFAULT_OUTPUT_FILENAME = "split-screen.exe"
PACKAGE_SCRIPT = PROJECT_ROOT / "scripts" / "package_build.py"


def build_nuitka_command(
    mode: str,
    output_dir: Path,
    output_filename: str,
    show_console: bool,
    target_package: Path,
) -> list[str]:
    """실행할 Nuitka CLI 명령어 리스트를 조립합니다."""
    console_mode = "force" if show_console else "disable"
    return [
        sys.executable,
        "-m",
        "nuitka",
        f"--mode={mode}",
        "--python-flag=-m",
        "--enable-plugin=tk-inter",
        f"--windows-console-mode={console_mode}",
        f"--output-dir={output_dir}",
        f"--output-filename={output_filename}",
        "--assume-yes-for-downloads",
        str(target_package),
    ]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Nuitka로 split-screen 실행 파일(.exe)을 빌드합니다."
    )
    parser.add_argument(
        "--mode",
        choices=("standalone", "onefile"),
        default="standalone",
        help="Nuitka 빌드 모드 선택 (기본값: standalone)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"빌드 출력 폴더 (기본값: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--output-filename",
        type=str,
        default=DEFAULT_OUTPUT_FILENAME,
        help=f"생성할 실행 파일명 (기본값: {DEFAULT_OUTPUT_FILENAME})",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="디버깅용 콘솔(CMD) 창 표시 (미지정 시 콘솔 창 숨김)",
    )
    parser.add_argument(
        "--package",
        action="store_true",
        help="빌드 성공 후 scripts/package_build.py를 이어서 실행해 ./.build/에 ZIP 생성",
    )
    # --package 함께 사용 시 버전 결정 방식 (상호 배타, 기본값: --current)
    ver_group = parser.add_mutually_exclusive_group()
    ver_group.add_argument(
        "--old",
        action="store_const",
        dest="version_mode",
        const="old",
        help="--package와 함께 사용 시 ./.build 기준 가장 최신 버전으로 압축",
    )
    ver_group.add_argument(
        "-c",
        "--current",
        action="store_const",
        dest="version_mode",
        const="current",
        help="--package와 함께 사용 시 git 최신 태그 버전으로 압축 (기본값)",
    )
    ver_group.add_argument(
        "-n",
        "--new",
        action="store_const",
        dest="version_mode",
        const="new",
        help="--package와 함께 사용 시 git 최신 태그의 다음 patch 버전으로 압축",
    )
    parser.set_defaults(version_mode="current")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if not DEFAULT_TARGET_PACKAGE.is_dir():
        print(f"[오류] 빌드 대상 패키지를 찾을 수 없습니다: {DEFAULT_TARGET_PACKAGE}", file=sys.stderr)
        return 1

    cmd = build_nuitka_command(
        mode=args.mode,
        output_dir=args.output_dir,
        output_filename=args.output_filename,
        show_console=args.console,
        target_package=DEFAULT_TARGET_PACKAGE,
    )

    print("[빌드 시작]", " ".join(cmd))
    result = subprocess.run(cmd, cwd=PROJECT_ROOT, check=False)
    if result.returncode != 0:
        print(f"[오류] Nuitka 빌드가 실패했습니다 (exit code={result.returncode}).", file=sys.stderr)
        return result.returncode

    if args.mode == "standalone":
        exe_path = args.output_dir / "split_screen.dist" / args.output_filename
    else:
        exe_path = args.output_dir / args.output_filename
    print(f"[빌드 완료] {exe_path}")

    # --package 옵션이 지정된 경우 standalone 결과물을 ZIP으로 압축
    if args.package:
        if args.mode != "standalone":
            print("[안내] --package 자동 압축은 standalone 모드에서만 지원됩니다.")
            return 0

        pkg_cmd = [sys.executable, str(PACKAGE_SCRIPT), f"--{args.version_mode}"]

        print("[패키징 시작]", " ".join(pkg_cmd))
        pkg_res = subprocess.run(pkg_cmd, cwd=PROJECT_ROOT, check=False)
        return pkg_res.returncode

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
