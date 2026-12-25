"""명령줄:
    python -m krpatch scan      --data DATA_DIR [--game-dir DIR] [--text-only|--captions-only]
    python -m krpatch install   --data DATA_DIR [--game-dir DIR] [--dry-run] [-j N] [--caption-font OUT.ttf]
    python -m krpatch uninstall --data DATA_DIR [--game-dir DIR] [--dry-run] [--keep-backup]
DATA_DIR holds text.krp and captions.wmx (captions.wmx missing -> text only). --krp / --wmx override single files.
Exit codes: 0 done, 1 done with skipped locations (warn), 2 error (PatchError), 3 text could not be applied (BASE),
130 cancelled."""
import argparse
import json
import multiprocessing
import os
import sys
import time

from .patcher import Patcher, PatchError, PatchCancelled, STAGES


def _console_utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass


class Bar:
    def __init__(self):
        self.last = (None, -1)
        self.t = 0

    def __call__(self, stage, done, total):
        now = time.time()
        pct = int(done * 100 / total) if total else 100
        if (stage, pct) == self.last or (now - self.t < 0.5 and done != total and stage == self.last[0]):
            return
        self.last = (stage, pct)
        self.t = now
        sys.stdout.write('\r  %-16s %3d%%  (%d/%d)   ' % (STAGES.get(stage, stage), pct, done, total))
        if done >= total:
            sys.stdout.write('\n')
        sys.stdout.flush()


def log(text):
    sys.stdout.write('\r' + ' ' * 70 + '\r' + text + '\n')
    sys.stdout.flush()


def _print_counts(rep):
    t = rep.get('text')
    if t:
        if t.get('missing_data'):
            log('글자: 데이터(text.krp) 없음')
        else:
            sk = ', '.join('%s %d' % (k, v) for k, v in sorted((t.get('skipped') or {}).items())) or '없음'
            log('글자: 전체 %d / 쓸 곳 %d / 이미 적용 %d / 건너뜀 %d (%s) / 옮겨진 자리 %d / 기반 %s'
                % (t['total'], t['applied'], t['already'], t['skipped_total'], sk, t.get('relocated', 0),
                   {True: '충족', False: '불충족', None: '-'}[t.get('base_ok')]))
            if t.get('stranded'):
                log('  예전에 설치된 한글 중 묶음·선행 조건이 맞지 않는 곳: %d' % t['stranded'])
    c = rep.get('captions')
    if c:
        if c.get('missing_data'):
            log('자막: 데이터(captions.wmx) 없음')
        elif c.get('error'):
            log('자막: 문제 - %s' % c['error'])
        else:
            log('자막: 전체 %s / 쓸 곳 %s / 이미 적용 %s / 건너뜀 %s / 옮겨진 자리 %s'
                % (c.get('total'), c.get('applied', c.get('pre')), c.get('already', c.get('post')),
                   c.get('skipped', c.get('other')), c.get('relocated', 0)))


def main(argv=None):
    _console_utf8()
    ap = argparse.ArgumentParser(prog='python -m krpatch', description='Madden NFL 27 한글 패치 v0.2 설치/제거')
    ap.add_argument('command', choices=['scan', 'install', 'uninstall', 'status'])
    ap.add_argument('--data', help='data 폴더(text.krp, captions.wmx)')
    ap.add_argument('--krp', help='글자 패치 파일(text.krp) 직접 지정')
    ap.add_argument('--wmx', help='자막 표식 파일(captions.wmx) 직접 지정')
    ap.add_argument('--game-dir', help='게임 폴더(지정하지 않으면 스팀·EA·에픽 기록에서 찾음)')
    ap.add_argument('--state-root', help='사용자 자료 폴더(기본: %%LOCALAPPDATA%%\\MaddenKR)')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--text-only', action='store_true', help='글자만')
    g.add_argument('--captions-only', action='store_true', help='자막 표식만')
    ap.add_argument('--dry-run', action='store_true', help='만들고 확인만, 게임 파일은 바꾸지 않음')
    ap.add_argument('-j', '--jobs', type=int, default=None, help='동시 작업 수(기본: CPU 수)')
    ap.add_argument('--keep-backup', action='store_true', help='제거 후에도 백업을 지우지 않음')
    ap.add_argument('--verified', action='store_true', help='제거: 게임 파일 무결성 검사를 방금 마쳤음(확인 못 한 곳이 있어도 백업 정리)')
    ap.add_argument('--old-krp', action='append', default=[], help='이전에 설치한 판의 text.krp(설치 기록이 없을 때 이전 한글을 알아보는 데 씀)')
    ap.add_argument('--no-relocate', action='store_true', help='옮겨진 위치 찾기 끔')
    ap.add_argument('--cross-seconds', type=float, default=180.0, help='다른 CAS 파일 찾기 시간 상한(초)')
    ap.add_argument('--caption-font', help='설치 뒤 자막 글꼴을 이 경로에 만듦')
    ap.add_argument('--record', help='설치 기록(JSON)을 이 경로에 저장')
    ap.add_argument('--json', help='결과 dict를 JSON으로 저장')
    ap.add_argument('--allow-running', action='store_true', help=argparse.SUPPRESS)   # test only
    a = ap.parse_args(argv)
    comps = ('text',) if a.text_only else ('captions',) if a.captions_only else ('text', 'captions')
    p = None
    try:
        p = Patcher(data_dir=a.data, krp_path=a.krp, wmx_path=a.wmx, game_dir=a.game_dir, state_root=a.state_root,
                    jobs=a.jobs, on_progress=Bar(), on_log=log, allow_running=a.allow_running,
                    relocate=not a.no_relocate, cross_seconds=a.cross_seconds, old_krps=a.old_krp)
        inf = p.info()
        if inf['text']:
            t = inf['text']
            log('글자 패치 %s (%s, 시험한 게임 버전 %s / 빌드 %s, 쓰기 %d곳)' % (t.get('patch_version'), t.get('format'),
                                                                     t.get('game_version'), t.get('target_build'), t['writes']))
        if inf['captions']:
            log('자막 표식 %s (%.0f MB)' % (inf['captions']['file'], inf['captions']['bytes'] / 1e6))
        if a.command == 'status':
            st = p.status()
            print(json.dumps(st, ensure_ascii=False, indent=1, default=str))
            return 0
        if a.command == 'scan':
            r = p.scan(components=comps)
            gi = r['game']
            log('게임 폴더: %s (%s, 버전 %s, 빌드 %s)' % (gi['game_dir'], gi['source'], gi['game_version'], gi['buildid']))
            for pr in r['problems']:
                log('  - %s' % pr['text'])
            if r.get('journal'):
                log('중단된 작업이 남아 있습니다(설치·제거 때 먼저 복구): %s' % r['journal'])
            _print_counts(r)
            res = r
            code = 0
        elif a.command == 'install':
            res = p.install(components=comps, dry_run=a.dry_run, caption_font_path=a.caption_font)
            _print_counts(res)
            m = res['message']
            log('결과: %s (%.0f초)' % (m['text'], res['secs']))
            code = {'ok': 0, 'warn': 1, 'error': 3}[m['level']]
        else:
            res = p.uninstall(components=comps, dry_run=a.dry_run, keep_backup=a.keep_backup, verified=a.verified)
            t = res.get('text') or {}
            if t:
                log('글자: 되돌림 %s / 우리 결과였던 곳 %s / 남김 %s / 백업 없음 %s / 확인 못 함 %s'
                    % (t.get('restored'), t.get('post'), t.get('kept'), t.get('no_backup'), t.get('unknown')))
            m = res['message']
            log('결과: %s (%.0f초)' % (m['text'], res['secs']))
            code = 0 if m['level'] == 'ok' else 1
        if a.record:
            p.save_record(a.record, res)
            log('설치 기록: %s' % a.record)
        if a.json or os.environ.get('KRPATCH_RESULT_JSON'):
            with open(a.json or os.environ['KRPATCH_RESULT_JSON'], 'w', encoding='utf-8') as f:
                json.dump(res, f, ensure_ascii=False, indent=1, default=str)
        return code
    except PatchCancelled as ex:
        log('취소: %s' % ex)
        return 130
    except PatchError as ex:
        log('오류: %s' % ex)
        return 2
    except KeyboardInterrupt:
        log('사용자가 중단했습니다.')
        return 130


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
