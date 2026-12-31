"""Turn a capture_review shot list and an optional local comparison into a silent draft."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

# Seconds on screen, in the narrative order of capture_review.py
SHOTS = {'01-workbench.png': 5, '02-players.png': 6, '03-training.png': 5,
         '04-analysis.png': 7, '05-report.png': 6, '06-point.png': 6,
         '07-inputs.png': 7, '08-defense.png': 6}


def assemble(folder: Path, out: Path, clip: Path | None = None) -> None:
    info = json.loads((folder / 'manifest.json').read_text('utf-8'))
    names = [shot['file'] for shot in info['shots']]
    if names[:5] != list(SHOTS)[:5] or names != [s for s in SHOTS if s in names]:
        raise ValueError('截图清单不完整或顺序错误')
    if out.suffix.lower() != '.mp4' or out.exists() or out.is_symlink():
        raise ValueError('请指定一个尚不存在的 MP4 文件')
    if clip:
        point = info.get('point', '')
        if (info.get('demo') is not False or not point or not re.fullmatch(r'R[1-5]-F\d{1,5}', point)
                or clip.name != point + '.mp4' or not clip.is_file() or clip.is_symlink()
                or info.get('video') != clip.parent.name + '/' + clip.name
                or clip.parent.name not in ('videos-context', 'videos')):
            raise ValueError('请选择本地复盘 manifest.json 指向的同点位 MP4')
    if not all(shutil.which(t) for t in ('ffmpeg', 'ffprobe')):
        raise ValueError('需要 PATH 中的 ffmpeg 和 ffprobe')
    args = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror', '-n']
    filters = []
    total = 0
    def add(source, seconds=None):
        nonlocal total
        if not source.is_file() or source.is_symlink():
            raise ValueError('缺少原始素材')
        if seconds:
            args.extend(['-f', 'image2', '-loop', '1', '-framerate', '1',
                         '-t', str(seconds), '-pattern_type', 'none'])
        else:
            args.extend(['-f', 'mov'])
        args.extend(['-threads', '1', '-protocol_whitelist', 'file', '-i', str(source.resolve())])
        filters.append(f'[{total}:v:0]setpts=PTS-STARTPTS,'
                       'scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                       f'pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,fps=60[s{total}]')
        total += 1
    for name in names:
        add(folder / name, SHOTS[name])
        if name == '07-inputs.png' and clip:
            add(clip)
    filters.append(''.join(f'[s{i}]' for i in range(total)) + f'concat=n={total}:v=1:a=0[v]')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        rough = Path(tmp) / 'output.mp4'
        subprocess.run(args + ['-filter_complex_threads', '2', '-filter_complex', ';'.join(filters),
                       '-map', '[v]', '-map_metadata', '-1', '-an', '-c:v', 'libx264',
                       '-threads', '4', '-preset', 'veryfast', '-crf', '16',
                       '-movflags', '+faststart', str(rough)], check=True)
        streams = json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(rough)]))['streams']
        minimum = 60 * sum(SHOTS[name] for name in names)
        if (len(streams) != 1 or streams[0]['codec_name'] != 'h264'
                or (streams[0]['width'], streams[0]['height']) != (1920, 1080)
                or int(streams[0]['nb_frames']) < minimum + int(bool(clip))):
            raise ValueError('输出未通过帧数、格式或尺寸检查')
        with out.open('xb') as dst, rough.open('rb') as src:
            shutil.copyfileobj(src, dst)
    print(f"已生成无声粗剪，{int(streams[0]['nb_frames']) / 60:.2f} 秒。")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shots', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--clip', type=Path, help='manifest.json 对应的本地对比 MP4，可选')
    opts = parser.parse_args()
    try:
        assemble(opts.shots, opts.output, opts.clip)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
