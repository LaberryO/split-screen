"""Nuitka 빌드 결과물(dist/split_screen.dist)을 ZIP으로 압축하는 패키징 스크립트.

기본 동작:
- 소스 디렉터리: ./dist/split_screen.dist
- 출력 디렉터리: ./.build
- 출력 파일명: {appName}-{version}.zip (ZIP 내부 최상위 폴더: {appName}/)
- 버전 결정 모드 (상호 배타, 기본값: --current):
  - --current (기본값): git 최신 태그 버전 그대로 압축 (./.build 최신 버전과 괴리가 있으면 경고 출력)
  - --old             : ./.build 폴더 내 기존 압축 파일 중 가장 최신 버전 그대로 압축(덮어쓰기)
  - --new             : git 최신 태그의 다음 patch 버전으로 압축 (중복 시 자동 증가 후 경고 출력)

사용 예시:
    uv run python scripts/package_build.py            # 기본값(--current): git 최신 태그 버전
    uv run python scripts/package_build.py --current  # git 최신 태그 버전 그대로
    uv run python scripts/package_build.py --old      # ./.build 기준 가장 최신 버전 덮어쓰기
    uv run python scripts/package_build.py --new      # git 최신 태그 기준 다음 patch 버전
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

# 버전 결정 모드 상수
VERSION_MODE_OLD = "old"
VERSION_MODE_CURRENT = "current"
VERSION_MODE_NEW = "new"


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


def parse_semver_tuple(version_str: str) -> tuple[int, int, int] | None:
    """SemVer 문자열을 비교 가능한 (major, minor, patch) 튜플로 변환합니다."""
    match = SEMVER_PATTERN.match(version_str.strip())
    if not match:
        return None
    return (
        int(match.group("major")),
        int(match.group("minor")),
        int(match.group("patch")),
    )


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


def get_latest_build_version(app_name: str, output_dir: Path) -> str | None:
    """output_dir(./.build)에 존재하는 {appName}-{version}.zip 중 가장 최신 버전을 반환합니다."""
    if not output_dir.is_dir():
        return None

    prefix = f"{app_name}-"
    best_tuple: tuple[int, int, int] | None = None
    best_version: str | None = None

    for path in output_dir.glob(f"{prefix}*.zip"):
        if not path.is_file():
            continue
        stem = path.stem  # 예: split-screen-v0.0.3
        if not stem.startswith(prefix):
            continue
        ver_str = stem[len(prefix) :]
        ver_tuple = parse_semver_tuple(ver_str)
        if ver_tuple is None:
            continue
        if best_tuple is None or ver_tuple > best_tuple:
            best_tuple = ver_tuple
            best_version = ver_str

    return best_version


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


def _format_fallback_version(fallback_version: str) -> str:
    clean_ver = fallback_version.strip()
    return clean_ver if clean_ver.startswith("v") else f"v{clean_ver}"


def resolve_archive_path(
    app_name: str,
    output_dir: Path,
    fallback_version: str,
    version_mode: str = VERSION_MODE_CURRENT,
    latest_git_tag: str | None = None,
) -> tuple[Path, list[str]]:
    """버전 모드(--old / --current / --new)에 따라 ZIP 파일 경로와 경고 목록을 결정합니다.

    Args:
        app_name: 프로젝트(앱) 이름.
        output_dir: ZIP 파일이 저장될 출력 폴더(./.build).
        fallback_version: git 태그가 없을 때 사용할 기본 버전.
        version_mode: 'old', 'current'(기본값), 'new' 중 하나.
        latest_git_tag: 테스트 주입용 git 최신 태그 (None이면 git에서 직접 조회).

    반환값:
        (archive_path, warnings)
    """
    warnings: list[str] = []
    git_tag = latest_git_tag if latest_git_tag is not None else get_latest_git_tag()
    latest_build_ver = get_latest_build_version(app_name, output_dir)

    # ------------------------------------------------------------------
    # 1. --old: ./.build 기준 가장 최신 버전 그대로 덮어쓰기
    # ------------------------------------------------------------------
    if version_mode == VERSION_MODE_OLD:
        if latest_build_ver:
            candidate_version = latest_build_ver
            candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"
            warnings.append(
                f"[안내] --old 옵션에 따라 '{output_dir}'의 최신 버전 "
                f"'{candidate_version}'({candidate_path.name})을 덮어씁니다."
            )
            return candidate_path, warnings

        # ./.build에 기존 압축 파일이 없으면 git 최신 태그(또는 pyproject 버전)로 폴백
        candidate_version = git_tag if git_tag else _format_fallback_version(fallback_version)
        candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"
        warnings.append(
            f"[경고] '{output_dir}'에 기존 압축 파일이 없어 '{candidate_version}' 버전으로 생성합니다."
        )
        return candidate_path, warnings

    # ------------------------------------------------------------------
    # 2. --current (기본값): git tag 기준 가장 최신 버전 그대로
    # ------------------------------------------------------------------
    if version_mode == VERSION_MODE_CURRENT:
        candidate_version = git_tag if git_tag else _format_fallback_version(fallback_version)
        candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"

        # ./.build 최신 버전과 git 최신 태그 버전 사이에 괴리가 있으면 경고 출력
        if latest_build_ver:
            git_tuple = parse_semver_tuple(candidate_version)
            build_tuple = parse_semver_tuple(latest_build_ver)
            if git_tuple != build_tuple:
                warnings.append(
                    f"[경고] 버전 괴리 감지: git 최신 태그({candidate_version})와 "
                    f"'{output_dir}' 최신 빌드({latest_build_ver})가 서로 다릅니다."
                )

        if candidate_path.exists():
            warnings.append(
                f"[경고] '{output_dir}'에 이미 '{candidate_path.name}'(버전 {candidate_version})이 존재합니다. "
                f"--current 기준에 따라 기존 파일을 덮어씁니다."
            )

        return candidate_path, warnings

    # ------------------------------------------------------------------
    # 3. --new: git tag 기준 다음 patch 버전 (중복 시 자동 증가 + 경고)
    # ------------------------------------------------------------------
    if version_mode == VERSION_MODE_NEW:
        if git_tag:
            candidate_version = bump_patch_version(git_tag)
        else:
            candidate_version = _format_fallback_version(fallback_version)

        initial_version = candidate_version
        candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"

        if candidate_path.exists():
            existing_name = candidate_path.name
            while candidate_path.exists():
                candidate_version = bump_patch_version(candidate_version)
                candidate_path = output_dir / f"{app_name}-{candidate_version}.zip"

            warnings.append(
                f"[경고] '{output_dir}'에 이미 '{existing_name}'(버전 {initial_version})이 존재합니다. "
                f"다음 버전 '{candidate_version}'({candidate_path.name})으로 압축을 진행합니다."
            )

        return candidate_path, warnings

    raise ValueError(f"알 수 없는 version_mode입니다: {version_mode}")


def compress_build(
    source_dir: Path,
    output_dir: Path,
    archive_name: str | None = None,
    version_mode: str = VERSION_MODE_CURRENT,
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
        archive_path, warnings = resolve_archive_path(
            app_name=project_name,
            output_dir=output_dir,
            fallback_version=fallback_version,
            version_mode=version_mode,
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

    # 버전 결정 방식 (상호 배타, 기본값: --current)
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--old",
        action="store_const",
        dest="version_mode",
        const=VERSION_MODE_OLD,
        help="./.build 폴더 내 기존 압축 파일 중 가장 최신 버전으로 덮어쓰기",
    )
    mode_group.add_argument(
        "-c",
        "--current",
        action="store_const",
        dest="version_mode",
        const=VERSION_MODE_CURRENT,
        help="git 최신 태그 버전 그대로 압축 (기본값, ./.build와 버전 괴리 시 경고 출력)",
    )
    mode_group.add_argument(
        "-n",
        "--new",
        action="store_const",
        dest="version_mode",
        const=VERSION_MODE_NEW,
        help="git 최신 태그의 다음 patch 버전으로 압축 (중복 시 자동 증가)",
    )
    parser.set_defaults(version_mode=VERSION_MODE_CURRENT)

    parser.add_argument(
        "--name",
        type=str,
        default=None,
        help="출력 ZIP 파일명 직접 지정 (미지정 시 버전 모드에 따라 자동 결정)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        archive_path, warnings = compress_build(
            source_dir=args.source,
            output_dir=args.output_dir,
            archive_name=args.name,
            version_mode=args.version_mode,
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
