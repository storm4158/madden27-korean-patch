# 한글패치 설치 프로그램 (소스)

배포판 `MaddenKR_Setup.exe`의 소스입니다. 일반 사용자는 [Releases](../../../releases)에서 받은 zip만 쓰면 됩니다.

## 동작 방식
- 패치 파일(`.krp`)에는 **우리가 바꾼 부분의 차이, 위치, 해시, 압축 설정 기록만** 들어 있습니다. EA 게임 자료·폰트·압축 프로그램은 들어 있지 않습니다.
- 설치할 때 **사용자 PC의 게임 파일을 읽어** 한글판 데이터를 만듭니다. 압축은 게임 폴더에 원래 있는 Oodle 라이브러리를, 폰트는 게임에 들어 있는 폰트를 씁니다.
- 7,600곳의 결과를 **모두 해시로 확인한 뒤에만** 씁니다. 하나라도 다르면 아무것도 쓰지 않습니다.
- 쓰기 전에 원본을 `%LOCALAPPDATA%\MaddenKR\backup_<게임 판>`에 백업하고, 진행 기록을 남깁니다. 중간에 꺼져도 다음 실행 때 이어서 끝내거나 되돌릴 수 있습니다.
- 게임 판(Steam build id)이 패치와 다르면 설치를 거부합니다.

## 구성
| 파일 | 설명 |
|---|---|
| `krpatch/` | 설치 핵심 라이브러리 (상태 확인·만들기·설치·제거·복구) |
| `gui.py` | 한글 설치 화면 (tkinter) |
| `MaddenKR_Setup.spec` | PyInstaller 설정 (폴더형, 관리자 권한 요청) |
| `build_release.py` / `.bat` | exe 빌드와 배포 zip 만들기 |
| `release_files/` | 배포 폴더에 들어가는 설명서·파일 속성 |
| `tests/test_krpatch.py` | 단위 시험 |

## 빌드
Python 3.14, `pyinstaller`, `fonttools==4.68.0`, `zopfli==0.4.3`이 필요합니다. `.krp` 파일은 Releases에서 받아 `build_release.py --krp <경로>`로 지정합니다.

명령줄 사용: `python -m krpatch status|install|uninstall --krp <파일> [--game-dir <게임 폴더>]`

`.krp` 생성 도구는 원본 게임 사본과 작업 기록이 필요한 개발용 도구라 저장소에 넣지 않았습니다.
