"""Apply the same 25-fps keep ranges as stream.cjs to the selected original voice."""
import json, sys, wave, array, subprocess as sp, tempfile
from pathlib import Path

def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

def main(w):
    meta=read(w/'inputs'/'metadata.json')
    job=read(w/'job.json')
    if meta['source']!=str(Path(job['source']).resolve()) or job.get('sha256',meta['sha256'])!=meta['sha256']:
        raise ValueError('Input changed, rerun prep and check task')
    keep=read(w/'timeline.json')['keep']
    end=total=0
    for a,b in keep:
        if type(a) is not int or type(b) is not int or not end<=a<b or b>meta['duration']*25+1:
            raise ValueError('Invalid keep intervals')
        total+=b-a
        end=b
    if not total:raise ValueError('Empty edit')
    args=['ffmpeg','-nostdin','-v','error','-xerror','-threads','2','-filter_threads','1',
          '-i',job['source'],'-map',f"0:{meta['audio']['index']}",'-vn','-ar','48000','-ac','1','-f','s16le','pipe:1']
    out=w/'speech.wav'
    pos=round(meta['audio_offset']*48000)
    padded=0
    with tempfile.TemporaryFile(dir=w) as err, sp.Popen(args,stdout=sp.PIPE,stderr=err) as p:
        try:
            with wave.open(str(out.with_suffix('.part')),'wb') as f:
                f.setparams((1,2,48000,total*1920,'NONE','not compressed'))
                for a,b in keep:
                    start=a*1920; stop=b*1920
                    while pos<start:
                        n=min(32768,start-pos)
                        if len(p.stdout.read(2*n))!=2*n:
                            raise ValueError('Audio ends before a retained shot')
                        pos+=n
                    cursor=start
                    fade=min(336,(stop-start)//2)
                    while cursor<stop:
                        n=min(32768,stop-cursor)
                        blank=min(n,max(pos-cursor,0))
                        buf=bytes(2*blank)+p.stdout.read(2*(n-blank))
                        missing=n-len(buf)//2
                        padded+=missing
                        samples=array.array('h',buf+bytes(missing*2))
                        for i in range(min(n,max(0,fade-(cursor-start)))):
                            samples[i]=round(samples[i]*(cursor-start+i)/fade)
                        for i in range(max(0,stop-cursor-fade),n):
                            samples[i]=round(samples[i]*(stop-cursor-1-i)/fade)
                        f.writeframesraw(samples.tobytes())
                        cursor+=n;pos+=n-blank
                while p.stdout.read(65536):pass
            if p.wait():
                err.seek(0)
                raise ValueError(err.read()[-1000:].decode(errors='replace'))
        except BaseException:
            p.kill()
            raise
    out.with_suffix('.part').replace(out)
    print(json.dumps(dict(frames=total,samples=total*1920,padded_tail=padded,offset=meta['audio_offset'])))
if __name__=='__main__': main(Path(sys.argv[1]).resolve())
