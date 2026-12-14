"""명령줄: python -m krpatch {status,install,uninstall} --krp PATH [--game-dir DIR] [--backup-dir DIR] [--dry-run] [-j N]"""
import argparse
import multiprocessing
import os
import sys
import time

from .patcher import Patcher, PatchError, STAGES

OVERALL = {'original': '원본(한글패치 없음)', 'installed': '한글패치 설치됨', 'partial': '일부만 설치됨',
           'unknown': '알 수 없음(원본도 한글판도 아닌 구역 있음)', 'interrupted': '이전 작업이 중단됨(설치/제거를 다시 실행하면 복구)',
           'unavailable': '확인 불가'}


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
        sys.stdout.write('\r  %-14s %3d%%  (%d/%d)   ' % (STAGES.get(stage, stage), pct, done, total))
        if done >= total:
            sys.stdout.write('\n')
        sys.stdout.flush()


def log(text):
    sys.stdout.write('\r' + ' ' * 60 + '\r' + text + '\n')
    sys.stdout.flush()


def main(argv=None):
    _console_utf8()
    ap = argparse.ArgumentParser(prog='python -m krpatch', description='Madden NFL 27 한글패치 설치/제거')
    ap.add_argument('command', choices=['status', 'install', 'uninstall'])
    ap.add_argument('--krp', required=True, help='패치 파일(.krp)')
    ap.add_argument('--game-dir', help='게임 폴더(지정하지 않으면 Steam에서 찾음)')
    ap.add_argument('--backup-dir', help='원본 백업 폴더(기본: %%LOCALAPPDATA%%\\MaddenKR\\backup_<판>)')
    ap.add_argument('--work-dir', help='임시 작업 폴더(기본: 백업 폴더\\work)')
    ap.add_argument('--dry-run', action='store_true', help='만들고 확인만 하고 게임 파일은 바꾸지 않음')
    ap.add_argument('-j', '--jobs', type=int, default=None, help='동시 작업 수(기본: CPU 수)')
    ap.add_argument('--keep-backup', action='store_true', help='제거 후에도 백업을 지우지 않음')
    ap.add_argument('--allow-running', action='store_true', help=argparse.SUPPRESS)   # test only
    a = ap.parse_args(argv)
    try:
        p = Patcher(a.krp, game_dir=a.game_dir, backup_dir=a.backup_dir, work_dir=a.work_dir, jobs=a.jobs,
                    on_progress=Bar(), on_log=log, allow_running=a.allow_running)
        inf = p.info()
        log('한글패치 %s (게임 판 %s 전용, 구역 %d곳, 파일 %d개)' % (inf['patch'], inf['buildid'], inf['writes'], inf['cas']))
        if a.command == 'status':
            st = p.status()
            log('게임 폴더: %s' % st['game_dir'])
            log('게임 판: %s (Steam 앱 정보: %s)' % (st['game_buildid'] or '알 수 없음', st['acf'] or '없음'))
            for pr in st['problems']:
                log('  - %s' % pr.text)
            c = st.get('counts') or {}
            log('상태: %s' % OVERALL.get(st['overall'], st['overall']))
            if c:
                log('  원본 %d / 한글 %d / 알 수 없음 %d' % (c['original'], c['installed'], c['unknown']))
            log('백업: %s (%d곳)' % (st['backup_dir'], st['backup']))
            if st['journal']:
                log('중단된 작업: %s (%s 시작, %d곳)' % (st['journal']['op'], st['journal']['started'], len(st['journal']['ids'])))
            return 0
        if a.command == 'install':
            r = p.install(dry_run=a.dry_run)
        else:
            r = p.uninstall(dry_run=a.dry_run, keep_backup=a.keep_backup)
        log('완료: %s (%.0f초)' % (r['action'], r['secs']))
        if os.environ.get('KRPATCH_RESULT_JSON'):
            import json
            with open(os.environ['KRPATCH_RESULT_JSON'], 'w', encoding='utf-8') as f:
                json.dump(r, f, ensure_ascii=False, indent=1)
        return 0
    except PatchError as ex:
        log('오류: %s' % ex)
        return 2
    except KeyboardInterrupt:
        log('사용자가 중단했습니다.')
        return 130


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.exit(main())
