import copy
from pathlib import Path
import sys
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread, QTimer
from PySide6.QtGui import (QColor, QFont, QIcon, QKeySequence, QPainter, QPen,
                           QPixmap, QShortcut, QUndoCommand, QUndoStack)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QStyle, QStyledItemDelegate,
    QStyleOptionViewItem, QVBoxLayout, QWidget)

from .. import niagara, textures
from ..__main__ import json_text, read, render, write
from ..model import emitter, validate
from .inspector import DataDialog, Inspector, label
from .preview import ACCENTS, Preview, duration
from .style import STYLE
from .timeline import Timeline


ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "samples/studio/星环星云.tscn"
FILTERS = ("所有特效 (*.tscn *.prefab *.unity *.uasset *.t3d *.zip *.json);;"
           "Godot 4 场景 (*.tscn);;Unity 粒子 (*.prefab *.unity);;"
           "UE5 Niagara (*.uasset *.t3d *.zip);;特效工程 (*.json)")
ENGINES = {"godot":"Godot 4", "ue5":"UE5 Niagara", "unity":"Unity Shuriken", "studio":"VFX Bridge"}


def mark():
    pix = QPixmap(72,72)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#263f39"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(QRectF(2,2,68,68),15,15)
    p.translate(36,36)
    p.rotate(-30)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for angle,col in [(0,"#a2f0d7"),(65,"#73bcac")]:
        p.save()
        p.rotate(angle)
        p.setPen(QPen(QColor(col),3.2))
        p.drawEllipse(QRectF(-23,-10,46,20))
        p.restore()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#defff4"))
    p.drawEllipse(QPointF(0,0),4,4)
    p.end()
    return pix


def button(caption, slot, role=None, tip=None):
    b = QPushButton(caption)
    if role:
        b.setObjectName(role)
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda checked=False: slot())
    return b


def rule():
    w = QFrame()
    w.setObjectName("rule")
    w.setFixedHeight(1)
    return w


def bar(parent, margin=12, height=None):
    w = QWidget()
    layout = QHBoxLayout(w)
    layout.setContentsMargins(margin,7,margin,7)
    layout.setSpacing(7)
    if height:
        w.setFixedHeight(height)
    parent.addWidget(w)
    return layout


class Worker(QThread):
    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.operation()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class LayerRow(QStyledItemDelegate):
    def sizeHint(self,option,index):
        return QSize(120,49)

    def paint(self,painter,option,index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt,index)
        name = opt.text
        style = opt.widget.style()
        text_area = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText,opt,opt.widget)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem,opt,painter,opt.widget)
        rect = text_area.adjusted(2,0,-4,0)
        painter.save()
        painter.setPen(QColor("#d9e9e7"))
        painter.setFont(option.font)
        title = painter.fontMetrics().elidedText(name,Qt.TextElideMode.ElideMiddle,rect.width())
        painter.drawText(rect.left(),rect.center().y()-1,title)
        painter.setFont(QFont("Microsoft YaHei UI",8))
        painter.setPen(QColor("#90a6b4"))
        sub = index.data(Qt.ItemDataRole.UserRole)
        painter.drawText(rect.left(),rect.center().y()+15,sub)
        painter.restore()


class LayerEdit(QUndoCommand):
    def __init__(self, window, after, index, library=None):
        super().__init__("图层修改")
        self.window = window
        self.before = window.fx["emitters"]
        self.after = after
        self.old_index = window.index
        self.index = index
        self.previous_library = window.fx.get("textures",{})
        self.library = library if library is not None else self.previous_library

    def redo(self):
        self.window.set_library(self.library)
        self.window.set_layers(self.after,self.index)

    def undo(self):
        self.window.set_library(self.previous_library)
        self.window.set_layers(self.before,self.old_index)


class Studio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1350,835)
        self.setMinimumSize(880,580)
        self.logo = mark()
        self.setWindowIcon(QIcon(self.logo))
        self.worker = None
        self.path = self.source_path = None
        self.index = 0
        self.fx = None
        self.playing = True
        self.clock = time.monotonic()
        self.history = QUndoStack(self)
        self.history.setUndoLimit(80)
        self.setAcceptDrops(True)
        root = QWidget()
        self.setCentralWidget(root)
        appbox = QVBoxLayout(root)
        appbox.setSpacing(0)
        appbox.setContentsMargins(0,0,0,0)
        header = QWidget()
        header.setObjectName("top")
        header.setFixedHeight(62)
        top = QHBoxLayout(header)
        top.setContentsMargins(16,7,16,7)
        icon = QLabel()
        icon.setPixmap(self.logo.scaled(35,35,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        top.addWidget(icon)
        top.addWidget(label("VFX Bridge","brand"))
        top.addSpacing(6)
        top.addWidget(label("特效工作台"))
        top.addStretch()
        top.addWidget(button("导入特效",self.open_dialog,"primary","Ctrl+O"))
        top.addWidget(button("保存工程",self.save,None,"Ctrl+S"))
        more = QPushButton("文件")
        menu = QMenu(more)
        for title,slot in [("新建工程",self.new_file),("工程另存为…",lambda:self.save(True)),("导出到引擎…",self.export)]:
            menu.addAction(title,slot)
        samples = menu.addMenu("打开示例")
        for title,path in [("Godot · 星环星云",DEMO),("Godot · 16 层粒子场景",ROOT/"samples/godot/test.tscn"),
                           ("Unity · Beacon",ROOT/"samples/unity/Beacon.prefab"),("UE5 · 五层爆发",niagara.LAYERED)]:
            samples.addAction(title,lambda checked=False,path=path:self.open_path(path))
        more.setMenu(menu)
        top.addWidget(more)
        appbox.addWidget(header)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)
        appbox.addWidget(split,1)
        left = QWidget()
        left.setMinimumWidth(172)
        side = QVBoxLayout(left)
        side.setContentsMargins(10,14,10,10)
        side.setSpacing(7)
        self.engine = label("", "engine")
        self.asset = label("", "filename")
        self.asset.setWordWrap(True)
        self.asset.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.engine)
        side.addWidget(self.asset)
        side.addSpacing(10)
        side.addWidget(rule())
        layerbar = bar(side,2)
        layerbar.addWidget(label("发射器","heading"))
        self.layer_count = label("","mono")
        layerbar.addWidget(self.layer_count)
        layerbar.addStretch()
        layerbar.addWidget(button("＋",self.add_layer,"small","添加发射器"))
        self.list = QListWidget()
        self.list.setItemDelegate(LayerRow(self.list))
        self.list.setAlternatingRowColors(False)
        self.list.setUniformItemSizes(True)
        self.list.currentRowChanged.connect(self.select_layer)
        self.list.itemChanged.connect(self.visibility)
        side.addWidget(self.list,1)
        self.solo = QCheckBox("仅预览选中层")
        self.solo.toggled.connect(self.set_solo)
        side.addWidget(self.solo)
        tools = bar(side,0)
        tools.addWidget(button("复制层",self.duplicate,"small"))
        self.remove_button = button("删除层",self.remove,"small")
        tools.addWidget(self.remove_button)
        side.addWidget(rule())
        history = bar(side,0)
        undo = button("撤销",self.history.undo,"small","Ctrl+Z")
        redo = button("重做",self.history.redo,"small","Ctrl+Y")
        undo.setEnabled(False)
        redo.setEnabled(False)
        self.history.canUndoChanged.connect(undo.setEnabled)
        self.history.canRedoChanged.connect(redo.setEnabled)
        history.addWidget(undo)
        history.addWidget(redo)
        split.addWidget(left)
        middle = QWidget()
        middle.setObjectName("center")
        col = QVBoxLayout(middle)
        col.setContentsMargins(0,0,0,0)
        col.setSpacing(0)
        toolbar = bar(col)
        toolbar.addWidget(label("粒子预览","heading"))
        toolbar.addStretch()
        self.grid = button("网格",self.toggle_grid,"small")
        self.grid.setCheckable(True)
        self.grid.setChecked(True)
        toolbar.addWidget(self.grid)
        toolbar.addWidget(button("适配视角",lambda:self.view.fit(),"small","双击视口也可适配"))
        self.view = Preview()
        col.addWidget(self.view,1)
        col.addWidget(rule())
        transport = bar(col)
        self.play = button("Ⅱ  暂停",self.toggle_play,"play","空格")
        self.play.setMinimumWidth(74)
        transport.addWidget(self.play)
        transport.addWidget(button("回到起点",lambda:self.seek(0,False),"small"))
        self.readout = label("","mono")
        transport.addWidget(self.readout)
        transport.addStretch()
        self.speed = QComboBox()
        for s in (.25,.5,1,2):
            self.speed.addItem(f"{s:g}×",s)
        self.speed.setCurrentIndex(2)
        self.speed.setToolTip("播放速度")
        transport.addWidget(self.speed)
        self.repeat = QCheckBox("循环预览")
        self.repeat.setChecked(True)
        transport.addWidget(self.repeat)
        self.timeline = Timeline()
        self.timeline.seek.connect(lambda t:self.seek(t,True))
        self.timeline.picked.connect(self.list.setCurrentRow)
        col.addWidget(self.timeline)
        split.addWidget(middle)
        right = QWidget()
        right.setMinimumWidth(236)
        rbox = QVBoxLayout(right)
        rbox.setContentsMargins(0,0,0,0)
        rbox.setSpacing(0)
        props = bar(rbox)
        props.addWidget(label("图层属性","heading"))
        props.addStretch()
        props.addWidget(button("层数据 { }",self.edit_data,"small","编辑完整 JSON，包括源引擎附加字段"))
        rbox.addWidget(rule())
        self.inspector = Inspector(self.edit_layer)
        self.inspector.error.connect(self.message)
        self.inspector.texture_requested.connect(self.attach_texture)
        rbox.addWidget(self.inspector,1)
        self.notes = button("",self.show_notes)
        rbox.addWidget(self.notes)
        split.addWidget(right)
        split.setStretchFactor(1,1)
        split.setSizes([218,818,310])
        appbox.addWidget(rule())
        foot = bar(appbox,13,31)
        self.status = label("", "status")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        foot.addWidget(self.status,1)
        self.state = label("", "mono")
        foot.addWidget(self.state)
        self.history.cleanChanged.connect(self.update_title)
        for seq,slot in [("Ctrl+O",self.open_dialog),("Ctrl+S",self.save),("Ctrl+Shift+S",lambda:self.save(True)),
                         ("Ctrl+Z",self.history.undo),("Ctrl+Y",self.history.redo),("Ctrl+Shift+Z",self.history.redo)]:
            QShortcut(QKeySequence(seq),self,activated=slot)
        self.view.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.transport_shortcut = QShortcut(QKeySequence("Space"),self.view,activated=self.toggle_play)
        self.transport_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        self.install(read(DEMO),DEMO)
        self.list.setCurrentRow(2)
        self.view.zoom = 1.33
        self.seek(1.8,False)
        self.timer.start()

    def update_title(self,*args):
        if not self.fx:
            return
        dirty = not self.history.isClean()
        self.setWindowTitle(f"{self.fx['name']}{' *' if dirty else ''} · VFX Bridge")
        self.state.setText("有未保存的修改" if dirty else ("工程已保存" if self.path else "源文件预览"))

    def message(self,text):
        self.status.setText(text)
        self.status.setToolTip(text)

    def install(self,fx,path):
        self.fx = fx
        self.source_path = path
        self.path = path if path and path.suffix.lower()==".json" else None
        self.history.clear()
        self.solo.setChecked(False)
        self.view.load(fx)
        self.timeline.fx = fx
        source = fx.get("source") if isinstance(fx.get("source"),dict) else {}
        self.engine.setText(ENGINES.get(source.get("engine"),"VFX Bridge").upper())
        self.asset.setText(fx["name"])
        self.asset.setToolTip(str(path or fx["name"]))
        self.set_layers(fx["emitters"],0)
        self.seek(0,False)
        self.set_playing(True)
        self.update_title()
        self.message(str(path) if path else "新建特效工程")

    def set_layers(self,layers,index):
        structural = len(layers)!=len(self.fx["emitters"])
        self.fx["emitters"] = layers
        if structural:
            self.view.hidden.clear()
        self.timeline.end = duration(self.fx)
        self.view.time = min(self.view.time,self.timeline.end)
        self.list.blockSignals(True)
        self.list.clear()
        for i,e in enumerate(layers):
            parts = e["name"].split("/")
            title = parts[-2] if len(parts)>1 and parts[-1] in ("CPUParticles3D","GPUParticles3D") else parts[-1]
            item = QListWidgetItem(title or e["name"])
            emission = []
            if e["rate"]:
                emission.append(f'{e["rate"]:.4g} 粒/s')
            if e["bursts"]:
                emission.append(f'{len(e["bursts"])} 次爆发')
            item.setData(Qt.ItemDataRole.UserRole,"  ·  ".join(emission) or "无发射事件")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if i in self.view.hidden else Qt.CheckState.Checked)
            swatch = QPixmap(8,8)
            swatch.fill(QColor(ACCENTS[i%len(ACCENTS)]))
            item.setIcon(QIcon(swatch))
            item.setToolTip(e["name"]+"\n勾选控制视口可见性")
            self.list.addItem(item)
        self.list.setCurrentRow(index)
        self.list.blockSignals(False)
        self.layer_count.setText(f"{len(layers):02d}")
        self.remove_button.setEnabled(len(layers)>1)
        self.select_layer(index)
        self.refresh_time()

    def select_layer(self,index):
        if index < 0 or not self.fx:
            return
        self.index = self.timeline.selected = index
        self.set_solo(self.solo.isChecked())
        e = self.fx["emitters"][index]
        if self.inspector.editing_field:
            self.inspector.layer = e
        else:
            self.inspector.show_layer(e)
        self.notes.setText(f'导入说明  ·  {len(e["notes"])}')
        self.notes.setEnabled(bool(e["notes"]))
        self.timeline.update()

    def validate_layer(self,candidate):
        # Existing PNG records have already been verified on import. Reuse that
        # result here: rehashing multi-MB atlases on each keystroke stalls the UI.
        validate({"format":"vfxbridge/1","name":"edit","emitters":[candidate],
                  "textures":self.fx.get("textures",{})}, check_texture_bytes=False)

    def set_library(self,library):
        if self.fx.get("textures",{}) is library:
            return
        if library:
            self.fx["textures"] = library
        else:
            self.fx.pop("textures",None)
        self.view.load_textures(library)

    def attach_texture(self):
        file,_ = QFileDialog.getOpenFileName(self,"导入粒子面片","", "PNG 图像 (*.png)")
        if not file:
            return
        try:
            library = dict(self.fx.get("textures",{}))
            key = textures.register(library,textures.compact_png(Path(file).read_bytes()))
            layers = list(self.fx["emitters"])
            e = copy.deepcopy(layers[self.index])
            sprite = e.setdefault("sprite",dict(columns=1,rows=1,speed=[0,0],offset=[0,0],
                                                  blend="mix",clock="lifetime",loop=False))
            sprite["texture"] = key
            layers[self.index] = e
            self.history.push(LayerEdit(self,layers,self.index,library))
            self.message("已嵌入贴图 · "+Path(file).name)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,"贴图导入失败",str(exc))

    def edit_layer(self,candidate):
        self.validate_layer(candidate)
        if candidate == self.fx["emitters"][self.index]:
            return
        layers = list(self.fx["emitters"])
        layers[self.index] = candidate
        self.history.push(LayerEdit(self,layers,self.index))
        self.message("已更新图层 · "+candidate["name"])

    def add_layer(self):
        layers = list(self.fx["emitters"])
        e = emitter(self.unique("新发射器"))
        e.update(rate=35, speed=[.4,1.5], size=[.05,.12], spread=25)
        self.history.push(LayerEdit(self,layers+[e],len(layers)))

    def unique(self,base):
        names = {e["name"] for e in self.fx["emitters"]}
        name = base
        n = 1
        while name in names:
            n += 1
            name = f"{base} {n}"
        return name

    def duplicate(self):
        layers = list(self.fx["emitters"])
        e = copy.deepcopy(layers[self.index])
        e["name"] = self.unique(e["name"]+" 副本")
        layers.insert(self.index+1,e)
        self.history.push(LayerEdit(self,layers,self.index+1))

    def remove(self):
        layers = list(self.fx["emitters"])
        if len(layers)>1:
            layers.pop(self.index)
            self.history.push(LayerEdit(self,layers,min(self.index,len(layers)-1)))

    def edit_data(self):
        DataDialog(self,self.fx["emitters"][self.index],self.edit_layer).exec()

    def show_notes(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("图层导入说明")
        dlg.resize(530,320)
        box = QVBoxLayout(dlg)
        e = self.fx["emitters"][self.index]
        box.addWidget(label(e["name"],"heading"))
        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText("\n\n".join(e["notes"]))
        box.addWidget(body)
        box.addWidget(button("关闭",dlg.accept))
        dlg.exec()

    def visibility(self,item):
        i = self.list.row(item)
        if item.checkState()==Qt.CheckState.Unchecked:
            self.view.hidden.add(i)
        else:
            self.view.hidden.discard(i)
        self.view.update()

    def set_solo(self,on):
        self.view.solo = self.index if on else None
        self.view.update()

    def toggle_grid(self):
        self.view.show_grid = self.grid.isChecked()
        self.view.update()

    def set_playing(self,on):
        self.playing = on
        self.clock = time.monotonic()
        icon = QStyle.StandardPixmap.SP_MediaPause if on else QStyle.StandardPixmap.SP_MediaPlay
        self.play.setIcon(self.style().standardIcon(icon))
        self.play.setText("暂停" if on else "播放")

    def toggle_play(self):
        if not self.playing and self.view.time>=self.timeline.end:
            self.seek(0,False)
        self.set_playing(not self.playing)

    def seek(self,t,pause=True):
        if pause:
            self.set_playing(False)
        self.clock = time.monotonic()
        self.view.time = min(self.timeline.end,max(0,t))
        self.refresh_time()

    def refresh_time(self):
        self.timeline.time = self.view.time
        self.readout.setText(f"{self.view.time:05.2f} / {self.timeline.end:.2f} s")
        self.timeline.update()
        self.view.update()

    def tick(self):
        if not self.playing or self.worker or not self.isVisible() or self.isMinimized():
            self.clock = time.monotonic()
            return
        now = time.monotonic()
        t = self.view.time + (now-self.clock)*self.speed.currentData()
        self.clock = now
        if t >= self.timeline.end:
            if self.repeat.isChecked():
                t %= self.timeline.end
            else:
                t = self.timeline.end
                self.set_playing(False)
        self.view.time = t
        self.refresh_time()

    def commit_focus(self):
        focus = QApplication.focusWidget()
        if focus and self.inspector.isAncestorOf(focus):
            focus.clearFocus()

    def may_replace(self):
        self.commit_focus()
        if self.history.isClean():
            return True
        result = QMessageBox.question(self,"保存修改","保存当前工程的修改？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if result == QMessageBox.StandardButton.Save:
            return self.save()
        return result == QMessageBox.StandardButton.Discard

    def new_file(self):
        if self.worker or not self.may_replace():
            return
        e = emitter("发射器")
        e.update(rate=30,speed=[1,3],size=[.05,.12],spread=22)
        self.install({"format":"vfxbridge/1","name":"未命名特效","source":{"engine":"studio"},"emitters":[e]},None)

    def background(self,caption,operation,done):
        self.message(caption)
        self.centralWidget().setEnabled(False)
        worker = Worker(operation,self)
        self.worker = worker
        def finished():
            self.centralWidget().setEnabled(True)
            self.worker = None
            if worker.error:
                self.message("操作失败 · "+worker.error)
                QMessageBox.warning(self,"VFX Bridge",worker.error)
            else:
                done(worker.result)
            worker.deleteLater()
        worker.finished.connect(finished)
        worker.start()

    def open_path(self,path):
        if self.worker or not self.may_replace():
            return
        path = Path(path).resolve()
        self.background("正在读取 "+path.name,lambda:read(path),lambda data:self.install(data,path))

    def open_dialog(self):
        if self.worker:
            return
        file,_ = QFileDialog.getOpenFileName(self,"导入特效或打开工程",str(self.source_path.parent if self.source_path else ROOT),FILTERS)
        if file:
            self.open_path(Path(file))

    def dragEnterEvent(self,event):
        if not self.worker and event.mimeData().hasUrls() and len(event.mimeData().urls())==1:
            if event.mimeData().urls()[0].isLocalFile():
                event.acceptProposedAction()

    def dropEvent(self,event):
        self.open_path(Path(event.mimeData().urls()[0].toLocalFile()))
        event.acceptProposedAction()

    def save(self,save_as=False):
        if self.worker:
            return False
        self.commit_focus()
        path = self.path
        if save_as or path is None:
            default = (path or Path.home()/(self.fx["name"].replace("/","_")+".vfx.json"))
            file,_ = QFileDialog.getSaveFileName(self,"保存可编辑工程",str(default),"特效工程 (*.json)")
            if not file:
                return False
            path = Path(file)
            if not path.suffix:
                path = path.with_suffix(".json")
        try:
            if path.suffix.lower() != ".json":
                raise ValueError("工程文件扩展名应为 .json")
            write(path,json_text(validate(self.fx)))
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,"保存工程失败",str(exc))
            return False
        self.path = path
        self.history.setClean()
        self.update_title()
        self.message("已保存 · "+str(path))
        return True

    def export(self):
        if self.worker:
            return
        self.commit_focus()
        file,_ = QFileDialog.getSaveFileName(self,"导出特效",str(Path.home()/self.fx["name"].replace("/","_")),
                 "Godot 场景 (*.tscn);;Niagara 资产 (*.uasset);;UE 场景包 (*.zip);;UE 编辑器脚本 (*.py)")
        if not file:
            return
        path = Path(file).resolve()
        if path in {self.source_path,self.path,niagara.SEED,niagara.FOUNTAIN,niagara.LAYERED,DEMO}:
            QMessageBox.warning(self,"导出特效","请选择独立的输出文件以保留源资产。")
            return
        base = self.source_path if self.source_path and self.source_path.suffix.lower()==".uasset" and path.suffix.lower()==".uasset" else None
        def convert():
            target = "godot" if path.suffix.lower()==".tscn" else "ue5"
            content,notes = render(self.fx,target,path,base=base)
            write(path,content)
            return notes
        def done(notes):
            self.message("已导出 · "+str(path))
            if notes:
                msg = QMessageBox(QMessageBox.Icon.Information,"已导出",f"已写入 {path.name}，有 {len(notes)} 项导出说明。",parent=self)
                msg.setDetailedText("\n".join(notes))
                msg.exec()
        self.background("正在生成 "+path.name,convert,done)

    def closeEvent(self,event):
        if self.worker or not self.may_replace():
            event.ignore()
        else:
            event.accept()


def launch(path=None):
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("VFX Bridge")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    studio = Studio()
    studio.show()
    if path:
        QTimer.singleShot(0,lambda:studio.open_path(path))
    return app.exec()
