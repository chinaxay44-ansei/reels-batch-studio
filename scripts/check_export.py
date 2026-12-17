"""Stream a finished Reel, verify the edit against the original, produce review images.
Supply the actual edit decisions, an inspected CTA rectangle and optionally a face patch.
All times in seconds, all frame spans are [start,stop), all boxes x0 y0 x1 y1 at full size.
No uploads, speech or face recognition; a crop of the same shot is used as a visual check.
"""
from __future__ import annotations
import argparse, json, math, os, re, struct, subprocess as sp, sys
from pathlib import Path
from fractions import Fraction
from hashlib import sha256

for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[k]='1'
import numpy as np
import cv2 as cv
cv.setNumThreads(1)

def report(path):
    return json.loads(sp.check_output(['ffprobe','-v','error','-show_format','-show_streams','-of','json',str(path)]))

def getstreams(path):
    m=report(path)
    return tuple(next(s for s in m['streams'] if s['codec_type']==k) for k in ['video','audio'])

def front_index(path):
    """Read actual atom headers. Encoded video can contain the byte sequence 'moov'."""
    with open(path,'rb') as f:
        while True:
            raw=f.read(8)
            if len(raw)<8:return False
            n,tag=struct.unpack('>I4s',raw)
            if tag in (b'moov',b'mdat'):return tag==b'moov'
            if n==0:return False
            if n==1:
                n=struct.unpack('>Q',f.read(8))[0]
                if n<16:return False
                f.seek(n-16,1)
            elif n>=8:f.seek(n-8,1)
            else:return False

def digest(path):
    h=sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(512*1024),b''):h.update(b)
    return h.hexdigest()

def ff(path):
    return ['ffmpeg','-v','error','-nostdin','-xerror','-threads','3','-i',str(path)]

def mono(path,sr=12000):
    raw=sp.check_output(ff(path)+['-vn','-map','0:a:0','-ac','1','-ar',str(sr),'-f','f32le','-'])
    return np.frombuffer(raw,dtype='<f4')

def loudness(path):
    p=sp.run(['ffmpeg','-hide_banner','-nostats','-threads','2','-i',str(path),'-vn',
              '-af','ebur128=peak=true:framelog=verbose','-f','null','-'],capture_output=True,check=True)
    s=p.stderr.decode('utf-8','replace').split('Summary:')[-1]
    out={}
    for name,pat in [('LUFS',r'\bI:\s+(-?[\d.]+)\s+LUFS'),('true_peak_dB',r'Peak:\s+(-?[\d.]+)\s+dBFS'),('LRA',r'LRA:\s+(-?[\d.]+)\s+LU')]:
        m=re.search(pat,s)
        if m:out[name]=float(m.group(1))
    return out

def sync(path,src,keep,source_rate,intro_s=0):
    """Find the original voice inside the mix in short windows per kept section."""
    from scipy import signal
    hz=12000
    filt=signal.butter(3,(185,4450),btype='band',output='sos',fs=hz)
    sound=[signal.sosfilt(filt,mono(p,hz)).astype(np.float32) for p in [path,src]]
    mix,ref=sound; tick=intro_s; found=[]
    radius=int(.158*hz)
    for i,(start,end) in enumerate(keep):
        a=round(start*hz/source_rate)
        b=round(end*hz/source_rate)
        nd=round(tick*hz)
        tick+=(end-start)/source_rate
        d=b-a
        if d<.26*hz:continue
        margin=min(int(.12*hz),d//6)
        for subset in np.array_split(np.arange(margin,d-margin,dtype=np.int32),max(1,round(d/(2.7*hz)))):
            l,r=map(int,[subset[0],subset[-1]+1])
            y=ref[a+l:a+r]
            if len(y)<.15*hz or np.mean(y*y)<1e-8:continue
            lo=max(0,nd+l-radius);hi=min(len(mix),nd+r+radius)
            x=mix[lo:hi]
            if len(x)<len(y):continue
            cr=signal.correlate(x,y,mode='valid',method='fft')
            power=np.r_[0,np.cumsum(x*x,dtype=np.float64)]
            div=np.sqrt(np.maximum((power[len(y):]-power[:-len(y)])*np.dot(y,y),1e-16))
            strength=cr/div
            arg=int(np.argmax(strength)); lag=arg+lo-nd-l
            found.append({'cut':i,'t':round((nd+l)/hz,3),'r':round(float(strength[arg]),4),'lag_ms':round(lag*1000/hz,2)})
    lags=[abs(x['lag_ms']) for x in found if x['r']>.35]
    return {'tested':len(found),'correlated':len(lags),'max_lag_ms':max(lags,default=None),'min_r':min((x['r'] for x in found),default=None),
            'offsets':found,'edit_duration':round(tick,5)}

def sec_ranges(indices,fps):
    x=sorted(set(map(int,indices)))
    if not x:return []
    spans=[]; first=last=x[0]
    for n in x[1:]:
        if last+1!=n:
            spans.append([round(first/fps,4),round((last+1)/fps,4)])
            first=n
        last=n
    spans.append([round(first/fps,4),round((last+1)/fps,4)])
    return spans

def tag_score(gray,ref,box):
    """Match three inner text patches independently to allow slight CTA movement."""
    x0,y0,x1,y1=box
    w=x1-x0;h=y1-y0
    ans=[]
    for f in [0.17,0.5,0.83]:
        a=x0+round(w*(f-.11)); b=x0+round(w*(f+.11))
        u=y0+round(.20*h); v=y1-round(.20*h)
        patch=ref[u:v,a:b]
        pad=max(8,round(w*.078));dh=max(9,round(h*.64))
        band=gray[max(0,u-dh):v+dh,max(0,a-pad):b+pad]
        if patch.std()<6:ans.append(0.)
        else:ans.append(float(cv.minMaxLoc(cv.matchTemplate(band,patch,cv.TM_CCOEFF_NORMED))[1]))
    return ans

def still(path,sec,w,h):
    raw=sp.check_output(['ffmpeg','-v','error','-nostdin','-ss',str(sec),'-threads','2','-i',str(path),'-an','-frames:v','1',
        '-vf',f'scale={w}:{h}:flags=area','-pix_fmt','gray','-threads','1','-f','rawvideo','-'])
    return np.frombuffer(raw,np.uint8).reshape(h,w)

def scales(patch):
    return [cv.resize(patch,None,fx=z,fy=z,interpolation=cv.INTER_AREA if z<1 else cv.INTER_LINEAR)
            for z in (.34,.44,.56,.70,.80,.90,1.,1.09,1.20,1.34,1.50,1.70) if min(patch.shape)*z>10]

def match_footage(gray,bank):
    sm=cv.resize(gray,(180,320),interpolation=cv.INTER_AREA)
    scores=[]
    for x in bank:
        if x.shape[0]>320 or x.shape[1]>180:continue
        scores.append(float(cv.minMaxLoc(cv.matchTemplate(sm,x,cv.TM_CCOEFF_NORMED))[1]))
    return max(scores,default=0)

def write_sheets(thumbs,fps,folder):
    paths=[]
    for i in range(0,len(thumbs),20):
        chosen=thumbs[i:i+20]
        page=np.full((math.ceil(len(chosen)/5)*450,1250,3),(25,21,18),np.uint8)
        for j,(n,img) in enumerate(chosen):
            x=(j%5)*250;y=(j//5)*450
            page[y:y+432,x+4:x+247]=img
            cv.putText(page,f'{n/fps:06.2f} s',(x+9,y+446),cv.FONT_HERSHEY_SIMPLEX,.42,(232,230,215),1,cv.LINE_AA)
        name=folder/f'grid-{i//20:02d}.jpg'
        name.write_bytes(cv.imencode('.jpg',page,[cv.IMWRITE_JPEG_QUALITY,95])[1].tobytes())
        paths.append(name.name)
    return paths


def scan(path,info,out,checks):
    v,a=getstreams(path)
    fps=float(Fraction(v['avg_frame_rate']))
    w,h=360,640
    W,H=v['width'],v['height'];N=int(v.get('nb_frames') or round(float(v['duration'])*fps))
    out.mkdir(parents=True,exist_ok=True)
    box=info.get('cta_box');probe=info.get('patch_box');cstart=info.get('ref_sec',.48)
    if box:
        cb=tuple(round(x*s) for x,s in zip(box,[w/W,h/H,w/W,h/H]))
        if cb[0]<0 or cb[1]<0 or cb[2]>w or cb[3]>h or cb[2]-cb[0]<24 or cb[3]-cb[1]<5:
            raise ValueError(f'CTA rectangle invalid at {W}x{H}: {box}')
    if probe:
        f=still(path,info.get('patch_sec',cstart),180,320)
        x0,y0,x1,y1=[round(x*s) for x,s in zip(probe,[180/W,320/H,180/W,320/H])]
        bank=scales(f[y0:y1,x0:x1])
        if not bank:raise ValueError('The reference crop must include the speaker’s eyes and nose.')
    if box:ref=still(path,cstart,w,h)
    if 'checks_s' in info:
        inds=[min(N-1,max(0,round(t*fps))) for t in info['checks_s']]
    else:
        inds=[int(n) for n in np.linspace(0,N-1,40)]
    picks={0,N-1,*inds}
    if checks:
        picks.update(int(s*fps) for s in checks)
    d=round(fps*.4); masks=np.zeros(N,dtype=bool)
    for s,e in info.get('face_intervals',[]):
        if not (0<=s<e<=N/fps+.05):raise ValueError(f'Bad face interval {s} {e}')
        masks[round(s*fps):round(e*fps)]=True
    cmd=ff(path)+['-map','0:v:0','-an','-vf',f'scale={w}:{h}:in_color_matrix=bt709:flags=area',
                      '-pix_fmt','bgr24','-threads','2','-fps_mode','passthrough','-f','rawvideo','pipe:1']
    proc=sp.Popen(cmd,stdout=sp.PIPE,bufsize=w*h*3)
    last=None; n=0; luma=[]; motion=[]; ctas=[]; faces=[]; thumbs=[]
    try:
        while True:
            raw=proc.stdout.read(w*h*3)
            if not raw:break
            if len(raw)!=w*h*3:raise ValueError(f'Incomplete frame {n}')
            im=np.frombuffer(raw,np.uint8).reshape(h,w,3)
            g=cv.cvtColor(im,cv.COLOR_BGR2GRAY)
            luma.append(float(g.mean()))
            if box:ctas.append(tag_score(g,ref,cb))
            if last is not None:motion.append(float(cv.absdiff(g,last).mean()))
            if n in picks:thumbs.append((n,cv.resize(im,(243,432),interpolation=cv.INTER_AREA)))
            if probe and n%d==d//2:
                faces.append([n,match_footage(g,bank),int(masks[n]) if n<N else 0])
            last=g; n+=1
    finally:
        proc.stdout.close()
        if proc.wait():raise RuntimeError('Failed to decode export')
    result={'frames':n,'fps':fps,'luma_range':[round(min(luma),1),round(max(luma),1)],
            'low_motion':sec_ranges(np.where(np.asarray(motion)<.032)[0]+1,fps),
            'sheets':write_sheets(thumbs,fps,out)}
    if info.get('face_intervals'):
        result['planned_speaker_pct']=round(100*int(masks.sum())/n,2)
    if probe and faces:
        f=np.array(faces);det=f[:,1]>.68
        result['sampled_speaker_match_pct']=round(100*float(det.mean()),2)
        result['sampled_intersection_pct']=round(100*float(np.mean(det & (f[:,2]>0))),2)
        result['planned_but_uncertain_s']=[round(t/fps,3) for t in f[(f[:,2]>0)&(~det),0]]
        np.savetxt(out/'shot_check.csv',f,fmt=['%d','%.4f','%d'],delimiter=',',header='frame,crop_correlation,planned',comments='')
    if ctas:
        cc=np.array(ctas)
        result['cta_min']=cc.min(0).round(4).tolist()
        result['cta_worst_s']=(cc.argmin(0)/fps).round(4).tolist()
        result['cta_suspect']=sec_ranges(np.flatnonzero(cc.min(1)<.60),fps)
        np.savetxt(out/'cta_check.csv',cc,fmt='%.4f',delimiter=',',header='left,middle,right',comments='')
    return result

def verify(info,folder,checks=None):
    path=Path(info['output']).resolve()
    v,a=getstreams(path)
    duration=float(v['duration'])
    fps=float(Fraction(v['avg_frame_rate']))
    obj={'file':str(path),'sha256':digest(path),'bytes':path.stat().st_size,'duration':duration,'faststart':front_index(path),
         'v':{k:v.get(k) for k in ['codec_name','pix_fmt','profile','level','width','height','sample_aspect_ratio','display_aspect_ratio','r_frame_rate','avg_frame_rate','bit_rate','start_time','color_space','color_transfer','color_primaries','nb_frames']},
         'a':{k:a.get(k) for k in ['codec_name','sample_rate','channels','duration','start_time','bit_rate']},
         'mix':loudness(path)}
    issues=[]
    if (v['width'],v['height'])!=(1080,1920) or v.get('sample_aspect_ratio','1:1')!='1:1':issues.append('geometry')
    if fps!=25. or v['codec_name']!='h264' or v['pix_fmt']!='yuv420p' or a['codec_name']!='aac' or a['sample_rate']!='48000':issues.append('codec/rate')
    if v.get('color_space')!='bt709' or v.get('color_primaries')!='bt709' or v.get('color_transfer')!='bt709':issues.append('colour metadata')
    if not obj['faststart']:issues.append('moov placement')
    if v.get('profile')!='High' or v.get('level')!=41:issues.append('profile or level')
    if abs(float(a['duration'])-duration)>1.1/fps or abs(float(a.get('start_time',0))-float(v.get('start_time',0)))>.5/fps:issues.append('track offsets')
    if not (-18<=obj['mix'].get('LUFS',-100)<=-12) or obj['mix'].get('true_peak_dB',10)>-.5:issues.append('loudness/peak')
    if info.get('source') and info.get('keep_src_frames'):
        src=Path(info['source']).resolve()
        sv,sa=getstreams(src)
        rate=float(info.get('edit_rate') or Fraction(sv['avg_frame_rate']))
        total_source_frames=round(float(sv['duration'])*rate) if info.get('edit_rate') else int(sv.get('nb_frames') or round(float(sv['duration'])*rate))
        keep=info['keep_src_frames']
        last=0
        for b,e in keep:
            if not (0<=b<e<=total_source_frames):raise ValueError(f'Invalid source frames {b}..{e}')
            if b<last:issues.append('repeated or reordered section')
            last=e
        obj['source_duration']=float(sv['duration'])
        obj['audio_check']=sync(path,src,keep,rate,float(info.get('intro_s',0)))
        c=obj['audio_check']
        if c['correlated']<.9*c['tested'] or not c['tested'] or (c['max_lag_ms'] or 0)>1000/fps:issues.append('speech timing')
        if duration+1/fps<c['edit_duration'] or duration-c['edit_duration']>1.2:issues.append('edit duration')
    obj['picture']=scan(path,info,folder,checks)
    s=obj['picture']
    if s['frames']!=int(v.get('nb_frames',-1)) or abs(s['frames']/fps-duration)>.1/fps:issues.append('frame count')
    if s.get('planned_speaker_pct',0)<30:issues.append('face EDL')
    if s.get('sampled_speaker_match_pct',100)<30:issues.append('check face montage')
    if 'cta_min' not in s or s['cta_suspect']:issues.append('inspect CTA')
    if any(e-b>.30 for b,e in s['low_motion']):issues.append('held frames')
    if s['luma_range'][0]<8 or s['luma_range'][1]>246:issues.append('exposure excursions')
    if info.get('_captions_end') and abs(info['_captions_end']-duration)>.042:issues.append('last caption end')
    obj['cut_sha256']=info.get('_cut_sha256')
    obj['review']=sorted(set(issues))
    (folder/'qa.json').write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf-8')
    summary={k:obj[k] for k in ['duration','bytes','mix','review']}
    if 'audio_check' in obj:summary.update({k:x for k,x in obj['audio_check'].items() if k!='offsets'})
    summary.update({k:x for k,x in s.items() if k not in ['sheets','low_motion','planned_but_uncertain_s','cta_suspect']})
    print(json.dumps(summary,ensure_ascii=False))
    return obj

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('manifest',type=Path,help='JSON UTF-8, input and output paths absolute or relative to this manifest')
    ap.add_argument('--out',type=Path)
    ap.add_argument('--also',nargs='*',type=float,help='Extra cut times to review')
    ap.add_argument('--strict',action='store_true',help='Return 2 for any manual review flags')
    opt=ap.parse_args()
    manifest=opt.manifest.resolve()
    info=json.loads(manifest.read_text(encoding='utf-8-sig'))
    for k in ['source','output']:
        if k in info:info[k]=str((manifest.parent/info[k]).resolve())
    folder=opt.out or manifest.parent/'qa'
    if 'transcript' in info:
        table=(manifest.parent/info['transcript']).resolve()
        if not table.is_file():raise FileNotFoundError(table)
        if table.suffix.lower()=='.json':
            cues=json.loads(table.read_text(encoding='utf-8-sig'))
            if isinstance(cues,list) and cues and all(isinstance(r,dict) and 'start' in r and 'end' in r for r in cues):
                t=0.;pts=[]
                for row in cues:
                    a,b=float(row['start']),float(row['end'])
                    if abs(a-t)>.042 or b<=a:raise ValueError(f'Check caption boundaries at {a} s')
                    if not str(row.get('text') or row.get('he') or row.get('line') or '').strip():raise ValueError(f'Empty caption at {a} s')
                    pts.append(.5*(a+b));t=b
                info['checks_s']=sorted({*info.get('checks_s',[]),*pts})
                info['_captions_end']=t
    info['_cut_sha256']=digest(manifest)
    obj=verify(info,folder,opt.also)
    if opt.strict and obj['review']:sys.exit(2)

if __name__=='__main__':main()
