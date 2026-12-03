"""Emitter controls. Every edit is applied to a copy and validated before commit."""
import copy
import json

from PySide6.QtCore import Signal, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView, QSizePolicy)


def label(text, role="muted"):
    w = QLabel(text)
    w.setObjectName(role)
    return w


def line(text):
    field = QLineEdit(text)
    field.setMinimumWidth(26)
    field.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
    return field


class DataDialog(QDialog):
    def __init__(self, parent, layer, accept_layer):
        super().__init__(parent)
        self.setWindowTitle("编辑完整层数据")
        self.resize(640, 640)
        box = QVBoxLayout(self)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("code")
        self.editor.setPlainText(json.dumps(layer, ensure_ascii=False, indent=2))
        box.addWidget(self.editor)
        error = label("", "error")
        error.setWordWrap(True)
        box.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用修改")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        def commit():
            try:
                accept_layer(json.loads(self.editor.toPlainText()))
                self.accept()
            except (ValueError, TypeError, KeyError) as exc:
                error.setText(str(exc))
        buttons.accepted.connect(commit)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)


class KeysDialog(QDialog):
    def __init__(self, parent, layer, field, accept_layer):
        super().__init__(parent)
        burst = field == "bursts"
        self.setWindowTitle("编辑爆发事件" if burst else "编辑寿命颜色键")
        self.resize(560, 345)
        box = QVBoxLayout(self)
        table = QTableWidget(0, 3 if burst else 5)
        table.setHorizontalHeaderLabels(["时刻 (s)", "最少", "最多"] if burst else ["寿命 (0–1)", "R", "G", "B", "A"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        box.addWidget(table)
        def add_row(values):
            row = table.rowCount()
            table.insertRow(row)
            for i,v in enumerate(values):
                table.setItem(row,i,QTableWidgetItem(str(v)))
        for entry in layer[field]:
            add_row([entry["time"], entry.get("min_count",entry["count"]), entry["count"]] if burst else entry)
        row = QHBoxLayout()
        add, remove = QPushButton("添加"), QPushButton("移除选中")
        add.clicked.connect(lambda: add_row([0, 10, 10] if burst else [1 if table.rowCount() else 0, 1, 1, 1, 1]))
        remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        box.addLayout(row)
        error = label("", "error")
        error.setWordWrap(True)
        box.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        def commit():
            data = []
            try:
                for i in range(table.rowCount()):
                    values = [table.item(i,j).text() for j in range(table.columnCount())]
                    if burst:
                        t, low, high = float(values[0]), int(values[1]), int(values[2])
                        data.append(dict(time=t, count=high, **({"min_count": low} if low != high else {})))
                    else:
                        data.append(list(map(float, values)))
                candidate = copy.deepcopy(layer)
                candidate[field] = sorted(data,key=lambda k:k["time"] if burst else k[0])
                accept_layer(candidate)
                self.accept()
            except (AttributeError, TypeError, ValueError) as exc:
                error.setText(str(exc))
        buttons.accepted.connect(commit)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)


class Inspector(QScrollArea):
    error = Signal(str)
    texture_requested = Signal()

    def __init__(self, accept_layer):
        super().__init__()
        self.accept_layer = accept_layer
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = None
        self.editing_field = False

    def show_layer(self, e):
        self.layer = e
        if self.body:
            self.takeWidget().deleteLater()
        self.body = QWidget()
        self.body.setObjectName("inspector")
        self.box = QVBoxLayout(self.body)
        self.box.setContentsMargins(14, 7, 14, 16)
        self.box.setSpacing(7)
        self.setWidget(self.body)
        self.section("图层")
        self.field("名称", "name")
        self.section("发射")
        self.field("发射率  /s", "rate")
        self.field("周期  s", "duration")
        self.field("启动延迟  s", "delay", 0)
        self.field("周期间隔  s", "repeat_delay", 0)
        check = QCheckBox("循环发射")
        check.setChecked(e["loop"])
        check.toggled.connect(lambda v: self.change("loop",v))
        self.form.addRow("", check)
        self.action(f'爆发事件   ·   {len(e["bursts"])}', lambda: self.keys("bursts"))
        self.section("粒子")
        self.field("寿命  s", "lifetime")
        self.field("初速  m/s", "speed")
        self.field("尺寸  m", "size")
        self.field("扩散角  °", "spread")
        self.section("外观")
        color = e["color"]
        rgb = QColor.fromRgbF(*(max(0,min(1,v)) for v in color))
        pick = QPushButton(rgb.name().upper())
        pick.setStyleSheet(f"border-left: 8px solid {rgb.name()}; text-align:left;")
        def choose_color():
            chosen = QColorDialog.getColor(rgb,self,"起始颜色",QColorDialog.ColorDialogOption.ShowAlphaChannel)
            if chosen.isValid():
                self.change("color",list(chosen.getRgbF()))
        pick.clicked.connect(choose_color)
        self.form.addRow("起始颜色",pick)
        self.action(f'寿命颜色键   ·   {len(e["gradient"])}', lambda: self.keys("gradient"))
        if sprite := e.get("sprite"):
            self.form.addRow("纹理图集",label(f'{sprite["columns"]} × {sprite["rows"]}   /   {sprite["blend"]}'))
        self.action("替换 PNG 贴图" if sprite else "添加 PNG 贴图",self.texture_requested.emit)
        self.section("空间与运动")
        self.choice("模拟空间", "space", [("局部","local"), ("世界","world")])
        for title, field in [("位置  m","position"),("方向","direction"),("重力  m/s²","gravity"),("漂移  m/s","drift")]:
            self.field(title,field)
        shape = e["shape"]
        kinds = [("点","point"),("球体","sphere"),("球壳","shell"),("盒体","box")]
        combo = QComboBox()
        for title,kind in kinds:
            combo.addItem(title, kind)
        combo.setCurrentIndex(combo.findData(shape["kind"]))
        def change_shape():
            kind = combo.currentData()
            value = {"kind":kind}
            if kind in ("shell","sphere"):
                value["radius"] = shape.get("radius", 1)
            if kind == "box":
                value["half_extents"] = shape.get("half_extents",[1,1,1])
            self.change("shape",value)
        combo.currentIndexChanged.connect(change_shape)
        self.form.addRow("发射形状",combo)
        if "radius" in shape:
            self.field("半径  m","radius",parent="shape")
        if "half_extents" in shape:
            self.field("半尺寸  m","half_extents",parent="shape")
        self.box.addStretch()

    def keys(self, field):
        KeysDialog(self,self.layer,field,self.accept_layer).exec()

    def change(self, key, value, parent=None):
        candidate = copy.deepcopy(self.layer)
        (candidate[parent] if parent else candidate)[key] = value
        self.accept_layer(candidate)

    def section(self,title):
        self.box.addWidget(label(title,"section"))
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(8)
        self.form.setVerticalSpacing(6)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.box.addLayout(self.form)

    def choice(self,title,key,values):
        w = QComboBox()
        for caption,value in values:
            w.addItem(caption,value)
        w.setCurrentIndex(w.findData(self.layer[key]))
        w.currentIndexChanged.connect(lambda: self.change(key,w.currentData()))
        self.form.addRow(title,w)

    def action(self,title,slot):
        b = QPushButton(title+"   ›")
        b.clicked.connect(slot)
        self.form.addRow("",b)

    def field(self,title,key,default=None,parent=None):
        record = self.layer[parent] if parent else self.layer
        value = record.get(key,default)
        items = value if isinstance(value,list) else [value]
        fields = []
        row = QHBoxLayout()
        row.setSpacing(4)
        def commit():
            if not any(w.isModified() for w in fields):
                return
            try:
                current = (self.layer[parent] if parent else self.layer).get(key,default)
                if isinstance(value,str):
                    result = fields[0].text().strip()
                else:
                    old_values = current if isinstance(current,list) else [current]
                    result = [float(w.text()) if w.isModified() else old for w,old in zip(fields,old_values)]
                    if not isinstance(value,list):
                        result = result[0]
                self.editing_field = True
                self.change(key,result,parent)
                for w in fields:
                    w.setModified(False)
            except (ValueError,TypeError) as exc:
                self.error.emit("修改未应用 · "+str(exc))
                current = (self.layer[parent] if parent else self.layer).get(key,default)
                for w,original in zip(fields,current if isinstance(current,list) else [current]):
                    w.setText(str(original))
            finally:
                self.editing_field = False
        for i,item in enumerate(items):
            w = line(str(item) if isinstance(item,str) else format(item,".10g"))
            w.setAccessibleName(title + (f" {i+1}" if len(items)>1 else ""))
            if len(items) in (2,3):
                w.setToolTip((["最小值","最大值"] if len(items)==2 else ["X","Y","Z"])[i])
            w.editingFinished.connect(commit)
            row.addWidget(w)
            fields.append(w)
        self.form.addRow(title,row)
