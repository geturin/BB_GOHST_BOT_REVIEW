"""Build the actual preview and timeline code with deterministic doubles in a temporary directory."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def check(src, replay=None):
    include = src / 'src' / 'Game' / 'ReplayAi'
    assert (include / 'ReviewTimeline.inl').is_file()
    with tempfile.TemporaryDirectory(prefix='review-check-') as folder:
        exe = Path(folder) / 'timeline'
        subprocess.run([os.environ.get('CXX', 'g++'), '-std=c++14', '-Wall', '-Wextra',
                        '-Werror', '-I', str(include), str(HERE / 'test_timeline.cpp'),
                        '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
        if replay is not None:
            sys.path.insert(0, str(HERE.parent))
            from raw_inputs import decode
            from scoring import identity
            raw = replay.read_bytes()
            q = decode(raw)
            if len(q.rounds) > 5:
                raise ValueError('This preview supports at most five rounds')
            manager = bytearray(0x64ef0)
            manager[8:0x8d4] = raw[:0x8cc]
            for i, inputs in enumerate(q.rounds):
                for side in (0, 1):
                    start = 0x8d4 + (2*i+side)*0x3840*2
                    manager[start:start+2*len(inputs)] = inputs[:,side].astype('<u2').tobytes()
            key = identity(q)
            subprocess.run([str(exe), key], input=manager, check=True)
        subprocess.run([str(exe), '--simulated-rounds'], check=True)
        subprocess.run([str(exe), '--independent-lengths'], check=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('src', type=Path, help='patched BB IM source tree')
    p.add_argument('replay', type=Path, nargs='?', help='optional .dat for replay ID check')
    check(**vars(p.parse_args()))
