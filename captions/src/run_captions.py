r"""Madden NFL 27 Korean commentary captions - v0.2 distribution build (marker path only).

Derived from the development version (ID-marker path, kocap/wmdetect.py + kocap/wmengine.py): a clip whose inaudible ID marker
decodes is captioned ~0.13 s after its speech starts.  The acoustic matcher / index / speech recognition of the
development version are NOT part of this build (no index folder, no --acoustic).

Where things live (kocap/paths.py): tables in <program folder>\\data, settings + logs in %LOCALAPPDATA%\\MaddenKR\\captions,
caption font in %LOCALAPPDATA%\\MaddenKR\\fonts (Seol Sans made by the installer; missing -> Malgun Gothic).

  MaddenKR_Captions.exe --game-pid 1234        # quit when that Madden27.exe process ends (the helper passes this)
  MaddenKR_Captions.exe --test-caption         # show one sample caption for ~8 s and quit (installer "caption test")
  MaddenKR_Captions.exe --list-devices
  MaddenKR_Captions.exe --replay game.wav --offscreen --events-out ev.jsonl --replay-speed 8     # offline check (WAV)
  --wm-ids PATH  --ko GLOB  --speakers PATH  --pauses PATH  --log FILE  --display-config FILE  (override the defaults)
  --style A..F  --position top|upper|bottom  --font-px 44  --box-opacity 0.7  --malgun  --screen N  (display overrides)

Caption look/position: caption_display.json in the settings folder (re-read while running; the tray menu writes it).
Two caption slots: commentary slot + smaller PA-announcer slot above it; banks in skip_banks (default cadence, pchat)
are decoded but not shown.  Speaker colours, line-by-line reveal: see kocap/capstyle.py and the tray menu.
Korean text: TSV files with columns clip_id, ko.  Clips without Korean show nothing.
Run only ONE caption program at a time (a second one exits at once; --replay / --test-caption are exempt).
"""
import argparse
import logging
import os
import sys

sys.dont_write_bytecode = True
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
if not getattr(sys, 'frozen', False):       # source run: app_version.py is next to src\\ (the build bundles it)
    sys.path.insert(1, os.path.dirname(ROOT))
from app_version import VERSION  # noqa: E402


def _fix_std_streams():
    """Windowless run (pythonw / PyInstaller console=False): sys.stdout / sys.stderr are None, and any print() or
    traceback would raise or vanish.  stdout -> devnull, stderr -> logs\\stderr.log (append)."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    if sys.stderr is None:
        try:
            from kocap import paths
            os.makedirs(paths.log_dir(), exist_ok=True)
            sys.stderr = open(os.path.join(paths.log_dir(), 'stderr.log'), 'a', encoding='utf-8', buffering=1)
        except OSError:
            sys.stderr = open(os.devnull, 'w', encoding='utf-8')


_fix_std_streams()


ABOUT_TEXT = (
    '매든 NFL 27 한글 패치 - 중계 해설 자막\n\n'
    '해설 음성에 숨은 표식을 읽어 한글 자막을 띄웁니다. 게임 파일의 음성은 이 프로그램이 읽기만 하며 바꾸지 않습니다.\n\n'
    '이 자막 프로그램은 다른 분이 만든 한글 자막 도구에서 아이디어와 출발점을 얻었으며, '
    '그 작성자의 사용 허락을 받았습니다. 자세한 출처는 설치 폴더의 NOTICE.txt를 보세요.\n\n'
    'Python, PySide6(Qt), numpy, PyAudioWPatch 사용. 이 프로그램은 EA·Madden NFL과 무관한 비공식 팬 제작물입니다.')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ko', action='append', default=None, help='Korean TSV (clip_id, ko); repeatable, globs ok')
    ap.add_argument('--device', default='', help='loopback device index or name part (default: default playback)')
    ap.add_argument('--list-devices', action='store_true')
    ap.add_argument('--screen', type=int, default=None)
    ap.add_argument('--offset', type=int, default=None, help='old option: bottom position, px above the bottom edge '
                    '(at 1080p); same as --position bottom --margin-px N')
    ap.add_argument('--malgun', action='store_true', help='use Malgun Gothic instead of Seol Sans')
    ap.add_argument('--style', default=None, help='display preset A..F (see kocap/capstyle.py PRESETS)')
    ap.add_argument('--position', choices=['top', 'upper', 'bottom'], default=None)
    ap.add_argument('--font-px', type=float, default=None, help='caption glyph size at 1080p')
    ap.add_argument('--box-opacity', type=float, default=None, help='0 = no box .. 1 = solid')
    ap.add_argument('--margin-px', type=float, default=None, help='distance from the top/bottom edge at 1080p')
    ap.add_argument('--display-config', default=None, help='display settings JSON (default caption_display.json)')
    ap.add_argument('--game-pid', type=int)
    ap.add_argument('--replay', help='play an audio file through the engine instead of capturing')
    ap.add_argument('--record', help='also write the captured 16 kHz audio to this WAV (for calibration)')
    ap.add_argument('--show-missing', action='store_true')
    ap.add_argument('--wm-ids', default='', help='marker table (default data\\wm_ids.tsv)')
    ap.add_argument('--test-caption', action='store_true', help='show one sample caption and quit (no capture)')
    ap.add_argument('--notice', default='', help='show this text once as a caption ~4 s after start (helper messages)')
    ap.add_argument('--speakers', default='', help='speaker table (default data\\speaker.tsv)')
    ap.add_argument('--pauses', default='', help='pause table (default data\\pauses.tsv)')
    ap.add_argument('--log', default='', help='log file (default %%LOCALAPPDATA%%\\MaddenKR\\captions\\logs\\captions.log)')
    ap.add_argument('--wm-params', default='')
    ap.add_argument('--events-out', default='')
    ap.add_argument('--replay-speed', type=float, default=1.0)
    ap.add_argument('--block-ms', type=int, default=10, help='capture block (decision granularity), ms')
    ap.add_argument('--offscreen', action='store_true', help='no visible window (automated checks)')
    ap.add_argument('--exit-after', type=float, default=0, help='quit after this many seconds (tests)')
    o = ap.parse_args()
    if o.offscreen:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        try:          # A9: test printout of names like "Piñeiro" on a cp949 console must not raise
            sys.stdout.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    from kocap import paths
    try:
        paths.ensure_user_dirs()
    except OSError:
        pass
    logging.basicConfig(filename=o.log or os.path.join(paths.log_dir(), 'captions.log'), level=logging.INFO,
                        encoding='utf-8', format='%(asctime)s %(message)s')
    sys.excepthook = lambda t, v, tb: logging.getLogger('kocap').error('uncaught', exc_info=(t, v, tb))
    logging.info('MaddenKR captions %s start: app %s, data %s, user %s, fonts %s', VERSION, paths.app_dir(), paths.data_dir(),
                 paths.user_dir(), paths.font_dir())
    mutex = None
    if not (o.replay or o.test_caption or o.list_devices or o.offscreen):
        from kocap.gamewatch import single_instance
        mutex = single_instance(r'Local\MaddenKR_Captions_v02' + os.environ.get('MADDENKR_TEST_TAG', ''))
        if mutex is None:
            logging.info('another caption program is already running; exiting')
            return 0
    paths.seed_display_config()
    from kocap.capture import loopback_devices, LoopbackCapture, FileReplay
    if o.list_devices:
        devs, default = loopback_devices()
        for d in devs:
            print(('* ' if d['index'] == default else '  ') + f"{d['index']}: {d['name']} "
                  f"({int(d['defaultSampleRate'])} Hz, {d['maxInputChannels']} ch)")
        return 0
    import json
    from PySide6 import QtCore, QtGui, QtWidgets
    from kocap import capstyle
    from kocap.wmengine import WmCaptionEngine, WmParams
    from kocap.overlay import CaptionOverlay
    QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    from kocap import paths as _paths
    app_icon = QtGui.QIcon(os.path.join(_paths.data_dir(), 'MaddenKR_128.png'))   # tray / window icon (PNG: no image plugin needed)
    if app_icon.isNull():
        logging.warning('icon file missing: %s', os.path.join(_paths.data_dir(), 'MaddenKR_128.png'))
        app_icon = app.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_MediaVolume)
    app.setWindowIcon(app_icon)
    disp_over = {'preset': o.style, 'position': o.position, 'font_px': o.font_px, 'box_opacity': o.box_opacity,
                 'margin_px': o.margin_px, 'screen': o.screen, 'font': 'malgun' if o.malgun else None}
    if o.offset is not None:
        disp_over.update(position=disp_over['position'] or 'bottom', margin_px=disp_over['margin_px'] or o.offset)
    from kocap.speakers import SpeakerTable, default_path
    speakers = SpeakerTable(o.speakers or default_path())      # background load (CAP5)
    from kocap import pauses as _pauses
    pause_table = _pauses.PauseTable(o.pauses or _pauses.default_path())    # background load (CAP8)
    overlay = CaptionOverlay(config_file=o.display_config or capstyle.config_path(),
                             overrides={k: v for k, v in disp_over.items() if v is not None}, speakers=speakers,
                             pauses=pause_table)
    logging.info('display style: preset %s, position %s, font %s %.0fpx, speaker colours %s (caster %s, analyst %s, '
                 'PA %s; table %s)', overlay.style_['preset'], overlay.style_['position'], overlay.style_['font'],
                 overlay.style_['font_px'], 'on' if overlay.style_['speaker_colors'] else 'off',
                 overlay.style_['caster_color'], overlay.style_['analyst_color'], overlay.style_['pa_text_color'],
                 speakers.path)
    logging.info('line reveal: %s (split long one-line chunks %s, min speech %.1fs, pause snap %.1fs comm / %.1fs pa, '
                 'chunk snap %s; table %s)', 'on' if overlay.style_['line_reveal'] else 'off',
                 'on' if overlay.style_['line_reveal_split_single'] else 'off', overlay.style_['line_reveal_min_s'],
                 overlay.style_['pause_snap_s'], overlay.style_['pa_pause_snap_s'],
                 'on' if overlay.style_['pause_chunk_snap'] else 'off', pause_table.path)
    SAMPLE = {'clip_id': 'test', 'start_s': 0.0, 'commit_s': 0.3, 'end_s': 6.0,
              'ko': '자막 시험입니다. 이 위치와 크기가 괜찮은지 확인해 보세요. 긴 문장은 말에 맞춰 나눠서 보여 줍니다.'}
    if o.test_caption:                   # installer "caption test": one sample caption, no capture, no tables
        QtCore.QTimer.singleShot(600, lambda: overlay.post(dict(SAMPLE)))
        QtCore.QTimer.singleShot(int((o.exit_after or 8) * 1000), app.quit)
        rc = app.exec()
        return rc
    from kocap.durations import ClipDurations
    durations = ClipDurations()          # full clip lengths for caption timing
    ko_paths = o.ko or [paths.default_ko_glob()]
    from kocap.matcher import Params          # only chain_gap is read in marker-only mode (same as the development build)
    params = Params()

    evout = open(o.events_out, 'w', encoding='utf-8') if o.events_out else None
    _keep = ('clip_id', 'start_s', 'commit_s', 'end_s', 'score', 'margin', 'src', 'wm_id', 'n_corr', 'marker_s',
             'wm_why', 'wm_delay_s', 'wall_lag_s', 'ko', 'provisional')

    def write_ev(kind, d):
        if evout is not None:
            evout.write(json.dumps(dict(d, kind=kind), ensure_ascii=False, default=float) + '\n')
            evout.flush()

    def on_caption(ev):
        write_ev('caption', {k: ev[k] for k in _keep if k in ev})
        if not ev.get('ko') and o.show_missing:
            ev = dict(ev, ko=ev.get('en') or ev['clip_id'].rsplit('/', 1)[-1])
        dur = durations.get(ev['clip_id'])
        if dur:
            ev = dict(ev, duration_s=dur)
        if o.offscreen:
            print(f"caption {ev['start_s']:7.2f}s +{ev['delay_s']:.2f}s {ev.get('src', 'ac'):3s} {ev['clip_id']} "
                  f"{ev.get('ko') or ''}", flush=True)
        overlay.post(ev)

    wp = WmParams(**json.loads(o.wm_params)) if o.wm_params else WmParams()
    wp.enabled, wp.acoustic = True, False      # v0.2: marker path only (no index, no matcher)

    def on_wm(d, ent):
        write_ev('decode', {'wm_id': d.wm_id, 'start_s': d.start_s, 'at_s': d.at_s, 'n_corr': d.n_corrected,
                            'conf_db': d.conf_db, 'min_dom_db': d.min_dom_db, 'upgrade': d.upgrade,
                            'clip_id': ent[0] if ent else None})
    wm_ids = o.wm_ids or paths.default_wm_ids()
    engine = WmCaptionEngine(None, ko_paths, params, on_caption=on_caption,
                             on_status=lambda s: logging.info(s), wm_ids=wm_ids,
                             wm_params=wp, durations=durations, on_wm=on_wm)
    logging.info('ID-marker path: on (table %s)', wm_ids)
    logging.info('acoustic path: off (marker only; 1-corrected reads confirmed by context: '
                 'crew/bank clean caption within %.0f s, level >= %.0f dBFS, hold %.1f s); Korean rows %d',
                 wp.wm1_recent_s, wp.wm1_min_db, wp.wm1_hold_s, len(engine.ko))
    if o.replay:
        src = FileReplay(o.replay, engine.queue, speed=o.replay_speed, block_s=o.block_ms / 1000)
    else:
        # the capture opens the device itself, follows the Windows default device and comes back after a device loss;
        # without any device it waits (2026-12-23)
        src = LoopbackCapture(o.device or None, engine.queue, record_path=o.record, block_s=o.block_ms / 1000)
    import time as _time
    # CAP3: hand the interpreter lock over every 2 ms (default 5 ms) so the capture / marker threads never wait long
    # behind a matcher step; capture loss and acoustic lag are reported in the 10 s status line
    sys.setswitchinterval(0.002)
    engine.capture = src
    cpu0, wall0 = _time.process_time(), _time.monotonic()
    engine.start()
    src.start()
    if o.replay:                       # quit 3 s after the file has been played (checked on the GUI thread)
        done = QtCore.QTimer()
        done.timeout.connect(lambda: (not src.is_alive()) and QtCore.QTimer.singleShot(3000, app.quit))
        done.start(500)
    if o.exit_after:
        QtCore.QTimer.singleShot(int(o.exit_after * 1000), app.quit)
    tray = None
    if not o.offscreen and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
        icon = app_icon
        tray = QtWidgets.QSystemTrayIcon(icon)
        tray.setToolTip('Madden NFL 27 한글 패치 - 중계 자막')
        menu = QtWidgets.QMenu()
        pause = menu.addAction('자막 잠시 멈춤')
        pause.setCheckable(True)
        pause.toggled.connect(lambda on: (setattr(engine, 'paused', on), overlay.clear()))
        pa_act = menu.addAction('장내 아나운서 자막 (해설 위 작은 칸)')
        pa_act.setCheckable(True)
        pa_act.triggered.connect(lambda on: overlay.save_choice(pa_enabled=bool(on)))
        spk_act = menu.addAction('해설자 색 구분')
        spk_act.setCheckable(True)
        spk_act.triggered.connect(lambda on: overlay.save_choice(speaker_colors=bool(on)))
        rev_act = menu.addAction('줄 차례 표시 (두 줄 자막을 말에 맞춰 한 줄씩)')
        rev_act.setCheckable(True)
        rev_act.triggered.connect(lambda on: overlay.save_choice(line_reveal=bool(on)))
        pos_menu = menu.addMenu('자막 위치')
        pos_group = QtGui.QActionGroup(pos_menu)
        for key, label in capstyle.POSITIONS.items():
            a = pos_menu.addAction(label)
            a.setCheckable(True)
            a.setData(key)
            pos_group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: overlay.save_choice(position=k))
        sty_menu = menu.addMenu('자막 모양')
        sty_group = QtGui.QActionGroup(sty_menu)
        for key, pr in capstyle.PRESETS.items():
            a = sty_menu.addAction(f"{key}: {pr['_name']}")
            a.setCheckable(True)
            a.setData(key)
            sty_group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: overlay.save_choice(preset=k))
        test = menu.addAction('자막 시험 표시')
        test.triggered.connect(lambda: overlay.post(dict(SAMPLE)))

        def sync_checks():
            pa_act.setChecked(bool(overlay.style_['pa_enabled']))
            spk_act.setChecked(bool(overlay.style_['speaker_colors']))
            rev_act.setChecked(bool(overlay.style_['line_reveal']))
            for a in pos_group.actions():
                a.setChecked(a.data() == overlay.style_['position'])
            for a in sty_group.actions():
                a.setChecked(a.data() == overlay.style_['preset'])
        menu.aboutToShow.connect(sync_checks)
        menu.addSeparator()

        def open_logs():
            try:
                os.startfile(paths.user_dir())
            except OSError:
                pass
        menu.addAction('설정·기록 폴더 열기', open_logs)
        about = menu.addAction('정보 · 출처')
        about.triggered.connect(lambda: QtWidgets.QMessageBox.information(
            None, '매든 한글 자막', ABOUT_TEXT))
        menu.addAction('종료', app.quit)
        tray.setContextMenu(menu)
        tray.show()
    if o.notice:                         # message from the helper (e.g. "the game was updated")
        QtCore.QTimer.singleShot(4000, lambda: overlay.post({
            'clip_id': 'notice', 'start_s': 0.0, 'commit_s': 0.3, 'end_s': 12.0, 'ko': o.notice}))
        if tray is not None:
            QtCore.QTimer.singleShot(1500, lambda: tray.showMessage(
                '매든 한글 패치', o.notice, QtWidgets.QSystemTrayIcon.MessageIcon.Warning, 10000))
    if not o.replay and not o.offscreen:
        # tell the user when captions cannot come (and when they can again): engine.state() is what is really going on
        TROUBLE = {
            'no_device': (5, '소리 장치를 쓸 수 없어 자막을 멈췄습니다. 장치가 다시 연결되면 저절로 이어집니다.'),
            'reopening': (15, '소리 장치를 다시 여는 중입니다. 열리면 자막이 저절로 이어집니다.'),
            'error': (0, '자막 처리에 오류가 되풀이되고 있습니다. 계속 다시 시도합니다. 자세한 내용은 기록 폴더의 captions.log에 있습니다.'),
            'rate': (0, '지금 소리 장치에서는 자막 표식을 읽을 수 없습니다. Windows 소리 설정에서 48000 Hz로 바꿔 주세요.')}
        poll = {'code': 'ok', 'since': _time.monotonic(), 'told': ''}

        def poll_state():
            code, text = engine.state()
            now = _time.monotonic()
            if code != poll['code']:
                poll.update(code=code, since=now)
            if tray is not None:
                tray.setToolTip(f'Madden NFL 27 한글 패치 - 중계 자막\n{text}')
            if code in TROUBLE:
                wait, msg = TROUBLE[code]
                if poll['told'] != code and now - poll['since'] >= wait:
                    poll['told'] = code
                    logging.warning('told the user: %s', msg)
                    if tray is not None:
                        tray.showMessage('매든 한글 자막', msg, QtWidgets.QSystemTrayIcon.MessageIcon.Warning, 10000)
            elif poll['told'] and now - poll['since'] >= 2:
                poll['told'] = ''
                logging.info('told the user: captions go on (%s)', text)
                if tray is not None:
                    tray.showMessage('매든 한글 자막', '자막이 다시 이어집니다.',
                                     QtWidgets.QSystemTrayIcon.MessageIcon.Information, 5000)
        et = QtCore.QTimer()
        et.timeout.connect(poll_state)
        et.start(2000)
    if o.game_pid:
        from kocap.gamewatch import game_pids

        def check():
            try:
                if o.game_pid not in game_pids():
                    logging.info('Madden PID %s ended; quitting', o.game_pid)
                    app.quit()
            except OSError:
                logging.exception('game check failed')
        t = QtCore.QTimer()
        t.timeout.connect(check)
        t.start(1000)
    rc = app.exec()
    src.stop()
    engine.stop()
    src.join(2)
    engine.join(2)
    st = dict(engine.wm_stats, wm_cpu_core=engine.wm_cpu / max(1e-6, engine.hi_s),
              matcher_cpu_core=(engine.matcher.cpu / max(1e-6, engine.audio_s)) if engine.matcher is not None else 0.0,
              audio_s=engine.audio_s if engine.matcher is not None else engine.hi_s,
              process_cpu_core=(_time.process_time() - cpu0) / max(1e-6, _time.monotonic() - wall0),
              wall_s=_time.monotonic() - wall0, **engine.status_numbers())
    logging.info('wm stats %s', st)
    write_ev('stats', st)
    if evout is not None:
        evout.close()
    if tray:
        tray.hide()
    return rc


if __name__ == '__main__':
    sys.exit(main())
