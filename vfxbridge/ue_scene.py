"""Portable Unreal actor selection: standard T3D plus the referenced Niagara packages."""
import copy
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from . import niagara
from .model import effect
from .ue_sprite_assets import BundleSprites


def encode(fx, output, tool):
    folder = re.sub(r"[^\w]+","_",output.stem).strip("_") or "Effect"
    stream = io.BytesIO()
    notes = []
    level = ["Begin Map","   Begin Level"]
    with ZipFile(stream,"w") as archive:
        def add(path,data):
            archive.writestr(ZipInfo(path),data,compress_type=ZIP_DEFLATED)

        directory = f"VFXBridge/{folder}"
        materials = BundleSprites(fx.get("textures",{}),directory,add,tool)
        for index, source in enumerate(fx["emitters"]):
            name = source["name"]
            sprite=source.get("sprite")
            material=materials.material(sprite) if sprite else None
            if sprite and sprite["columns"]*sprite["rows"]>1 and (sprite["speed"]!=[1,1] or sprite["offset"]!=[0,0]
                    or sprite["clock"]=="seconds" and source["lifetime"]!=[1,1] or not sprite["loop"]):
                notes.append(f"{name} · 原生场景材质按归一化寿命从零播放一轮图集")
            if sprite and (source["color"][:3]!=[1,1,1] or any(k[1:4]!=[1,1,1] for k in source["gradient"])):
                notes.append(f"{name} · 图集材质保留纹理 RGB 和粒子透明度，额外 RGB 着色需复核")
            # Each actor carries the placement. Each system carries simulation data.
            pieces = ([None] if source["rate"] else []) + source["bursts"]
            if not pieces:
                raise ValueError(f"{name} 没有可放置的发射事件或连续发射率")
            for j,event in enumerate(pieces):
                layer = copy.deepcopy(source)
                layer.update(position=[0,0,0],rate=0 if event else source["rate"],bursts=[event] if event else [])
                stem = f"FX{index+1:03d}_{j+1:02d}"
                member = f"Content/{directory}/{stem}.uasset"
                native, losses = niagara.native_asset(dict(fx,emitters=[layer]),Path(member),tool,material=material)
                add(member,native)
                notes.extend(f"{name} · {loss}" for loss in losses)
                pos = niagara.to_ue(source["position"],100)
                ref = f"/Game/{directory}/{stem}.{stem}"
                actor_label = name if len(pieces)==1 else name+f" [{j+1}]"
                level.extend([
                    f"      Begin Actor Class=/Script/Niagara.NiagaraActor Name={stem}",
                    '         Begin Object Class=/Script/Niagara.NiagaraComponent Name="NiagaraComponent0"',
                    "         End Object",
                    '         Begin Object Name="NiagaraComponent0"',
                    f'            Asset=/Script/Niagara.NiagaraSystem\'"{ref}"\'',
                    "            RelativeLocation=(X=%.17g,Y=%.17g,Z=%.17g)" % tuple(pos),
                    "            bAutoActivate=True",
                    "         End Object",
                    "         ActorLabel="+json.dumps(actor_label,ensure_ascii=False),
                    "      End Actor"])
        level.extend(["   End Level","Begin Surface","End Surface","End Map",""])
        add(folder+".t3d","\r\n".join(level).encode("utf-8"))
        add("LICENSE-VFXBook.txt",niagara.SEED.with_name("LICENSE").read_bytes())
        demo = niagara.ROOT/"samples/godot/test.tscn"
        if fx.get("source",{}).get("sha256")==hashlib.sha256(demo.read_bytes()).hexdigest():
            add("LICENSE-Godot.md",demo.with_name("LICENSE.md").read_bytes())
            add("LICENSE-Kenney.txt",(demo.parent/"kenney/LICENSE.txt").read_bytes())
    return stream.getvalue(),list(dict.fromkeys(notes))


def components(text):
    actor = None
    component = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Begin Actor "):
            klass = re.search(r"\bClass=(\S+)",line)
            actor = None
            if klass and klass[1].strip('"') == "/Script/Niagara.NiagaraActor":
                label = re.search(r'\bName="?([\w-]+)',line)
                actor = {"label":label[1] if label else "Niagara","position":[0,0,0]}
                if " ParentActor=" in line:
                    raise ValueError("当前 T3D 读取需要独立放置的 NiagaraActor")
            component = False
        elif actor is not None:
            if line.startswith("Begin Object "):
                component = bool(re.search(r'\bName="?NiagaraComponent0"?(?:\s|$)',line))
            elif line=="End Object":
                component = False
            elif line.startswith("ActorLabel="):
                actor["label"] = json.loads(line.split("=",1)[1])
            elif component and line.startswith("Asset="):
                obj = re.fullmatch(r"""Asset=(?:/Script/Niagara\.)?NiagaraSystem'["]?(/Game/(?:[\w-]+/)*[\w-]+)\.([\w-]+)["]?'""",line)
                if not obj or obj[1].rsplit("/",1)[-1]!=obj[2]:
                    raise ValueError("不能解析 NiagaraComponent 引用的 /Game 资产")
                actor["member"] = "Content/"+obj[1][6:]+".uasset"
            elif component and line.startswith(("RelativeLocation=","RelativeRotation=","RelativeScale3D=")):
                key, value = line.split("=",1)
                pairs = {k:float(v) for k,v in re.findall(r"(\w+)=([-+.\deE]+)",value)}
                if key=="RelativeLocation":
                    actor["position"] = niagara.from_ue([pairs.get(k,0) for k in "XYZ"],0.01)
                elif any(v != (1 if key=="RelativeScale3D" else 0) for v in pairs.values()):
                    raise ValueError("T3D 中的旋转或缩放尚未映射")
            elif line=="End Actor":
                if "member" not in actor:
                    raise ValueError("NiagaraActor 缺少有效的系统资产引用")
                yield actor
                actor = None
    if actor is not None:
        raise ValueError("T3D 的 NiagaraActor 定义不完整")


def read_actors(level, resolve, tool):
    layers, loaded, textures = [], {}, {}
    for actor in components(level):
        member = actor["member"]
        if member not in loaded:
            asset=niagara.extract(resolve(member),tool,resolve=resolve)
            textures.update(asset.get("textures",{}))
            loaded[member] = asset["emitters"]
        emitters = copy.deepcopy(loaded[member])
        for e in emitters:
            e["name"] = actor["label"] if len(emitters)==1 else actor["label"]+"/"+e["name"]
            e["position"] = [a+b for a,b in zip(e["position"],actor["position"])]
            layers.append(e)
    if not layers:
        raise ValueError("T3D 没有可提取的 NiagaraActor")
    return layers,textures


def extract(path,tool):
    if path.suffix.lower()==".t3d":
        root = next((p/"Content" for p in path.resolve().parents if (p/"Content").is_dir()),None)
        if root is None:
            raise ValueError("请将 T3D 放在 UE 工程目录中，以便解析 Content 里的 Niagara 资产")
        def resolve(member):
            target = (root.parent/member).resolve()
            if not target.is_relative_to(root.resolve()):
                raise ValueError("T3D 资源路径越出 Content")
            return target
        data = path.read_bytes()
        level = data.decode("utf-16" if data.startswith((b"\xff\xfe",b"\xfe\xff")) else "utf-8-sig")
        layers,textures = read_actors(level,resolve,tool)
    else:
        try:
            with ZipFile(path) as archive, tempfile.TemporaryDirectory() as tmp:
                names = archive.namelist()
                scenes = [n for n in names if n.lower().endswith(".t3d")]
                if len(scenes)!=1 or len(set(names))!=len(names):
                    raise ValueError("UE 场景包需要一个 T3D 和无重名的资产条目")
                def resolve(member):
                    if member not in names:
                        raise ValueError("UE 场景包缺少 "+member)
                    target=(Path(tmp)/member).resolve()
                    if not target.is_relative_to(Path(tmp).resolve()) or not re.fullmatch(r"Content/(?:[\w-]+/)*[\w-]+\.uasset",member):
                        raise ValueError("UE 场景包的资产路径无效")
                    if target.is_file():
                        return target
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(member) as source, target.open("wb") as f:
                        shutil.copyfileobj(source,f)
                    return target
                layers,textures=read_actors(archive.read(scenes[0]).decode("utf-8-sig"),resolve,tool)
        except BadZipFile as exc:
            raise ValueError("无效的 UE 场景 ZIP") from exc
    fx=effect(path,"ue5_scene",layers)
    if textures:
        fx["textures"]=textures
    return fx
