"""Rebuild opening captions from the user's original movie and packaged lettering."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


ORIGINAL = '1da243be06350264bb7514813b132d082903c986f1f7dd72c5b01854f147532a'
EARLIER = '6d1b1dfe1e8693780ae8913cce52933516c3346f2f8f059eb6bc01b99c1d1628'
CURRENT_LOCAL = '5cb2267e0ae9a30d611f2dfe67afa10a9a643fc6faf7dadf76d02b04f29c7c35'


def digest(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def run(ffmpeg, *args):
    result = subprocess.run([str(ffmpeg), '-nostdin', '-hide_banner', '-v', 'error', *map(str, args)],
                            capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        message = result.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise ValueError('FFmpeg 처리 오류. ' + (message[-1] if message else 'FFmpeg 파일을 확인하세요.'))
    return result.stdout


def audio_stream_hash(ffmpeg, movie):
    return run(ffmpeg, '-i', movie, '-map', '0:a:0', '-c', 'copy', '-f', 'hash', '-')


def build(ffmpeg, source, destination, recipe_dir):
    cues = json.loads((recipe_dir / 'recipe.json').read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='d3-opening-') as folder:
        temp = Path(folder)
        inputs, filters = [], []
        for index, cue in enumerate(cues, 1):
            layer = recipe_dir / cue['layer']
            if cue['sample'] is not None:
                combined = temp / layer.name
                run(ffmpeg, '-ss', cue['sample'], '-i', source, '-i', layer,
                    '-filter_complex', '[0:v][1:v]overlay=format=rgb', '-frames:v', 1, combined)
                layer = combined
            inputs.extend(['-i', layer])
            previous = '0:v' if index == 1 else f'v{index - 1}'
            time = f"gte(t,{cue['start']})*lt(t,{cue['end']})"
            filters.append(f"[{previous}][{index}:v]overlay={cue['x']}:{cue['y']}:enable='{time}'[v{index}]")
        run(ffmpeg, '-i', source, *inputs, '-filter_complex', ';'.join(filters),
            '-map', '0:a:0', '-map', f'[v{len(cues)}]', '-c:a', 'copy', '-c:v', 'libx264',
            '-profile:v', 'main', '-level:v', '3.1', '-pix_fmt', 'yuv420p', '-preset', 'fast',
            '-crf', '17', '-color_primaries', 'bt709', '-colorspace', 'bt709', '-color_trc', 'bt709',
            '-movflags', '+faststart', '-video_track_timescale', '2997', '-brand', 'mp42', destination)
    if audio_stream_hash(ffmpeg, source) != audio_stream_hash(ffmpeg, destination):
        raise ValueError('변환 영상의 원본 음성이 일치하지 않습니다.')


def installed_hashes(video):
    known = {EARLIER, CURRENT_LOCAL}
    marker = video.with_name('disgaea3-ko-opening.json')
    if marker.is_file():
        data = json.loads(marker.read_text(encoding='utf-8'))
        if data.get('source_sha256') == ORIGINAL:
            known.add(data['target_sha256'])
    return known, marker


def apply(video, recipe, ffmpeg, is_running, restore=False):
    if is_running():
        raise ValueError('Vita3K를 종료한 뒤 오프닝을 변경하세요.')
    existing = digest(video)
    known, marker = installed_hashes(video)
    if existing not in {ORIGINAL, *known}:
        raise ValueError('북미판 PCSE00022 1.00의 dis3.mp4 원본이 필요합니다.')
    if restore and existing == ORIGINAL:
        return '오프닝 영상은 이미 원본입니다.'
    if not restore and existing in known - {EARLIER}:
        return '오프닝 자막이 이미 적용되어 있습니다.'
    backup = video.with_name(video.name + '.pre-korean')
    if backup.exists() and digest(backup) != ORIGINAL:
        raise ValueError('오프닝 원본 백업의 SHA-256이 일치하지 않습니다.')
    if existing != ORIGINAL and not backup.is_file():
        raise ValueError('오프닝 원본 백업을 찾을 수 없습니다.')
    import shutil

    with tempfile.TemporaryDirectory(dir=video.parent, prefix='.opening-ko-') as folder:
        folder = Path(folder)
        temp = folder / video.name
        original = backup if backup.is_file() else video
        if restore:
            shutil.copyfile(backup, temp)
        else:
            build(ffmpeg, original, temp, recipe)
        if is_running() or digest(video) != existing:
            raise ValueError('변환 중 게임 또는 파일 상태가 바뀌었습니다. Vita3K를 닫고 다시 실행하세요.')
        if not backup.is_file():
            staged_backup = folder / 'original.mp4'
            shutil.copyfile(video, staged_backup)
            if digest(staged_backup) != ORIGINAL:
                raise ValueError('오프닝 원본 백업을 확인할 수 없습니다.')
            if os.name == 'nt':
                os.rename(staged_backup, backup)
            else:
                os.link(staged_backup, backup)
        if restore and digest(temp) != ORIGINAL:
            raise ValueError('복구 영상의 원본 해시가 일치하지 않습니다.')
        if not restore:
            staged_marker = folder / marker.name
            staged_marker.write_text(json.dumps({'source_sha256': ORIGINAL, 'target_sha256': digest(temp)}) + '\n',
                                     encoding='utf-8')
            # Write the hash first so an install interrupted by a failed rename can still be retried.
            os.replace(staged_marker, marker)
        os.replace(temp, video)
    return '오프닝 영상을 원본으로 복구했습니다.' if restore else '오프닝 자막을 적용했습니다.'
