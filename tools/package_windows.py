"""Build and verify an allowlisted Windows player zip from local release inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import struct
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.2.2'
FOLDER = f'ReFrame-v{VERSION}'
PYTHON = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
NUMPY = '08beddf13648eb95f8d867350f6a018a4be2e5ad54c8d8caed89ebca558b2818'
IM = '87439d1f3c7418bec0d3144990fe8acded3347e1'
DETOURS = 'e4bfd6b03e50de46b47abfbd1e46b384f0c5f833'
WORKBENCH = """
combo_library.py route_training.py
adaptive.py characters.py coexist.py coexist_models.py compare_video.py
defense.py defense_moves.py ghost_setup.py hardware.py install_im.py online_db.py
raw_inputs.py reader.py render.py replay_library.py replay_meta.py run_review.py
scan.py scoring.py selection.py studio.py viewer.py studio.html timeline.html
demo.html stick.webp start.cmd
""".split()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pe(data, machine, dll):
    check(data[:2] == b'MZ', 'Expected a PE file')
    start = struct.unpack_from('<I', data, 60)[0]
    check(data[start:start+4] == b'PE\0\0' and
          struct.unpack_from('<H', data, start+4)[0] == machine and
          bool(struct.unpack_from('<H', data, start+22)[0] & 0x2000) == dll,
          'Wrong architecture or PE type')


def crlf(body):
    return body.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')


def components(native, media, pyzip, numpy):
    files = {}

    def add(name, data):
        p = PurePosixPath(name)
        check(not p.is_absolute() and str(p) == name and '..' not in p.parts
              and ':' not in name and '\\' not in name and name not in files,
              'Invalid or duplicate archive path ' + name)
        files[name] = data

    def notices(folder, prefix):
        paths = [p for p in folder.rglob('*') if p.is_file()]
        check(paths, 'Missing notices in ' + str(folder))
        for item in sorted(paths):
            check(not item.is_symlink() and (item.suffix.lower() in ('.txt', '.md', '', '.rst') or item.name in ('COPYING.GPLv2', 'COPYING.GPLv3', 'COPYING.LGPLv2.1')),
                  'Unexpected notice file ' + str(item))
            add(prefix + item.relative_to(folder).as_posix(), item.read_bytes())

    binary = (native/'dinput8.dll').read_bytes()
    report = json.loads((native/'resources.json').read_text('utf-8'))
    pe(binary, 0x14c, True)
    check(report['upstream'] == IM and report['detours'] == DETOURS and
          report['patch_sha256'] == sha((ROOT/'native/ReFrame-v9.0.1.patch').read_bytes()) and
          report['dll_sha256'] == sha(binary) and len(report['resources']) == 15,
          'Native release metadata mismatch')
    for key in (b'DirectInput8Create', b'BBSCAN2', b'BBPROBE1', b'BBTRAIN1',
                b'BBPAIR 3', b'ReFrame-Progress-v2', 'BBCF_IM_REVIEW_MANUAL'.encode('utf-16le')):
        check(key in binary, 'Missing review protocol ' + repr(key))
    add('dinput8.dll', binary)
    add('licenses/native-build.json', (native/'resources.json').read_bytes())
    add('licenses/LICENSE', (ROOT/'LICENSE').read_bytes())
    add('licenses/THIRD_PARTY.md', (ROOT/'THIRD_PARTY.md').read_bytes())
    notices(ROOT/'packaging/notices', 'licenses/native/')
    notices(media/'licenses', 'licenses/media/')
    add('启动复盘.cmd', crlf((ROOT/'packaging/Start.cmd').read_bytes()))
    text = (ROOT/'packaging/使用说明.txt').read_text('utf-8-sig')
    add('使用说明.txt', crlf(text.encode('utf-8-sig')))
    for name in WORKBENCH:
        data = (ROOT/'AutoReview'/name).read_bytes()
        add('AutoReview/' + name, crlf(data) if name.endswith('.cmd') else data)
    check(('RE:FRAME ' + VERSION).encode() in files['AutoReview/studio.html'], 'UI version mismatch')

    runtime = 'AutoReview/runtime/'
    for name in ('ffmpeg.exe', 'ffprobe.exe'):
        data = (media/'bin'/name).read_bytes()
        pe(data, 0x8664, False)
        add(runtime + 'ffmpeg/' + name, data)

    base = runtime + 'python/'
    site = base + 'Lib/site-packages/'
    for archive, expected, dest in ((pyzip, PYTHON, base), (numpy, NUMPY, site)):
        check(sha(archive.read_bytes()) == expected, 'Runtime digest mismatch ' + archive.name)
        with zipfile.ZipFile(archive) as src:
            for item in src.infolist():
                if not item.is_dir():
                    data = src.read(item)
                    if item.filename == 'python312._pth':
                        data = b'python312.zip\r\n.\r\nLib\\site-packages\r\n..\\..\r\n'
                    add(dest + item.filename, data)
    pe(files[base+'python.exe'], 0x8664, False)
    check(files[base+'LICENSE.txt'] and files[site+'numpy-1.26.4.dist-info/LICENSE.txt'],
          'Missing runtime license')
    check(len({key.casefold() for key in files}) == len(files), 'Windows filename collision')
    return files


def archive(files, output, patch_from=None):
    manifest = ''.join(sha(data) + '  ' + name + '\n' for name, data in sorted(files.items()))
    contents = {**files, 'SHA256SUMS.txt': manifest.encode('utf-8')}
    folder = FOLDER
    if patch_from:
        bases = {
            'ReFrame-v0.1.1': 'a01e28cf9bebc94d1cedca5d62b4f2a2ca18be14d050d5ad02d6a31232993f98',
            'ReFrame-v0.2.0': '48998cedaf36901565f7442924f9ea2677a60f350c38940aeb341bdc43a4a826',
            'ReFrame-v0.2.1': 'ca956f7de1c664b3c04686abfb3c159e805ba336f91b0e8b8c7cfb8bbd7204c9',
        }
        # Always ship the complete workbench module set, even if one of the
        # supported installations has a missing or partially updated script.
        delta = {'AutoReview/' + name: contents['AutoReview/' + name] for name in WORKBENCH}
        for previous in patch_from:
            digest = sha(previous.read_bytes())
            prefix = next((k for k, v in bases.items() if v == digest), None)
            check(prefix is not None, 'Expected original v0.1.1, v0.2.0 and v0.2.1 player ZIPs')
            del bases[prefix]
            with zipfile.ZipFile(previous) as prev:
                base = {x.filename.removeprefix(prefix+'/'):prev.read(x) for x in prev.infolist()}
            delta.update({k:v for k,v in contents.items() if v != base.get(k)})
            check(all(delta.get(k,base.get(k)) == v for k,v in contents.items()), 'Incomplete patch')
        check(not bases, 'Missing earlier player package')
        check(not any(k.endswith(('.dll','.exe')) for k in delta), 'Expected a workbench-only patch')
        folder = FOLDER + '-Patch'
        contents = delta
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'x', zipfile.ZIP_DEFLATED) as dst:
        for name, data in sorted(contents.items()):
            item = zipfile.ZipInfo(folder + '/' + name, (2027, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (0o100644 << 16) | 0x20
            if not item.filename.isascii():
                # Unicode Path extra field for older unzip clients that ignore bit 11.
                raw = item.filename.encode('utf-8')
                item.extra = struct.pack('<HHBI', 0x7075, len(raw)+5, 1, zlib.crc32(raw)) + raw
            dst.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(output) as src:
        check(len(src.infolist()) == len(contents), 'File count mismatch')
        for name, data in contents.items():
            check(src.read(folder + '/' + name) == data, 'Archive error: ' + name)
    print(f'{sha(output.read_bytes())}  {output.name}  ({len(contents)} files)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', type=Path, default=ROOT/'native/out')
    parser.add_argument('--media', type=Path, required=True, help='Media build containing bin/ and licenses/')
    parser.add_argument('--python-zip', type=Path, required=True)
    parser.add_argument('--numpy-wheel', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--patch-from', type=Path, nargs=3, help='Make an upgrade from the official v0.1.1, v0.2.0 and v0.2.1 ZIPs')
    args = parser.parse_args()
    name = f'{FOLDER}-Patch.zip' if args.patch_from else f'{FOLDER}-Windows-x64.zip'
    archive(components(args.native, args.media, args.python_zip, args.numpy_wheel),
            args.output or ROOT/'dist'/name, args.patch_from)
