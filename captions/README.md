# 중계 해설 자막 프로그램 · 대기 프로그램 (소스, 0.2.2)

배포판의 `MaddenKR_Captions.exe`(자막)와 `MaddenKR_Helper.exe`(대기 프로그램)의 소스입니다. 설치 프로그램이 `data/captions_app.zip`에서 풀어 `%LOCALAPPDATA%\Programs\MaddenKR\`에 설치합니다.

## 동작 방식
- 설치기가 게임의 중계 음성 파일에 **들리지 않는 ID 표식**을 더해 둡니다(`captions.wmx`). 자막 프로그램은 게임이 내는 소리를 듣고(WASAPI loopback) 표식을 읽어, 그 번호에 해당하는 한글 자막 문장을 화면에 띄웁니다. 소리 모양을 비교하는 방식이 아니라서 표식이 있는 클립만 자막이 나옵니다.
- 기본 소리 출력 장치가 바뀌거나 장치가 끊겼다 돌아오면 따라가서 다시 듣습니다.
- 게임 메모리는 건드리지 않고, 인터넷에 접속하지 않습니다.
- 대기 프로그램(`helper/`)은 Qt·numpy 없이 표준 라이브러리만 써서 아주 가볍습니다. 3초마다 `Madden27.exe`를 확인해 게임이 뜨면 자막(과 오버레이)을 켜고, 게임이 끝나면 함께 끕니다. 게임 버전이 설치 때와 달라졌으면 한 번 알립니다.
- 설정·기록은 `%LOCALAPPDATA%\MaddenKR\captions\`에 씁니다. 프로그램 폴더에는 아무것도 쓰지 않습니다.

## 구성
| 경로 | 설명 |
|---|---|
| `src/run_captions.py`, `src/kocap/` | 자막 프로그램 (PySide6): 표식 읽기(`wmdetect.py`, `wmengine.py`), 자막 표 색인·매칭, 화면 표시(`capstyle.py`, `overlay.py`), 트레이 |
| `helper/` | 대기 프로그램(`helper_main.py`)과 Windows 시작 등록(`startup.py`) |
| `captions.spec`, `helper.spec` | PyInstaller 설정 (폴더형) |
| `build_app.py` | 두 프로그램을 빌드해 `dist/captions_app.zip`으로 묶음 |
| `app_version.py` | 버전 번호(여기 한 곳). 빌드가 `version_*.txt`의 번호 자리를 채움 |
| `data/caption_display.default.json` | 첫 실행 때 쓰는 자막 표시 기본 설정 |
| `../assets/` | 프로그램 아이콘 (`MaddenKR.ico`는 두 exe의 아이콘, `MaddenKR_128.png`는 트레이·창 아이콘으로 `build_app.py`가 `data/`에 넣음) |
| `licenses/` | 함께 들어가는 오픈 소스 라이선스 (Qt LGPL·GPL, Apache-2.0, PortAudio 등의 전문은 `../installer/release_files/licenses/`) |

## 데이터 (저장소에 없음)
한글 자막 표(`data/ko/*.tsv`), 표식 번호 표(`wm_ids.tsv`), 화자 표(`speaker.tsv`), 쉬는 곳 표(`pauses.tsv`), 클립 길이 표(`clip_durations.tsv`)는 EA의 게임 데이터에서 파생된 것이라 저장소에 넣지 않았습니다. 배포 zip의 `captions_app.zip` 안에만 들어 있습니다.

## 빌드
Python 3.12, `pyinstaller`, `PySide6`, `numpy`, `PyAudioWPatch`가 필요합니다.
```
python build_app.py --data <자막 표 폴더>
```

## 출처
중계 자막 기능은 다른 분이 공개한 "매든 27 한글 자막 도구"(작성자 예이히밍, 사용 허락 받음)에서 아이디어와 출발점을 얻었습니다. `kocap/features.py`의 소리 처리 기본값과 `kocap/gamewatch.py`의 게임 감시 구조를 참고했고, 코드는 이 프로젝트에서 새로 작성했습니다. 자세한 내용은 [`../installer/release_files/NOTICE_captions.txt`](../installer/release_files/NOTICE_captions.txt)를 보세요.
