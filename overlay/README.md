# 한글 오버레이 (0.1.0)

게임 화면의 영어 문구를 읽어서(Windows OCR) 사전에 있는 문구이면 그 위에 한글을 덮어 보여 주는 프로그램입니다.
게임 메모리와 파일은 건드리지 않고, 인터넷으로 아무것도 보내지 않습니다.

## 준비
- Windows 10(2004 이후)/11
- Windows **영어(English) 문자 인식(OCR)**: 설정 → 시간 및 언어 → 언어 및 지역 → 언어 추가 → English (United States).
  (또는 관리자 PowerShell: `Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0"`)
  - 켤 때 첫 줄에 `OCR en-US+ko`가 보이면 준비된 것입니다.
  - 영어 OCR이 없으면 시작할 때 한국어로 설치 방법을 알려 주고, 한국어 엔진으로 대신 읽습니다(정확도가 떨어짐).
- 매든은 **테두리 없는 창(Borderless)** 모드로 실행합니다.

## 실행
- **배포판(권장, Python 필요 없음):** Releases에서 `MaddenKR_Overlay_0.1.0.zip`을 받아 풀고
  `MaddenKR_Overlay.exe`를 실행합니다. 자세한 사용법은 같이 들어 있는 `오버레이_설명서.txt`를 보세요.
  - 검은 콘솔 창이 오버레이 본체입니다. 끝내기: **Ctrl+Alt+Q** 또는 콘솔 창 닫기.
  - 매든이 아직 안 켜져 있으면 `[쉼]`이라고 나오며 매든 창이 맨 앞에 올 때까지 기다립니다.
  - `--wait-game`을 붙이면 매든 실행을 기다렸다가 시작하고, 매든이 꺼지면 같이 꺼집니다.
- **소스로 직접 실행:**
  ```
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  start_overlay.bat
  ```

## 동작
- 매든 창이 맨 앞에 있을 때만 그 창 안만 읽고, 다른 창으로 바꾸면 숨고 읽기를 멈춥니다(`require_game_foreground`).
- 덮개는 스크린샷·녹화에 찍히지 않습니다(WDA_EXCLUDEFROMCAPTURE).
- 사전(`server_dict.tsv`)에 있는 문구만 바꿉니다. 실행 중에 사전 파일을 바꿔 끼우면 자동으로 다시 읽습니다.
- 처음 보는 문구는 영어로 남고, `unknown.tsv`에 글자로 기록됩니다(문구·횟수·처음/마지막으로 본 시각, 내 PC에만 저장).
- 모든 경로(`dict`, `unknown`, `unknown_crops`, `overlay.trace.path`)는 `overlay_config.json`이 있는 폴더(배포판은 exe 폴더) 기준입니다.

## 개인 정보 관련 기본값
| 설정 | 기본값 | 설명 |
|---|---|---|
| `unknown` | `unknown.tsv` | 미번역 문구 기록(켜짐). 제보에 씀 |
| `unknown_crops` | `""` (꺼짐) | 폴더 이름을 적으면 미번역 줄 주변 화면 조각 그림도 저장. 계정 이름이 찍힐 수 있어 기본 꺼짐 |
| `overlay.trace.enabled` | `false` | 덮개 동작 진단 기록(`work/overlay_trace.tsv`, 글 내용은 안 씀). 버그 조사 때만 |
| `privacy_zones` | 화면 오른쪽 아래 | `--once` 시험 저장 그림에서 계정 ID 영역을 모자이크 |

## 사전 키우기에 참여하기
플레이 후 `unknown.tsv`를 GitHub 이슈의 "미번역 기록 보내기 (오버레이)" 양식으로 보내 주세요.
보내기 전에 메모장으로 열어 본인 게이머태그·계정 이름(친구·상대 이름 포함)이 들어 있는 줄을 지워 주세요.
첨부가 안 되면 zip으로 압축하거나 확장자를 `.txt`로 바꿔 올려 주세요.

## 사전 형식 (`server_dict.tsv`)
탭으로 나눈 표입니다: `id`, `영어`, `한글`, `종류(label/sentence/template)`, `메모`.
template의 `{n}`(숫자), `{name}`(이름) 같은 자리는 화면 값으로 채워집니다.

## 시험(게임 없이)
```
MaddenKR_Overlay.exe --source 스크린샷.png --once --mode B
```
화면 대신 그림 파일을 한 번 읽어 `out\live_B.png`(한글을 덮은 결과, 계정 ID 영역 모자이크)를 저장합니다.
소스에서는 `python live.py --source ... --once`, 여러 장은 `python offline_render.py "폴더\*.png"`.

## 배포판 만들기 (PyInstaller, onedir)
```
pip install pyinstaller
pyinstaller --noconfirm --onedir --console --name MaddenKR_Overlay --hidden-import offline_render live.py
copy overlay_config.json dist\MaddenKR_Overlay\
copy server_dict.tsv dist\MaddenKR_Overlay\
copy 오버레이_설명서.txt dist\MaddenKR_Overlay\
```
`winrt-runtime`에 PyInstaller 훅이 들어 있어 OCR 부품(`_table.pywinrt`)은 자동으로 같이 묶입니다.
설정·사전은 exe 안에 넣지 않고 exe 옆에 둡니다(사용자가 고치거나 새 사전으로 바꿔 끼울 수 있게).
