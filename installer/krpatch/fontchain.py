"""Korean UI font rebuild from the GAME's own fonts (nothing from the fonts is shipped; only this recipe).

In-process port of tools/kr_pipeline font_tune.py, font_names.py (clone), fonts_r2/build_composite.py and
fonts_r2b/build_r2b.py exactly as chained by qa/DIST/phase1/font_chain.py (PASS, byte-identical). Needs fontTools 4.68.0.

inputs (paths of TTF files extracted from the target's cas files):
  seolsansvar  original Seol Sans variable font (region of the 'body' write)
  dfp          original bold font (region of the 'title' write) - name table source
  resolve-boldcn, shapiro-75heavy, shapiropro-72heavy   game Latin fonts (RES)
outputs: body_R2c.ttf ('body'), title_R2.ttf ('title')

KRP2 (v0.2, W3) additions:
  'kairos' recipe (kind 'kairos'): port of tools/kr_pipeline/fonts_kairos/build_composite_kairos.py - the game's ORIGINAL
      kairossans-cnboldit RES (input 'kairos') + Seol Sans Black (wght 900 instance of input 'seolsansvar') Hangul,
      sheared/scaled; result byte-identical to the applied FONTKAIROS_G1 TTF (sha256 8503ff17...0310).
  make_caption_font(game_dir, out_path, ...): captions app font (Seol Sans Bold static, renamed 'Seol Sans KR Bold')."""
import copy
import io
import os
import struct


def tune(src, ref, out, scale=0.95, latin_x=0.8, hangul_dy=0.0, metric_override=None):
    from fontTools.ttLib import TTFont
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    t = TTFont(src)
    r = TTFont(ref)
    upm = t['head'].unitsPerEm
    rk = upm / 1000.0 * (1000.0 / r['head'].unitsPerEm)
    gs = t.getGlyphSet()
    cmap = t.getBestCmap()
    latin = {g for cp, g in cmap.items() if cp < 0x2E80 or 0xFF01 <= cp <= 0xFF5E}
    glyf = t['glyf']
    hmtx = t['hmtx']
    order = t.getGlyphOrder()
    new = {}
    for name in order:
        sx = scale * (latin_x if name in latin else 1.0)
        sy = scale
        dy = 0.0 if name in latin else hangul_dy
        pen = TTGlyphPen(None)
        tp = TransformPen(pen, (sx, 0, 0, sy, 0, dy))
        rec = DecomposingRecordingPen(gs)
        gs[name].draw(rec)
        rec.replay(tp)
        new[name] = pen.glyph()
        adv, lsb = hmtx[name]
        hmtx[name] = (int(round(adv * sx)), int(round(lsb * sx)))
    for name, g in new.items():
        glyf[name] = g
    t['maxp'].maxComponentDepth = 0
    h, rh = t['hhea'], r['hhea']
    o, ro = t['OS/2'], r['OS/2']
    h.ascent, h.descent, h.lineGap = int(round(rh.ascent * rk)), int(round(rh.descent * rk)), int(round(rh.lineGap * rk))
    o.sTypoAscender, o.sTypoDescender, o.sTypoLineGap = (int(round(ro.sTypoAscender * rk)), int(round(ro.sTypoDescender * rk)),
                                                         int(round(ro.sTypoLineGap * rk)))
    o.usWinAscent, o.usWinDescent = int(round(ro.usWinAscent * rk)), int(round(ro.usWinDescent * rk))
    if metric_override:
        h.ascent, h.descent, h.lineGap = metric_override
        o.sTypoAscender, o.sTypoDescender, o.sTypoLineGap = metric_override
        o.usWinAscent, o.usWinDescent = metric_override[0], -metric_override[1]
    o.sxHeight = int(round(o.sxHeight * scale)) if getattr(o, 'sxHeight', 0) else 0
    o.sCapHeight = int(round(o.sCapHeight * scale)) if getattr(o, 'sCapHeight', 0) else 0
    o.xAvgCharWidth = int(round(o.xAvgCharWidth * scale * latin_x))
    t['head'].flags &= ~(1 << 4)
    t.recalcBBoxes = True
    t.save(out)


def names_clone(src, glyphs, out):
    from fontTools.ttLib import TTFont
    s = TTFont(src)
    g = TTFont(glyphs)
    g['name'] = s['name']
    if 'OS/2' in s and 'OS/2' in g:
        g['OS/2'].usWeightClass = s['OS/2'].usWeightClass
        g['OS/2'].fsSelection = s['OS/2'].fsSelection
    if 'head' in s and 'head' in g:
        g['head'].macStyle = s['head'].macStyle
    g.save(out)


def build_composite(base_p, src_p, out_p, maxk=1.0):
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0
    from fontTools.pens.boundsPen import BoundsPen
    b = TTFont(base_p)
    s = TTFont(src_p)
    if not (b['head'].unitsPerEm == s['head'].unitsPerEm == 1000) or 'CFF ' in b or 'glyf' not in s:
        raise ValueError('font composite preconditions')
    bcm = b.getBestCmap()
    scm = s.getBestCmap()

    def cap(t, cm):
        gs = t.getGlyphSet()
        bp = BoundsPen(gs)
        gs[cm[ord('H')]].draw(bp)
        return bp.bounds[3]
    cap_b, cap_s = cap(b, bcm), cap(s, scm)
    k = min(maxk, cap_s / cap_b)
    glyf = b['glyf']
    hmtx = b['hmtx']
    vmtx = b['vmtx'] if 'vmtx' in b else None
    order0 = list(b.getGlyphOrder())
    if any(glyf[n].isComposite() for n in order0):
        raise ValueError('base has composite glyphs')
    if abs(k - 1.0) > 1e-9:
        for n in order0:
            g = glyf[n]
            if g.numberOfContours > 0:
                g.coordinates.scale((k, k))
                g.coordinates.toInt()
                g.recalcBounds(glyf)
            adv, lsb = hmtx[n]
            hmtx[n] = (int(round(adv * k)), g.xMin if g.numberOfContours > 0 else int(round(lsb * k)))
    sgl = s['glyf']
    smtx = s['hmtx']
    A = bcm[ord('A')]
    vadv = vmtx[A][0] if vmtx else None
    newname = {}
    go = list(order0)
    need = set(scm.values())
    stack = list(need)
    while stack:
        g0 = sgl[stack.pop()]
        if g0.isComposite():
            for comp in g0.components:
                if comp.glyphName not in need:
                    need.add(comp.glyphName)
                    stack.append(comp.glyphName)
    for gname in sorted(need, key=s.getGlyphID):
        newname[gname] = 'r2L_' + gname
    for gname in sorted(need, key=s.getGlyphID):
        nn = newname[gname]
        if nn in glyf:
            raise ValueError('glyph name clash')
        g = copy.deepcopy(sgl[gname])
        if g.isComposite():
            for comp in g.components:
                comp.glyphName = newname[comp.glyphName]
        glyf[nn] = g
        go.append(nn)
        hmtx[nn] = tuple(smtx[gname])
        if vmtx:
            vmtx[nn] = (vadv, 0)
    for st in b['cmap'].tables:
        if not st.isUnicode():
            continue
        for cp, gname in scm.items():
            if st.format in (12, 13) or cp <= 0xFFFF:
                st.cmap[cp] = newname[gname]
    b.setGlyphOrder(go)
    kern = newTable('kern')
    kern.version = 0
    kern.kernTables = []
    for sst in s['kern'].kernTables:
        nt = KernTable_format_0()
        nt.version = 0
        nt.coverage = sst.coverage
        nt.format = 0
        nt.apple = False
        nt.kernTable = {(newname[a], newname[c]): v for (a, c), v in sst.kernTable.items()}
        kern.kernTables.append(nt)
    b['kern'] = kern
    b.recalcBBoxes = True
    tmp = out_p + '.tmp'
    b.save(tmp)
    b.close()
    o = TTFont(base_p)
    n = TTFont(tmp)
    for tag in ('head', 'hhea', 'vhea', 'OS/2', 'post'):
        if tag not in o:
            continue
        for kk, v in vars(o[tag]).items():
            if kk in ('tableTag', 'checkSumAdjustment') or kk.startswith('_'):
                continue
            if tag in ('hhea', 'vhea') and kk.startswith('numberOf'):
                continue
            if tag == 'post' and kk in ('extraNames', 'mapping', 'glyphOrder'):
                continue
            setattr(n[tag], kk, v)
    n['name'] = o['name']
    n.recalcBBoxes = False
    n.recalcTimestamp = False
    n.save(out_p)
    n.close()
    o.close()
    os.remove(tmp)


def space_advance(src, dst, adv):
    """fonts_r2b binary patch: only the U+0020 advance (+ hmtx checksum + head checkSumAdjustment) changes."""
    from fontTools.ttLib import TTFont
    t = TTFont(src)
    cm = t.getBestCmap()
    g = cm[0x20]
    gid = t.getGlyphID(g)
    if sorted(cp for cp, x in cm.items() if x == g) != [0x20] or gid >= t['hhea'].numberOfHMetrics:
        raise ValueError('space glyph preconditions')
    old_adv, lsb = t['hmtx'][g]
    t.close()
    d = bytearray(open(src, 'rb').read())
    numTables = struct.unpack_from('>H', d, 4)[0]
    tabs = {}
    for i in range(numTables):
        tag, cs, off, ln = struct.unpack_from('>4sIII', d, 12 + 16 * i)
        tabs[tag] = (12 + 16 * i, off, ln)

    def csum(b):
        b = bytes(b) + b'\0' * ((4 - len(b) % 4) % 4)
        return sum(struct.unpack('>%dI' % (len(b) // 4), b)) & 0xFFFFFFFF
    rec, off, ln = tabs[b'hmtx']
    if struct.unpack_from('>H', d, off + 4 * gid)[0] != old_adv:
        raise ValueError('hmtx layout')
    struct.pack_into('>H', d, off + 4 * gid, adv)
    struct.pack_into('>I', d, rec + 4, csum(d[off:off + ln]))
    hrec, hoff, hln = tabs[b'head']
    struct.pack_into('>I', d, hoff + 8, 0)
    struct.pack_into('>I', d, hoff + 8, (0xB1B0AFBA - csum(d)) & 0xFFFFFFFF)
    with open(dst, 'wb') as f:
        f.write(d)


def set_modified(src, dst, ts):
    from fontTools.ttLib import TTFont
    f = TTFont(src)
    f['head'].modified = ts
    f.recalcTimestamp = False
    f.save(dst)


def instance(var_bytes, weight, out):
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    instancer.instantiateVariableFont(TTFont(io.BytesIO(var_bytes)), {'wght': weight}, updateFontNames=True).save(out)


KAIROS_KEEP = {
    'all': None,
    'latA': [(0x0000, 0x017F), (0x2000, 0x206F), (0x20AC, 0x20AC), (0x2122, 0x2122)],
    'basic': [(0x0000, 0x00FF), (0x2000, 0x206F), (0x20AC, 0x20AC), (0x2122, 0x2122)],
}


def kairos_composite(kairos_p, seol_p, chars, out_p, sx, sy, sh, dy, dx, adv_pad, profile='basic'):
    """Port of tools/kr_pipeline/fonts_kairos/build_composite_kairos.py build() (G1, 2026-12-18), same bytes.
    ORIGINAL Kairos TTF (Latin glyph records kept verbatim, hinting/name/OS-2/post kept) + Seol Hangul (decomposed,
    affine x' = sx*x + sh*(sy*y+dy) + dx, y' = sy*y+dy), only the code points of the `profile` Latin ranges are kept."""
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0
    from fontTools.ttLib.tables._g_l_y_f import Glyph
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    rs = KAIROS_KEEP[profile]

    def is_dropped_cp(cp):
        if rs is None:
            return 0x0370 <= cp <= 0x052F
        return not any(a <= cp <= b for a, b in rs)

    def hdr_bbox(data):
        if not data:
            return (0, 0, 0, 0, 0)
        return struct.unpack('>hhhhh', data[:10])
    K = TTFont(kairos_p, recalcBBoxes=False, recalcTimestamp=False)
    S = TTFont(seol_p)
    sgs = S.getGlyphSet()
    scm = S.getBestCmap()
    if not (K['head'].unitsPerEm == S['head'].unitsPerEm == 1000):
        raise ValueError('kairos composite preconditions')
    kcm = K.getBestCmap()
    order0 = list(K.getGlyphOrder())
    for tag in K.keys():            # decompile every table before setGlyphOrder (glyph-ID based tables)
        if tag != 'GlyphOrder':
            K[tag]
    for st in K['cmap'].tables:
        st.cmap
    keep_cps = {cp for cp in kcm if not is_dropped_cp(cp)}
    keep_g = {'.notdef'} | {kcm[cp] for cp in keep_cps}
    order = [g for g in order0 if g in keep_g]
    kglyf = K['glyf']
    glyphs = {g: kglyf.glyphs[g] for g in order}
    for g in order:
        if not (hasattr(glyphs[g], 'data') or (glyphs[g].numberOfContours == 0 and not hasattr(glyphs[g], 'program'))):
            raise ValueError('kairos glyph state %s' % g)
    metrics = {g: K['hmtx'].metrics[g] for g in order}
    hcps = []
    for c in chars:
        cp = ord(c)
        if 0xAC00 <= cp <= 0xD7A3 and cp not in kcm and cp in scm and cp not in hcps:
            hcps.append(cp)
    M = (sx, 0, sh * sy, sy, dx + sh * dy, dy)
    new_max_pts = new_max_cont = 0
    han = {}
    for cp in hcps:
        name = 'uni%04X' % cp
        if name in glyphs:
            raise ValueError('glyph name clash')
        rec = DecomposingRecordingPen(sgs)
        sgs[scm[cp]].draw(rec)
        pen = TTGlyphPen(None)
        rec.replay(TransformPen(pen, M))
        g = pen.glyph()
        g.recalcBounds(None)
        data = g.compile(None, recalcBBoxes=False)
        glyphs[name] = Glyph(data)
        order.append(name)
        han[cp] = name
        metrics[name] = (int(round(S['hmtx'][scm[cp]][0] * sx)) + adv_pad, g.xMin)
        new_max_cont = max(new_max_cont, g.numberOfContours)
        new_max_pts = max(new_max_pts, len(g.coordinates))
    K.setGlyphOrder(order)
    kglyf.glyphOrder = order
    kglyf.glyphs = glyphs
    K['hmtx'].metrics = metrics
    K['post'].extraNames = []
    K['post'].mapping = {}
    if hasattr(K['post'], 'glyphOrder'):
        K['post'].glyphOrder = order
    for st in K['cmap'].tables:
        st.cmap = {cp: g for cp, g in st.cmap.items() if g in keep_g and not (st.isUnicode() and is_dropped_cp(cp))}
        if st.platformID == 1:
            continue
        if st.isUnicode():
            for cp, n in han.items():
                st.cmap[cp] = n
    kern = newTable('kern')
    kern.version = K['kern'].version
    kern.kernTables = []
    for sst in K['kern'].kernTables:
        if sst.format != 0:
            raise ValueError('kern format')
        nt = KernTable_format_0()
        nt.version = sst.version
        nt.coverage = sst.coverage
        nt.format = 0
        nt.apple = getattr(sst, 'apple', False)
        if hasattr(sst, 'tupleIndex'):
            nt.tupleIndex = sst.tupleIndex
        nt.kernTable = {(a, b): v for (a, b), v in sst.kernTable.items() if a in keep_g and b in keep_g}
        if nt.kernTable:
            kern.kernTables.append(nt)
    K['kern'] = kern
    xs = []
    adv_max = 0
    min_lsb = min_rsb = 10 ** 6
    x_ext = -10 ** 6
    for g in order:
        nc, x0, y0, x1, y1 = hdr_bbox(getattr(glyphs[g], 'data', b''))
        adv, lsb = metrics[g]
        adv_max = max(adv_max, adv)
        if nc == 0:
            continue
        xs.append((x0, y0, x1, y1))
        min_lsb = min(min_lsb, lsb)
        min_rsb = min(min_rsb, adv - lsb - (x1 - x0))
        x_ext = max(x_ext, lsb + (x1 - x0))
    hd = K['head']
    hd.xMin = min(b[0] for b in xs)
    hd.yMin = min(b[1] for b in xs)
    hd.xMax = max(b[2] for b in xs)
    hd.yMax = max(b[3] for b in xs)
    hh = K['hhea']
    hh.advanceWidthMax = adv_max
    hh.minLeftSideBearing = min_lsb
    hh.minRightSideBearing = min_rsb
    hh.xMaxExtent = x_ext
    hh.numberOfHMetrics = len(order)
    mp = K['maxp']
    mp.numGlyphs = len(order)
    mp.maxPoints = max(mp.maxPoints, new_max_pts)
    mp.maxContours = max(mp.maxContours, new_max_cont)
    if han:
        o2 = K['OS/2']
        o2.ulUnicodeRange2 |= 1 << (56 - 32)
        o2.ulCodePageRange1 |= 1 << 19
    K.save(out_p)
    K.close()
    S.close()
    return len(han)


def needed_inputs(which, recipe):
    """names of the font inputs one recipe reads (so the installer only needs those originals for that font)."""
    p = recipe[which]
    if p.get('kind') == 'kairos':
        return {p['base'], p['seol']}
    return {'seolsansvar', p['tune_ref'], p['names_from'], p['latin']}


def build(which, inputs, work, recipe):
    """which = 'body' | 'title' | 'kairos'; inputs = {name: ttf bytes}; recipe = manifest['fonts']['recipe']. -> TTF bytes"""
    os.makedirs(work, exist_ok=True)
    j = lambda n: os.path.join(work, n)
    for n, b in inputs.items():
        with open(j(n + '.ttf'), 'wb') as f:
            f.write(b)
    p = recipe[which]
    if p.get('kind') == 'kairos':
        # Seol Sans static instance (Black) from the game's variable font + the game's ORIGINAL Kairos RES
        instance(inputs[p['seol']], p['weight'], j('seol_static.ttf'))
        n = kairos_composite(j(p['base'] + '.ttf'), j('seol_static.ttf'), p['chars'], j('kairos_composite.ttf'),
                             p['sx'], p['sy'], p['sh'], p['dy'], p['dx'], p['adv_pad'], p['profile'])
        if n != p['hangul']:
            raise ValueError('kairos composite: %d Hangul != %d' % (n, p['hangul']))
        with open(j('kairos_composite.ttf'), 'rb') as f:
            return f.read()
    instance(inputs['seolsansvar'], p['weight'], j('static.ttf'))
    tune(j('static.ttf'), j(p['tune_ref'] + '.ttf'), j('tuned.ttf'), p['scale'], p['latin_x'], p['hangul_dy'], p['metrics'])
    names_clone(j(p['names_from'] + '.ttf'), j('tuned.ttf'), j('named0.ttf'))
    set_modified(j('named0.ttf'), j('named.ttf'), recipe['head_modified'])
    build_composite(j('named.ttf'), j(p['latin'] + '.ttf'), j('composite.ttf'))
    final = j('composite.ttf')
    if p.get('space_advance'):
        space_advance(final, j('final.ttf'), p['space_advance'])
        final = j('final.ttf')
    with open(final, 'rb') as f:
        return f.read()


# ---------------------------------------------------------------- caption font (W4 captions app, installer step 7)
# Original seolsansvar RES of build 27207998 (= pre of the fonts_R2c 'body' write). Read from the game when it is still
# original; otherwise from the installer's backup store (any region whose sha256 matches).
CAPTION_SRC = {'cas': 'Data/Win32/superbundlelayout/football_installpackage_00/cas_16.cas', 'off': 141711743,
               'len': 5438492, 'sha': 'd649c09022d693bd3fa50e2276b9cd0d2d73ad5207e4978fe9fe2bea14cdeb84'}
# = tools/legacy_proto/seolsans_bold_named.ttf (sha256 17b559f9...61c0, 3,400,836 B) when built from that RES
CAPTION_NAMES = {1: 'Seol Sans KR Bold', 2: 'Regular', 4: 'Seol Sans KR Bold', 6: 'SeolSansKRBold'}
CAPTION_MODIFIED = 3876703960


def _caption_var_bytes(game_dir, backup_dir=None, dll=None):
    import hashlib
    from . import blocks, oodle as _oodle
    s = CAPTION_SRC
    stream = None
    p = os.path.join(game_dir, *s['cas'].split('/'))
    if os.path.exists(p):
        with open(p, 'rb') as f:
            f.seek(s['off'])
            b = f.read(s['len'])
        if hashlib.sha256(b).hexdigest() == s['sha']:
            stream = b
    if stream is None and backup_dir and os.path.exists(os.path.join(backup_dir, 'backup_index.json')):
        import json
        with open(os.path.join(backup_dir, 'backup_index.json'), encoding='utf-8') as f:
            idx = json.load(f)
        cands = []
        if idx.get('format') == 2:            # W1 BlobStore: {"blobs": {pre_sha256: [file, offset, length]}}
            e = idx.get('blobs', {}).get(s['sha'])
            if e:
                cands.append(list(e[:3]) + [s['sha']])
        else:                                 # 0.1.0 format 1: {"regions": {id: [file, offset, length, sha]}}
            cands = list(idx.get('regions', {}).values())
        for e in cands:
            if len(e) >= 4 and e[3] == s['sha'] and e[2] == s['len']:
                with open(os.path.join(backup_dir, e[0]), 'rb') as f:
                    f.seek(e[1])
                    b = f.read(e[2])
                if hashlib.sha256(b).hexdigest() == s['sha']:
                    stream = b
                    break
    if stream is None:
        return None
    ok = _oodle.get(dll or os.path.join(game_dir, 'oo2core_9_win64.dll'))
    return blocks.decode(stream, blocks.parse(stream)[0], ok)


def make_caption_font(game_dir, out_path, backup_dir=None, var_bytes=None, dll=None, log=None):
    """Caption font for the captions app: static Bold (wght 700) instance of the game's Seol Sans variable font,
    family renamed 'Seol Sans KR Bold'. Byte-identical to tools/legacy_proto/seolsans_bold_named.ttf.
    Source: var_bytes if given, else the game's seolsansvar RES when still original, else the installer backup
    (backup_dir = krpatch backup store). -> True on success; False (nothing written) when no source / any error."""
    try:
        if var_bytes is None:
            var_bytes = _caption_var_bytes(game_dir, backup_dir, dll)
        if var_bytes is None:
            if log:
                log('자막 글꼴: 게임의 원본 Seol 글꼴을 찾지 못했습니다(맑은 고딕 사용)')
            return False
        from fontTools.ttLib import TTFont
        from fontTools.varLib import instancer
        f = instancer.instantiateVariableFont(TTFont(io.BytesIO(var_bytes)), {'wght': 700}, updateFontNames=True)
        for r in f['name'].names:
            if r.nameID in CAPTION_NAMES:
                r.string = CAPTION_NAMES[r.nameID]
        f['head'].modified = CAPTION_MODIFIED
        f.recalcTimestamp = False
        buf = io.BytesIO()
        f.save(buf)
        data = buf.getvalue()
        TTFont(io.BytesIO(data))['cmap']            # parses back
        d = os.path.dirname(os.path.abspath(out_path))
        os.makedirs(d, exist_ok=True)
        tmp = out_path + '.part'
        with open(tmp, 'wb') as o:
            o.write(data)
            o.flush()
            os.fsync(o.fileno())
        os.replace(tmp, out_path)
        return True
    except Exception as ex:          # never fatal for the installer: the app falls back to Malgun Gothic
        if log:
            log('자막 글꼴 만들기 실패: %s: %s' % (type(ex).__name__, ex))
        return False


# recipe recorded into the manifest by make_krp (parameters of qa/DIST/phase1/font_chain.py)
RECIPE = {
    'head_modified': 3876718565,
    'body': {'weight': 500, 'tune_ref': 'resolve-boldcn', 'scale': 0.95, 'latin_x': 0.8, 'hangul_dy': 60.0,
             'metrics': [854, -195, 0], 'names_from': 'seolsansvar', 'latin': 'resolve-boldcn', 'space_advance': 220},
    'title': {'weight': 700, 'tune_ref': 'shapiro-75heavy', 'scale': 0.95, 'latin_x': 0.85, 'hangul_dy': 60.0,
              'metrics': [951, -205, 0], 'names_from': 'dfp', 'latin': 'shapiropro-72heavy', 'space_advance': None},
}
# KRP2: G1 minigame ground-text font (tools/kr_pipeline/fonts_kairos fit_kairos.json params). make_krp2 adds
# 'chars' (the Hangul syllables, priority order) and 'hangul' (their count) from the config.
RECIPE_KAIROS = {'kind': 'kairos', 'base': 'kairos', 'seol': 'seolsansvar', 'weight': 900, 'sx': 0.82, 'sy': 0.905,
                 'sh': 0.16, 'dy': 47.0, 'dx': -0.16 * 380, 'adv_pad': 0, 'profile': 'basic'}
