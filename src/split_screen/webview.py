"""Windows Edge WebView2 내장 브라우저 호스트 및 로그인 팝업 모듈.

외부 Python 패키지나 별도 WebView2Loader.dll 동봉 없이,
Windows 10/11에 기본 설치된 Microsoft Edge WebView2 런타임의
`EmbeddedBrowserWebView.dll`을 ctypes로 직접 로드하여
tkinter 자식 프레임(HWND) 내부에 Chromium 기반 웹 뷰를 임베딩합니다.

모든 웹 슬롯과 노트북 로그인 팝업은 동일한 프로필 폴더(`UserDataFolder`)를
공유하므로, 노트북 팝업에서 1회 로그인하면 쿠키·세션이 저장되어
외부 디스플레이 슬롯에서도 로그인된 상태로 즉시 출력됩니다.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from typing import Callable, Sequence
import winreg

# ---------------------------------------------------------------------------
# COM / Win32 상수 및 기본 구조체
# ---------------------------------------------------------------------------
S_OK = 0
E_NOINTERFACE = -2147467262  # 0x80004002
COINIT_APARTMENTTHREADED = 0x2
LOAD_WITH_ALTERED_SEARCH_PATH = 0x00000008

# Edge WebView2 런타임 레지스트리 클라이언트 GUID
_WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_REG_PATHS: tuple[tuple[int, str], ...] = (
    (
        winreg.HKEY_LOCAL_MACHINE,
        rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}",
    ),
    (
        winreg.HKEY_LOCAL_MACHINE,
        rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}",
    ),
    (
        winreg.HKEY_CURRENT_USER,
        rf"Software\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}",
    ),
)

# 프로세스 내 COM 초기화 및 프로필별 WebView2 환경 싱글톤 캐시
# - "web": 웹 URL 슬롯 및 로그인 팝업 공유 (쿠키·세션 공유)
# - "video": 로컬 동영상 슬롯 전용 (웹 애니메이션 GPU 부하로부터 프로세스 격리)
_com_initialized = False
_webview2_dll: ctypes.WinDLL | None = None
_shared_env_ptrs: dict[str, int] = {}
_env_creation_in_progress: set[str] = set()
_pending_env_callbacks: dict[str, list[Callable[[int, str | None], None]]] = {}
# 비동기 COM 콜백 객체가 GC로 회수되지 않도록 보관
_active_com_handlers: set[object] = set()


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# COM 콜백 핸들러용 함수 포인터 타입 정의 (x64 Windows stdcall/WINFUNCTYPE)
_QI_FUNC = ctypes.WINFUNCTYPE(
    ctypes.c_long,
    ctypes.c_void_p,
    ctypes.POINTER(_GUID),
    ctypes.POINTER(ctypes.c_void_p),
)
_ADDREF_FUNC = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_RELEASE_FUNC = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
_INVOKE_PTR_FUNC = ctypes.WINFUNCTYPE(
    ctypes.c_long,
    ctypes.c_void_p,
    ctypes.c_long,
    ctypes.c_void_p,
)


class _ComHandlerVtbl(ctypes.Structure):
    """IUnknown + Invoke(HRESULT, void*) 4개 슬롯으로 구성된 COM 완료 핸들러 vtable."""

    _fields_ = [
        ("QueryInterface", _QI_FUNC),
        ("AddRef", _ADDREF_FUNC),
        ("Release", _RELEASE_FUNC),
        ("Invoke", _INVOKE_PTR_FUNC),
    ]


class _ComHandlerObj(ctypes.Structure):
    """COM 인터페이스 포인터(첫 필드가 lpVtbl 포인터인 구조체)."""

    _fields_ = [("lpVtbl", ctypes.POINTER(_ComHandlerVtbl))]


class _AsyncCompletedHandler:
    """WebView2 비동기 완료 콜백(Environment / Controller 생성)용 경량 COM 객체."""

    def __init__(self, on_invoke: Callable[[int, int], None]) -> None:
        self._on_invoke = on_invoke
        self._ref_count = 1

        # ctypes 콜백 래퍼가 GC되지 않도록 인스턴스 속성으로 유지
        self._qi_cb = _QI_FUNC(self._query_interface)
        self._addref_cb = _ADDREF_FUNC(self._add_ref)
        self._release_cb = _RELEASE_FUNC(self._release)
        self._invoke_cb = _INVOKE_PTR_FUNC(self._invoke)

        self._vtbl = _ComHandlerVtbl(
            QueryInterface=self._qi_cb,
            AddRef=self._addref_cb,
            Release=self._release_cb,
            Invoke=self._invoke_cb,
        )
        self._obj = _ComHandlerObj(lpVtbl=ctypes.pointer(self._vtbl))
        _active_com_handlers.add(self)

    @property
    def ptr(self) -> ctypes.c_void_p:
        return ctypes.cast(ctypes.byref(self._obj), ctypes.c_void_p)

    def _query_interface(
        self,
        _this: int,
        _riid: ctypes.POINTER(_GUID),
        ppv: ctypes.POINTER(ctypes.c_void_p),
    ) -> int:
        # WebView2 런타임이 핸들러 IID 또는 IUnknown을 질의할 때 자기 자신을 반환
        if ppv:
            ppv[0] = ctypes.addressof(self._obj)
            self._ref_count += 1
            return S_OK
        return E_NOINTERFACE

    def _add_ref(self, _this: int) -> int:
        self._ref_count += 1
        return self._ref_count

    def _release(self, _this: int) -> int:
        self._ref_count = max(0, self._ref_count - 1)
        if self._ref_count == 0:
            _active_com_handlers.discard(self)
        return self._ref_count

    def _invoke(self, _this: int, hr: int, result_ptr: int | None) -> int:
        try:
            self._on_invoke(int(hr), int(result_ptr or 0))
        finally:
            # 호출 완료 후 초기 소유 참조 1개를 반납
            self._release(_this)
        return S_OK


# ---------------------------------------------------------------------------
# COM vtable 헬퍼 (ICoreWebView2Environment / Controller / CoreWebView2)
# ---------------------------------------------------------------------------
def _vtable_fn(obj_ptr: int, index: int, restype: object, *argtypes: object):
    """COM 객체 포인터의 지정 vtable 인덱스에서 함수 포인터를 추출합니다."""
    vtbl_ptr = ctypes.c_void_p.from_address(obj_ptr).value
    if not vtbl_ptr:
        raise RuntimeError("유효하지 않은 COM vtable 포인터입니다.")
    fn_addr = ctypes.c_void_p.from_address(
        vtbl_ptr + index * ctypes.sizeof(ctypes.c_void_p)
    ).value
    if not fn_addr:
        raise RuntimeError(f"vtable[{index}] 함수 포인터가 비어 있습니다.")
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(fn_addr)


def _com_addref(obj_ptr: int) -> None:
    if obj_ptr:
        _vtable_fn(obj_ptr, 1, ctypes.c_ulong)(obj_ptr)


def _com_release(obj_ptr: int) -> None:
    if obj_ptr:
        _vtable_fn(obj_ptr, 2, ctypes.c_ulong)(obj_ptr)


def _ensure_com_sta() -> None:
    """현재 GUI 스레드에 COM STA(Single-Threaded Apartment)를 초기화합니다."""
    global _com_initialized
    if _com_initialized:
        return
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    # S_OK(0), S_FALSE(1), RPC_E_CHANGED_MODE(0x80010106) 모두 계속 진행 가능
    ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    _com_initialized = True


# ---------------------------------------------------------------------------
# URL 정규화 및 공유 프로필 경로 유틸리티
# ---------------------------------------------------------------------------
def get_default_user_data_folder(profile_name: str = "web") -> Path:
    """프로필별 WebView2 사용자 데이터 폴더 경로를 반환합니다.

    - 'web'  : 로그인 쿠키와 세션을 공유·영구 저장할 기본 프로필
    - 'video': 로컬 동영상 전용 격리 프로필 (웹 슬롯과 별도 Chromium 프로세스 실행)
    """
    folder_name = "webview2_video_profile" if profile_name == "video" else "webview2_profile"
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        folder = Path(local_app_data) / "split-screen" / folder_name
    else:
        folder = Path.home() / ".split-screen" / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def normalize_web_url(raw_url: str) -> str:
    """사용자 입력 URL에 스킴(http/https)이 없으면 안전하게 보정합니다."""
    url = raw_url.strip()
    if not url:
        return ""
    lower = url.lower()
    if lower.startswith(("http://", "https://", "file://", "about:", "edge://")):
        return url
    # 로컬호스트나 사설 IP 대역은 기본적으로 http:// 적용
    host_part = lower.split("/", 1)[0].split(":", 1)[0]
    if host_part in ("localhost", "127.0.0.1") or host_part.startswith(
        ("192.168.", "10.", "172.")
    ):
        return f"http://{url}"
    return f"https://{url}"


def parse_video_hash(url: str) -> tuple[str, int]:
    """로컬 동영상 플레이어 URL 해시에서 (방향, 세로형 종료 카운트)를 파싱합니다.

    지원 형식:
    - 신형: '#o=landscape&e=2', '#o=portrait&e=1', '#o=pending&e=1'
    - 구형 하위 호환: '#landscape', '#portrait'

    반환값:
        (orientation, ended_count)
        - orientation: 'landscape', 'portrait', 또는 ''
        - ended_count: 분할 화면 표시 영상(세로형/일반)이 종료된 누적 횟수
    """
    if "#" not in url:
        return "", 0
    frag = url.rsplit("#", 1)[1].strip()
    if not frag:
        return "", 0
    if frag in ("landscape", "portrait"):
        return frag, 0

    orientation = ""
    ended_count = 0
    for part in frag.split("&"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k == "o":
            if v in ("landscape", "portrait"):
                orientation = v
        elif k == "e":
            try:
                ended_count = max(0, int(v))
            except ValueError:
                ended_count = 0
    return orientation, ended_count


def build_local_video_player_url(
    video_paths: str | Sequence[str],
    loop: bool = True,
    muted: bool = True,
    object_fit: str = "contain",
) -> str:
    """재생바(controls) 없이 로컬 MP4/WebM 단일 파일 또는 재생목록을 자동 재생하는 HTML을 생성합니다.

    설정(재생목록 순서/반복/음소거/맞춤 모드) 조합마다 고유 파일명을 생성하므로,
    목록이나 옵션 변경 시 WebView2가 즉시 새 플레이어 페이지로 전환되어 실시간 반영됩니다.
    """
    if isinstance(video_paths, str):
        raw_list = [video_paths]
    else:
        raw_list = list(video_paths)

    resolved_paths: list[Path] = []
    for raw in raw_list:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        p = Path(cleaned).expanduser().resolve()
        if p.is_file():
            resolved_paths.append(p)

    if not resolved_paths:
        return ""

    is_auto_fullscreen = object_fit == "auto_fullscreen"
    fit_css = (
        "contain"
        if is_auto_fullscreen
        else (object_fit if object_fit in ("contain", "cover", "fill") else "contain")
    )
    video_uris = [p.as_uri() for p in resolved_paths]

    # 설정 조합별 해시 파일명으로 캐시 충돌 방지 및 목록/옵션 변경 시 즉시 리로드 유도
    # 템플릿 버전(v5)을 해시에 포함해 자리교체 종료 카운트/가로형 예외 처리와 자동 분리
    key = (
        "v5|"
        + "|".join(str(p) for p in resolved_paths)
        + f"|{int(loop)}|{int(muted)}|{object_fit}"
    )
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]

    player_dir = get_default_user_data_folder("web").parent / "video_players"
    html_path = player_dir / f"player_{digest}.html"

    # 이미 동일한 설정의 플레이어 HTML이 존재하면 불필요한 디스크 쓰기를 건너뜀
    if html_path.is_file():
        return html_path.resolve().as_uri()

    player_dir.mkdir(parents=True, exist_ok=True)

    # 단일 파일 반복 시에도 ended 이벤트를 정확히 받기 위해 HTML loop 속성 대신 JS ended 핸들러 사용
    muted_attr = " muted" if muted else ""
    playlist_json = json.dumps(video_uris, ensure_ascii=False)
    loop_js = "true" if loop else "false"
    auto_fs_js = "true" if is_auto_fullscreen else "false"

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<style>
  html, body {{
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: #000000;
    cursor: none;
  }}
  video {{
    display: block;
    width: 100%;
    height: 100%;
    object-fit: {fit_css};
    background: #000000;
    pointer-events: none;
  }}
</style>
</head>
<body>
  <video id="v" preload="auto" autoplay playsinline{muted_attr}></video>
  <script>
    const playlist = {playlist_json};
    const loopAll = {loop_js};
    const autoFullscreen = {auto_fs_js};
    const v = document.getElementById('v');
    let currentIdx = 0;
    let consecutiveErrors = 0;
    let stallTimer = null;
    let lastObservedTime = -1;
    let frozenSeconds = 0;
    let recovering = false;
    let currentOrientation = 'pending';
    let swapEndedCount = 0;

    const clearStallTimer = () => {{
      if (stallTimer !== null) {{
        clearTimeout(stallTimer);
        stallTimer = null;
      }}
    }};

    const syncHashState = () => {{
      const oVal = autoFullscreen ? currentOrientation : 'portrait';
      const tag = `#o=${{oVal}}&e=${{swapEndedCount}}`;
      if (window.location.hash !== tag) {{
        try {{
          window.history.replaceState(null, '', tag);
        }} catch (_e) {{
          window.location.hash = tag;
        }}
      }}
    }};

    const reportOrientation = () => {{
      if (!v.videoWidth || !v.videoHeight) return;
      // 가로형(width > height)은 전체화면 확장 신호(landscape), 세로/정방형은 슬롯 원본 비율(portrait)
      currentOrientation = (v.videoWidth > v.videoHeight) ? 'landscape' : 'portrait';
      syncHashState();
    }};

    const tryPlay = () => {{
      const p = v.play();
      if (p && typeof p.catch === 'function') {{
        p.catch(() => {{
          // 브라우저 정책으로 유음 자동재생이 차단되면 음소거 후 재생 보장
          v.muted = true;
          v.play().catch(() => {{}});
        }});
      }}
    }};

    const recoverFromFreeze = () => {{
      if (recovering || !playlist.length || document.hidden || v.ended) return;
      recovering = true;
      frozenSeconds = 0;
      const resumeAt = (Number.isFinite(v.currentTime) && v.currentTime > 0.2) ? v.currentTime : 0;
      const onMeta = () => {{
        v.removeEventListener('loadedmetadata', onMeta);
        if (resumeAt > 0 && Number.isFinite(v.duration) && resumeAt < v.duration - 0.5) {{
          try {{ v.currentTime = resumeAt; }} catch (_e) {{}}
        }}
        recovering = false;
        tryPlay();
      }};
      v.addEventListener('loadedmetadata', onMeta);
      v.load();
      setTimeout(() => {{ recovering = false; }}, 3000);
    }};

    const scheduleStallRecovery = () => {{
      if (stallTimer !== null) return;
      // 2초 이상 버퍼링/정지 상태가 지속되면 재생 재개 시도
      stallTimer = setTimeout(() => {{
        stallTimer = null;
        if (!document.hidden && !v.ended) {{
          tryPlay();
        }}
      }}, 2000);
    }};

    const playIndex = (idx) => {{
      if (!playlist.length) return;
      clearStallTimer();
      lastObservedTime = -1;
      frozenSeconds = 0;
      recovering = false;
      // 다음 영상 로딩 전 이전 영상의 landscape 해시 잔상을 제거해 전환 깜빡임 방지
      currentOrientation = 'pending';
      syncHashState();
      currentIdx = idx;
      v.src = playlist[currentIdx];
      v.load();
      tryPlay();
    }};

    v.addEventListener('loadedmetadata', reportOrientation);

    v.addEventListener('playing', () => {{
      consecutiveErrors = 0;
      frozenSeconds = 0;
      clearStallTimer();
      reportOrientation();
    }});

    v.addEventListener('waiting', scheduleStallRecovery);
    v.addEventListener('stalled', scheduleStallRecovery);

    v.addEventListener('pause', () => {{
      // 전체화면 전환이나 포커스 변경 등으로 의도치 않게 일시정지된 경우 자동 복구
      if (!document.hidden && !v.ended && !recovering) {{
        setTimeout(() => {{
          if (!document.hidden && v.paused && !v.ended && !recovering) {{
            tryPlay();
          }}
        }}, 250);
      }}
    }});

    document.addEventListener('visibilitychange', () => {{
      // 숨겨졌다가 다시 표시될 때 자동 재생 재개
      if (!document.hidden && !v.ended) {{
        frozenSeconds = 0;
        if (v.paused) {{
          tryPlay();
        }}
      }}
    }});

    // currentTime 프리즈 워치독: GPU 부하 등으로 디코더가 얼어붙은 상태(3초 무진행) 자동 복구
    setInterval(() => {{
      if (document.hidden || v.ended || recovering || !playlist.length) {{
        frozenSeconds = 0;
        return;
      }}
      if (v.paused) {{
        tryPlay();
        return;
      }}
      const nowTime = v.currentTime;
      if (lastObservedTime >= 0 && Math.abs(nowTime - lastObservedTime) < 0.05) {{
        frozenSeconds += 1;
        if (frozenSeconds >= 3) {{
          recoverFromFreeze();
        }}
      }} else {{
        frozenSeconds = 0;
        lastObservedTime = nowTime;
      }}
    }}, 1000);

    v.addEventListener('ended', () => {{
      clearStallTimer();
      frozenSeconds = 0;
      // 가로형 전체화면 영상 종료 시에는 자리 교체를 건너뛰고,
      // 분할 화면에 표시되는 세로형(또는 일반 모드) 영상 종료 시에만 카운트 증가
      const wasLandscapeFullscreen = autoFullscreen && (currentOrientation === 'landscape');
      if (!wasLandscapeFullscreen) {{
        swapEndedCount += 1;
        syncHashState();
      }}
      if (playlist.length <= 1) {{
        if (loopAll) {{
          v.currentTime = 0;
          tryPlay();
        }}
        return;
      }}
      const nextIdx = currentIdx + 1;
      if (nextIdx < playlist.length) {{
        playIndex(nextIdx);
      }} else if (loopAll) {{
        // 컨트롤러의 '다음 동영상' 버튼에서 ExecuteScript로 호출하는 전역 함수
    window.__splitScreenNextVideo = () => {{
      if (!playlist.length) return;
      if (playlist.length === 1) {{
        v.currentTime = 0;
        tryPlay();
        return;
      }}
      playIndex((currentIdx + 1) % playlist.length);
    }};

    playIndex(0);
      }}
    }});

    v.addEventListener('error', () => {{
      // 재생 불가능한 파일이 섞여 있을 때 무한 루프를 막으며 다음 항목으로 스킵
      clearStallTimer();
      frozenSeconds = 0;
      recovering = false;
      consecutiveErrors += 1;
      if (playlist.length > 1 && consecutiveErrors < playlist.length) {{
        const nextIdx = (currentIdx + 1) % playlist.length;
        if (nextIdx !== 0 || loopAll) {{
          playIndex(nextIdx);
        }}
      }}
    }});

    // 컨트롤러의 '다음 동영상' 버튼에서 ExecuteScript로 호출하는 전역 함수
    window.__splitScreenNextVideo = () => {{
      if (!playlist.length) return;
      if (playlist.length === 1) {{
        v.currentTime = 0;
        tryPlay();
        return;
      }}
      playIndex((currentIdx + 1) % playlist.length);
    }};

    playIndex(0);
  </script>
</body>
</html>
"""
    html_path.write_text(html_doc, encoding="utf-8")
    return html_path.resolve().as_uri()


# ---------------------------------------------------------------------------
# Edge WebView2 런타임 탐색 및 환경 싱글톤 생성
# ---------------------------------------------------------------------------
def find_webview2_embedded_dll() -> Path | None:
    """설치된 Microsoft Edge WebView2 런타임의 EmbeddedBrowserWebView.dll 경로를 찾습니다."""
    arch_dir = "x64" if ctypes.sizeof(ctypes.c_void_p) == 8 else "x86"

    base_dirs: list[Path] = []
    for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        val = os.environ.get(env_key)
        if val:
            candidate = Path(val) / "Microsoft" / "EdgeWebView" / "Application"
            if candidate.is_dir():
                base_dirs.append(candidate)

    # 1. 레지스트리에 등록된 공식 설치 버전(pv) 우선 확인
    versions: list[str] = []
    for hive, subkey in _REG_PATHS:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                pv, _ = winreg.QueryValueEx(key, "pv")
                if isinstance(pv, str) and pv.strip():
                    versions.append(pv.strip())
        except OSError:
            continue

    for ver in versions:
        for base in base_dirs:
            dll = base / ver / "EBWebView" / arch_dir / "EmbeddedBrowserWebView.dll"
            if dll.is_file():
                return dll

    # 2. 폴백: EdgeWebView\Application 하위 폴더에서 최신 버전 직접 탐색
    for base in base_dirs:
        subdirs = sorted(
            (p for p in base.iterdir() if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        for sub in subdirs:
            dll = sub / "EBWebView" / arch_dir / "EmbeddedBrowserWebView.dll"
            if dll.is_file():
                return dll

    return None


def is_webview2_available() -> bool:
    """현재 PC에서 Edge WebView2 내장 브라우저 기능을 사용할 수 있는지 반환합니다."""
    return find_webview2_embedded_dll() is not None


def _load_webview2_dll() -> ctypes.WinDLL:
    """EmbeddedBrowserWebView.dll을 로드하고 CreateWebViewEnvironmentWithOptionsInternal을 바인딩합니다."""
    global _webview2_dll
    if _webview2_dll is not None:
        return _webview2_dll

    dll_path = find_webview2_embedded_dll()
    if dll_path is None:
        raise RuntimeError(
            "Microsoft Edge WebView2 런타임이 설치되어 있지 않습니다."
        )

    kernel32 = ctypes.windll.kernel32
    kernel32.LoadLibraryExW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE

    hmod = kernel32.LoadLibraryExW(str(dll_path), None, LOAD_WITH_ALTERED_SEARCH_PATH)
    if not hmod:
        raise OSError(f"EmbeddedBrowserWebView.dll 로드 실패: {dll_path}")

    dll = ctypes.WinDLL(str(dll_path), handle=hmod)
    dll.CreateWebViewEnvironmentWithOptionsInternal.argtypes = [
        ctypes.c_bool,  # checkRunningInstance
        ctypes.c_int,  # runtimeType (0 = Installed EdgeWebView2)
        wintypes.LPCWSTR,  # userDataFolder
        ctypes.c_void_p,  # environmentOptions (NULL)
        ctypes.c_void_p,  # environmentCreatedHandler
    ]
    dll.CreateWebViewEnvironmentWithOptionsInternal.restype = ctypes.c_long
    _webview2_dll = dll
    return dll


def _acquire_shared_environment(
    on_ready: Callable[[int, str | None], None],
    profile_name: str = "web",
) -> None:
    """프로필별 UserDataFolder 기반의 ICoreWebView2Environment 싱글톤을 비동기로 획득합니다."""
    _ensure_com_sta()

    existing_ptr = _shared_env_ptrs.get(profile_name, 0)
    if existing_ptr:
        on_ready(existing_ptr, None)
        return

    waiters = _pending_env_callbacks.setdefault(profile_name, [])
    waiters.append(on_ready)
    if profile_name in _env_creation_in_progress:
        return

    _env_creation_in_progress.add(profile_name)
    try:
        dll = _load_webview2_dll()
        user_data_dir = str(get_default_user_data_folder(profile_name))
    except Exception as exc:  # noqa: BLE001
        _env_creation_in_progress.discard(profile_name)
        callbacks = _pending_env_callbacks.pop(profile_name, [])
        for cb in callbacks:
            cb(0, str(exc))
        return

    def _on_env_created(hr: int, env_ptr: int) -> None:
        _env_creation_in_progress.discard(profile_name)
        err: str | None = None
        if hr == S_OK and env_ptr:
            _com_addref(env_ptr)
            _shared_env_ptrs[profile_name] = env_ptr
        else:
            err = f"WebView2 환경 생성 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"

        final_ptr = _shared_env_ptrs.get(profile_name, 0)
        callbacks = _pending_env_callbacks.pop(profile_name, [])
        for cb in callbacks:
            cb(final_ptr, err)

    handler = _AsyncCompletedHandler(_on_env_created)
    hr = dll.CreateWebViewEnvironmentWithOptionsInternal(
        True,
        0,
        user_data_dir,
        None,
        handler.ptr,
    )
    if hr != S_OK:
        _env_creation_in_progress.discard(profile_name)
        _active_com_handlers.discard(handler)
        err_msg = f"WebView2 초기화 호출 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"
        callbacks = _pending_env_callbacks.pop(profile_name, [])
        for cb in callbacks:
            cb(0, err_msg)


# ---------------------------------------------------------------------------
# WebView2 단일 슬롯 호스트 클래스
# ---------------------------------------------------------------------------
class WebView2Host:
    """단일 Win32 자식 HWND(tkinter Frame 등)에 Edge WebView2를 임베딩·제어하는 호스트."""

    # ICoreWebView2Environment vtable 인덱스
    _ENV_CREATE_CONTROLLER = 3

    # ICoreWebView2Controller vtable 인덱스
    _CTRL_PUT_IS_VISIBLE = 4
    _CTRL_PUT_BOUNDS = 6
    _CTRL_PUT_ZOOM_FACTOR = 8
    _CTRL_NOTIFY_PARENT_POS = 23
    _CTRL_CLOSE = 24
    _CTRL_GET_CORE_WEBVIEW2 = 25

    # ICoreWebView2 vtable 인덱스
    _WV_GET_SOURCE = 4
    _WV_NAVIGATE = 5
    _WV_EXECUTE_SCRIPT = 29
    _WV_RELOAD = 31

    def __init__(
        self,
        parent_hwnd: int,
        width: int,
        height: int,
        initial_url: str = "",
        zoom_factor: float = 1.0,
        profile_name: str = "web",
        on_ready: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._parent_hwnd = int(parent_hwnd)
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        self._pending_url = normalize_web_url(initial_url)
        self._current_url = ""
        self._zoom_factor = max(0.25, min(4.0, float(zoom_factor)))
        self._profile_name = profile_name
        self._on_ready = on_ready
        self._on_error = on_error

        self._controller_ptr: int = 0
        self._webview_ptr: int = 0
        self._closed = False

        _acquire_shared_environment(
            self._on_environment_ready,
            profile_name=self._profile_name,
        )

    @property
    def is_ready(self) -> bool:
        """WebView2 컨트롤러와 코어 인스턴스가 생성 완료되었는지 반환합니다."""
        return not self._closed and bool(self._controller_ptr) and bool(self._webview_ptr)

    def _on_environment_ready(self, env_ptr: int, err: str | None) -> None:
        if self._closed:
            return
        if err or not env_ptr:
            if self._on_error is not None:
                self._on_error(err or "WebView2 환경을 사용할 수 없습니다.")
            return

        create_ctrl = _vtable_fn(
            env_ptr,
            self._ENV_CREATE_CONTROLLER,
            ctypes.c_long,
            wintypes.HWND,
            ctypes.c_void_p,
        )
        handler = _AsyncCompletedHandler(self._on_controller_created)
        hr = create_ctrl(env_ptr, wintypes.HWND(self._parent_hwnd), handler.ptr)
        if hr != S_OK:
            _active_com_handlers.discard(handler)
            if self._on_error is not None:
                self._on_error(
                    f"WebView2 컨트롤러 생성 요청 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"
                )

    def _on_controller_created(self, hr: int, controller_ptr: int) -> None:
        if self._closed:
            if hr == S_OK and controller_ptr:
                # 이미 닫힌 뒤 콜백이 도착했다면 즉시 Close 처리
                try:
                    _vtable_fn(controller_ptr, self._CTRL_CLOSE, ctypes.c_long)(
                        controller_ptr
                    )
                except Exception:  # noqa: BLE001
                    pass
            return

        if hr != S_OK or not controller_ptr:
            if self._on_error is not None:
                self._on_error(
                    f"WebView2 컨트롤러 생성 실패 (HRESULT=0x{hr & 0xFFFFFFFF:08X})"
                )
            return

        _com_addref(controller_ptr)
        self._controller_ptr = controller_ptr

        wv_out = ctypes.c_void_p()
        get_wv = _vtable_fn(
            controller_ptr,
            self._CTRL_GET_CORE_WEBVIEW2,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr_wv = get_wv(controller_ptr, ctypes.byref(wv_out))
        if hr_wv != S_OK or not wv_out.value:
            if self._on_error is not None:
                self._on_error(
                    f"ICoreWebView2 획득 실패 (HRESULT=0x{hr_wv & 0xFFFFFFFF:08X})"
                )
            return

        self._webview_ptr = int(wv_out.value)

        # 초기 크기, 가시성, 줌 배율, URL 일괄 적용
        self.set_bounds(self._width, self._height)
        self.set_visible(True)
        self.set_zoom_factor(self._zoom_factor)
        if self._pending_url:
            self.navigate(self._pending_url)

        if self._on_ready is not None:
            self._on_ready()

    def set_bounds(self, width: int, height: int) -> None:
        """부모 프레임 크기에 맞춰 WebView2 렌더링 영역을 갱신합니다."""
        self._width = max(1, int(width))
        self._height = max(1, int(height))
        if not self._controller_ptr or self._closed:
            return
        put_bounds = _vtable_fn(
            self._controller_ptr,
            self._CTRL_PUT_BOUNDS,
            ctypes.c_long,
            wintypes.RECT,
        )
        put_bounds(self._controller_ptr, wintypes.RECT(0, 0, self._width, self._height))

    def set_visible(self, visible: bool) -> None:
        """WebView2 표시 여부를 설정합니다."""
        if not self._controller_ptr or self._closed:
            return
        put_vis = _vtable_fn(
            self._controller_ptr,
            self._CTRL_PUT_IS_VISIBLE,
            ctypes.c_long,
            wintypes.BOOL,
        )
        put_vis(self._controller_ptr, bool(visible))

    def set_zoom_factor(self, zoom: float) -> None:
        """웹 페이지 확대/축소 배율(예: 1.0 = 100%, 0.8 = 80%)을 적용합니다."""
        clamped = max(0.25, min(4.0, float(zoom)))
        self._zoom_factor = clamped
        if not self._controller_ptr or self._closed:
            return
        put_zoom = _vtable_fn(
            self._controller_ptr,
            self._CTRL_PUT_ZOOM_FACTOR,
            ctypes.c_long,
            ctypes.c_double,
        )
        put_zoom(self._controller_ptr, clamped)

    def notify_parent_position_changed(self) -> None:
        """부모 창 위치가 바뀌었을 때 WebView2 내부 팝업/드롭다운 좌표를 동기화합니다."""
        if not self._controller_ptr or self._closed:
            return
        notify_fn = _vtable_fn(
            self._controller_ptr,
            self._CTRL_NOTIFY_PARENT_POS,
            ctypes.c_long,
        )
        notify_fn(self._controller_ptr)

    def navigate(self, url: str) -> None:
        """지정한 URL로 이동합니다."""
        normalized = normalize_web_url(url)
        self._pending_url = normalized
        if not normalized or not self._webview_ptr or self._closed:
            return
        nav_fn = _vtable_fn(
            self._webview_ptr,
            self._WV_NAVIGATE,
            ctypes.c_long,
            wintypes.LPCWSTR,
        )
        hr = nav_fn(self._webview_ptr, normalized)
        if hr == S_OK:
            self._current_url = normalized

    def reload(self) -> None:
        """현재 웹 페이지를 새로고침합니다."""
        if not self._webview_ptr or self._closed:
            return
        reload_fn = _vtable_fn(
            self._webview_ptr,
            self._WV_RELOAD,
            ctypes.c_long,
        )
        reload_fn(self._webview_ptr)

    def execute_script(self, script: str) -> bool:
        """현재 WebView2 문서 컨텍스트에서 JavaScript를 비동기로 실행합니다."""
        if not self._webview_ptr or self._closed or not script:
            return False
        exec_fn = _vtable_fn(
            self._webview_ptr,
            self._WV_EXECUTE_SCRIPT,
            ctypes.c_long,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
        )
        hr = exec_fn(self._webview_ptr, script, None)
        return hr == S_OK

    def get_source_url(self) -> str:
        """현재 WebView2가 표시 중인 실제 URL을 조회합니다."""
        if not self._webview_ptr or self._closed:
            return self._pending_url or self._current_url

        uri_ptr = ctypes.c_void_p()
        get_src = _vtable_fn(
            self._webview_ptr,
            self._WV_GET_SOURCE,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = get_src(self._webview_ptr, ctypes.byref(uri_ptr))
        if hr != S_OK or not uri_ptr.value:
            return self._current_url or self._pending_url

        try:
            return ctypes.wstring_at(uri_ptr.value)
        finally:
            ole32 = ctypes.windll.ole32
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree(uri_ptr.value)

    def close(self) -> None:
        """WebView2 컨트롤러와 COM 참조를 안전하게 해제합니다."""
        if self._closed:
            return
        self._closed = True

        if self._controller_ptr:
            try:
                _vtable_fn(self._controller_ptr, self._CTRL_CLOSE, ctypes.c_long)(
                    self._controller_ptr
                )
            except Exception:  # noqa: BLE001
                pass

        if self._webview_ptr:
            try:
                _com_release(self._webview_ptr)
            except Exception:  # noqa: BLE001
                pass
            self._webview_ptr = 0

        if self._controller_ptr:
            try:
                _com_release(self._controller_ptr)
            except Exception:  # noqa: BLE001
                pass
            self._controller_ptr = 0


# ---------------------------------------------------------------------------
# 노트북 화면용 로그인 / 상호작용 팝업 창
# ---------------------------------------------------------------------------
class WebLoginPopup:
    """노트북 화면에서 웹 페이지 로그인 및 메뉴 조작을 수행하는 WebView2 팝업 창.

    외부 디스플레이 슬롯과 동일한 UserDataFolder 프로필을 공유하므로,
    이 창에서 로그인 후 닫으면 외부 디스플레이에 로그인 세션이 즉시 반영됩니다.
    """

    def __init__(
        self,
        parent: tk.Misc,
        initial_url: str,
        title: str = "웹 로그인 / 조작 (프로필 공유)",
        on_apply_url: Callable[[str], None] | None = None,
        on_closed: Callable[[], None] | None = None,
    ) -> None:
        self._parent = parent
        self._on_apply_url = on_apply_url
        self._on_closed = on_closed
        self._host: WebView2Host | None = None
        self._poll_job: str | None = None

        win = tk.Toplevel(parent)
        win.title(title)
        win.geometry("1100x760")
        win.minsize(640, 420)
        self._window = win

        # 상단 주소창 및 제어 툴바
        toolbar = ttk.Frame(win, padding=(8, 6))
        toolbar.pack(fill=tk.X)

        ttk.Label(toolbar, text="URL:").pack(side=tk.LEFT, padx=(0, 4))
        self._url_var = tk.StringVar(value=normalize_web_url(initial_url))
        self._url_entry = ttk.Entry(toolbar, textvariable=self._url_var)
        self._url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self._url_entry.bind("<Return>", lambda _e: self._navigate_from_entry())

        ttk.Button(toolbar, text="이동", command=self._navigate_from_entry).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(toolbar, text="새로고침", command=self._reload).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(
            toolbar,
            text="현재 URL 슬롯에 적용",
            command=self._apply_current_url,
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(toolbar, text="완료 (닫기)", command=self.close).pack(side=tk.LEFT)

        self._info_var = tk.StringVar(
            value="이 창에서 로그인하면 쿠키가 저장되어 외부 디스플레이 슬롯에 공유됩니다."
        )
        ttk.Label(
            win,
            textvariable=self._info_var,
            foreground="#444444",
            padding=(8, 0, 8, 4),
        ).pack(fill=tk.X)

        # 하단 WebView2 임베딩 컨테이너 프레임
        self._host_frame = tk.Frame(win, bg="black")
        self._host_frame.pack(fill=tk.BOTH, expand=True)

        win.update_idletasks()
        self._host = WebView2Host(
            parent_hwnd=self._host_frame.winfo_id(),
            width=max(1, self._host_frame.winfo_width()),
            height=max(1, self._host_frame.winfo_height()),
            initial_url=initial_url,
            zoom_factor=1.0,
            on_ready=self._on_webview_ready,
            on_error=self._on_webview_error,
        )

        self._host_frame.bind("<Configure>", self._on_frame_resize)
        win.bind("<Configure>", self._on_window_move)
        win.protocol("WM_DELETE_WINDOW", self.close)

    def _on_webview_ready(self) -> None:
        self._info_var.set(
            "준비 완료 — 로그인 후 [완료 (닫기)]를 누르면 외부 디스플레이 슬롯이 자동 새로고침됩니다."
        )
        self._schedule_url_sync()

    def _on_webview_error(self, message: str) -> None:
        self._info_var.set(f"오류: {message}")

    def _on_frame_resize(self, event: tk.Event) -> None:
        if self._host is not None:
            self._host.set_bounds(event.width, event.height)

    def _on_window_move(self, _event: tk.Event) -> None:
        if self._host is not None:
            self._host.notify_parent_position_changed()

    def _navigate_from_entry(self) -> None:
        if self._host is not None:
            url = normalize_web_url(self._url_var.get())
            if url:
                self._url_var.set(url)
                self._host.navigate(url)

    def _reload(self) -> None:
        if self._host is not None:
            self._host.reload()

    def _apply_current_url(self) -> None:
        """현재 탐색된 페이지의 URL을 컨트롤러 슬롯 입력칸에 반영합니다."""
        url = (
            self._host.get_source_url()
            if self._host is not None
            else self._url_var.get()
        )
        url = normalize_web_url(url)
        if url:
            self._url_var.set(url)
            if self._on_apply_url is not None:
                self._on_apply_url(url)
            self._info_var.set(f"슬롯 URL 반영됨: {url}")

    def _schedule_url_sync(self) -> None:
        """로그인 리다이렉트 등으로 바뀐 현재 URL을 주소창에 주기적으로 동기화합니다."""
        if not self._window.winfo_exists():
            return
        if self._host is not None and self._host.is_ready:
            # 사용자가 주소창을 직접 입력 중이 아닐 때만 최신 URL 반영
            if self._window.focus_get() is not self._url_entry:
                current = self._host.get_source_url()
                if current and current != "about:blank" and current != self._url_var.get():
                    self._url_var.set(current)
        self._poll_job = self._window.after(800, self._schedule_url_sync)

    def close(self) -> None:
        """팝업 창과 WebView2 리소스를 정리하고 닫힘 콜백을 호출합니다."""
        if self._poll_job is not None:
            try:
                self._window.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None

        if self._host is not None:
            self._host.close()
            self._host = None

        try:
            if self._window.winfo_exists():
                self._window.destroy()
        except tk.TclError:
            pass

        if self._on_closed is not None:
            self._on_closed()
