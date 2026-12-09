# split-screen

노트북에서 **HDMI**로 연결된 **외부 디스플레이(사이니지/TV)**에 외부 프로그램 창이나 **내장 웹 브라우저(Edge WebView2)**를 **1 / 2 / 3 / 4 / 6분할**로 출력하는 Windows 화면 분할 프로그램입니다.  
Windows 디스플레이 해상도를 변경하지 않고(EDID 기준 유지), 분할된 각 슬롯마다 **외부 창(DWM 미러링)**과 **웹 URL(내장 브라우저)**을 자유롭게 혼합하여 출력할 수 있습니다.

---

## 1. 사전 준비 (HDMI 연결)

1. 노트북과 외부 디스플레이(TV/모니터)를 **HDMI 케이블**로 연결합니다.
2. Windows에서 `Win + P`를 눌러 디스플레이 모드를 **확장(Extend)**으로 설정합니다.
   - **노트북 화면**: 설정 컨트롤러 및 원본 프로그램·로그인 조작
   - **외부 디스플레이**: 분할 출력 전용 (별도 조작 불필요)
3. 외부 창 미러링(`DWM`)으로 띄울 로컬 프로그램(PPT, 동영상 플레이어 등)이 있다면 미리 실행해 둡니다.  
   *(웹 페이지는 별도 브라우저 창을 열지 않고 **`웹 URL (내장 브라우저)`** 모드로 바로 띄울 수 있습니다.)*

---

## 2. 실행 방법

### 방법 A. 배포용 실행 파일 (`.exe`)로 실행 *(Python 미설치 PC 가능)*
1. `.build/` 폴더의 압축 파일(예: `split-screen-v0.0.5.zip`)을 원하는 위치에 압축 해제합니다.
2. 압축 해제된 `split-screen` 폴더 안의 **`split-screen.exe`**를 더블클릭해 실행합니다.

### 방법 B. 개발 환경(`uv`)에서 실행
프로젝트 루트 디렉터리에서 아래 명령어를 실행합니다.

```powershell
uv run split-screen
```

또는 모듈 직접 실행:

```powershell
uv run python -m split_screen
```

---

## 3. 화면별 사용 순서

1. **출력 디스플레이 선택 (HDMI / EDID)**
   - HDMI로 연결된 보조 디스플레이가 목록 최상단에 자동 선택됩니다.
   - 하단에서 장치명, 연결 방식(HDMI), 현재 해상도, EDID 네이티브 해상도 및 비율을 확인할 수 있습니다.
   - 케이블을 나중에 연결했거나 새 프로그램을 띄웠다면 **`새로고침`** 버튼을 누릅니다.

2. **분할 레이아웃 선택**
   - 드롭다운에서 원하는 분할 방식을 선택합니다:
     - `1분할 (전체화면)` (`1×1`)
     - `2분할 - 좌/우 (Half)` (`1×2`, 기본값)
     - `2분할 - 상/하 (Half)` (`2×1`)
     - `3분할 - 좌/중/우` (`1×3`)
     - `4분할 - 격자 (2x2 Grid)` (`2×2`)
     - `6분할 - 격자 (2x3 Grid)` (`2×3`)
   - 필요에 따라 **구분선 두께(px)**와 **색상**을 조절합니다. (`0px` 설정 시 구분선 없음)

3. **분할 화면별 독립 설정 (탭 1 ~ N)**
   - 각 탭 상단에서 **소스 유형**을 독립적으로 선택할 수 있습니다.
   - **모드 A. `외부 창 (DWM)`** *(로컬 앱·PPT·영상 등)*
     - **대상 창**: 해당 영역에 미러링할 외부 프로그램 창 선택
     - **`창 비율을 슬롯에 맞추기`**: 원본 창의 크기를 현재 분할 슬롯의 가로:세로 비율에 맞게 자동 리사이즈 (여백·뭉개짐 없이 1:1 출력)
     - **독립 비율**: `원본 비율 유지 (Source)`, `비율 유지 채우기 (Cover)` *(왜곡 없이 넘치는 가장자리만 균등 크롭)*, `16:9`, `16:10`, `4:3`, `9:16 (세로)`, `1:1`, `강제 늘리기 (Stretch)`, `사용자 지정 (Custom)`
     - **제목 표시줄/테두리 자동 숨김 (Client Area Only)**: OS 기본 타이틀바와 외곽 테두리를 자동 제거
     - **추가 크롭 & 상단 크롭 프리셋**: **`DPI 보정 px`** *(배율 자동 보정)* 또는 **`비율 (%)`** *(해상도 무관)* 단위 선택 가능 (`초기화 0`, `Chrome 탭+주소창 88`, `Chrome + 북마크 120` 프리셋 제공)
   - **모드 B. `웹 URL (내장 브라우저)`** *(대시보드·사내 웹·로그인 페이지 등)*
     - **웹 URL**: 표시할 주소 입력 후 `Enter` 또는 **`적용`** (제목 표시줄 없이 슬롯 크기에 자동 반응형 렌더링)
     - **표시 옵션**: **배율(`50%~200%`)**, **자동 새로고침 주기(초, `0`=꺼짐)** 설정
     - **`노트북에서 열기 (로그인/조작)`**: 노트북 화면에 공유 프로필(`%LOCALAPPDATA%\split-screen\webview2_profile`) 기반 팝업 창을 엽니다. 로그인 완료 후 팝업을 닫으면 쿠키가 저장·공유되어 출력 중인 외부 디스플레이 슬롯이 자동 새로고침됩니다. *(팝업 상단의 **`현재 URL 슬롯에 적용`** 버튼으로 이동한 대시보드 주소를 바로 반영할 수 있습니다.)*
     - **`지금 새로고침`**: 해당 웹 슬롯을 즉시 새로고침
   - *출력이 이미 켜져 있는 상태에서 값을 바꾸면 외부 디스플레이에 즉시 반영됩니다.*

4. **공통 출력 옵션**
   - **디스플레이 창 항상 위 (Topmost)**: 외부 디스플레이에서 다른 창이나 작업표시줄에 가리지 않도록 유지
   - **출력 중 절전/화면 꺼짐 방지** *(기본 해제)*: 장시간 운영 시 필요한 경우에만 체크합니다. 출력 중지 또는 프로그램 종료 시 OS 절전 설정(`SetThreadExecutionState`)이 자동으로 원상복구됩니다.

5. **출력 시작 및 종료**
   - **`디스플레이 출력 시작 / 적용`** 버튼을 눌러 출력을 시작합니다.
   - 종료 시 노트북 컨트롤러의 **`출력 중지`** 버튼을 누르거나, 외부 디스플레이 화면에서 **`ESC`** 키를 누릅니다.

---

## 4. 운영 팁 및 주의사항

- **웹 페이지는 `웹 URL (내장 브라우저)` 모드 권장**  
  노트북 화면에 브라우저 창을 띄워두지 않아도 되고, 제목 표시줄 크롭이나 창 가려짐(Occlusion)으로 인한 화면 멈춤 문제가 없습니다.
- **외부 창(DWM) 모드에서 Chrome/Edge를 써야 할 때**  
  아래처럼 Chrome 앱 모드로 실행하면 탭바·주소창이 없는 순수 웹 창이 열립니다.
  ```powershell
  start chrome --app=https://원하는주소
  ```
- **외부 창(DWM) 모드 최소화·가림 주의**  
  Windows DWM 미러링 특성상 원본 프로그램 창을 **최소화**하거나 다른 창으로 **완전히 가리면**, 일부 앱(특히 Chrome/Edge)이 절전을 위해 화면 갱신을 멈출 수 있습니다. 원본 창은 노트북에서 최소화하지 않은 상태로 유지해 주세요.

---

## 5. 개발자용 명령어 (테스트 / 빌드 / 패키징)

### 단위 테스트 실행
```powershell
uv run python -m unittest discover -s tests -v
```

### Nuitka 실행 파일 빌드 (`scripts/run_build.py`)
```powershell
# 기본 빌드 (standalone -> dist/split_screen.dist/split-screen.exe)
uv run python scripts/run_build.py

# 단일 exe로 빌드
uv run python scripts/run_build.py --mode onefile

# 디버깅용 콘솔 창 표시
uv run python scripts/run_build.py --console

# 빌드 후 ./.build/ ZIP 패키징까지 한 번에 실행 (버전 옵션 전달 가능)
uv run python scripts/run_build.py --package            # 기본값(--current): git 최신 태그 버전
uv run python scripts/run_build.py --package --old      # ./.build 기준 최신 버전 덮어쓰기
uv run python scripts/run_build.py --package --new      # git 최신 태그 다음 patch 버전
```

### 빌드 결과물 ZIP 패키징 (`scripts/package_build.py`)
```powershell
# 기본값 (--current / -c): git 최신 태그 버전 그대로 압축
# ./.build/ 내 최신 ZIP 버전과 괴리가 있으면 경고 메시지 출력
uv run python scripts/package_build.py
uv run python scripts/package_build.py --current

# --old: ./.build/ 폴더 기준 가장 최신 버전 파일 그대로 덮어쓰기
uv run python scripts/package_build.py --old

# --new / -n: git 최신 태그 기준 다음 patch 버전으로 압축 (중복 시 자동 증가 + 경고)
uv run python scripts/package_build.py --new

# 출력 파일명 직접 지정
uv run python scripts/package_build.py --name split-screen-custom.zip
```
