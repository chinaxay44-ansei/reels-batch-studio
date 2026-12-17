"""Small synthesis library for building a bespoke 48 kHz stereo score and foley."""
import numpy as np
from scipy import signal,ndimage
from math import sin,cos,pi,sqrt
sr=48000
rng=np.random.default_rng(0)
def seed(value):
 global rng
 rng=np.random.default_rng(value)
def amp(db): return 10**(db/20)
def db(x):return 20*np.log10(np.maximum(x,1e-10))
def rms(x):return np.sqrt(np.mean(x*x))
def fil(x,f,mode='lowpass',order=2):
 return signal.sosfilt(signal.butter(order,f,mode,fs=sr,output='sos'),x,axis=0)
def peakfilter(x,f,q,g):
 A=10**(g/40);w=2*pi*f/sr;a=sin(w)/(2*q)
 return signal.lfilter([1+a*A,-2*cos(w),1-a*A],[1+a/A,-2*cos(w),1-a/A],x)
def smooth(x,t):
 return ndimage.uniform_filter1d(x,max(2,int(t*sr)),axis=0)
def T(dur):return np.arange(round(dur*sr))/sr
def hz(m):return 440*2**((m-69)/12)
def env(t,a,d,r=.02):return (1-np.exp(-t/a))*np.exp(-t/d)*np.minimum(1,np.maximum(0,(t[-1]-t)/r))
def noise(t,low,high):
 x=fil(rng.standard_normal(len(t)),(low,high),'bandpass')
 return x/rms(x)
def osc(f,t):return np.sin(2*pi*f*t)
def note(m,d,kind=0):
 t=T(d)
 f=hz(m)
 a=2*pi*f*t
 if kind==0: # damped tine piano
  p=a+.20*np.sin(a*2.004)*np.exp(-t*11)+.36*np.sin(a*.997)*np.exp(-t*7)
  y=(.65*np.sin(p)+.38*np.sin(p*1.0016)+.20*np.sin(a*2.004+.1)*np.exp(-t*3)+.13*np.sin(a*3.01+.2)*np.exp(-t*7)+.07*np.sin(a*5.014)*np.exp(-t*15))
  y*=env(t,.004,.42,.1)
  y+=noise(t,510,3300)*.037*env(t,.001,.024)
 if kind==1: # filtered bass
  p=a+.27*np.sin(a)*np.exp(-t*6)
  y=np.tanh(1.1*(np.sin(p)+.36*np.sin(2*p)+.14*np.sin(3*p)+.16*np.sin(p*2.009+.36)))
  y*=env(t,.012,.56,min(.13,d*.25))
 if kind==2: # strings
  y=sum(np.sin(a*(1+u)+rng.uniform(0,6.28)+.22*osc(2+rng.random(),t)) for u in (-.007,-.003,0,.004,.007))/4
  y+=.17*np.sin(2.002*a)+.053*np.sin(2.998*a)
  y*=env(t,.30,2.8,.64)
 if kind==3: # plucked low string
  y=(np.sin(a+.28*np.sin(a*2))*np.exp(-t*7.9)+np.sin(2.002*a)*.37*np.exp(-t*10)+np.sin(3.014*a)*.23*np.exp(-t*16)+noise(t,325,1700)*.044*np.exp(-t*40))
  y*=env(t,.004,1.7,.04)
 return y
def norm(x):return x/(np.max(abs(x))+1e-12)
def hit(d=.48):
 t=T(d)
 p=t*51+3.6*(1-np.exp(-t*30))
 return np.tanh(1.8*np.sin(2*pi*p)+.6*np.sin(2*pi*p*1.98)*np.exp(-t*11))*env(t,.001,.094)+noise(t,1000,5100)*.083*np.exp(-t*100)
def snap():
 t=T(.18)
 n=noise(t,1450,5600)*.67+np.sin(2*pi*(t*229+1.6*(1-np.exp(-t*48))))*1.33
 return n*(env(t,.0004,.033)+env(np.maximum(0,t-.0084),.0001,.014)+env(np.maximum(0,t-.0131),.0002,.017))
def hat(d):
 t=T(d*4);return (noise(t,6000,13400)+.37*noise(t,2600,4100))*env(t,.001,d,.01)
def put(a,at,x,peak,pan=0):
 if at< -len(x)/sr or at>=len(a)/sr:return
 s=round(at*sr)
 e=min(len(a),s+len(x))
 if e<=0 or s>=e:return
 y=norm(x)*amp(peak)
 y=y[max(-s,0):e-s]
 a[max(s,0):e]+=y[:,None]*np.array([sqrt(1-pan),sqrt(1+pan)])
def room(a,secs,mix,delay=.01):
 t=T(secs)
 for i in range(2):
  ir=noise(t,180,6800)*np.exp(-t/secs*7)
  ir[:round(delay*sr)]=0
  ir/=np.linalg.norm(ir)
  a[:,i]+=signal.oaconvolve(a[:,i],ir)[:len(a)]*mix
 return a

def limit(x,ceiling=-1.8):
    # Per-sample linked stereo control, then verify true peak after encoding.
    peak=np.abs(x).max(axis=1) if x.ndim==2 else np.abs(x)
    envelope=ndimage.maximum_filter1d(peak,2401)
    gain=smooth(np.minimum(1,amp(ceiling)/np.maximum(envelope,1e-7)),.021)
    return x*gain[:,None] if x.ndim==2 else x*gain
