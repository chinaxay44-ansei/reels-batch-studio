"""Copy an already limited-range Rec.709 H.264 encode and restore any omitted colour tags.
This does not convert pixels. The destination must be new. Check all coded slices and AAC.
"""
from pathlib import Path
import argparse,json,subprocess as sp

def meta(p):
    return json.loads(sp.check_output(['ffprobe','-v','error','-show_streams','-of','json',p]))['streams']
def proof(p,video):
    args=['ffmpeg','-nostdin','-v','error','-i',str(p)]
    if video:args+=['-map','0:v:0','-c:v','copy','-bsf:v','filter_units=pass_types=1-5']
    else:args+=['-map','0:a:0','-c:a','copy']
    return sp.check_output(args+['-f','hash','-hash','sha256','-']).decode().strip()
def repair(p,d):
    v,a=meta(p)[:2]
    if not (v['codec_name']=='h264' and a['codec_name']=='aac' and v.get('color_space')=='bt709' and v.get('color_range','tv')=='tv'):
        raise ValueError('Use only on verified Rec.709 limited-range H.264 AAC exports.')
    if any(v.get(k) not in ('bt709',None,'unknown') for k in ('color_transfer','color_primaries')):
        raise ValueError('Source has a different colour encoding.')
    if d.exists():raise FileExistsError(str(d))
    sp.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-n','-i',str(p),'-map','0:v:0','-map','0:a:0','-map_metadata','0','-c','copy',
        '-bsf:v','h264_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1',
        '-colorspace','bt709','-color_trc','bt709','-color_primaries','bt709','-color_range','tv','-movflags','+faststart+write_colr',str(d)],check=True)
    vv,aa=meta(d)[:2]
    if not all(vv.get(k)=='bt709' for k in ['color_space','color_transfer','color_primaries']):raise ValueError('Metadata validation failed.')
    for s,t in [(v,vv),(a,aa)]:
        for k in ('codec_name','nb_frames','duration','start_time','width','height','sample_rate','avg_frame_rate'):
            if s.get(k)!=t.get(k):raise ValueError((k,s.get(k),t.get(k)))
    video=proof(p,True);audio=proof(p,False)
    if video!=proof(d,True) or audio!=proof(d,False):raise ValueError('Compressed slices or audio samples changed.')
    print('Coded video slices and AAC packets identical.',video,audio)
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path)
    ap.add_argument('output',type=Path)
    opt=ap.parse_args()
    repair(opt.source,opt.output)
