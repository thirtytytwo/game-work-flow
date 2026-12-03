"""Exercise the desktop import, edit, preview and save paths without opening a window."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox

from vfxbridge.__main__ import read
from vfxbridge.niagara import LAYERED
from vfxbridge.studio.preview import particles
from vfxbridge.studio.window import STYLE, Studio


def run():
    app = QApplication([])
    if os.name == "nt" and app.platformName()=="offscreen":
        for name in ("msyh.ttc","msyhbd.ttc","consola.ttf","segoeui.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["SystemRoot"])/"Fonts"/name))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    w = Studio()
    w.show()
    w.seek(1.8)
    app.processEvents()
    out = ROOT/"build/studio-check"
    out.mkdir(parents=True,exist_ok=True)
    assert len(w.fx["emitters"]) == 4 and w.view.count>100
    assert w.grab().save(str(out/"studio.png"))

    def finish():
        end = time.monotonic()+150
        while w.worker and time.monotonic()<end:
            app.processEvents()
            time.sleep(.01)
        assert w.worker is None, "import timed out"

    def open_asset(path, expected):
        w.open_path(path)
        finish()
        assert w.source_path == path.resolve()
        assert len(w.fx["emitters"]) == expected
        w.seek(1.2)
        app.processEvents()

    errors = []
    with tempfile.TemporaryDirectory() as tmp, patch.object(QMessageBox,"warning",side_effect=lambda *args:errors.append(args[-1])):
        folder = Path(tmp)
        open_asset(ROOT/"samples/godot/test.tscn",16)
        open_asset(LAYERED,5)
        if w.fx.get("textures"):
            assert [(e["sprite"]["columns"],e["sprite"]["rows"]) for e in w.fx["emitters"] if "sprite" in e] == [(8,5),(8,8)]
            w.list.setCurrentRow(2)
            w.set_solo(True)
            w.view.fit()
            w.seek(1.20)
            one = w.view.grab().toImage()
            w.seek(1.45)
            assert w.view.grab().toImage()!=one
        open_asset(ROOT/"samples/unity/Beacon.prefab",2)
        original = copy.deepcopy(w.fx)
        core,halo = w.fx["emitters"]
        assert core["speed"]==[2.5,4] and core["rate"]==60
        assert abs(halo["position"][1]-1.2)<1e-6 and core["direction"][1]>.999
        assert halo["bursts"]==[dict(time=t,count=64,min_count=40) for t in (.5,1.5)]
        assert not list(particles(halo,1,.49,200))
        assert 40<=len(list(particles(halo,1,.5,200)))<=64
        original_frame = list(particles(halo,1,.65,200))
        assert original_frame == list(particles(halo,1,.65,200))
        w.solo.setChecked(True)
        w.seek(.65)
        assert w.view.grab().toImage().size().width()>100
        field = next(f for f in w.inspector.findChildren(QLineEdit) if f.accessibleName()=="发射率  /s")
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field,"25")
        QTest.keyClick(field,Qt.Key.Key_Return)
        assert w.fx["emitters"][0]["rate"]==25 and w.fx["emitters"][1]==original["emitters"][1]
        w.history.undo()
        assert w.fx==original
        w.history.redo()
        png = ROOT/"samples/godot/kenney/smoke_05.png"
        with patch.object(QFileDialog,"getOpenFileName",return_value=(str(png),"")):
            w.attach_texture()
        assert w.fx["emitters"][0]["sprite"]["texture"] in w.view.images
        w.history.undo()
        assert not w.fx.get("textures")
        w.history.redo()
        w.duplicate()
        assert len(w.fx["emitters"])==3
        w.history.undo()
        w.list.item(0).setCheckState(Qt.CheckState.Unchecked)
        w.view.grab()
        assert w.view.count==0
        w.list.item(0).setCheckState(Qt.CheckState.Checked)
        w.solo.setChecked(False)
        modified = copy.deepcopy(w.fx)
        target = folder/"复验.vfx.json"
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(target),"")):
            assert w.save()
        open_asset(target,2)
        assert w.fx == modified and w.history.isClean()
        godot = folder/"BeaconEdited.tscn"
        with patch.object(QFileDialog,"getSaveFileName",return_value=(str(godot),"")):
            w.export()
            finish()
        reread = read(godot)
        assert reread["emitters"][0]["rate"]==25 and reread["emitters"][1]["bursts"]==halo["bursts"]
        assert reread["textures"]==modified["textures"]
        # Unity material GUID references resolve across project subdirectories.
        assets = folder/"Assets"
        art = assets/"Art"
        art.mkdir(parents=True)
        mat_id,tex_id = "abcdef0123456789"*2,"fedcba9876543210"*2
        scene = assets/"Beacon.unity"
        scene.write_text((ROOT/"samples/unity/Beacon.prefab").read_text().replace("0000000000000000f000000000000000",mat_id))
        (art/"Dust.mat.meta").write_text(f"fileFormatVersion: 2\nguid: {mat_id}\n")
        (art/"Dust.png.meta").write_text(f"fileFormatVersion: 2\nguid: {tex_id}\n")
        (art/"Dust.png").write_bytes(png.read_bytes())
        (art/"Dust.mat").write_text("--- !u!21 &2100000\nMaterial:\n  m_SavedProperties:\n    m_TexEnvs:\n    - _MainTex:\n        m_Texture: {fileID: 2800000, guid: "+tex_id+", type: 3}\n")
        open_asset(scene,2)
        assert len(w.fx["textures"])==1 and all("sprite" in e for e in w.fx["emitters"])
        assert not errors, errors
        before = w.fx
        broken = folder/"broken.prefab"
        broken.write_bytes(b"invalid prefab")
        w.open_path(broken)
        finish()
        assert errors and w.fx is before
    w.close()
    print("Passed: Godot 16 layers, Niagara 5 layers, Unity prefab/scene, deterministic preview, isolated edit, texture, undo/redo, save/reopen, export and failed-import recovery.")


if __name__=="__main__":
    run()
