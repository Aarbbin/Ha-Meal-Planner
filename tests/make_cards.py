import random
from PIL import Image, ImageDraw
import sys
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/cards/"
random.seed(1)
def food(w,h):
    im=Image.new("RGB",(w,h)); d=ImageDraw.Draw(im)
    for _ in range(4000):
        x,y=random.randint(0,w),random.randint(0,h); c=random.choice([(200,90,30),(60,140,50),(150,60,40),(230,180,60),(120,70,40)])
        r=random.randint(5,25); d.ellipse((x-r,y-r,x+r,y+r),fill=c)
    d.ellipse((w*0.3,h*0.3,w*0.5,h*0.5),fill=(245,245,240))  # a bit of white plate
    return im
def text(d,x0,y0,x1,y1):
    y=y0
    while y<y1:
        d.rectangle((x0,y,x0+random.randint(int((x1-x0)*0.5),x1-x0),y+8),fill=(30,30,30)); y+=22
front=Image.new("RGB",(1000,1400),(252,252,250)); front.paste(food(1000,650),(0,0)); d=ImageDraw.Draw(front)
text(d,40,700,600,1350)
for i in range(6): d.ellipse((700,720+i*100,760,780+i*100),fill=(90,170,60))  # green ingredient icons
front.save("" + OUT + "front.jpg")
back=Image.new("RGB",(1400,1000),(252,252,250)); d=ImageDraw.Draw(back)
for r in range(2):
    for c in range(3):
        x,y=40+c*450,40+r*480
        back.paste(food(400,180),(x,y)); text(d,x,y+200,x+400,y+440)
back.save("" + OUT + "back.jpg")
