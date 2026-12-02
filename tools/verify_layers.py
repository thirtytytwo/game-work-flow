"""Regression checks for native multi-emitter graphs and actor placement."""
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
from zipfile import ZipFile

from vfxbridge.__main__ import json_text, read, render, write
from vfxbridge.niagara import LAYERED, SEED, class_name, package
from vfxbridge.niagara_package import section
from vfxbridge.textures import png_bytes


def rgba(source):
    from PIL import Image
    with Image.open(source) as image:
        return hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()


def sprite_pixels(fx, e):
    key=e["sprite"]["texture"]
    return rgba(io.BytesIO(png_bytes(key,fx["textures"][key])))


def check_animated_bundle(out, tool, require):
    source=read(out/"godot/saved-layers.tscn",["Explosion","Smoke"])
    archive=out/"GodotAtlases.zip"
    payload,losses=render(source,"ue5",archive,tool)
    write(archive,payload)
    restored=read(archive,tool=tool)
    evidence={}
    for before,after in zip(source["emitters"],restored["emitters"],strict=True):
        a,b=before["sprite"],after["sprite"]
        require(before["name"]==after["name"] and all(a[k]==b[k] for k in ("columns","rows","blend")),
                "rebuilt UE material grid or blend differs")
        digest=sprite_pixels(restored,after)
        require(digest==sprite_pixels(source,before),"regenerated UE Texture2D pixels differ")
        evidence[after["name"]]={"grid":[b["columns"],b["rows"]],"rgba_sha256":digest,"clock":b["clock"]}
    with ZipFile(archive) as z:
        art=[n for n in z.namelist() if "/Art/" in n]
        require(len(art)==5,"expected two Texture2D assets, two instances and one shared material")
    require(set(evidence)=={"Explosion","Smoke"},"missing restored atlases")
    return {"route":"Godot saved flipbooks → new native Niagara systems/materials/textures → IR",
            "artifact":archive.name,"sprites":evidence,"native_art_packages":art,"losses":losses}


def check_layers(out, engine, tool, command, require):
    root = Path(__file__).resolve().parents[1]
    project = out/"godot"
    original = read(LAYERED,tool=tool)
    layers = {e["name"]:e for e in original["emitters"]}
    require(list(layers)==["HumanModel","RBD","Explosion","Smoke","Spark"],"Niagara handle order")
    require(layers["Smoke"]["bursts"]==[{"count":5,"min_count":2,"time":0}] and layers["Spark"]["bursts"][0]["count"]==127,
            "authored spawn modules")
    write(out/"niagara-explosion-layers.vfx.json",json_text(original))
    scene=project/"explosion-layers.tscn"
    write(scene,render(original,"godot",scene)[0])

    def simulate(path, saved):
        result=command([engine,"--headless","--fixed-fps","60","--log-file",str(project/"layers-probe.log"),
                        "--path",str(project),"--script",str(root/"tools/check_timeline.gd"),"--",
                        "res://"+path.name,"res://"+saved.name])
        rows=[s.removeprefix("VFX_TIMELINE ") for s in result.splitlines() if s.startswith("VFX_TIMELINE ")]
        require(len(rows)==1,result)
        return json.loads(rows[0])

    saved=project/"saved-layers.tscn"
    playback=simulate(scene,saved)
    initial=playback["initial"]
    require(initial["HumanModel"] and sum(initial.values())==1,"initial Niagara layers")
    launches={v["layer"]:v for v in playback["launches"]}
    require(len(playback["launches"])==4 and all(abs(v["at"]-1)<0.035 for v in launches.values()),"delayed launches")
    require(2<=launches["Smoke"]["count"]<=5 and launches["Spark"]["count"]==127,"runtime particle counts")
    native=out/"from-ue5"/LAYERED.relative_to(SEED.parent)
    restored=read(saved)
    write(native,render(restored,"ue5",native,tool)[0])
    require(native.read_bytes()==LAYERED.read_bytes(),"five-emitter native package readback after Godot save")

    # Edit only the smoke layer; check every unrelated native graph and script export.
    edited=copy.deepcopy(restored)
    smoke=next(e for e in edited["emitters"] if e["name"]=="Smoke")
    smoke.update(delay=0.6,position=[0.25,1.75,-0.5],bursts=[{"time":0.125,"min_count":3,"count":8}])
    path=out/"from-layered/Content/VFX/LayeredFX.uasset"
    write(path,render(edited,"ue5",path,tool,base=LAYERED)[0])
    before, source=package(LAYERED,tool)
    after, target=package(path,tool)
    require(target["FolderName"]=="/Game/VFX/LayeredFX","edited system folder")
    changed=[e for e,f in zip(source["Exports"],target["Exports"]) if section(before,e)!=section(after,f)]
    owners={source["Exports"][e["OuterIndex"]-1]["ObjectName"] for e in changed}
    require(owners=={"Smoke_9","ExplosionSystem"} and all(class_name(source,e)=="NiagaraScript" for e in changed),
            "edit changed unrelated binary export data")

    content=SEED.parent/"Content"
    deps=set()
    pending=[LAYERED]
    while pending:
        current=pending.pop()
        doc=source if current==LAYERED else package(current,tool)[1]
        for item in doc["Imports"]:
            name=item["ObjectName"]
            if name.startswith("/Game/") and name not in deps:
                deps.add(name)
                dep=content/(name[6:]+".uasset")
                require(dep.is_file(),"missing sample dependency "+name)
                pending.append(dep)
                for folder in ("from-ue5","from-layered"):
                    target_path=out/folder/dep.relative_to(SEED.parent)
                    target_path.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(dep,target_path)
    require(len(deps)==13,"sample dependency closure")
    shutil.copyfile(SEED.with_name("LICENSE"),out/"from-layered/LICENSE-VFXBook.txt")
    back=read(path,tool=tool)
    edited_scene=project/"edited-layers.tscn"
    write(edited_scene,render(back,"godot",edited_scene)[0])
    updated=simulate(edited_scene,project/"edited-saved.tscn")
    event=next(v for v in updated["launches"] if v["layer"]=="Smoke")
    require(abs(event["at"]-0.725)<0.035 and 3<=event["count"]<=8 and event["position"]==smoke["position"],
            "edited timing or placement did not reach Godot")
    require(all(abs(v["at"]-1)<0.035 for v in updated["launches"] if v["layer"]!="Smoke"),"unrelated launch time changed")
    records=next(r["source_images"] for r in json.loads((root/"samples/sources.json").read_text("utf-8")) if "source_images" in r)
    for im in records:
        digest=rgba(root/im["file"])
        require(im["rgba_sha256"]==digest,"author reference pixels")
        for fx in (original,restored,back):
            layer=next(e for e in fx["emitters"] if e["name"]==im["layer"])
            require(sprite_pixels(fx,layer)==digest and [layer["sprite"][k] for k in ("columns","rows")]==im["grid"],
                    "native-to-Godot atlas differs from artist PNG: "+im["layer"])
    return {"route":"Five-layer NiagaraSystem → Godot runtime/save → single NiagaraSystem",
            "godot_runtime":playback,"byte_identical_to_source":True,"edited_niagara":path.relative_to(out).as_posix(),
            "edited_godot_runtime":updated,"edited_export_owners":sorted(owners),"project_dependencies":sorted(deps)}


def check_actors(out, engine, tool, probe, require):
    root=Path(__file__).resolve().parents[1]
    project=out/"godot"
    scene=read(root/"samples/godot/test.tscn")
    scene["emitters"]=[e for e in scene["emitters"] if e["name"] in
                       ("Testers/GPUParticlesSmoke/GPUParticles3D","Testers/CPUParticlesExplosion/CPUParticles3D")]
    bundle=out/"GodotLayers.zip"
    write(bundle,render(scene,"ue5",bundle,tool)[0])
    returned=read(bundle,tool=tool)
    require(len(returned["emitters"])==2,"actor bundle count")
    with ZipFile(bundle) as archive:
        names=archive.namelist()
        require(sum(n.endswith(".uasset") and "/Art/" not in n for n in names)==2
                and sum("/Art/" in n and n.endswith(".uasset") for n in names)==3
                and sum(n.endswith(".t3d") for n in names)==1,"bundle layout")
        # Read the actual emitted selection against loose Content as well.
        folder=out/"ue-actors"
        for member in names:
            require(".." not in Path(member).parts and not Path(member).is_absolute(),"unexpected member")
            write(folder/member,archive.read(member))
        loose=read(folder/"GodotLayers.t3d",tool=tool)
        require(returned["emitters"]==loose["emitters"] and returned["textures"]==loose["textures"],"loose T3D and archive disagree")
    smoke=next(e for e in returned["emitters"] if "Smoke" in e["name"])
    digest=sprite_pixels(returned,smoke)
    require(digest==rgba(root/"samples/godot/kenney/smoke_05.png") and smoke["sprite"]["blend"]=="mix",
            "native Godot smoke texture or material blend changed")
    back=project/"actor-layers.tscn"
    write(back,render(returned,"godot",back)[0])
    for i,(a,b) in enumerate(zip(scene["emitters"],returned["emitters"])):
        require(a["name"]==b["name"] and a["position"]==b["position"],"actor placement")
        native_name=a["name"].replace("/","_")+f"_{i}_0"
        measured=probe(engine,project,back.name,native_name)
        require(measured["amount"]==a["bursts"][0]["count"] if a["bursts"] else
                math.isclose(measured["mean_rate"],a["rate"],rel_tol=1e-6),"actor layer emission")
    return {"route":"Godot smoke + burst → two Niagara systems and T3D actors → Godot",
            "artifact":bundle.name,"object_count":2,"native_art_packages":3,"smoke_rgba_sha256":digest,
            "layer_positions_m":[e["position"] for e in returned["emitters"]]}


def check_full_scene(out,engine,tool,probe,require):
    original_project=out/"original-godot"
    source=original_project/"test.tscn"
    original=probe(engine,original_project,source.name,"*")
    spec=read(source)
    archive=out/"GodotDemo.zip"
    data,losses=render(spec,"ue5",archive,tool)
    write(archive,data)
    target=out/"godot"/"full-demo-roundtrip.tscn"
    write(target,render(read(archive,tool=tool),"godot",target)[0])
    returned=probe(engine,target.parent,target.name,"*")
    require(len(original)==16 and original.keys()==returned.keys(),"full-scene emitter identity")
    for name,a in original.items():
        b=returned[name]
        require(a["burst"]==b["burst"] and math.isclose(a["mean_rate"],b["mean_rate"],rel_tol=1e-6),name+" emission")
        require(all(math.isclose(x,y,abs_tol=1e-6) for x,y in zip(a["position"],b["position"])),name+" position")
    return {"route":"Full Godot demo → native UE actor set → Godot",
            "artifact":archive.name,"layers":returned,
            "losses":[f"{e['name']} · {n}" for e in spec["emitters"] for n in e["notes"]]+losses}
