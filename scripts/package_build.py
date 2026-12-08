"""Nuitka 빌드 결과물(dist/split_screen.dist)을 ZIP으로 압축하는 패키징 스크립트.

기본 동작:
- 소스 디렉터리: ./dist/split_screen.dist
- 출력 디렉터리: ./.build
- 출력 파일명: split-screen-v{version}-{YYYYMMDD-HHMMSS}.zip (ZIP 내부 최상위 폴더: split-screen/)

사용 예시:
    uv run python scripts/package_build.py
    uv run python scripts/package_build.py --name split-screen-latest.zip
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys
import tomllib
import zipfile

# 프로젝트 루트 경로 (scripts/ 의 상위 디렉터리)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE_DIR = PROJECT_ROOT / "dist" / "split_screen.dist"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / ".build"
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"


def read_project_metadata() -> tuple[str, str]:
    """pyproject.toml에서 프로젝트 이름과 버전을 읽어옵니다."""
    if not PYPROJECT_PATH.is_file():
        return ("split-screen", "0.0.0")

    with PYPROJECT_PATH.open("rb") as f:
        data = tomllib.load(f)

    project = data.get("project", {})
    name = str(project.get("name", "split-screen"))
    version = str(project.get("version", "0.0.0"))
    return name, version


def compress_build(
    source_dir: Path,
    output_dir: Path,
    archive_name: str | None = None,
    compress_level: int = 9,
) -> Path:
    """빌드 디렉터리를 ZIP 파일로 압축하여 output_dir에 저장합니다.

    압축 해제 시 파일들이 흩어지지 않도록 ZIP 내부에 최상위 폴더(프로젝트명)를
    한 겹 감싸서 저장합니다.
    """
    if not source_dir.is_dir():
        raise FileNotFoundError(
            f"빌드 결과 폴더를 찾을 수 없습니다: {source_dir}\n"
            "먼저 Nuitka 빌드를 실행한 뒤 압축 스크립트를 실행해 주세요."
        )

    project_name, version = read_project_metadata()
    output_dir.mkdir(parents=True, exist_ok=True)

    if archive_name:
        filename = archive_name if archive_name.endswith(".zip") else f"{archive_name}.zip"
    else:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{project_name}-v{version}-{timestamp}.zip"

    archive_path = output_dir / filename
    root_folder_in_zip = Path(project_name)

    files = sorted(p for p in source_dir.rglob("*") if p.is_file())
    if not files:
        raise RuntimeError(f"압축할 파일이 비어 있습니다: {source_dir}")

    # ZIP_DEFLATED로 최대 압축(level=9) 적용
    with zipfile.ZipFile(
        archive_path,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=compress_level,
    ) as zf:
        for file_path in files:
            rel_path = file_path.relative_to(source_dir)
            arcname = (root_folder_in_zip / rel_path).as_posix()
            zf.write(file_path, arcname=arcname)

    return archive_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Nuitka 빌드 결과물(dist/split_screen.dist)을 ./.build 폴더에 ZIP으로 압축합니다."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE_DIR,
        help=f"압축할 빌드 폴더 경로 (기본값: {DEFAULT_SOURCE_DIR})",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"압축 파일이 저장될 폴더 경로 (기본값: {DEFAULT_OUTPUT_DIR})",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="출력 ZIP 파일명 지정 (미지정 시 버전+타임스탬프 자동 생성)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        archive_path = compress_build(
            source_dir=args.source,
            output_dir=args.output_dir,
            archive_name=args.name,
        )
    except Exception as exc:
        print(f"[오류] {exc}", file=sys.stderr)
        return 1

    size_mb = archive_path.stat().st_size / (1024 * 1024)
    print(f"[완료] 압축 파일 생성: {archive_path} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
