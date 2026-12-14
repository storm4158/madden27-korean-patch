"""krpatch - Madden NFL 27 한글패치 설치 핵심 라이브러리 (KRP1 패치 파일).

공개 API (UI에서 쓰는 것):
    Patcher(krp_path, game_dir=None, backup_dir=None, work_dir=None, jobs=None,
            on_progress=None, on_log=None, allow_running=False, cancel=None)
        .info() / .locate() / .check() / .status() / .install(dry_run=False) / .uninstall(dry_run=False) / .recover()
    PatchError, Problem, STAGES
자세한 설명: tools/dist/README.md"""
__version__ = '0.1.0'

from .patcher import Patcher, PatchError, Problem, STAGES  # noqa: E402,F401
