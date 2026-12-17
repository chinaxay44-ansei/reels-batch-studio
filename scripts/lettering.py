"""Shape one logical line. Reuse the returned transparent bitmap as a texture."""
from functools import lru_cache
import unicodedata as ud
from PIL import Image,ImageFont,ImageDraw,features


@lru_cache(maxsize=60)
def face(path,px):
    if not features.check('raqm'):raise RuntimeError('Install a Pillow build with RAQM for bidirectional text.')
    return ImageFont.truetype(str(path),px,layout_engine=ImageFont.Layout.RAQM)


@lru_cache(maxsize=256)
def missing(font,text):
    f=face(font,52)
    def img(c):
        mask=f.getmask(c)
        return mask.size,bytes(mask)
    unknown=img(chr(0x10fffe))
    return ''.join(c for c in dict.fromkeys(text)
        if not c.isspace() and not ud.category(c).startswith(('C','M')) and img(c)==unknown)


def ltr(s):
    """Keep mixed-script tokens such as PDF, 9/10 and S&P 500 intact in RTL runs."""
    return '\u200e'+s+'\u200e'


def line(text,font,size,colour='white',direction='rtl',max_width=900,stroke=0,outline=None,
         bg=None,pad=(6,6),radius=0,min_size=18):
    """One line, native shaping; explicit bidirectional marks are supported. Width includes pads."""
    if not text.strip() or '\n' in text:raise ValueError('Pass one nonempty line')
    dx,dy=pad
    if max_width<=2*dx:raise ValueError('Text box is narrower than padding')
    bad=missing(font,text)
    if bad:raise ValueError(f'Glyphs missing from {font}: {bad}')
    px=round(size*2)
    sw=round(stroke*2)
    while True:
        f=face(font,px)
        l,t,r,b=f.getbbox(text,stroke_width=sw,direction=direction)
        w,h=r-l+4*dx,b-t+4*dy
        if w<=2*max_width:break
        px=min(px-1,int(px*(max_width-2*dx)*2/max(r-l,1)))
        if px<min_size*2:raise ValueError('Split this caption into shorter phrases')
    im=Image.new('RGBA',(w,h))
    d=ImageDraw.Draw(im)
    if bg is not None:d.rounded_rectangle((0,0,w-1,h-1),radius=radius*2,fill=bg)
    d.text((dx*2-l,dy*2-t),text,font=f,fill=colour,stroke_width=sw,stroke_fill=outline or colour,direction=direction)
    return im.resize((max(1,round(w/2)),max(1,round(h/2))),Image.Resampling.LANCZOS)
