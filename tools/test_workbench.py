"""Run the legacy and current workbench tests on an isolated, fully synthetic fixture."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def prepare(target):
    source = ROOT / 'AutoReview'
    target.mkdir()
    for pattern in ('*.py', '*.html', '*.webp', '*.cmd'):
        for path in source.glob(pattern):
            shutil.copy2(path, target / path.name)
    shutil.copytree(source / 'tests', target / 'tests',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.exe'))
    sys.path.insert(0, str(target))
    import demo
    import ghost_setup as gs

    (target / 'sample.dat').write_bytes(demo.example_bytes())
    prefix = 'im-staging/BBCF_IM/ReplayAI/'
    with zipfile.ZipFile(gs.PACK, 'w', zipfile.ZIP_DEFLATED) as z:
        for index, code in enumerate(gs.SOURCES):
            player = 0x110000100000003 + index
            rows = []
            for i in range(106):
                players = (player, 0x110000100000100 + i)
                chars = (0, 1 if i < 8 else 2)
                if i % 2:
                    players, chars = players[::-1], chars[::-1]
                raw = demo.example_bytes(1 + index * 106 + i, players=players, chars=chars)
                _, pick = gs._pick(raw, player, 0)
                z.writestr(prefix + 'Cache/' + pick.name, raw)
                rows.append(pick.line() + '\n')
            z.writestr(prefix + f'Bots/{code}_0/list.txt', ''.join(rows))
    # Bind only the temporary copy to the test corpus. The real package check stays intact.
    module = target / 'ghost_setup.py'
    module.write_text(module.read_text('utf-8').replace(gs.PACK_SHA,
                      hashlib.sha256(gs.PACK.read_bytes()).hexdigest()), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mod', type=Path, help='Patched copy of BBCF Improvement Mod for native tests')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td:
        work = Path(td) / 'AutoReview'
        prepare(work)
        if args.mod:
            shutil.copytree(args.mod.resolve(strict=True) / 'src', work.parent / 'mod/src')
            shutil.copytree(args.mod.resolve() / "resource/replayai", work.parent / "mod/resource/replayai")
        sys.exit(subprocess.call([sys.executable, '-B', '-X', 'utf8', '-m', 'unittest',
                                  'discover', '-v', '-s', 'tests'], cwd=work))
