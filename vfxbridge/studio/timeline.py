from math import floor, log10
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .preview import ACCENTS


class Timeline(QWidget):
    seek = Signal(float)
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.fx = None
        self.end = 1
        self.time = 0
        self.selected = 0
        self.setFixedHeight(94)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip("点击或拖动定位到指定时间")
        self.gutter = 80

    def indices(self):
        total = len(self.fx["emitters"])
        start = min(max(0,self.selected-2),max(0,total-4))
        return range(start,min(total,start+4))

    def position(self, point):
        return max(0,min(1,(point.x()-self.gutter)/max(1,self.width()-self.gutter-10)))*self.end

    def mousePressEvent(self, event):
        if not self.fx:
            return
        if event.position().x() < self.gutter:
            row = int((event.position().y()-21)//17)
            indices = self.indices()
            if 0<=row<len(indices):
                self.picked.emit(indices[row])
        else:
            self.seek.emit(self.position(event.position()))

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton and event.position().x() >= self.gutter:
            self.seek.emit(self.position(event.position()))

    def paintEvent(self,event):
        if not self.fx:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(1,self.width()-self.gutter-10)
        left = self.gutter
        h = self.height()
        p.setFont(QFont("Consolas",8))
        step = 10**floor(log10(self.end/4))
        if self.end/step > 12:
            step *= 5
        elif self.end/step > 7:
            step *= 2
        for tick in range(int(self.end/step)+1):
            x = left+w*step*tick/self.end
            p.setPen(QColor("#303a47"))
            p.drawLine(QPointF(x,16),QPointF(x,h))
            p.setPen(QColor("#93a2b3"))
            p.drawText(QPointF(x+3,12),f"{tick*step:g}s")
        for row,index in enumerate(self.indices()):
            e = self.fx["emitters"][index]
            y = 22+row*17
            col = QColor(ACCENTS[index%len(ACCENTS)])
            p.setPen(QColor("#d7e2ed") if index==self.selected else QColor("#9daabb"))
            p.setFont(QFont("Microsoft YaHei UI",8))
            text = p.fontMetrics().elidedText(e["name"].split("/")[-1],Qt.TextElideMode.ElideRight,left-14)
            p.drawText(QRectF(5,y-3,left-10,17),Qt.AlignmentFlag.AlignVCenter,text)
            period = e["duration"] + e.get("repeat_delay",0)
            start = e.get("delay",0)
            # Subpixel periods are visually indistinguishable from a single active band.
            dense = period/self.end*w < 2
            while start < self.end:
                a = left+w*start/self.end
                b = left+w*min(self.end,start+e["duration"])/self.end
                if dense and e["loop"]:
                    b = left+w
                fill = QColor(col)
                fill.setAlpha(98 if index==self.selected else 54)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(a,y,max(1,b-a-1),9),2,2)
                p.fillRect(QRectF(a,y,2,9),col)
                for burst in e["bursts"]:
                    x = a+w*burst["time"]/self.end
                    if x<=left+w:
                        p.setBrush(col)
                        p.drawPolygon(QPolygonF([QPointF(x,y),QPointF(x+4,y+4),QPointF(x,y+9),QPointF(x-4,y+4)]))
                if not e["loop"] or dense:
                    break
                start += period
        x = left+w*self.time/self.end
        p.setPen(QPen(QColor("#aff7e3"),1))
        p.drawLine(QPointF(x,13),QPointF(x,h))
        p.setBrush(QColor("#aff7e3"))
        p.drawPolygon(QPolygonF([QPointF(x-4,4),QPointF(x+4,4),QPointF(x+4,10),QPointF(x,14),QPointF(x-4,10)]))
        p.end()
