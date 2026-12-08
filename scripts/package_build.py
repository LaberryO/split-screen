"""Nuitka 빌드 결과물(dist/split_screen.dist)을 ZIP으로 압축하는 패키징 스크립트.

기본 동작:
- 소스 디렉터리: ./dist/split_screen.dist
- 출력 디렉터리: ./.build
- 출력 파일명: {appName}-{version}.zip (ZIP 내부 최상위 폴더: {appName}/)
- 버전 결정 규칙:
  1. git 히스토리 기준 최신 태그(latest tag)의 다음 patch 버전 (예: v0.0.2 -> v0.0.3)
  2. git 태그가 없는 경우 pyproject.toml의 version 사용
  3. ./.build 에 해당 버전 ZIP이 이미 존재하면, 겹치지 않는 다음 버전으로 자동 증가 후 경고 출력

사용 예시:
    uv run python scripts/package_build.py              # 최신 태그의 다음 버전 (예: v0.0.3)
    uv run python scripts/package_build.py --current    # 최신 태그의 현재 버전 그대로 (예: v0.0.2)
    uv run python scripts/package_build.py --name split-screen-custom.zip
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

# 프로젝트 루트 경로 (scripts/ 의 상위 디렉터리)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE_DIR = PROJECT_ROOT / "dist" / "split_screen.dist"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / ".build"
PYPROJECT_PATH = PROJECT_ROOT / "pyproject.toml"

# SemVer 형식 파싱 정규식 (예: v0.0.2, 1.2.3)
SEMVER_PATTERN = re.compile(r"^(?P<prefix>v?)(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")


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


def get_latest_git_tag(repo_root: Path = PROJECT_ROOT) -> str | None:
    """git 로그(현재 HEAD 기준)에서 가장 최근 태그를 조회합니다.

    1순위: `git describe --tags --abbrev=0` (현재 브랜치 히스토리 상 최신 태그)
    2순위: `git tag -l --sort=-v:refname` (버전 정렬 기준 전체 최신 태그 폴백)
    """
    try:
        res = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except OSError:
        return None

    try:
        res = subprocess.run(
            ["git", "tag", "-l", "--sort=-v:refname"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            tags = [line.strip() for line in res.stdout.splitlines() if line.strip()]
            if tags:
                return tags[0]
    except OSError:
        pass

    return None


def bump_patch_version(version_str: str) -> str:
    """SemVer 문자열의 patch 번호를 +1 증가시킵니다 (예: v0.0.2 -> v0.0.3)."""
    match = SEMVER_PATTERN.match(version_str.strip())
    if not match:
        raise ValueError(
            f"지원하지 않는 버전 형식입니다: '{version_str}' (예: v0.0.2 또는 0.1.0)"
        )

    prefix = match.group("prefix")
    major = int(match.group("major"))
    minor = int(match.group("minor"))
    patch = int(match.group("patch")) + 1
    return f"{prefix}{major}.{minor}.{patch}"


def resolve_next_archive_path(
    app_name: str,
    output_dir: Path,
    fallback_version: str,
    use_current: bool = False,
) -> tuple[Path, list[str]]:
    """git 최신 태그와 ./.build 기존 파일을 기준으로 ZIP 파일 경로를 결정합니다.

    Args:
        app_name: 프로젝트(앱) 이름.
        output_dir: ZIP 파일이 저장될 출력 폴더.
        fallback_version: git 태그가 없을 때 사용할 기본 버전.
        use_current: True이면 최신 태그의 현재 버전 그대로 사용, False이면 다음 patch 버전 사용.

    반환값:
        (archive_path, warnings)
        - archive_path: 최종 저장할 ZIP 파일 경로 ({appName}-{version}.zip)
        - warnings: 중복 파일 충돌 시 사용자에게 표시할 경고 메시지 목록
    """
    warnings: list[str] = []
    latest_tag = get_latest_git_tag()

    if latest_tag:
        # --current 지정 시 현재 태그 그대로, 기본값은 다음 patch 버전
        candidate_version = latest_tag if use_current else bump_patch_version(latest_tag)
    else:
        # 태그가 없는 초기 저장소는 pyproject.toml 버전 사용
        clean_ver = fallback_version.strip()
        candidate_version = clean_ver if clean_ver.startswith("v") else f"v{clean_ver}"

    initial_version = candidate_version
    candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"

    if candidate_path.exists():
        existing_name = candidate_path.name
        if use_current:
            # --current 명시 시에는 버전을 올리지 않고 경고 후 현재 버전 파일 덮어쓰기
            warnings.append(
                f"[경고] '{output_dir}'에 이미 '{existing_name}'(현재 버전 {initial_version})이 존재합니다. "
                f"--current 옵션에 따라 기존 파일을 덮어씁니다."
            )
        else:
            # 기본 모드: ./.build 에 동일 버전이 있으면 겹치지 않을 때까지 다음 버전으로 증가
            while candidate_path.exists():
                candidate_version = bump_patch_version(candidate_version)
                candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"

            warnings.append(
                f"[경고] '{output_dir}'에 이미 '{existing_name}'(버전 {initial_version})이 존재합니다. "
                f"다음 버전 '{candidate_version}'({candidate_path.name})으로 압축을 진행합니다."
            )

    return candidate_path, warnings


def compress_build(
    source_dir: Path,
    output_dir: Path,
    archive_name: str | None = None,
    use_current: bool = False,
    compress_level: int = 9,
) -> tuple[Path, list[str]]:
    """빌드 디렉터리를 ZIP 파일로 압축하여 output_dir에 저장합니다.

    압축 해제 시 파일들이 흩어지지 않도록 ZIP 내부에 최상위 폴더(프로젝트명)를
    한 겹 감싸서 저장합니다.
    """
    if not source_dir.is_dir():
        raise FileNotFoundError(
            f"빌드 결과 폴더를 찾을 수 없습니다: {source_dir}\n"
            "먼저 Nuitka 빌드를 실행한 뒤 압축 스크립트를 실행해 주세요."
        )

    project_name, fallback_version = read_project_metadata()
    output_dir.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    if archive_name:
        filename = archive_name if archive_name.endswith(".zip") else f"{archive_name}.zip"
        archive_path = output_dir / filename
    else:
        archive_path, warnings = resolve_next_archive_path(
            app_name=project_name,
            output_dir=output_dir,
            fallback_version=fallback_version,
            use_current=use_current,
        )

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

    return archive_path, warnings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Nuitka 빌드 결과물(dist/split_screen.dist)을 ./.build 폴더에 {appName}-{version}.zip으로 압축합니다."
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
        "-c",
        "--current",
        action="store_true",
        help="git 최신 태그의 다음 버전 대신 현재 태그 버전 그대로 압축 (예: v0.0.2)",
    )
    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="출력 ZIP 파일명 직접 지정 (미지정 시 git 최신 태그 기반 버전 자동 결정)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        archive_path, warnings = compress_build(
            source_dir=args.source,
            output_dir=args.output_dir,
            archive_name=args.name,
            use_current=args.current,
        )
    except Exception as exc:
        print(f"[오류] {exc}", file=sys.stderr)
        return 1

    for warn in warnings:
        print(warn, file=sys.stderr)

    size_mb = archive_path.stat().st_size / (1024 * 1024)
    print(f"[완료] 압축 파일 생성: {archive_path} ({size_mb:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
