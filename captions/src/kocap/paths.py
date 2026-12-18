"""Where things live (v0.2 distribution; no absolute development paths anywhere).

  APP_DIR    folder of the program: the exe folder when frozen (PyInstaller), else the folder of run_captions.py
  DATA_DIR   APP_DIR\\data      read-only tables shipped with the program (ko\\*.tsv, wm_ids.tsv, speaker.tsv, ...)
  USER_DIR   %LOCALAPPDATA%\\MaddenKR\\captions   settings (caption_display.json) and logs\\ - the program folder
             is never written to
  FONT_DIR   %LOCALAPPDATA%\\MaddenKR\\fonts      caption font made by the installer from the game's Seol Sans
             (seolsans_bold_named.ttf / seolsans_bold_static.ttf); missing -> Malgun Gothic
Environment overrides (tests / portable use): MADDENKR_APP_DIR, MADDENKR_DATA_DIR, MADDENKR_USER_DIR, MADDENKR_FONT_DIR.
"""
import os
import sys


def _local_appdata():
    base = os.environ.get('LOCALAPPDATA')
    if not base:
        base = os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return base


def app_dir():
    p = os.environ.get('MADDENKR_APP_DIR')
    if p:
        return os.path.abspath(p)
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # source layout: src\\kocap\\paths.py -> the folder that holds data\\ is one level above src\\
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # src
    parent = os.path.dirname(here)
    return parent if os.path.isdir(os.path.join(parent, 'data')) else here


def data_dir():
    return os.path.abspath(os.environ.get('MADDENKR_DATA_DIR') or os.path.join(app_dir(), 'data'))


def maddenkr_dir():
    return os.path.join(_local_appdata(), 'MaddenKR')


def user_dir():
    return os.path.abspath(os.environ.get('MADDENKR_USER_DIR') or os.path.join(maddenkr_dir(), 'captions'))


def font_dir():
    return os.path.abspath(os.environ.get('MADDENKR_FONT_DIR') or os.path.join(maddenkr_dir(), 'fonts'))


def log_dir():
    return os.path.join(user_dir(), 'logs')


def ensure_user_dirs():
    for d in (user_dir(), log_dir()):
        os.makedirs(d, exist_ok=True)


def default_ko_glob():
    return os.path.join(data_dir(), 'ko', '*.tsv')


def default_wm_ids():
    return os.path.join(data_dir(), 'wm_ids.tsv')


def default_speakers():
    return os.path.join(data_dir(), 'speaker.tsv')


def default_pauses():
    return os.path.join(data_dir(), 'pauses.tsv')


def default_durations():
    return os.path.join(data_dir(), 'clip_durations.tsv')


def display_config_path():
    return os.path.join(user_dir(), 'caption_display.json')


def default_display_config():
    return os.path.join(data_dir(), 'caption_display.default.json')


def seed_display_config():
    """First run: copy the shipped default look to the user's settings file (never overwrites)."""
    dst, src = display_config_path(), default_display_config()
    if not os.path.exists(dst) and os.path.exists(src):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, 'rb') as f, open(dst, 'wb') as g:
                g.write(f.read())
        except OSError:
            pass
