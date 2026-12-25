# 한글패치 설치 프로그램 (소스, 0.2.2)

배포판 `MaddenKR_Setup.exe`의 소스입니다. 일반 사용자는 [Releases](../../../releases)에서 받은 zip만 쓰면 됩니다.

## 동작 방식
- 패치 데이터는 **우리가 바꾼 부분의 차이, 위치, 해시, 조립법**만 담습니다. EA 게임 자료·폰트·압축 프로그램은 들어 있지 않습니다.
  - `data/text.krp` (KRP2): 글자 한글화. 설치할 때 **사용자 PC의 게임 파일을 읽어** 그 자리에서 한글판 데이터를 만듭니다. 압축은 게임 폴더에 원래 있는 Oodle 라이브러리를, 폰트는 게임에 들어 있는 폰트를 씁니다.
  - `data/captions.wmx` (WMX2): 중계 해설 음성에 더할 표식의 차이(XOR). 원본에 XOR해서 쓰고, 다시 XOR하면 원본이 됩니다.
- **알고 있는 원본만 바꿉니다.** 자리마다 원본 지문(pre)과 결과 지문(post)을 두고, 지금 바이트가 원본이면 쓰고, 이미 결과면 그대로 두고, 그 밖이면(이전 패치 흔적·게임 업데이트·손상) 건너뜁니다. 길이는 항상 같습니다. 그래서 게임 판·스토어를 보고 막지 않습니다.
- **위치 따라가기:** 같은 CAS 파일 안에서 옮겨진 데이터는 찾기 표지(앞 12바이트)와 길이 전체의 지문으로 찾아 씁니다.
- **이전 판 위에 덮어 설치:** 설치 기록과 설치 사본의 `text.krp`로 이전 판의 결과를 알아보고, 백업한 원본으로 되돌린 뒤 새 결과를 씁니다(`upgrade.py`). 글꼴 같은 기반 묶음이 바뀌면 그것을 쓰는 글자를 먼저 모두 되돌려 이전 판과 새 판이 섞이지 않게 합니다. 백업이 없는 곳은 이전 결과를 그대로 둡니다.
- **묶음과 선행 조건:** 짝인 데이터(기반 글꼴·글자 크기 표, 메뉴 색인 짝, 바닥 글꼴, 원본·사본 짝)는 구성원이 전부 맞을 때만 씁니다. 하나라도 아니면 묶음 전체를 건너뜁니다(□ 글자 방지).
- 조립 결과는 쓰기 전에 결과 지문과 대조하고, 쓴 뒤에 전부 다시 읽어 확인합니다. 다르면 쓰지 않고 건너뜁니다.
- 쓰기 전에 원본(글자 데이터)을 `%LOCALAPPDATA%\MaddenKR\`에 백업하고, 한 번에 쓸 묶음의 원본을 일지에 먼저 적습니다. 중간에 꺼져도 다음 실행 때 그 구간을 정리하고 이어서 합니다. 이때 지금 바이트가 "쓰기 전", "쓴 뒤", 또는 둘이 섞인 상태일 때만 쓰고, 그 사이 게임 업데이트로 바뀐 곳은 건드리지 않습니다.
- 설치 상태는 `%LOCALAPPDATA%\MaddenKR\state\installed.json`에 기록하며, 제거는 "지금 바이트가 우리 결과인 자리만" 되돌립니다(옮겨진 결과도 찾음). 원본도 우리 결과도 아닌 곳은 세어서 알리고 백업을 남깁니다.

## 구성
| 경로 | 설명 |
|---|---|
| `krpatch/` | 설치 핵심 라이브러리 (게임 폴더 찾기, 상태 판정, 재배치, 묶음, 이전 판 교체, 조립, 쓰기·일지·백업, 제거, 결과 보고). `python -m krpatch ...` 명령줄도 지원 |
| `krpatch/tests/` | 단위 시험 (가짜 게임 폴더로 하므로 게임 자료 불필요) |
| `wmx/` | 자막 표식(`captions.wmx`) 형식과 적용·되돌리기 엔진 (`wmxformat.py`, `wmxengine.py`) |
| `gui.py` | 설치 화면 (tkinter): 시작 → 구성 요소 → 훑기 결과 → 진행 → 결과, 제거. 버전은 `APP_VERSION` 한 줄 |
| `MaddenKR_Setup.spec` | PyInstaller 설정 (폴더형, 관리자 권한 요청, 콘솔 없음) |
| `build_release.py` | exe 빌드 + 데이터·문서 묶기 + 금지 문자열 검사 + 배포 zip + 해시 |
| `../assets/MaddenKR.ico` | 설치기 exe·설치 창·바로가기 아이콘 (`MaddenKR_Setup.spec`이 가리킴) |
| `release_files/` | 배포 폴더에 들어가는 `README.txt`, `NOTICE.txt`, `NOTICE_captions.txt`, `licenses/` |

## 시험
```
python -m unittest discover -s installer/krpatch/tests -v        (저장소 루트에서)
```
Python 3.14(표준 `compression.zstd` 사용)가 필요합니다. 게임의 `oo2core_9_win64.dll`이 있으면 환경 변수 `KRPATCH_TEST_OODLE`에 경로를 주면 Oodle 시험도 같이 돌립니다.

## 빌드
Python 3.14, `pyinstaller`, `fonttools`, `zopfli`가 필요합니다. `text.krp`와 `captions.wmx`는 **저장소에 없습니다**(EA 게임 데이터에서 파생된 것이라 Releases의 zip에만 들어 있습니다). 자막 프로그램 zip은 [`../captions`](../captions/), 오버레이 zip은 [`../overlay`](../overlay/)에서 먼저 만듭니다.
```
python build_release.py --krp <text.krp> --wmx <captions.wmx> [--captions-zip F] [--overlay-zip F] [--out DIR]
```
`.krp`·`.wmx`를 만드는 도구는 원본 게임 사본과 작업 기록이 필요한 개발용 도구라 저장소에 넣지 않았습니다.
