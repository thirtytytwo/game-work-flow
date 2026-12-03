"""Deterministic particle playback. Seeking and editing never depend on frame rate."""
import base64
from functools import lru_cache
from math import ceil, cos, floor, hypot, log10, pi, radians, sin, sqrt
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..model import normalized


ACCENTS = ["#70dfde", "#94a6fc", "#d9b2fd", "#ecb679", "#8ad2af"]
_rng = random.Random(971)
RANDOM = [tuple(_rng.random() for _ in range(10)) for _ in range(8192)]


def lerp(pair, t):
    return pair[0] + (pair[1] - pair[0]) * t


def birth_events(e, now, budget):
    """Yield (age, random-stream index). Sample large windows without simulating from zero."""
    local = now - e.get("delay", 0)
    if local < 0:
        return
    duration, rate = e["duration"], e["rate"]
    period = duration + e.get("repeat_delay", 0)
    oldest = max(0, local-e["lifetime"][1])
    first = floor(oldest/period) if e["loop"] else 0
    last = floor(local/period) if e["loop"] else 0
    cycle_step = max(1, ceil((last-first+1)/budget))
    quota = max(1, budget // max(1, ceil((last-first+1)/cycle_step)))
    for cycle in range(first, last+1, cycle_step):
        start = period*cycle
        lo, hi = max(0, oldest-start), min(duration, local-start)
        if hi < lo:
            continue
        seed = cycle*251
        if rate:
            # Carry fractional emission across loops, excluding the inter-loop gap.
            phase = (cycle*duration*rate) % 1
            a = max(0, ceil(lo*rate+phase))
            b = min(floor(hi*rate+phase), ceil(duration*rate+phase)-1)
            step = max(1, ceil((b-a+1)/quota))
            for i in range(a, b+1, step):
                yield local-start-(i-phase)/rate, seed+i
        remaining = quota
        events = e["bursts"]
        for index, b in enumerate(events):
            if not lo <= b["time"] <= hi:
                continue
            minimum = b.get("min_count", b["count"])
            key = (seed+index*89+1709) % len(RANDOM)
            count = minimum + int(RANDOM[key][0]*(b["count"]-minimum+1))
            step = max(1, ceil(count/max(1, remaining)))
            for i in range(0, count, step):
                yield local-start-b["time"], key+i
            remaining -= ceil(count/step)
            if remaining <= 0:
                break


def cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def particles(e, index, time, budget):
    axis = normalized(e["direction"])
    u = normalized(cross(axis, (1,0,0) if abs(axis[0]) < .9 else (0,1,0)))
    v = cross(axis, u)
    cone = 1-cos(radians(e["spread"]))
    pos = e["position"]
    shape = e["shape"]
    for age, seed in birth_events(e, time, budget):
        r = RANDOM[(index*601 + seed*3023) % len(RANDOM)]
        life = lerp(e["lifetime"], r[0])
        if age < -1e-9 or age >= life:
            continue
        angle = 2*pi*r[1]
        axial = 1-cone*r[2]
        radial = sqrt(max(0, 1-axial**2))
        x, z = cos(angle)*radial, sin(angle)*radial
        speed = lerp(e["speed"], r[3])
        offset = (0, 0, 0)
        if shape["kind"] == "box":
            offset = [(2*k-1)*extent for k,extent in zip(r[4:7],shape["half_extents"])]
        elif shape["kind"] in ("sphere", "shell"):
            radius = shape["radius"] * (r[6]**(1/3) if shape["kind"] == "sphere" else 1)
            az = 2*pi*r[4]
            h = 2*r[5]-1
            horizontal = radius*sqrt(max(0,1-h*h))
            offset = (horizontal*cos(az), radius*h, horizontal*sin(az))
        point = tuple(pos[j]+offset[j]+age*(e["drift"][j] + speed*(axial*axis[j]+x*u[j]+z*v[j])
                                             + .5*age*e["gravity"][j]) for j in range(3))
        yield point, lerp(e["size"], r[7]), age/life, age, r


def tint(e, t):
    c = e["color"]
    keys = e["gradient"]
    if not keys:
        return c
    left = right = keys[0]
    for right in keys:
        if right[0] >= t:
            break
        left = right
    mix = (t-left[0])/(right[0]-left[0]) if right[0] > left[0] else 0
    return [c[i] * (left[i+1]+(right[i+1]-left[i+1])*mix) for i in range(4)]


def duration(fx):
    return max(e.get("delay",0)+e["duration"]+e["lifetime"][1]+
               (e.get("repeat_delay",0) if e["loop"] else 0) for e in fx["emitters"])


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(220, 200)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("拖动旋转视角 · 滚轮缩放 · 双击适配画面")
        self.fx = None
        self.hidden = set()
        self.solo = None
        self.time = 0
        self.yaw, self.pitch = -.35, .23
        self.zoom = 1
        self.center = [0, 0, 0]
        self.span = 3
        self.anchor = None
        self.show_grid = True
        self.images = {}
        self.tile = lru_cache(maxsize=384)(self._tile)
        self.count = 0

    def load(self, fx):
        self.fx = fx
        self.load_textures(fx.get("textures",{}))
        self.hidden.clear()
        self.solo = None
        self.fit()

    def load_textures(self,library):
        self.tile.cache_clear()
        self.images = {k:self.images[k] if k in self.images else QImage.fromData(base64.b64decode(t["png_base64"]), "PNG")
                       for k,t in library.items()}

    def layers(self):
        if not self.fx:
            return []
        return [(i,e) for i,e in enumerate(self.fx["emitters"])
                if i not in self.hidden and self.solo in (None, i)]

    def fit(self):
        low = [float("inf")]*3
        high = [-float("inf")]*3
        for i, e in self.layers():
            def include(p, size=0):
                for j in range(3):
                    low[j] = min(low[j], p[j]-size*.5)
                    high[j] = max(high[j], p[j]+size*.5)
            include(e["position"])
            delay = e.get("delay", 0)
            # Sample local age so late bursts and long initial delays stay in frame.
            anchor = min((b["time"] for b in e["bursts"]), default=0)
            for fraction in (.05, .4, .8):
                for p,size,*_ in particles(e,i,delay+anchor+e["lifetime"][1]*fraction,70):
                    include(p,size)
        if low[0] != float("inf"):
            self.center = [(a+b)/2 for a,b in zip(low,high)]
            self.span = max(.1, max(b-a for a,b in zip(low,high)))
        self.zoom = 1
        self.update()

    def _tile(self, key, cols, rows, frame, rgb):
        img = self.images[key]
        x, y = frame%cols, frame//cols
        x0, y0 = img.width()*x//cols, img.height()*y//rows
        width = max(1,img.width()*(x+1)//cols-x0)
        height = max(1,img.height()*(y+1)//rows-y0)
        tile = img.copy(x0,y0,width,height)
        if max(width,height)>192:
            tile = tile.scaled(192,192,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
        if rgb != (255,255,255):
            # Keep alpha separate while multiplying unassociated RGB channels.
            colored = tile.convertToFormat(QImage.Format.Format_RGB32)
            brush = QPainter(colored)
            brush.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            brush.fillRect(colored.rect(), QColor(*rgb))
            brush.end()
            colored.setAlphaChannel(tile.convertToFormat(QImage.Format.Format_Alpha8))
            tile = colored
        return tile.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.anchor = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            delta = event.position()-self.anchor
            self.yaw += delta.x()*.009
            self.pitch = min(1.48, max(-1.48, self.pitch + delta.y()*.009))
            self.anchor = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        self.anchor = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, event):
        self.fit()

    def wheelEvent(self, event):
        self.zoom = min(100,max(.02,self.zoom*1.15**(event.angleDelta().y()/120)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w,h = self.width(), self.height()
        bg = QLinearGradient(0,0,0,h)
        bg.setColorAt(0,QColor("#0b101b"))
        bg.setColorAt(.7,QColor("#101824"))
        bg.setColorAt(1,QColor("#141e29"))
        p.fillRect(self.rect(),bg)
        sy,cy,sp,cp = sin(self.yaw),cos(self.yaw),sin(self.pitch),cos(self.pitch)
        scale = min(w,h)*.76*self.zoom/self.span
        def project(pos):
            x,y,z = (a-b for a,b in zip(pos,self.center))
            depth = x*sy+z*cy
            return (w*.5+(x*cy-z*sy)*scale, h*.51-(y*cp-depth*sp)*scale, depth*cp+y*sp)
        if self.show_grid:
            unit = 10**floor(log10(max(.000001,self.span/self.zoom/3)))
            extent = unit*18
            ox, oz = (round(self.center[j]/unit)*unit for j in (0,2))
            for n in range(-18,19):
                p.setPen(QPen(QColor(97,135,159,43 if n%5 == 0 else 19),1))
                for a,b in [((ox+n*unit,0,oz-extent),(ox+n*unit,0,oz+extent)),
                            ((ox-extent,0,oz+n*unit),(ox+extent,0,oz+n*unit))]:
                    p.drawLine(QPointF(*project(a)[:2]),QPointF(*project(b)[:2]))
            mist = QLinearGradient(0,0,0,h)
            mist.setColorAt(0,QColor(11,16,27,254))
            mist.setColorAt(.48,QColor(13,20,31,170))
            mist.setColorAt(1,QColor(20,30,41,25))
            p.fillRect(self.rect(),mist)
        modes = {"add":QPainter.CompositionMode.CompositionMode_Plus,
                 "mix":QPainter.CompositionMode.CompositionMode_SourceOver,
                 "mul":QPainter.CompositionMode.CompositionMode_Multiply,
                 "sub":QPainter.CompositionMode.CompositionMode_Difference}
        layers = self.layers()
        self.count = 0
        for index,e in layers:
            sprite = e.get("sprite")
            p.setCompositionMode(modes[sprite["blend"] if sprite else "mix"])
            dots = []
            for point,size,t,age,r in particles(e,index,self.time,max(1,1800//len(layers))):
                x,y,depth = project(point)
                diameter = max(1, size*scale) if size>0 else 0
                if diameter and -diameter<x<w+diameter and -diameter<y<h+diameter:
                    dots.append((depth,x,y,diameter,t,age,r))
            self.count += len(dots)
            for _,x,y,d,t,age,r in sorted(dots):
                red,green,blue,alpha = tint(e,t)
                if alpha <= 0:
                    continue
                p.setOpacity(min(1.,alpha))
                rgb = tuple(round(max(0,min(1,c))*255) for c in (red,green,blue))
                rect = QRectF(x-d/2,y-d/2,d,d)
                if sprite:
                    cells = sprite["columns"]*sprite["rows"]
                    phase = lerp(sprite["offset"],r[8])+lerp(sprite["speed"],r[9])*(age if sprite["clock"]=="seconds" else t)
                    frame = floor(phase*cells)
                    frame = frame%cells if sprite["loop"] else max(0,min(cells-1,frame))
                    quantized = tuple(min(255,round(c/17)*17) for c in rgb)
                    img = self.tile(sprite["texture"],sprite["columns"],sprite["rows"],frame,quantized)
                    p.drawImage(rect,img)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(*rgb))
                    p.drawEllipse(rect)
        p.setCompositionMode(modes["mix"])
        p.setOpacity(1)
        p.setPen(QColor("#8da3b5"))
        p.setFont(QFont("Consolas",9))
        p.drawText(16,h-15, f"{self.count:,} particles")
        x0,y0 = w-43,h-36
        for label,color,vec in [("X","#dc928c",(1,0,0)),("Y","#9ecba9",(0,1,0)),("Z","#83a8df",(0,0,1))]:
            x,y,z = vec
            dx,dy = 18*(x*cy-z*sy), -18*(y*cp-(x*sy+z*cy)*sp)
            p.setPen(QPen(QColor(color),1.5))
            p.drawLine(QPointF(x0,y0),QPointF(x0+dx,y0+dy))
            p.drawText(QPointF(x0+dx*1.3-3,y0+dy*1.4+3),label)
        p.end()
