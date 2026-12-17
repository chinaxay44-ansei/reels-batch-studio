"""Prepare listening material or verify a finished Reels file. No speech recognition."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import wave

FF = ['ffmpeg', '-nostdin', '-y', '-hide_banner', '-nostats', '-xerror',
      '-threads', '2', '-filter_threads', '1', '-filter_complex_threads', '1']
RATE = 16000
CHUNK = 14
VERSION = 1


def digest(file):
    with file.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save_json(path, data):
    tmp = path.with_suffix('.json.part')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def run(args):
    p = sp.run(args, stdout=sp.PIPE, stderr=sp.PIPE, text=True, encoding='utf-8', errors='replace')
    if p.returncode:
        raise ValueError(p.stderr[-1400:].strip() or f'Failed: {args[0]}')
    return p


def probe(src):
    raw = json.loads(run(['ffprobe', '-v', 'error', '-of', 'json', '-show_format',
                          '-show_streams', src]).stdout)
    streams = raw['streams']
    video = next((s for s in streams if s['codec_type'] == 'video' and
                  not s.get('disposition', {}).get('attached_pic')), None)
    audio = next((s for s in streams if s['codec_type'] == 'audio' and
                  s.get('disposition', {}).get('default')), None)
    audio = audio or next((s for s in streams if s['codec_type'] == 'audio'), None)
    if not video or not audio:
        raise ValueError('Both video and speech tracks are required')
    dur = float(video.get('duration') or raw['format'].get('duration') or 0)
    if dur <= 0:
        raise ValueError('Invalid video duration')
    return video, audio, dur


def sheet(dur, landscape=False):
    # Select on timestamps rather than frame counts so VFR clips remain evenly sampled.
    w, h, grid = (320, 180, '4x5') if landscape else (180, 320, '5x4')
    font = next((p for p in [Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/arial.ttf',
                             Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')] if p.is_file()), None)
    fontarg = "fontfile='" + font.as_posix().replace(':', r'\:') + "':" if font else ''
    return (f"setpts=PTS-STARTPTS,select='lt(selected_n,20)*gte(t,selected_n*{dur/20:.7f})',"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,drawtext={fontarg}"
            r"text='%{pts\:hms}':x=4:y=6:fontcolor=white:fontsize=16:box=1:boxcolor=black@0.75,"
            f"tile={grid}:nb_frames=20")


def image_args(file):
    return ['-frames:v', '1', '-q:v', '3', '-threads:v', '1', '-update', '1', file]


def audio_chunks(src, out, audio):
    cmd = FF + ['-i', src, '-map', f"0:{audio['index']}", '-vn', '-ac', '1', '-ar', str(RATE),
                '-af', 'asetpts=PTS-STARTPTS,silencedetect=n=-35dB:d=0.20',
                '-f', 's16le', 'pipe:1']
    chunks, samples = [], 0
    with tempfile.TemporaryFile(dir=out) as log:
        with sp.Popen(cmd, stdout=sp.PIPE, stderr=log) as process:
            try:
                while buf := process.stdout.read(2 * RATE * CHUNK):
                    path = out / f'listen{len(chunks):02d}.wav'
                    tmp = path.with_suffix('.wav.part')
                    with wave.open(str(tmp), 'wb') as f:
                        f.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
                        f.writeframes(buf)
                    tmp.replace(path)
                    start = samples / RATE
                    samples += len(buf) // 2
                    chunks.append(dict(file=path.name, start=start, end=samples / RATE,
                                       sha256=digest(path)))
            except BaseException:
                process.kill()
                raise
        log.seek(0)
        text = log.read().decode('utf-8', errors='replace')
    if process.returncode or not chunks:
        raise ValueError('Audio extraction failed. ' + text[-800:])
    pauses = []
    for end, length in re.findall(r'silence_end: ([\d.]+) \| silence_duration: ([\d.]+)', text):
        pauses.append([round(max(0, float(end)-float(length)), 4), float(end)])
    return chunks, pauses


def prep(src, out):
    meta, view = out/'metadata.json', out/'overview.jpg'
    fingerprint = digest(src)
    if meta.is_file() and view.is_file():
        try:
            data = json.loads(meta.read_text(encoding='utf-8'))
            if (data['version'] == VERSION and data['sha256'] == fingerprint and
                    data['source'] == str(src) and data['chunks'] and
                    data['overview_sha256'] == digest(view) and
                    all(digest(out / c['file']) == c['sha256'] for c in data['chunks'])):
                return dict(reused=True, metadata=str(meta), chunks=len(data['chunks']))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    video, audio, duration = probe(src)
    rotation = next((s['rotation'] for s in video.get('side_data_list', []) if 'rotation' in s), 0)
    wide = (video['width'] > video['height']) != bool(rotation % 180)
    run(FF + ['-v', 'error', '-i', src, '-map', f"0:{video['index']}", '-an',
              '-vf', sheet(duration, wide)] + image_args(view))
    if not view.is_file():
        raise ValueError('No video frames')
    chunks, pauses = audio_chunks(src, out, audio)
    # All span times are seconds from the beginning of the selected audio stream.
    offset = float(audio.get('start_time', 0)) - float(video.get('start_time', 0))
    save_json(meta, dict(version=VERSION, source=str(src), sha256=fingerprint,
                         video=video, audio=audio, duration=duration, audio_offset=offset,
                         chunks=chunks, silences=pauses, overview_sha256=digest(view)))
    return dict(reused=False, metadata=str(meta), duration=duration, chunks=len(chunks))


def audit(src, out, expected):
    result = dict(ok=False, video=str(src), warnings=[], errors=[])
    report = out / 'audit.json'
    save_json(report, result)
    try:
        video, audio, duration = probe(src)
        result.update(duration=duration, sha256=digest(src))
        errors, warnings = result['errors'], result['warnings']
        def require(ok, reason):
            if not ok:
                errors.append(reason)
        require(video['codec_name'] == 'h264' and video.get('pix_fmt') == 'yuv420p',
                'Expected H.264 yuv420p')
        require((video['width'],video['height']) == (1080,1920) and
                not any(s.get('rotation',0) % 360 for s in video.get('side_data_list', [])) and
                video.get('sample_aspect_ratio','1:1') in ('1:1','N/A'), 'Expected upright 1080x1920')
        require(video['avg_frame_rate'] == '25/1', 'Expected 25 fps')
        require(audio['codec_name'] == 'aac' and audio['sample_rate'] == '48000', 'Expected AAC 48 kHz')
        require(expected > 0 and abs(duration - expected/25) < .001, 'Timeline duration mismatch')
        dt = abs(float(audio.get('duration', 0)) - duration)
        a0, v0 = (float(s.get('start_time', 0)) for s in (audio, video))
        require(dt <= .045 and abs(a0 - v0) <= .04 and max(abs(a0), abs(v0)) <= .04,
                'Audio/video start or duration mismatch')
        result.update(av_duration_delta=round(dt,5), av_start_delta=round(a0-v0,5))
        if errors:
            return result
        graph = (f"[0:{video['index']}]scale=270:480:flags=fast_bilinear,vfrdet,"
                 "blackdetect=d=0.08:pix_th=0.07,freezedetect=n=-55dB:d=0.48,"
                 f"split[full][pick];[pick]{sheet(duration)}[grid];"
                 f"[0:{audio['index']}]ebur128=peak=true:framelog=verbose[meters]")
        r = run(FF + ['-progress','pipe:1','-stats_period','60','-i',src,'-filter_complex',graph,
                      '-map','[full]','-map','[meters]','-fps_mode','passthrough','-threads:v','1',
                      '-f','null',os.devnull,'-map','[grid]'] + image_args(out/'overview.jpg'))
        log = r.stderr
        frames = int(re.findall(r'(?m)^frame=\s*(\d+)', r.stdout)[-1])
        require(frames == expected, f'Decoded {frames} frames, expected {expected}')
        var = re.search(r'VFR:[\d.]+ \((\d+)/',log)
        require(var is not None and int(var[1]) == 0, 'Variable or invalid frame timing')
        def level(pattern):
            value = re.findall(pattern,log)[-1]
            return None if 'inf' in value else float(value)
        loud = level(r'\bI:\s+(-?[\d.]+|-?inf) LUFS')
        peak = level(r'Peak:\s+(-?[\d.]+|-?inf) dBFS')
        require(peak is not None and peak > -70, 'Silent audio')
        if loud is None or not (-18 <= loud <= -12):
            warnings.append('Check speech loudness')
        if peak is not None and peak >= -0.5:
            warnings.append('Check peak headroom')
        black = [[float(a), float(b)] for a,b in re.findall(r'black_start:([\d.]+) black_end:([\d.]+)',log)]
        freezes = [float(t) for t in re.findall(r'freeze_start: ([\d.]+)',log)]
        if black:
            warnings.append('Review black intervals')
            require(sum(end-start for start,end in black) < duration*.95, 'Black video')
        if freezes:
            warnings.append('Review stationary frames including graphic holds')
        require((out/'overview.jpg').is_file(), 'No QA sheet')
        result.update(ok=not errors, frames=frames, lufs=loud, peak_db=peak, black=black, freezes=freezes)
    except Exception as exc:
        result['errors'].append(str(exc))
    finally:
        save_json(report, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest='action', required=True)
    for action in ('prep','audit'):
        sub = cmds.add_parser(action)
        sub.add_argument('video', type=Path)
        sub.add_argument('work', type=Path)
        if action == 'audit':
            sub.add_argument('--frames', type=int, required=True)
    args = parser.parse_args()
    src = args.video.resolve()
    out = args.work.resolve() / ('inputs' if args.action == 'prep' else 'qa')
    out.mkdir(parents=True,exist_ok=True)
    result = prep(src,out) if args.action == 'prep' else audit(src,out,args.frames)
    print(json.dumps(result,ensure_ascii=False))
    return 0 if result.get('ok',True) else 1


if __name__ == '__main__':
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())

