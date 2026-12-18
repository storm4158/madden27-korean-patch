"""Caption window: frameless, click-through, always on top, never takes focus, no taskbar entry.

Thread-safe entry point: CaptionOverlay.post(event_dict) (may be called from any thread).

Display rules (kocap.capstyle):
  * long Korean lines are split at natural boundaries into chunks of at most `max_lines` lines, and the chunks are
    shown one after another in step with the speech (clip duration = end_s - start_s of the event);
  * two caption slots (CAP2): commentary (everything except the 'pa' bank) at the style position, and the PA announcer
    in a smaller, lighter slot right above it; each slot has its own queue (capstyle.Lane): a new caption waits until
    the one on screen has shown its last chunk for its minimum time (bounded wait, stale ones skipped);
  * banks listed in the style's skip_banks (default cadence, pchat = players' voices) are never shown;
  * look and position come from a style preset + caption_display.json + CLI overrides, re-read while running;
  * speaker colours (CAP5): commentary chunks of the play-by-play caster / the analyst are drawn in caster_color /
    analyst_color (who speaks when: kocap/speakers.py table), PA-announcer lines in pa_text_color.
  * line-by-line reveal (CAP8): a two-line chunk shows its first line first and adds the second line when that part is
    spoken (box and line slots stay fixed; timing from the speech pauses of the original audio, kocap/pauses.py);
    style key line_reveal, tray menu toggle.
Default position: top centre (clear of the play-call menu, the score bug and the pre-snap prompts).

The painting helpers (caption_font, band_geometry, layout_chunks, paint_caption) are also used by
devtools/render_caption_samples.py to draw the same captions onto recorded game frames.
"""
import logging
import os
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import capstyle

log = logging.getLogger('kocap.display')

def _font_files(prefix):
    """Caption font(s) made by the installer in %LOCALAPPDATA%\\MaddenKR\\fonts (see paths.py); none -> Malgun Gothic."""
    import glob as _glob
    from . import paths
    d = paths.font_dir()
    out = [os.path.join(d, prefix + '_named.ttf'), os.path.join(d, prefix + '_static.ttf')]
    out += sorted(_glob.glob(os.path.join(d, prefix + '*.ttf')) + _glob.glob(os.path.join(d, prefix + '*.otf')))
    return out


FONT_FILES = {
    'seol_bold': _font_files('seolsans_bold'),
    'seol_black': _font_files('seolsans_black'),
}
SEOL_CANDIDATES = FONT_FILES['seol_bold']          # kept for older callers
_family_cache = {}


def resolve_family(name):
    """-> (family, needs_bold).  Seol Sans files carry the weight in the face itself; Malgun needs Bold."""
    if name in _family_cache:
        return _family_cache[name]
    fam = None
    for p in FONT_FILES.get(name, []):
        if os.path.exists(p):
            fid = QtGui.QFontDatabase.addApplicationFont(p)
            fams = QtGui.QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if fams:
                fam = (fams[0], False)
                log.info('caption font: %s (%s)', fams[0], p)
                break
    if fam is None:
        if name in FONT_FILES or name.lower() in ('malgun', 'malgun gothic'):
            fam = ('Malgun Gothic', True)
            if name in FONT_FILES:
                log.info('caption font: no Seol Sans file in the fonts folder -> Malgun Gothic')
        else:
            fam = (name, True)
    _family_cache[name] = fam
    return fam


def caption_font_family(prefer_seol=True):
    return resolve_family('seol_bold' if prefer_seol else 'malgun')[0]


def _scale(screen_rect):
    return screen_rect.height() / 1080.0


def caption_font(style, screen_rect):
    fam, bold = resolve_family(style['font'])
    f = QtGui.QFont(fam)
    f.setBold(bold)
    f.setPixelSize(max(16, round(style['font_px'] * _scale(screen_rect))))
    f.setHintingPreference(QtGui.QFont.PreferNoHinting)
    return f


def _metrics(style, screen_rect, font):
    s = _scale(screen_rect)
    fm = QtGui.QFontMetricsF(font)
    ui_w = min(screen_rect.width(), screen_rect.height() * 16 / 9)
    text_w = ui_w * style['max_width']
    pad_x, pad_y = 0.55 * font.pixelSize(), 0.30 * font.pixelSize()
    line_h = font.pixelSize() * style['line_gap']
    extra = (style['outline_px'] + style['shadow_px']) * s + 2
    return fm, text_w, pad_x, pad_y, line_h, extra


def band_geometry(style, screen_rect, font):
    """Window rectangle (screen coordinates) that can hold a full max_lines caption at the chosen position."""
    s = _scale(screen_rect)
    _fm, text_w, pad_x, pad_y, line_h, extra = _metrics(style, screen_rect, font)
    w = round(text_w + 2 * pad_x + 2 * extra)
    h = round(style['max_lines'] * line_h + 2 * pad_y + 2 * extra)
    x = screen_rect.x() + (screen_rect.width() - w) // 2
    pos = style['position']
    if pos == 'bottom':
        y = screen_rect.y() + screen_rect.height() - round(style['margin_px'] * s) - h
    elif pos == 'upper':
        y = screen_rect.y() + round(style['upper_y'] * screen_rect.height())
    else:
        y = screen_rect.y() + round(style['margin_px'] * s)
    return QtCore.QRect(x, y, w, h)


def panel_geometry(style, screen_rect, font, pa_font=None):
    """-> (window QRect in screen coordinates, commentary band QRectF, PA band QRectF or None), bands in window
    coordinates.  Commentary band = band_geometry() (same place as before); the PA band is directly above it (the
    window grows upward; for position 'top' the commentary band moves down by the PA band so nothing leaves the
    screen).  The PA space is reserved whether or not a PA caption is showing, so nothing jumps."""
    base = band_geometry(style, screen_rect, font)
    if pa_font is None:
        return base, QtCore.QRectF(0, 0, base.width(), base.height()), None
    s = _scale(screen_rect)
    pst = capstyle.pa_style(style)
    _fm, text_w, pad_x, pad_y, line_h, extra = _metrics(pst, screen_rect, pa_font)
    pw = round(text_w + 2 * pad_x + 2 * extra)
    ph = round(pst['max_lines'] * line_h + 2 * pad_y + 2 * extra)
    gap = round(style['pa_gap_px'] * s)
    w = max(base.width(), pw)
    if style['position'] == 'top':
        win_y = base.y()
    else:
        win_y = base.y() - ph - gap
    win = QtCore.QRect(screen_rect.x() + (screen_rect.width() - w) // 2, win_y, w, ph + gap + base.height())
    comm = QtCore.QRectF((w - base.width()) / 2, ph + gap, base.width(), base.height())
    pa = QtCore.QRectF((w - pw) / 2, 0, pw, ph)
    return win, comm, pa


def layout_chunks(text, style, screen_rect, font):
    """-> list of chunks, each a list of display lines."""
    fm, text_w, *_ = _metrics(style, screen_rect, font)
    measure = fm.horizontalAdvance
    fits = capstyle.chunk_fits(measure, text_w, style['max_lines'])
    chunks = capstyle.split_chunks(' '.join(text.split()), fits)
    return [capstyle.wrap_balanced(c, measure, text_w, style['max_lines']) for c in chunks]


def paint_caption(p, style, screen_rect, font, lines, band, color=None, box_lines=None):
    """Draw lines inside band (QRectF in painter coordinates): box sized to the text, text centred.
    color: text colour (default style['text_color']).
    box_lines (CAP8, line-by-line reveal): the box and the line slots are sized for these lines (the final ones) while
    only `lines` (the first ones) are drawn, so the box does not move when the next line is added.
    The box hugs the screen edge it is anchored to (bottom position grows upward)."""
    if not lines:
        return
    box_lines = box_lines if box_lines and len(box_lines) >= len(lines) else lines
    s = _scale(screen_rect)
    fm, _tw, pad_x, pad_y, line_h, extra = _metrics(style, screen_rect, font)
    paths, widest = [], 0.0
    for ln in lines:
        lp = QtGui.QPainterPath()
        lp.addText(0, 0, font, ln)
        paths.append(lp)
        widest = max(widest, fm.horizontalAdvance(ln))
    for ln in box_lines[len(lines):]:
        widest = max(widest, fm.horizontalAdvance(ln))
    box_w, box_h = widest + 2 * pad_x, len(box_lines) * line_h + 2 * pad_y
    bx = band.x() + (band.width() - box_w) / 2
    by = band.y() + extra if style['position'] != 'bottom' else band.bottom() - extra - box_h
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    if style['box_opacity'] > 0:
        c = QtGui.QColor(style['box_color'])
        c.setAlphaF(style['box_opacity'])
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(c)
        r = style['box_radius_px'] * s
        p.drawRoundedRect(QtCore.QRectF(bx, by, box_w, box_h), r, r)
    # baseline of the first line: centre the glyph block vertically in its line slot
    asc, desc = fm.ascent(), fm.descent()
    y0 = by + pad_y + (line_h - (asc + desc)) / 2 + asc
    full = QtGui.QPainterPath()
    full.setFillRule(QtCore.Qt.WindingFill)    # Seol Sans glyphs have overlapping contours: OddEvenFill leaves holes
    for i, lp in enumerate(paths):
        lp.translate(band.x() + (band.width() - fm.horizontalAdvance(lines[i])) / 2, y0 + i * line_h)
        full.addPath(lp)
    ow = style['outline_px'] * s
    oc = QtGui.QColor(style['outline_color'])
    if style['shadow_px'] > 0:
        sh = QtGui.QPainterPath(full)
        sh.setFillRule(QtCore.Qt.WindingFill)
        sh.translate(style['shadow_px'] * s, style['shadow_px'] * s)
        sc = QtGui.QColor(0, 0, 0, 150)
        p.setPen(QtGui.QPen(sc, 2 * ow + 1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
                 if ow > 0 else QtCore.Qt.NoPen)
        p.setBrush(sc)
        p.drawPath(sh)
    if ow > 0:
        oc.setAlpha(240)
        p.setPen(QtGui.QPen(oc, 2 * ow, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(full)
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(color or style['text_color']))
    p.drawPath(full)


class _Bridge(QtCore.QObject):
    event = QtCore.Signal(object)


class CaptionOverlay(QtWidgets.QWidget):
    TICK_MS = 50

    def __init__(self, screen_index=0, offset_px=None, font_family=None, size_ratio=None, style=None,
                 config_file=None, overrides=None, speakers=None, pauses=None):
        super().__init__()
        self.speakers = speakers               # kocap.speakers.SpeakerTable or None (CAP5)
        self.pauses = pauses                   # kocap.pauses.PauseTable or None (CAP8)
        self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint
                            | QtCore.Qt.WindowTransparentForInput | QtCore.Qt.WindowDoesNotAcceptFocus
                            | QtCore.Qt.NoDropShadowWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.config_file = config_file
        self.overrides = dict(overrides or {})
        if screen_index:
            self.overrides.setdefault('screen', screen_index)
        if font_family:                        # legacy argument (--malgun)
            self.overrides.setdefault('font', font_family)
        if offset_px is not None:              # legacy --offset: px above the bottom edge
            self.overrides.setdefault('position', 'bottom')
            self.overrides.setdefault('margin_px', offset_px)
        self._cfg_mtime = None
        self.style_ = style or self._load_style()
        self._font, self._pa_font, self._screen_rect = None, None, None
        self._pa_style = capstyle.pa_style(self.style_)
        self._comm_band = self._pa_band = None
        self.lane_c = capstyle.Lane('comm', lambda t: layout_chunks(t, self.style_, self._screen_rect, self._font))
        self.lane_p = capstyle.Lane('pa', lambda t: layout_chunks(t, self._pa_style, self._screen_rect, self._pa_font))
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.cfg_timer = QtCore.QTimer(self)
        self.cfg_timer.timeout.connect(self._check_config)
        if config_file:
            self.cfg_timer.start(2000)
        self.bridge = _Bridge()
        self.bridge.event.connect(self.show_event)
        self._apply_geometry()

    @property
    def lines(self):                           # commentary slot lines (kept for older callers)
        return self.lane_c.lines

    # ---- style / config
    def _load_style(self):
        cfg = capstyle.read_config(self.config_file) if self.config_file else {}
        try:
            self._cfg_mtime = os.path.getmtime(self.config_file) if self.config_file else None
        except OSError:
            self._cfg_mtime = None
        return capstyle.resolve_style(cfg, self.overrides)

    def _check_config(self):
        try:
            m = os.path.getmtime(self.config_file)
        except OSError:
            m = None
        if m != self._cfg_mtime:
            self.set_style(self._load_style())
            log.info('display style reloaded: preset %s, position %s, pa slot %s, skip banks %s, line reveal %s',
                     self.style_['preset'], self.style_['position'], 'on' if self.style_['pa_enabled'] else 'off',
                     ','.join(sorted(capstyle.skip_bank_set(self.style_))) or '-',
                     'on' if self.style_['line_reveal'] else 'off')

    def set_style(self, style):
        self.style_ = style
        self._apply_geometry()
        for lane in (self.lane_c, self.lane_p):    # re-flow what is on screen with the new style, keep its timing
            if lane.cur is not None:
                lane.cur['style'] = style
            lane.relayout(time.monotonic())
        if not self.style_['pa_enabled']:
            self.lane_p.clear()
        self._tick()

    def save_choice(self, **kv):
        """Tray menu choice: store it in the config file.  Command-line display options are folded into the file
        at the same time (otherwise they would keep overriding the choice).  Picking a preset resets the per-key
        tweaks (except screen / font) so the preset shows as designed."""
        if not self.config_file:
            self.overrides.update(kv)
        elif 'preset' in kv:
            keep = {k: v for k, v in capstyle.read_config(self.config_file).items()
                    if k in ('screen', 'font', 'pa_enabled', 'skip_banks', 'speaker_colors', 'caster_color',
                             'analyst_color', 'pa_text_color', 'line_reveal', 'line_reveal_min_s', 'pause_snap_s',
                             'pa_pause_snap_s', 'pause_chunk_snap', 'line_reveal_split_single')}
            keep.update({k: v for k, v in self.overrides.items() if k in ('screen', 'font')})
            capstyle.write_config(self.config_file, dict(keep, **kv), replace=True)
            self.overrides = {}
        else:
            capstyle.write_config(self.config_file, dict(self.overrides, **kv))
            self.overrides = {}
        self.set_style(self._load_style())

    def _apply_geometry(self):
        screens = QtGui.QGuiApplication.screens()
        scr = screens[min(max(0, int(self.style_['screen'])), len(screens) - 1)]
        self._screen_rect = scr.geometry()
        self._font = caption_font(self.style_, self._screen_rect)
        self._pa_style = capstyle.pa_style(self.style_)
        self._pa_font = caption_font(self._pa_style, self._screen_rect) if self.style_['pa_enabled'] else None
        self.family = self._font.family()
        self.setFont(self._font)
        g, self._comm_band, self._pa_band = panel_geometry(self.style_, self._screen_rect, self._font, self._pa_font)
        if self.geometry() != g:
            self.setGeometry(g)

    # ---- events
    def post(self, ev):
        self.bridge.event.emit(ev)

    def _log_lane(self, lane):
        for kind, clip, detail in lane.drain_events():
            log.info('%s [%s] %s %s', kind, lane.name, clip, detail)

    @QtCore.Slot(object)
    def show_event(self, ev):
        ko = ev.get('ko')
        if not ko:
            return
        clip_id = ev.get('clip_id', '?')
        bank = capstyle.bank_of(clip_id)
        if bank in capstyle.skip_bank_set(self.style_):
            log.info('skipped: player bank %s %s', bank, clip_id)
            return
        if bank == 'pa' and not self.style_['pa_enabled']:
            log.info('skipped: pa slot off %s', clip_id)
            return
        self._apply_geometry()                 # screen / DPI may have changed
        lane = self.lane_p if bank == 'pa' else self.lane_c
        if lane is self.lane_c and self.style_['speaker_colors'] and self.speakers is not None:
            segs = self.speakers.get(clip_id)
            if segs:
                ev = dict(ev, spk_segs=segs)
        if self.style_['line_reveal'] and self.pauses is not None:      # CAP8: where the speech pauses (None = proportional)
            pinfo = self.pauses.get(clip_id)
            if pinfo:
                ev = dict(ev, pause_info=pinfo)
        lane.offer(ev, time.monotonic(), self.style_)
        self._log_lane(lane)
        self._tick()
        # Lane.offer() already swapped the lane's lines (its own tick result is not returned), so _tick() can report
        # no change while the window is visible: always repaint after an offer or the old caption stays (CAP4 12-17)
        self.update()
        self.timer.start()

    def _tick(self):
        now = time.monotonic()
        changed = False
        for lane in (self.lane_c, self.lane_p):
            if lane.tick(now, self.style_):
                changed = True
            self._log_lane(lane)
        if not (self.lane_c.active or self.lane_p.active):
            self.timer.stop()
        # show/hide from the lanes' state, not only on a change: Lane.offer() already fills lines, so the tick
        # right after an offer reports no change and the window would never be shown (CAP2 hotfix 12-16)
        if self.lane_c.lines or self.lane_p.lines:
            if not self.isVisible():
                self.show()
                self._keep_on_top()
                changed = True
        elif self.isVisible():
            self.hide()
        if changed:
            self.update()

    def _keep_on_top(self):
        """Re-assert topmost without activating (ordinary SetWindowPos on our own window)."""
        if sys.platform != 'win32' or QtGui.QGuiApplication.platformName() != 'windows':
            return
        try:
            import ctypes
            HWND_TOPMOST, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = -1, 0x1, 0x2, 0x10, 0x200
            ctypes.windll.user32.SetWindowPos(int(self.winId()), HWND_TOPMOST, 0, 0, 0, 0,
                                              SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)
        except Exception:                      # noqa: BLE001 - cosmetic only
            pass

    def clear(self):
        self.lane_c.clear()
        self.lane_p.clear()
        self.timer.stop()
        self.hide()

    def paintEvent(self, _e):
        if not (self.lane_c.lines or self.lane_p.lines):
            return
        p = QtGui.QPainter(self)
        if self.lane_p.lines and self._pa_band is not None:
            paint_caption(p, self._pa_style, self._screen_rect, self._pa_font, self.lane_p.lines, self._pa_band,
                          box_lines=self.lane_p.box_lines)
        if self.lane_c.lines:
            paint_caption(p, self.style_, self._screen_rect, self._font, self.lane_c.lines, self._comm_band,
                          capstyle.speaker_color(self.style_, self.lane_c.speaker), box_lines=self.lane_c.box_lines)
        p.end()
