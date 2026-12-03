# Build from the repository root with PyInstaller, using requirements-studio.txt.
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH).parent
decoder = root / ".work/UAssetGUI.exe"
if not decoder.is_file():
    raise SystemExit("Run tools/setup-decoder.ps1 before packaging.")

data = [(str(root / "samples"), "samples"),
        (str(root / "vfxbridge/particle_timeline.gd"), "vfxbridge"),
        (str(root / "vfxbridge/ue_editor.py.in"), "vfxbridge"),
        (str(decoder), ".work"),
        (str(root / "tools/licenses/UAssetGUI-LICENSE.txt"), "licenses")]
for name in ("PySide6-Essentials", "shiboken6", "PyYAML", "Pillow", "blake3"):
    data.extend(copy_metadata(name))

a = Analysis([str(root / "vfxstudio.pyw")], pathex=[str(root)], datas=data)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="VFX Bridge", console=False)
app = COLLECT(exe, a.binaries, a.datas, name="VFX Bridge")
