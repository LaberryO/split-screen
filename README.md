# split-screen

노트북에서 **HDMI**로 연결된 **사이니지(또는 TV)**에 외부 프로그램 창을 **1 / 2 / 3 / 4 / 6분할**로 출력하는 Windows 화면 분할 프로그램입니다.  
Windows 디스플레이 해상도를 변경하지 않고(EDID 기준 유지), 분할된 각 화면이 **독립적인 비율(Aspect Ratio)**과 **제목 표시줄 숨김/크롭 설정**을 가집니다.

---

## 1. 사전 준비 (HDMI 연결)

1. 노트북과 사이니지(TV)를 **HDMI 케이블**로 연결합니다.
2. Windows에서 `Win + P`를 눌러 디스플레이 모드를 **확장(Extend)**으로 설정합니다.
   - **노트북 화면**: 설정 컨트롤러 및 원본 프로그램 조작
   - **사이니지 화면**: 분할 출력 전용 (별도 조작 불필요)
3. 사이니지에 띄울 외부 프로그램(브라우저, PPT, 동영상 플레이어 등)을 미리 실행해 둡니다.

---

## 2. 실행 방법

### 방법 A. 배포용 실행 파일 (`.exe`)로 실행 *(Python 미설치 PC 가능)*
1. `.build/` 폴더의 압축 파일(예: `split-screen-v0.0.3.zip`)을 원하는 위치에 압축 해제합니다.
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
   - 각 탭에서 아래 항목을 **서로 독립적으로** 설정할 수 있습니다:
     - **대상 창**: 해당 영역에 표시할 외부 프로그램 창 선택
     - **독립 비율**: `원본 비율 유지`, `16:9`, `16:10`, `4:3`, `9:16 (세로)`, `1:1`, `영역 꽉 채우기 (Fill)`, `사용자 지정 (Custom)`
     - **제목 표시줄/테두리 자동 숨김 (Client Area Only)**: OS 기본 타이틀바와 외곽 테두리를 자동 제거
     - **추가 크롭(px) & 상단 크롭 프리셋**: Chrome/Edge의 탭바·주소창·북마크바 등을 잘라낼 때 사용 (`0px`, `Chrome 탭+주소창 88px`, `Chrome + 북마크 120px` 버튼 및 스핀박스 조절)
   - *출력이 이미 켜져 있는 상태에서 값을 바꾸면 사이니지 화면에 즉시 반영됩니다.*

4. **공통 출력 옵션**
   - **사이니지 창 항상 위 (Topmost)**: 사이니지 화면에서 다른 창이나 작업표시줄에 가리지 않도록 유지
   - **출력 중 절전/화면 꺼짐 방지** *(기본 해제)*: 장시간 사이니지 운영 시 필요한 경우에만 체크합니다. 출력 중지 또는 프로그램 종료 시 OS 절전 설정(`SetThreadExecutionState`)이 자동으로 원상복구됩니다.

5. **출력 시작 및 종료**
   - **`사이니지 출력 시작 / 적용`** 버튼을 눌러 출력을 시작합니다.
   - 종료 시 노트북 컨트롤러의 **`출력 중지`** 버튼을 누르거나, 사이니지 화면에서 **`ESC`** 키를 누릅니다.

---

## 4. 운영 팁 및 주의사항

- **Chrome/Edge 탭바 없이 깔끔하게 띄우기 (권장)**  
  아래처럼 Chrome 앱 모드로 실행하면 전체화면(`F11`)이나 수동 크롭 없이도 탭바·주소창이 없는 순수 웹 창이 열립니다.
  ```powershell
  start chrome --app=https://원하는주소
  ```
- **원본 창 최소화 및 가림 주의**  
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

# 빌드 후 ./.build/ ZIP 패키징까지 한 번에 실행
uv run python scripts/run_build.py --package
uv run python scripts/run_build.py --package --current
```

### 빌드 결과물 ZIP 패키징 (`scripts/package_build.py`)
```powershell
# 기본: git 최신 태그의 다음 버전으로 자동 생성 ({appName}-{version}.zip, 예: split-screen-v0.0.3.zip)
# ./.build/ 에 동일 버전이 이미 존재하면 다음 버전으로 자동 증가 후 경고 출력
uv run python scripts/package_build.py

# 현재 버전 그대로 패키징 (git 최신 태그 버전 유지, 예: split-screen-v0.0.2.zip)
uv run python scripts/package_build.py --current

# 출력 파일명 직접 지정
uv run python scripts/package_build.py --name split-screen-custom.zip
```
