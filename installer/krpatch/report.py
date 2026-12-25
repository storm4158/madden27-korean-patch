"""Result summary -> user message (design 4-5) and the support record file ("설치 기록 저장").

judge(result) -> {'code', 'level', 'title', 'text'}
    code (uninstall): complete | partial | unverified (some places are neither original nor ours)
    code: complete | base_failed | version_diff | integrity | partial | nothing | captions_only | dry_run
    level: 'ok' | 'warn' | 'error'
save_record(path, patcher_or_none, result=None, scan=None) -> path (JSON, UTF-8)"""
import json
import os
import re
import time

INTEGRITY_HINT = '스팀/에픽/EA 앱에서 게임 파일 무결성 검사(복구)'


_USERS = re.compile(r'(?i)([a-z]:)?([\\/]+)(users|documents and settings)([\\/]+)(?!public[\\/]|default[\\/])([^\\/:*?"<>|\r\n]+)')


def mask_text(text):
    """no Windows account name / user folder in anything that may be shared (also the 8.3 short form and a profile that
    does not live under \\Users)."""
    if not isinstance(text, str) or not text:
        return text
    sep = r'[\\/]+'
    for var, name in (('LOCALAPPDATA', '%LOCALAPPDATA%'), ('APPDATA', '%APPDATA%'), ('OneDrive', '%OneDrive%'),
                      ('USERPROFILE', '%USERPROFILE%')):
        p = (os.environ.get(var) or '').rstrip('\\/')
        if len(p) > 3:
            text = re.sub(sep.join(re.escape(x) for x in re.split(r'[\\/]+', p)) + r'(?=[\\/\s"\'):,]|$)', lambda m: name, text,
                          flags=re.I)
    text = _USERS.sub(lambda m: '%USERPROFILE%', text)
    names = {os.environ.get('USERNAME') or '', os.path.basename((os.environ.get('USERPROFILE') or '').rstrip('\\/'))}
    for u in sorted((u for u in names if len(u) > 2), key=len, reverse=True):
        text = re.sub(r'(?<![0-9A-Za-z가-힣_])' + re.escape(u) + r'(?![0-9A-Za-z가-힣_])', '<사용자>', text, flags=re.I)
    return text


def mask_all(obj):
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        return {(mask_text(k) if isinstance(k, str) else k): mask_all(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [mask_all(v) for v in obj]
    return obj if isinstance(obj, (int, float, bool, type(None))) else mask_text(str(obj))


def _n(d, *keys):
    for k in keys:
        if isinstance(d, dict) and isinstance(d.get(k), (int, float)):
            return int(d[k])
    return 0


def judge(result):
    """result: dict from Patcher.install(dry_run=...) (also works with Patcher.scan()['plan'] shaped dicts)."""
    t = result.get('text') or {}
    c = result.get('captions') or {}
    vm = result.get('version_match')
    t_sel = bool(t.get('selected'))
    c_sel = bool(c.get('selected'))
    t_skip = _n(t, 'skipped_total')
    c_skip = _n(c, 'skipped')
    t_done = _n(t, 'applied') + _n(t, 'already')
    c_done = _n(c, 'applied') + _n(c, 'already')
    build_bad = _n(t, 'build_mismatch')
    stranded = _n(t, 'stranded')
    extra = []
    if build_bad:
        extra.append('조립 불일치 %d곳(이 PC에서 만든 결과가 시험한 결과와 달라 쓰지 않음).' % build_bad)
    reverted = _n(t, 'reverted_stranded')
    kept = _n(t, 'stranded_kept') if 'stranded_kept' in t else stranded
    if reverted and result.get('action') != 'dry-run':
        extra.append('짝이 맞지 않게 된 예전 한글 %d곳은 원본(영어)으로 되돌렸습니다(□ 방지).' % reverted)
    elif _n(t, 'stranded_to_revert') and result.get('action') == 'dry-run':
        extra.append('짝이 맞지 않게 된 예전 한글 %d곳은 설치 때 원본(영어)으로 되돌립니다.' % _n(t, 'stranded_to_revert'))
    if _n(t, 'old_kept'):
        extra.append('이전 판의 한글 %d곳은 새 한글로 바꾸지 못해 그대로 두었습니다(원본 백업이 없거나 새 데이터를 쓸 수 없음). '
                     '%s 뒤 다시 설치하면 새 한글이 됩니다.' % (_n(t, 'old_kept'), INTEGRITY_HINT))
    if kept:
        extra.append('예전에 설치된 한글 %d곳은 원본 백업이 없어 되돌리지 못했습니다. 일부 글자가 □로 보일 수 있으니 %s을 하세요.'
                     % (kept, INTEGRITY_HINT))
    if c.get('missing_data'):
        extra.append('자막 데이터(captions.wmx)가 없어 글자 한글화만 설치했습니다.')
    if c.get('error'):
        extra.append('자막 표식 설치 중 문제: %s' % c['error'])
    if _n(c, 'masked_no_backup'):
        extra.append('자막 표식 %d곳은 되돌리기용 백업을 남길 수 없어 쓰지 않았습니다(그 해설만 자막이 안 뜸).'
                     % _n(c, 'masked_no_backup'))
    if t.get('missing_data') and t_sel:
        extra.append('글자 패치 데이터(text.krp)가 없어 글자 한글화는 설치하지 않았습니다.')
    if result.get('action') == 'dry-run':
        code, level, title = 'dry_run', 'ok', '시험 실행(게임 파일은 바꾸지 않음)'
        body = '쓸 곳: 글자 %d곳, 자막 %d곳. 건너뜀: 글자 %d곳, 자막 %d곳.' % (
            _n(t, 'applied'), _n(c, 'applied'), t_skip, c_skip)
        return dict(code=code, level=level, title=title, text=' '.join([body] + extra))
    total_skip = t_skip + c_skip
    total_done = t_done + c_done
    if t_sel and t.get('base_ok') is False:
        cap = '자막은 적용했습니다. ' if c_sel and c_done else ''
        body = ('글자 한글화를 적용할 수 없습니다(글꼴 데이터가 다름). %s무결성 검사 또는 새 버전이 필요합니다.' % cap)
        return dict(code='base_failed', level='error', title='글자 한글화 불가', text=' '.join([body] + extra))
    if total_skip == 0 and total_done > 0:
        return dict(code='complete', level='ok' if not extra else 'warn', title='설치 완료',
                    text=' '.join(['설치 완료'] + extra))
    if total_done == 0 and total_skip == 0:
        return dict(code='nothing', level='warn', title='설치할 항목 없음', text=' '.join(['설치할 항목이 없습니다.'] + extra))
    if vm is False:
        body = ('게임이 업데이트됐습니다. 맞는 곳 %d곳만 적용했습니다(건너뜀 %d). 새 버전의 한글 패치가 나왔는지 확인하세요.'
                % (total_done, total_skip))
        return dict(code='version_diff', level='warn', title='일부만 적용(게임 버전 다름)', text=' '.join([body] + extra))
    if vm is True:
        body = ('게임 파일 일부가 원본이 아닙니다(이전 패치 흔적일 수 있음). %s 뒤 다시 설치하면 더 많이 한글화됩니다. '
                '(적용 %d곳, 건너뜀 %d곳)' % (INTEGRITY_HINT, total_done, total_skip))
        return dict(code='integrity', level='warn', title='일부만 적용', text=' '.join([body] + extra))
    body = ('맞는 곳 %d곳만 적용했습니다(건너뜀 %d). 게임 파일 무결성 검사 뒤 다시 설치하거나 새 버전의 한글 패치를 확인하세요.'
            % (total_done, total_skip))
    return dict(code='partial', level='warn', title='일부만 적용', text=' '.join([body] + extra))


def judge_uninstall(result):
    t = result.get('text') or {}
    c = result.get('captions') or {}
    kept = _n(t, 'kept') + _n(t, 'no_backup')
    extra = []
    if c.get('missing_data') and c.get('selected'):
        extra.append('자막 데이터(captions.wmx)가 없어 자막 표식은 되돌리지 못했습니다(설치 파일의 data 폴더가 필요).')
    if c.get('error'):
        extra.append('자막 표식 되돌리기 중 문제: %s' % c['error'])
    if _n(c, 'masked_no_backup'):
        extra.append('자막 표식 %d곳은 백업(captions_masked.wmxbak)이 없어 되돌리지 못했습니다. %s을 하면 완전히 원본이 됩니다.'
                     % (_n(c, 'masked_no_backup'), INTEGRITY_HINT))
    if kept:
        body = ('한글 %d곳은 원본 백업이 없거나 짝이 맞지 않아 되돌리지 못했습니다. %s을 하면 완전히 원본이 됩니다.'
                % (kept, INTEGRITY_HINT))
        return dict(code='partial', level='warn', title='일부만 되돌림', text=' '.join([body] + extra))
    if extra:
        return dict(code='partial', level='warn', title='일부만 되돌림', text=' '.join(['글자는 원본으로 되돌렸습니다.'] + extra))
    unknown = _n(t, 'unknown') + _n(c, 'unknown')
    if unknown:
        done = _n(t, 'restored') + _n(c, 'reverted')
        return dict(code='unverified', level='warn', title='원본인지 확인하지 못한 곳이 있음',
                    text='한글 패치가 쓴 곳 %d곳은 원본으로 되돌렸습니다. 하지만 %d곳은 원본도 이 패치의 결과도 아니라서 건드리지 않았습니다'
                         '(게임 업데이트로 내용이 바뀌었거나, 0.1.0 같은 다른 패치의 흔적). %s을 하면 완전히 원본이 됩니다. '
                         '원본 백업은 지우지 않고 남겨 두었습니다.' % (done, unknown, INTEGRITY_HINT))
    return dict(code='complete', level='ok', title='제거 완료', text='한글 패치를 제거했습니다. 게임 파일이 원본으로 돌아갔습니다.')


def save_record(path, record):
    """record: dict (Patcher.make_record()). Writes UTF-8 JSON; -> path"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    rec = mask_all(dict(record))
    rec.setdefault('saved', time.strftime('%Y-%m-%d %H:%M:%S'))
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(rec, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, path)
    return path
