"""Korean UI font rebuild from the GAME's own fonts (nothing from the fonts is shipped; only this recipe).

In-process port of tools/kr_pipeline font_tune.py, font_names.py (clone), fonts_r2/build_composite.py and
fonts_r2b/build_r2b.py exactly as chained by qa/DIST/phase1/font_chain.py (PASS, byte-identical). Needs fontTools 4.68.0.

inputs (paths of TTF files extracted from the target's cas files):
  seolsansvar  original Seol Sans variable font (region of the 'body' write)
  dfp          original bold font (region of the 'title' write) - name table source
  resolve-boldcn, shapiro-75heavy, shapiropro-72heavy   game Latin fonts (RES)
outputs: body_R2c.ttf ('body'), title_R2.ttf ('title')"""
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


def build(which, inputs, work, recipe):
    """which = 'body' | 'title'; inputs = {name: ttf bytes}; recipe = manifest['fonts']['params']. -> TTF bytes"""
    os.makedirs(work, exist_ok=True)
    j = lambda n: os.path.join(work, n)
    for n, b in inputs.items():
        with open(j(n + '.ttf'), 'wb') as f:
            f.write(b)
    p = recipe[which]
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


# recipe recorded into the manifest by make_krp (parameters of qa/DIST/phase1/font_chain.py)
RECIPE = {
    'head_modified': 3876718565,
    'body': {'weight': 500, 'tune_ref': 'resolve-boldcn', 'scale': 0.95, 'latin_x': 0.8, 'hangul_dy': 60.0,
             'metrics': [854, -195, 0], 'names_from': 'seolsansvar', 'latin': 'resolve-boldcn', 'space_advance': 220},
    'title': {'weight': 700, 'tune_ref': 'shapiro-75heavy', 'scale': 0.95, 'latin_x': 0.85, 'hangul_dy': 60.0,
              'metrics': [951, -205, 0], 'names_from': 'dfp', 'latin': 'shapiropro-72heavy', 'space_advance': None},
}
