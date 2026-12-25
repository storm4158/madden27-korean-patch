# 한글 오버레이 (소스, 0.2.2)

게임 화면의 영어 문구를 읽어서(Windows OCR) 사전에 있는 문구이면 그 위에 한글을 덮어 보여 주는 프로그램입니다. 한글패치 설치 프로그램이 선택 항목(기본 켬)으로 설치합니다.
게임 메모리와 파일은 건드리지 않고, 인터넷으로 아무것도 보내지 않습니다.

## 준비
- Windows 10(2004 이후)/11
- Windows **영어(English) 문자 인식(OCR)**: 설정 → 시간 및 언어 → 언어 및 지역 → 언어 추가 → English (United States).
  (또는 관리자 PowerShell: `Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0"`)
  - `MaddenKR_Overlay.exe --check-ocr`의 종료 코드가 0이면 준비된 것입니다(10 = 영어 없음, 11 = OCR 엔진 없음).
  - 영어 OCR이 없으면 한국어 엔진으로 대신 읽어 동작은 하지만 한글로 바뀌는 문구가 크게 줄어듭니다.
- 매든은 **테두리 없는 창(Borderless)** 모드로 실행합니다.

## 실행
- **배포판(권장, Python 필요 없음):** 설치 프로그램이 `%LOCALAPPDATA%\Programs\MaddenKR\overlay\`에 설치하고, 대기 프로그램이 게임이 뜨면 켭니다. 사용법은 같이 들어 있는 `오버레이_설명서.txt`(이 저장소의 [`assets/오버레이_설명서.txt`](assets/오버레이_설명서.txt))를 보세요.
- **소스로 직접 실행:**
  ```
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  start_overlay.bat
  ```

## 동작
- 매든 창이 맨 앞에 있을 때만 그 창 안을 읽고, 다른 창으로 바꾸면 숨고 읽기를 멈춥니다.
- 덮개는 기본 상태에서 스크린샷·녹화에 찍히지 않습니다. 녹화용 모드(Ctrl+Alt+R)를 켜면 찍힙니다(기본 꺼짐).
- 사전(`src/server_dict.tsv`)에 있는 문구만 바꿉니다. 실행 중에 사전 파일을 바꿔 끼우면 자동으로 다시 읽습니다.
- 처음 보는 문구는 영어로 남고, `unknown.tsv`에 글자로 기록됩니다(문구·횟수·처음/마지막으로 본 시각, 내 PC에만 저장).
- 배포판의 기록·설정은 `%LOCALAPPDATA%\MaddenKR\overlay\`에 쌓입니다(`overlay.log`, `unknown.tsv`). 설정은 `overlay_config.json`을 직접 고치기보다 `%LOCALAPPDATA%\MaddenKR\overlay\` 폴더에 `overlay_config.user.json`을 만들어 바꿀 항목만 적으면 다시 설치해도 유지됩니다.
- 화면이 0.5초 멈춰 있으면 1픽셀 옮겨 한 번 더 읽어, 첫 읽기가 놓친 문구를 더합니다(`overlay.second_read`).
- 단축키: Ctrl+Alt+K 켜기/끄기, Ctrl+Alt+Y 모드 전환(B 제자리에 덮기 ↔ A 목록 패널), Ctrl+Alt+T 패널, Ctrl+Alt+U 모르는 줄 기록, Ctrl+Alt+R 녹화용 모드, Ctrl+Alt+Q 끝내기. 트레이 아이콘의 오른쪽 클릭 메뉴로도 고를 수 있습니다.

## 개인 정보 관련 기본값
| 설정 | 기본값 | 설명 |
|---|---|---|
| `unknown` | `unknown.tsv` | 미번역 문구 기록(켜짐). 제보에 씀 |
| `unknown_exclude_account` | `true` | 이 PC의 Windows 계정·컴퓨터 이름이 든 줄은 기록하지 않음 |
| `unknown_exclude_names` | `[]` | 더 빼고 싶은 이름(내 캐릭터 이름 등) |
| `unknown_max_rows` | `8000` | 줄 수 상한. 넘으면 한 번만 나온 오래된 줄부터 정리(정리 전 파일은 `.old1`~`.old3`) |
| `unknown_crops` | `""` (꺼짐) | 폴더 이름을 적으면 미번역 줄 주변 화면 조각 그림도 저장. 계정 이름이 찍힐 수 있어 기본 꺼짐 |
| `overlay.trace.enabled` | `false` | 덮개 동작 진단 기록(글 내용은 안 씀). 버그 조사 때만 |
| `record_mode` | `false` | 녹화용 모드 |
| `privacy_zones` | 화면 오른쪽 아래 | `--once` 시험 저장 그림에서 계정 ID 영역을 모자이크 |

## 사전 키우기에 참여하기
플레이 후 `unknown.tsv`를 GitHub 이슈의 "미번역 기록 보내기 (오버레이)" 양식으로 보내 주세요.
보내기 전에 메모장으로 열어 본인 게이머태그·계정 이름(친구·상대 이름 포함)이 들어 있는 줄을 지워 주세요.
첨부가 안 되면 zip으로 압축하거나 확장자를 `.txt`로 바꿔 올려 주세요.

## 사전 형식 (`src/server_dict.tsv`)
탭으로 나눈 표입니다: `id`, `en`(영어), `ko`(한글), `kind`(label/sentence/template/ignore), 비고. 비고에는 맞춤 표시만 적습니다: `[대문자]`(대문자 글자에만), `[정확]`(틀이 정확히 맞을 때만), `[한줄]`(한 줄일 때만).
`src/words_en.txt`는 영어 낱말 목록으로, 진짜 낱말끼리 글자만 닮았다고 붙지 않게 하는 데 씁니다.
template의 `{n}`(숫자), `{name}`(이름) 같은 자리는 화면 값으로 채워집니다.

## 시험(게임 없이)
```
python src\live.py --source 스크린샷.png --once --mode B
```
화면 대신 그림 파일을 한 번 읽어 `src\out\live_B.png`(한글을 덮은 결과, 계정 ID 영역 모자이크)를 저장합니다. 여러 장은 `python src\offline_render.py "폴더\*.png"`.

## 배포판 만들기
```
pip install -r requirements.txt pyinstaller==6.22.3
python build.py
```
`dist\MaddenKR_Overlay_<버전>.zip`이 만들어지며, 설치기 `build_release.py`의 `--overlay-zip` 입력으로 씁니다.
설정·사전은 exe 안에 넣지 않고 exe 옆에 둡니다(사용자가 고치거나 새 사전으로 바꿔 끼울 수 있게).
