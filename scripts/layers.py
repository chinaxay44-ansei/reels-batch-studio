"""Optional OpenGL layers in 1080x1920 logical coordinates. No footage or style assumptions."""
import numpy as np, glfw, moderngl as gl
from PIL import Image, ImageColor
from math import sin,cos,pi,radians
W,H=1080,1920
def clamp(p,l=0.,h=1.):return max(l,min(h,p))
def line(x,a,b):return clamp((x-a)/(b-a))
def ease(u):return u*u*(3-2*u)
def smooth(x,a,b):return ease(line(x,a,b))
def out(x,a,b):return 1-(1-line(x,a,b))**3
def hit(x,a,b):
 u=line(x,a,b)
 return 1+2.4*(u-1)**3+1.4*(u-1)**2
def ramp(x,a,b):return (1-cos(pi*line(x,a,b)))/2
def interp(p,a,b):return a+(b-a)*p
def rgb(c):return tuple(x/255 for x in (ImageColor.getrgb(c) if type(c)==str else c)[:3])
def rot(r=0,y=0,x=0):
 z,y,x=map(radians,(r,y,x))
 return np.float32([[cos(z),-sin(z),0],[sin(z),cos(z),0],[0,0,1]])@np.float32([[cos(y),0,sin(y)],[0,1,0],[-sin(y),0,cos(y)]])@np.float32([[1,0,0],[0,cos(x),-sin(x)],[0,sin(x),cos(x)]])
VS="""
#version 330
in vec2 pos;
out vec2 uv;
out float shade;
uniform vec2 center,sz,pivot;
uniform mat3 R;
uniform float curl;
void main(){
 uv=pos;
 vec3 pt=vec3((pos-pivot)*sz,0.);
 float s=pow(pos.y,2.);
 pt.z=curl*sz.y*s*.5;
 pt.y-=sz.y*curl*curl*pos.y*s*.25;
 shade=1.+curl*(.1-.4*s);
 pt=R*pt;
 float q=1.-pt.z/2300.;
 vec2 xy=pt.xy+center*q;
 gl_Position=vec4(xy/vec2(540.,960.)-q,0.,q);
}
"""
FS="""
#version 330
in vec2 uv;
in float shade;
out vec4 col;
uniform sampler2D src;
uniform vec4 tint;
uniform vec4 box;
uniform vec4 fx;
uniform vec4 wipe;
uniform float hot;
void main(){
 vec2 u=box.xy+box.zw*uv;
 vec4 img=fx.x>.001?textureLod(src,u,fx.x):texture(src,u);
 if(fx.y>.5){
   img.rgb=vec3(1.);
   vec2 e=min(uv,1.-uv);
   vec2 feather=clamp(vec2(exp2(fx.x-0.65))/vec2(textureSize(src,0)),vec2(.003),vec2(.16));
   vec2 fall=smoothstep(vec2(0.),feather,e);
   img.a*=fall.x*fall.y;
 }
 if(hot<1. && max(img.r,img.g)-img.b>.23){
   float ma=smoothstep(.23,.39,max(img.r,img.g)-img.b);
   float reveal=smoothstep(.0,.22,uv.x+hot*1.26-1.);
   img.rgb=mix(img.rgb,vec3(.996,.987,.958),ma*(1.-reveal)*.93);
 }
 if(fx.z>-5.) {
   float p=uv.x+uv.y*.27-fx.z;
   img.rgb+=vec3(1.,.99,.85)*exp(-p*p*65.)*fx.w;
 }
 if(wipe.w>0.)img.a*=1.-smoothstep(wipe.z-.008,wipe.z+.008,dot(uv,wipe.xy));
 col=vec4(img.rgb*tint.rgb*shade,img.a*tint.a);
}
"""
VERTFULL="""
#version 330
in vec2 pos;
out vec2 uv;
void main(){
 uv=pos;
 gl_Position=vec4(2*pos-1,0.,1.);
}
"""
POST="""
#version 330
in vec2 uv;
out vec4 col;
uniform float seed;
uniform sampler2D src;

uniform vec4 a;
uniform vec4 b;

uniform float flash;
uniform float endwash;
uniform float blur;
uniform float vig;
uniform float grain;
float ns(vec2 p) {
 vec3 p3=fract(vec3(p.xyx)*.1031);
 p3+=dot(p3,p3.yzx+33.33);
 return fract((p3.x+p3.y)*p3.z);
}
void main(){
 vec2 p=uv;
 vec3 h=texture(src,p).rgb;
 if (blur>0.){
  vec2 delta=(p-vec2(.5,.45))*blur*.065;
  for(int i=1;i<=9;i++) h+=texture(src,p-delta*float(i)/9.).rgb;
  h*=.1;
 }
 vec2 f=(p-vec2(.5,.42))*vec2(1.0,.96);
 h*=mix(1.,.8,smoothstep(.075,.47,dot(f,f))*vig);
 h=mix(h,vec3(.018,.049,.061),a.z*smoothstep(a.x,a.y,p.y));

 h=mix(h,vec3(.017,.044,.069),b.z*(1.-smoothstep(b.x,b.y,p.y)));
 h=mix(h,vec3(.029,.06,.062),clamp(endwash,0.,1.));
 h+=vec3(1.,.81,.46)*flash*(.70+.50*sin(uv.y*5.+uv.x*1.4));
 float n=ns(gl_FragCoord.xy+vec2(seed,seed*.124))-.5;
 h+=n*grain;
 col=vec4(h,1.);
}
"""
class Tex:
 def __init__(self,ctx,im,mips=True):
  if isinstance(im,Image.Image):
   if im.mode not in ['RGBA','RGB']:im=im.convert('RGBA')
   self.w,self.h=im.size
   self.raw=ctx.texture((self.w,self.h),len(im.mode),im.tobytes())
  else:
   self.h,self.w,ch=im.shape
   self.raw=ctx.texture((self.w,self.h),ch,np.ascontiguousarray(im).tobytes())
  if mips:
   self.raw.build_mipmaps()
   self.raw.filter=(gl.LINEAR_MIPMAP_LINEAR,gl.LINEAR)
  else:self.raw.filter=(gl.LINEAR,gl.LINEAR)
  self.raw.repeat_x=False
  self.raw.repeat_y=False
 def size(self,w=None,h=None,s=1):
  if w is None:w=self.w*(h/self.h if h!=None else 1)
  if h is None:h=w*self.h/self.w
  return w*s,h*s
def quad(nx=1,ny=1):
 v=np.array([(x/nx,y/ny) for y in range(ny+1) for x in range(nx+1)],np.float32)
 inds=[]
 for j in range(ny):
  for i in range(nx):
   a=j*(nx+1)+i;b=a+nx+1
   inds.extend([a,a+1,b,b,a+1,b+1])
 return v[np.int32(inds)]
class Stage:
 def __init__(self,res=(1080,1920)):
  if not glfw.init():raise RuntimeError('no gl')
  glfw.window_hint(glfw.VISIBLE,glfw.FALSE)
  self.wnd=glfw.create_window(16,16,"Offscreen",None,None)
  if not self.wnd:raise RuntimeError("No OpenGL context, use a CPU compositor")
  glfw.make_context_current(self.wnd)
  self.ctx=c=gl.create_context()
  self.res=res
  t=c.texture(res,3);t.repeat_x=False;t.repeat_y=False
  self.base=c.framebuffer([t],c.depth_renderbuffer(res))
  self.output=c.framebuffer([c.texture(res,3)])
  self.g=c.program(vertex_shader=VS,fragment_shader=FS)
  self.postg=c.program(vertex_shader=VERTFULL,fragment_shader=POST)
  self.buf=c.buffer(quad().tobytes())
  self.q=c.simple_vertex_array(self.g,self.buf,'pos')
  self.paper=c.simple_vertex_array(self.g,c.buffer(quad(22,56).tobytes()),'pos')
  self.postq=c.simple_vertex_array(self.postg,self.buf,'pos')
  self.texbank={}
  self.unif={key:self.g[key] for key in self.g if key!='pos'}
  c.enable(gl.BLEND); c.blend_func=gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA
  self.solid=Tex(c,Image.new('RGB',(2,2),'white'))
  self.dynamic={}
 def begin(self,n,raw=None):
  self.n=n;self.t=n/25;self.raw=raw
  self.base.use();self.base.clear(.02,.052,.061,1)
  self.low=(.515,.825,0.,0); self.top=(-.06,.245,0.,0); self.grain=0.
  self.flash=0;self.endwash=0;self.blur=0;self.vig=0.
 def post(self):
  self.output.use()
  self.base.color_attachments[0].use(0)
  g=self.postg
  for k,v in [('seed',float(self.n*11.129)),('a',self.low),('b',self.top),('flash',self.flash),('endwash',self.endwash),('blur',self.blur),('vig',self.vig),('grain',self.grain)]:
   g[k].value=v
  self.postq.render()
 def finish(self):
  return self.output.read(components=3,alignment=1)
 def get(self,k,fn,mips=True):
  if k not in self.texbank:self.texbank[k]=Tex(self.ctx,fn(),mips)
  return self.texbank[k]
 def art(self,k):
  return self.get(k,lambda:Image.open(k).convert('RGBA'))
 def live(self,pixels,key="speaker"):
  """Update one GPU texture for each moving stream, RGB or RGBA."""
  arr=np.ascontiguousarray(pixels,dtype=np.uint8)
  if arr.ndim!=3 or arr.shape[2] not in (3,4):raise ValueError('Expected HxWx3 or HxWx4')
  tex=self.dynamic.get(key)
  if tex is not None and (tex.w,tex.h,tex.raw.components)!=(arr.shape[1],arr.shape[0],arr.shape[2]):
   tex.raw.release();tex=None
  if tex is None:tex=self.dynamic[key]=Tex(self.ctx,arr,False)
  else:tex.raw.write(arr)
  return tex
 def cover(self,tex,zoom=1.,x=540,y=960,**kw):
  self.draw(tex,x,y,s=max(1080/tex.w,1920/tex.h)*zoom,**kw)
 def discard(self,key):
  tex=self.texbank.pop(key,None)
  if tex is not None:tex.raw.release()
 def draw(self,tex,x=540,y=960,w=None,h=None,s=1,r=0,ry=0,rx=0,op=1,p=(.5,.5),tint='#ffffff',crop=(0,0,1,1),curl=0,lod=0,sh=-6,gloss=.29,mask=False,wipe=(0,0,0,0),hot=1.):
  if op<.002 or s<=0:return
  if isinstance(tex,str):tex=self.art(tex)
  size=tex.size(w,h,s)
  if min(size)<=0:return
  g=self.unif
  g['center'].value=(float(x),float(y))
  g['sz'].value=size
  g['pivot'].value=p
  g['R'].write(np.ascontiguousarray(rot(r,ry,rx).T).tobytes())
  g['curl'].value=curl
  g['tint'].value=(*rgb(tint),float(min(1,op)))
  g['box'].value=crop
  g['fx'].value=(float(lod),float(mask),float(sh),float(gloss))
  g['wipe'].value=wipe
  g['hot'].value=float(hot)
  tex.raw.use(0)
  (self.q if curl==0 else self.paper).render()
 def rect(self,x,y,w,h,color,op=1,**kw):
  self.draw(self.solid,x,y,w,h,tint=color,op=op,**kw)
 def shade(self,tex,x,y,*args,dx=12,dy=25,lr=4.5,amt=.55,**kw):
  self.draw(tex,x+dx,y+dy,*args,lod=lr,mask=True,tint='#040809',op=kw.get('op',1)*amt,**{k:v for k,v in kw.items() if k not in ('op','tint','lod','mask','sh')})
  self.draw(tex,x,y,*args,**kw)
 def dispose(self):
  self.ctx.finish()
  self.ctx.release()
  glfw.destroy_window(self.wnd)
  glfw.terminate()
