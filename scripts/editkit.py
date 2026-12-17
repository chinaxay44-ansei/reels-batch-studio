"""25 fps edit clock, sample-accurate dialogue and bounded-memory RGB compositing.
A shot function receives (output_index, source_index, rgb_source) and returns 1080x1920 RGB.
"""
from bisect import bisect_left
import json
from pathlib import Path
import subprocess as sp
import wave
import numpy as np

FPS=25
RATE=48000
STEP=RATE//FPS


class Edit:
    """Keep intervals are half open, measured on the 25 fps working clock."""
    def __init__(self,keep,tail=0):
        self.keep=[tuple(r) for r in keep]
        self.frames=[]
        last=0
        for a,b in self.keep:
            if type(a)!=int or type(b)!=int or not last<=a<b:
                raise ValueError('Keep strictly ordered, nonempty integer frame ranges')
            self.frames.extend(range(a,b))
            last=b
        if not self.frames or type(tail)!=int or tail<0:raise ValueError('Empty edit or invalid tail')
        self.content=len(self.frames)
        self.frames.extend([self.frames[-1]]*tail)
        self.N=len(self.frames)
        self.seconds=self.N/FPS

    @classmethod
    def from_gaps(cls,total,gaps,tail=0):
        """Create from removed source-second intervals after checking syllables by ear."""
        keep=[];prev=0
        for a,b in gaps:
            x,y=round(FPS*a),round(FPS*b)
            if not prev<=x<y<=total:raise ValueError((a,b))
            if x>prev:keep.append((prev,x))
            prev=y
        if prev<total:keep.append((prev,total))
        return cls(keep,tail)

    def index(self,source_sec):
        return bisect_left(self.frames,round(source_sec*FPS),0,self.content)

    def time(self,source_sec):
        return self.index(source_sec)/FPS

    def cues(self,source_lines):
        """List of source (start_seconds,text), mapped once. Resolve collapsed cues by hand."""
        lines=[(self.index(s),t) for s,t in source_lines]
        if not lines:raise ValueError('No captions')
        result=[]
        for (a,text),b in zip(lines,[r[0] for r in lines[1:]]+[self.N]):
            if a>=b or a>=self.content or not text.strip():raise ValueError(('Collapsed caption',a,b,text))
            result.append(dict(start=a/FPS,end=b/FPS,text=text))
        return result

    def voice(self,wav='listen/voice.wav',fade_ms=7,soften=()):
        """Return mono float32. Only soften known nonverbal intervals on the edited clock."""
        x=np.zeros(self.N*STEP,np.float32)
        i=0
        with wave.open(str(wav),'rb') as f:
            if (f.getnchannels(),f.getsampwidth(),f.getframerate())!=(1,2,RATE):raise ValueError('Use mono PCM16, 48 kHz')
            for j,(a,b) in enumerate(self.keep):
                frames=(b-a)*STEP
                f.setpos(min(f.getnframes(),a*STEP))
                data=np.frombuffer(f.readframes(frames),dtype='<i2').astype(np.float32)/32768
                if frames-len(data)>RATE*.25:raise ValueError('Audio shorter than video, listen and handle tail explicitly')
                fade=min(round(fade_ms*RATE/1000),len(data)//3)
                if fade>0:
                    r=np.sin(np.linspace(0,np.pi/2,fade))**2
                    if j>0 or a>0:data[:fade]*=r
                    if j<len(self.keep)-1:data[-fade:]*=r[::-1]
                x[i:i+len(data)]=data
                i+=frames
        for start,end,reduction in soften:
            a,b=round(start*RATE),round(end*RATE)
            if not (0<=a<b<=len(x) and reduction>=0):raise ValueError((start,end,reduction))
            u=np.arange(b-a)
            env=(np.sin(np.clip(u/312,0,1)*np.pi/2)*np.sin(np.clip((b-a-1-u)/1008,0,1)*np.pi/2))**2
            x[a:b]*=1-env*(1-10**(-reduction/20))
        return x

    def encode(self,source,mix,draw,dest='master.mp4',lang='und',crf=16,preset='fast'):
        """Render once, in source order. Video effects and typography belong in draw()."""
        source=Path(source).resolve(strict=True)
        mix=Path(mix).resolve(strict=True)
        dest=Path(dest).resolve()
        if dest.exists():raise FileExistsError('Use a new staging name for a new pass')
        meta=json.loads(sp.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_streams','-of','json',str(source)]))['streams'][0]
        w,h=meta['width'],meta['height']
        if any(int(s.get('rotation',0))%180 for s in meta.get('side_data_list',[])):w,h=h,w
        if meta.get('color_transfer') in ('smpte2084','arib-std-b67'):raise ValueError('Convert HDR to SDR before using this encoder')
        matrix=meta.get('color_space')
        if matrix not in ['bt709','bt470bg','smpte170m']:matrix='bt709' if max(w,h)>=1280 else 'bt601'
        with wave.open(str(mix),'rb') as f:
            if f.getframerate()!=RATE or f.getnframes()!=self.N*STEP:
                raise ValueError(f'Expected {self.N*STEP} samples at 48 kHz, including tail')
        read=['ffmpeg','-nostdin','-v','error','-threads','3','-i',str(source),'-an','-map','0:v:0','-vf',
              'fps=25:round=near,scale=in_color_matrix='+matrix+':out_range=full:flags=bilinear+accurate_rnd',
              '-frames:v',str(self.frames[-1]+1),'-threads','2','-pix_fmt','rgb24','-f','rawvideo','-']
        vf='scale=1080:1920:in_range=full:out_range=tv:out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int,format=yuv420p,setsar=1,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709'
        write=['ffmpeg','-v','error','-n','-nostdin','-f','rawvideo','-pixel_format','rgb24','-video_size','1080x1920',
               '-framerate','25','-i','pipe:0','-i',str(mix),'-map','0:v:0','-map','1:a:0','-map_metadata','-1',
               '-vf',vf,'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-color_range','tv',
               '-metadata:s:v:0','language='+lang,'-metadata:s:a:0','language='+lang,
               '-c:v','libx264','-profile:v','high','-level:v','4.1','-refs','4','-g','50','-threads','5',
               '-preset',preset,'-crf',str(crf),'-maxrate','21M','-bufsize','30M',
               '-x264-params','aq-mode=3:aq-strength=0.81:deblock=-1,-1',
               '-bsf:v','h264_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1',
               '-c:a','aac','-ar','48000','-b:a','256k','-movflags','+faststart+write_colr',str(dest)]
        decoder=sp.Popen(read,stdout=sp.PIPE,bufsize=w*h*3)
        encoder=None
        try:
            encoder=sp.Popen(write,stdin=sp.PIPE,bufsize=1080*1920*3)
            current=-1;rgb=None
            for n,idx in enumerate(self.frames):
                while current<idx:
                    raw=decoder.stdout.read(w*h*3)
                    if len(raw)!=w*h*3:raise RuntimeError(f'Short read at frame {current+1}. Check the source clock and orientation.')
                    rgb=np.frombuffer(raw,np.uint8).reshape(h,w,3)
                    current+=1
                pixels=draw(n,idx,rgb)
                if not isinstance(pixels,bytes):
                    pixels=np.asarray(pixels)
                    if pixels.shape!=(1920,1080,3) or pixels.dtype!=np.uint8:raise ValueError((pixels.shape,pixels.dtype))
                    pixels=np.ascontiguousarray(pixels).tobytes()
                if len(pixels)!=1920*1080*3:raise ValueError('Invalid RGB byte count')
                encoder.stdin.write(pixels)
                if n%125==0:print(f'{n}/{self.N}',flush=True)
            encoder.stdin.close()
            decoder.stdout.close()
            codes=decoder.wait(),encoder.wait()
            if any(codes):raise RuntimeError(f'Decoder and encoder exit {codes}')
        finally:
            for p in (encoder,decoder):
                if p and p.poll() is None:
                    p.terminate()
                    p.wait()
        return dest


def write_mix(path,sound):
    """Write one mono or stereo PCM24 master. A peak check is still needed after AAC."""
    import soundfile as sf
    y=np.asarray(sound)
    if y.ndim not in (1,2) or (y.ndim==2 and y.shape[1] not in (1,2)):raise ValueError('Use frames x channels')
    if not np.isfinite(y).all() or np.abs(y).max()>=1:raise ValueError('Check headroom')
    sf.write(path,y,RATE,subtype='PCM_24')
