"""Extract review media, never a transcript. Run under gate.py in the job directory."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess as sp
import wave


def chunks(path,seconds,overlap):
    items=[]
    with wave.open(str(path),'rb') as source:
        hz=source.getframerate()
        count=source.getnframes()
        length=round(seconds*hz)
        jump=round((seconds-overlap)*hz)
        if length<1 or jump<1:raise ValueError('Segment length must exceed overlap')
        for start in range(0,count,jump):
            source.setpos(start)
            n=min(count-start,length)
            output=path.parent/f'part-{len(items)+1:03d}.wav'
            with wave.open(str(output),'wb') as part:
                part.setparams(source.getparams())
                part.writeframes(source.readframes(n))
            items.append({'file':str(output),'start':round(start/hz,5),'end':round((start+n)/hz,5)})
            if start+n>=count:break
    return items


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--job',type=Path,default=Path('job.json'))
    ap.add_argument('--part',type=float,default=18)
    ap.add_argument('--overlap',type=float,default=.7)
    ap.add_argument('--every',type=float,default=3)
    ap.add_argument('--at',type=float)
    ap.add_argument('--seconds',type=float,default=4)
    ap.add_argument('--tempo',type=float,default=1)
    opt=ap.parse_args()
    if not (0<=opt.overlap<opt.part and opt.every>0 and .5<=opt.tempo<=2 and opt.seconds>0):
        ap.error('Check duration, overlap and tempo')
    spec=opt.job.resolve(strict=True)
    job=json.loads(spec.read_text(encoding='utf-8-sig'))
    src=Path(job['source'])
    dr=spec.parent/'listen'
    dr.mkdir(exist_ok=True)
    cmd=['ffmpeg','-nostdin','-v','error','-y','-threads','2']
    if opt.at is not None:
        out=dr/f'ear-{opt.at:.3f}-{opt.tempo:.3f}.wav'
        sp.run(cmd+['-ss',str(max(opt.at,0)),'-t',str(opt.seconds),'-i',str(src),'-vn','-af',f'atempo={opt.tempo}',
                    '-ar','16000','-ac','1','-c:a','pcm_s16le',str(out)],check=True)
        with wave.open(str(out),'rb') as f:
            if not f.getnframes():raise ValueError('Requested time outside the input')
        print(out)
        return
    meta=json.loads(sp.check_output(['ffprobe','-v','error','-of','json','-show_format','-show_streams',str(src)]))
    v=next(s for s in meta['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic'))
    a=next(s for s in meta['streams'] if s['codec_type']=='audio')
    rate=float(Fraction(v['avg_frame_rate']))
    duration=float(v.get('duration') or meta['format']['duration'])
    notes=[]
    if v.get('avg_frame_rate')!=v.get('r_frame_rate') or rate!=25:notes.append('Check timestamps and source FPS before using a 25 fps edit list.')
    if abs(float(v.get('start_time',0))-float(a.get('start_time',0)))>.01:notes.append('Audio start offset must be preserved or normalized first.')
    if abs(float(a.get('duration') or duration)-duration)>.04:notes.append('Audio and video have different lengths. Listen to the tail.')
    if any(s.get('rotation',0) for s in v.get('side_data_list',[])):notes.append('Normalize orientation before reading raw pixels.')
    if v.get('color_transfer') in ('smpte2084','arib-std-b67'):notes.append('Tone map HDR before the SDR compositor.')
    thumb=f'fps=1/{opt.every}:round=up,scale=216:384:force_original_aspect_ratio=decrease:flags=area,pad=216:384:(ow-iw)/2:(oh-ih)/2,setsar=1,tile=4x4:padding=2:color=0x101820'
    pcm=['-map',f"0:{a['index']}",'-ac','1','-c:a','pcm_s16le','-ar']
    sp.run(cmd+['-i',str(src),'-map',f"0:{v['index']}",'-an','-vf',thumb,'-threads','1','-q:v','2',str(dr/'sheet-%03d.jpg')]
           +pcm+['48000',str(dr/'voice.wav')]+pcm+['16000',str(dr/'mono16.wav')],check=True)
    parts=chunks(dr/'mono16.wav',opt.part,opt.overlap)
    # Include earlier sheets only when created for this invocation.
    sheets=[str(dr/f'sheet-{i:03d}.jpg') for i in range(1,math.ceil(duration/opt.every/16)+1) if (dr/f'sheet-{i:03d}.jpg').is_file()]
    if not parts or not sheets:raise ValueError('Missing audio or video. Inspect source streams.')
    (dr/'probe.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')
    summary=dict(duration=duration,fps=rate,size=[v['width'],v['height']],notes=notes,step=opt.every,sheets=sheets,audio=parts)
    (dr/'index.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
