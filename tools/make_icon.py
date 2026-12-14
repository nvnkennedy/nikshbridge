import os,sys
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtGui import QImage,QPainter,QGuiApplication
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtCore import Qt
from PIL import Image
app=QGuiApplication([])
out=sys.argv[1]
C={'icon':('#3ddc84','#4c9dff','#ffb23e'),'icon-light':('#12a150','#0a5fe0','#f08a00')}   # icon = for dark ground, icon-light = for light ground
sheet=Image.new('RGB',(900,330),'#121418');sheet.paste('#f1f3f6',(450,0,900,330))
for j,(n,(g,b,a)) in enumerate(C.items()):
    svg=f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
<rect x="2" y="2" width="27" height="96" rx="10" fill="{g}"/>
<rect x="71" y="2" width="27" height="96" rx="10" fill="{b}"/>
<path d="M15.5 15.5 84.500 84.500" stroke="{a}" stroke-width="23" stroke-linecap="round"/>
<circle cx="15.500" cy="15.500" r="5.500" fill="#ffffff"/>
<circle cx="84.500" cy="84.500" r="5.500" fill="#ffffff"/>
</svg>
'''
    open(f'{out}/{n}.svg','w',newline='\n').write(svg)
    r=QSvgRenderer(svg.encode());ims=[];x=450*j+12
    for z in (1024,256,128,64,48,40,32,30,24,20,16):
        q=QImage(z,z,QImage.Format_ARGB32);q.fill(Qt.transparent);p=QPainter(q);p.setRenderHint(QPainter.Antialiasing);r.render(p);p.end()
        f=f'{out}/{n}-{z}.png' if z!=1024 else f'{out}/{n}.png'
        q.save(f);im=Image.open(f).convert('RGBA')
        if z!=1024: ims.append(im)
        if z==256: sheet.paste(im,(x,20),im)
        if z in(64,32,24,16): sheet.paste(im,(x+275,{64:20,32:110,24:165,16:210}[z]),im)
    ims[0].save(f'{out}/{n}.ico',sizes=[i.size for i in ims],append_images=ims[1:])
    for i in ims: os.remove(f'{out}/{n}-{i.size[0]}.png')
    print(n,sorted(Image.open(f'{out}/{n}.ico').info['sizes']))
sheet.save(sys.argv[2])
