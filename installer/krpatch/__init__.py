"""krpatch - Madden NFL 27 한글 패치 v0.2 설치 핵심 라이브러리 (화면 없음).

공개 API (화면 W6이 쓰는 것) - 자세한 설명: the development notes
    Patcher(data_dir=None, krp_path=None, wmx_path=None, game_dir=None, state_root=None, jobs=None,
            on_progress=None, on_log=None, cancel=None, old_krps=())   old_krps: 이전에 설치한 판의 text.krp
        .info() .locate() .check(write=True, components=('text','captions')) .recover() .status()
        .scan(components=...) .install(components=..., dry_run=False, caption_font_path=None)
        .uninstall(components=..., dry_run=False, keep_backup=False, verified=False)
        .make_caption_font(out_path) .make_record(result=None) .save_record(path, result=None)
    PatchError, PatchCancelled, Problem, STAGES, COMPONENTS
    find_games() -> [GameInfo]          모든 스토어에서 찾은 게임 폴더 후보(유효한 것 먼저)
    locate_game(game_dir=None) -> GameInfo | None
    is_game_dir(path) -> bool
    judge(result) / judge_uninstall(result) -> {'code','level','title','text'}
    Paths(state_root=None), update_component(paths, name, info), purge(paths, logs=False)"""
__version__ = '0.2.2'

from .patcher import (Patcher, PatchError, PatchCancelled, Problem, STAGES, COMPONENTS,  # noqa: E402,F401
                      INSTALLER_VERSION, load_wmx_engine)
from .gamedir import GameInfo, find_games, is_game_dir, read_game_version  # noqa: E402,F401
from .gamedir import locate as locate_game  # noqa: E402,F401
from .report import judge, judge_uninstall, save_record  # noqa: E402,F401
from .statefile import Paths, update_component, purge, load_installed  # noqa: E402,F401
from .journal import Journal, JournalError  # noqa: E402,F401
