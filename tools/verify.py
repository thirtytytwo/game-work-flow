"""Exercise both native round trips, including an independent Godot engine probe."""
import argparse
import base64
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vfxbridge.__main__ import read, render, write, json_text
from vfxbridge.niagara import FOUNTAIN, SEED, class_name, package, props
from verify_layers import check_actors, check_animated_bundle, check_full_scene, check_layers


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition,reason):
    if not condition:
        raise RuntimeError(reason)


def check_numbers(e,count,life,lo,hi):
    require(e["bursts"]==[{"time":0,"count":count}],f"burst differs: {e['bursts']}")
    for actual,expected in zip(e["lifetime"]+e["speed"],[life,life,lo,hi]):
        require(math.isclose(actual,expected,rel_tol=1e-6),f"{actual} vs {expected}")


def engine_command(cmd):
    startup = None
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
    proc=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=120,
                        startupinfo=startup)
    if proc.returncode or "SCRIPT ERROR" in proc.stderr or "Parse Error" in proc.stderr:
        raise RuntimeError(proc.stdout+"\n"+proc.stderr)
    return proc.stdout


def probe(engine,folder,scene,node="."):
    log=engine_command([engine,"--headless","--log-file",str(folder/"probe.log"),"--path",str(folder),"--script",str(ROOT/"tools/check_scene.gd"),
                        "--","res://"+scene,node])
    lines=[s.removeprefix("VFX_PROBE ") for s in log.splitlines() if s.startswith("VFX_PROBE ")]
    require(len(lines)==1,log)
    return json.loads(lines[0])


def payload(asset, script):
    export=next(x for x in asset["Exports"] if x["ObjectName"]==script)
    store=next(p["Value"] for p in export["Data"] if p["Name"]=="RapidIterationParameters")
    if isinstance(store,str):
        # Some UE 5.1 property stores are reported as opaque UAssetAPI payloads.
        blob=base64.b64decode(store,validate=True)
        names=asset["NameMap"]
        tag=struct.pack("<iiii",names.index("ParameterData"),0,names.index("ArrayProperty"),0)
        require(blob.count(tag)==1,"expected one parameter byte array")
        offset=blob.index(tag)
        size=struct.unpack_from("<i",blob,offset+33)[0]
        return blob[offset+37:offset+37+size]
    array=next(p["Value"] for p in store if p["Name"]=="ParameterData")
    return bytes(p["Value"] for p in array)


def check_template_payload(path,tool):
    # Independent fixture oracle. Read UAssetAPI's deserialized byte arrays instead of
    # using the converter's variable-offset reader. Offsets belong to this pinned template.
    _,asset=package(path,tool)
    spawn=payload(asset,"SpawnScript")
    return {
        "count":struct.unpack_from("<i",payload(asset,"EmitterUpdateScript"),16)[0],
        "lifetime_s":struct.unpack_from("<f",spawn,124)[0],
        "min_speed_cm_s":struct.unpack_from("<f",spawn,144)[0],
        "max_speed_cm_s":struct.unpack_from("<f",spawn,140)[0]
    }


def verify_identity(path, template, tool):
    raw, asset = package(path,tool)
    original, authored = package(template,tool)
    expected = "/Game/" + path.relative_to(next(p for p in path.parents if p.name == "Content")).with_suffix("").as_posix()
    require(asset["FolderName"] == expected, "package path")
    require([e["ObjectName"] for e in asset["Exports"] if e["bIsAsset"]] == [path.stem], "object export name")
    require("NiagaraSystem "+path.stem in asset["Thumbnails"], "thumbnail object")
    require(asset["PersistentGuid"] != authored["PersistentGuid"], "aliased package GUID")
    reg = base64.b64decode(asset["AssetRegistryData"])
    dep, count, length = struct.unpack_from("<qii",reg)
    name = reg[16:16+length-1].decode("ascii") if length>0 else reg[16:16-2*length-2].decode("utf-16-le")
    require(count == 1 and name == path.stem, "asset registry object")
    old_registry = base64.b64decode(authored["AssetRegistryData"])
    old_dep = struct.unpack_from("<q",old_registry)[0]
    require(raw[dep:raw.index(reg)+len(reg)] == original[old_dep:original.index(old_registry)+len(old_registry)],
            "asset dependency table")
    require(raw[asset["PayloadTocOffset"]:] == original[authored["PayloadTocOffset"]:], "package trailer")
    return {"object_path":expected+"."+name, "persistent_guid":asset["PersistentGuid"]}


def verify_continuous(out, engine, tool, save, source, original_project, godot_project):
    def near(actual, expected):
        require(math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-7), f"{actual} vs {expected}")

    node = "Testers/GPUParticlesSmoke/GPUParticles3D"
    original = probe(engine,original_project,source.name,node)
    near(original["mean_rate"],100/1.5)
    spec = read(source,node)
    write(out/"godot-smoke.vfx.json",json_text(spec))
    folder = Path("Content/CH_07/CH_07_01_FirstNiagara")
    output = out/"from-godot/Content/VFX/SmokeFX.uasset"
    notes = save(spec,output,"ue5")
    identity = verify_identity(output,FOUNTAIN,tool)
    _, asset = package(output,tool)
    spawn, update = payload(asset,"SpawnScript"), payload(asset,"EmitterUpdateScript")
    near(struct.unpack_from("<f",update,24)[0],original["mean_rate"])
    for at,expected in [(184,1.5),(188,1.5),(240,100),(236,100),(244,200),(248,100)]:
        near(struct.unpack_from("<f",spawn,at)[0],expected)
    require(struct.unpack_from("<3f",spawn,436)==(0,0,-200),"gravity conversion")
    require(digest(output)!=digest(FOUNTAIN),"continuous output is an unmodified template")
    curves=[props(e["Data"]) for e in asset["Exports"] if class_name(asset,e)=="NiagaraDataInterfaceCurve"]
    require(len(curves)==2,"missing editor/cached curve")
    for c in curves:
        keys=props(c["Curve"])["Keys"]
        require(len(keys)==6 and len(c["ShaderLUT"])==27,"inconsistent curve/LUT sizes")
        decoded=[k["Value"][0]["Value"] for k in keys]
        require(all(k["InterpMode"]=="RCIM_Linear" for k in decoded),"curve interpolation")
        near(float(decoded[0]["Value"]),1)
        near(float(decoded[-1]["Value"]),0)
    smoke = read(output,tool=tool)
    back = godot_project/"smoke-roundtrip.tscn"
    save(smoke,back,"godot")
    checked = probe(engine,godot_project,back.name)
    for key in ("mean_rate","lifetime","speed_min","speed_max","size_min","size_max","spread"):
        near(checked[key],original[key])
    for key in ("direction","gravity","color"):
        for value, expected in zip(checked[key],original[key]):
            near(value,expected)
    require(all(abs(a-b)<0.015 for a,b in zip(checked["alpha"],original["alpha"])), "smoke opacity ramp")

    fountain = read(FOUNTAIN,tool=tool)
    write(out/"niagara-fountain.vfx.json",json_text(fountain))
    target = godot_project/"niagara-fountain.tscn"
    save(fountain,target,"godot")
    actual=probe(engine,godot_project,target.name)
    for key,expected in {"mean_rate":90,"lifetime":1.75,"lifetime_min":1.4,"speed_min":5,
                         "speed_max":8.5,"spread":32,"size_min":0.06,"size_max":0.12}.items():
        near(actual[key],expected)
    near(actual["gravity"][1],-9.8)
    require(actual["alpha"][0]>0.99 and actual["alpha"][-1]<0.01,"missing fountain opacity curve")
    rebuilt=out/"from-ue5"/folder/FOUNTAIN.name
    save(read(target),rebuilt,"ue5")
    require(digest(rebuilt)==digest(FOUNTAIN),"fountain native round trip differs")
    return [
        {"route":"Godot smoke → Niagara .uasset → Godot","artifact":output.relative_to(out).as_posix(),
         "source_probe":original,"godot_readback":checked,"independent_curve_keys":len(keys),"identity":identity,
         "sha256":digest(output),"losses":spec["emitters"][0]["notes"]+notes},
        {"route":"Niagara fountain → Godot → Niagara .uasset","artifact":target.relative_to(out).as_posix(),
         "godot_readback":actual,"returned_sha256":digest(rebuilt),"byte_identical_to_sample":True,
         "losses":fountain["emitters"][0]["notes"]}
    ]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--godot",type=Path,help="Godot 4 console executable")
    cli.add_argument("--uasset-tool",type=Path)
    cli.add_argument("--render",action="store_true",help="用桌面渲染器比较两个动画帧")
    cli.add_argument("--out",type=Path,default=ROOT/"build/verification")
    args=cli.parse_args()
    engine=args.godot or os.getenv("GODOT") or shutil.which("godot") or next(
        (ROOT/".work/godot").glob("*console.exe"),None)
    if not engine:
        cli.error("指定 --godot 来运行真实引擎验证")
    engine=str(Path(engine).resolve())
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    source=ROOT/"samples/godot/test.tscn"
    node="Testers/CPUParticlesExplosion/CPUParticles3D"
    sha=json.loads((ROOT/"samples/sources.json").read_text(encoding="utf-8"))
    for rec in sha:
        require(digest(ROOT/rec["file"])==rec["sha256"],rec["file"]+" changed")
        for dep in rec.get("dependencies",[])+rec.get("source_images",[]):
            require(digest(ROOT/dep["file"])==dep["sha256"],dep["file"]+" changed")
    # Import in a disposable copy. Keep the authors' sample and importer files pristine.
    original_project=out/"original-godot"
    shutil.copytree(source.parent,original_project,dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".godot"))
    engine_command([engine,"--headless","--editor","--log-file",str(original_project/"import.log"),"--import","--path",str(original_project)])
    native=probe(engine,original_project,"test.tscn",node)
    require(native["amount"]==400 and math.isclose(native["lifetime"],1.3,rel_tol=1e-6)
            and native["speed_min"]==native["speed_max"]==4,native)

    godot_project=out/"godot"
    godot_project.mkdir(exist_ok=True)
    write(godot_project/"project.godot",'config_version=5\n[application]\nconfig/name="VFXBridge verification"\n'
          'run/main_scene="res://preview.tscn"\n[display]\nwindow/size/viewport_width=720\n'
          'window/size/viewport_height=480\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n'
          'environment/defaults/default_clear_color=Color(0.025, 0.035, 0.055, 1)\n')
    report={"samples":[r["file"] for r in sha],"godot_original":native,
            "ue5_editor_playback":"pending","routes":[]}
    def save(spec,path,to):
        artifact,notes=render(spec,to,path,args.uasset_tool)
        write(path,artifact)
        return notes

    src=read(source,node)
    check_numbers(src["emitters"][0],400,1.3,4,4)
    write(out/"godot-explosion.vfx.json",json_text(src))
    output=out/"from-godot/Content/VFX/爆发_2.uasset"
    notes=save(src,output,"ue5")
    identity=verify_identity(output,SEED,args.uasset_tool)
    reread=read(output,tool=args.uasset_tool)
    check_numbers(reread["emitters"][0],400,1.3,4,4)
    oracle=check_template_payload(output,args.uasset_tool)
    require(oracle["count"]==400 and math.isclose(oracle["lifetime_s"],1.3,rel_tol=1e-6)
            and oracle["min_speed_cm_s"]==oracle["max_speed_cm_s"]==400,oracle)
    require(math.isclose(reread["emitters"][0]["duration"],1.3,rel_tol=1e-6),"loop duration")
    require(digest(output)!=digest(SEED),"template copied without changes")
    back=godot_project/"godot-roundtrip.tscn"
    save(reread,back,"godot")
    checked=probe(engine,godot_project,back.name)
    require(checked["emitting"] and checked["explosiveness"]==1 and checked["amount"]==400 and
            math.isclose(checked["lifetime"],1.3,rel_tol=1e-6) and checked["speed_min"]==checked["speed_max"]==4,checked)
    report["routes"].append({"route":"Godot → IR → Niagara .uasset → IR → Godot",
        "artifact":output.relative_to(out).as_posix(),"sha256":digest(output),
        "niagara_readback":{"count":400,"life_s":reread["emitters"][0]["lifetime"],"speed_mps":reread["emitters"][0]["speed"]},
        "independent_template_payload":oracle,"identity":identity,
        "godot_readback":checked,"losses":src["emitters"][0]["notes"]+notes})
    # Also build the editor recipe; syntax validation is explicitly separate from running UE.
    recipe=out/"from-godot/create_niagara.py"
    save(src,recipe,"ue5")
    compile(recipe.read_text(encoding="utf-8"),str(recipe),"exec")

    ue=read(SEED,tool=args.uasset_tool)
    check_numbers(ue["emitters"][0],1000,5,10,15)
    write(out/"niagara-burst.vfx.json",json_text(ue))
    target=godot_project/"niagara-burst.tscn"
    save(ue,target,"godot")
    write(godot_project/"preview.tscn",'[gd_scene format=3]\n'
          '[ext_resource type="PackedScene" path="res://niagara-burst.tscn" id="Effect"]\n'
          '[node name="Preview" type="Node3D"]\n'
          '[node name="Camera" type="Camera3D" parent="."]\nposition = Vector3(0,0,28)\ncurrent = true\n'
          '[node name="Burst" parent="." instance=ExtResource("Effect")]\n')
    checked=probe(engine,godot_project,target.name)
    require(checked["emitting"] and checked["explosiveness"]==1 and checked["amount"]==1000 and checked["lifetime"]==5
            and checked["speed_min"]==10 and checked["speed_max"]==15,checked)
    returned=read(target)
    check_numbers(returned["emitters"][0],1000,5,10,15)
    recreated=out/"from-ue5/Content/CH_07/CH_07_05_SimpleBurst/SimpleBurst.uasset"
    save(returned,recreated,"ue5")
    require(digest(recreated)==digest(SEED),"round trip did not reproduce the source package")
    for directory in ("from-godot","from-ue5"):
        shutil.copyfile(SEED.with_name("LICENSE"),out/directory/"LICENSE-VFXBook.txt")
    shutil.copyfile(source.with_name("LICENSE.md"),out/"from-godot/LICENSE-Godot.md")
    report["routes"].append({"route":"Niagara .uasset → IR → Godot → IR → Niagara .uasset",
        "artifact":target.relative_to(out).as_posix(),"godot_readback":checked,
        "returned_sha256":digest(recreated),"byte_identical_to_sample":True,
        "losses":ue["emitters"][0]["notes"]})
    report["ue5_editor_recipe"]="generated and syntax-checked"
    report["routes"].extend(verify_continuous(out,engine,args.uasset_tool,save,source,original_project,godot_project))
    report["routes"].append(check_layers(out,engine,args.uasset_tool,engine_command,require))
    report["routes"].append(check_actors(out,engine,args.uasset_tool,probe,require))
    report["routes"].append(check_full_scene(out,engine,args.uasset_tool,probe,require))
    report["routes"].append(check_animated_bundle(out,args.uasset_tool,require))
    write(godot_project/"fountain-preview.tscn",
          (godot_project/"preview.tscn").read_text(encoding="utf-8")
          .replace("niagara-burst.tscn","niagara-fountain.tscn").replace("Vector3(0,0,28)","Vector3(0,1.5,8)"))
    write(godot_project/"atlas-preview.tscn",
          (godot_project/"preview.tscn").read_text(encoding="utf-8")
          .replace("niagara-burst.tscn","explosion-layers.tscn").replace("Vector3(0,0,28)","Vector3(0,0.5,15)"))
    if args.render:
        for name,key in (("preview","godot_render"),("fountain-preview","fountain_render")):
            log=engine_command([engine,"--path",str(godot_project),"--rendering-method","gl_compatibility",
                            "--audio-driver","Dummy","--fixed-fps","30","--quit-after","120",
                            "--log-file",str(godot_project/(name+".log")),
                            "--script",str(ROOT/"tools/capture_preview.gd"),"--",name])
            frames=[s.removeprefix("VFX_RENDER ") for s in log.splitlines() if s.startswith("VFX_RENDER ")]
            require(len(frames)==1,log)
            report[key]=json.loads(frames[0])
        log=engine_command([engine,"--path",str(godot_project),"--rendering-method","gl_compatibility",
                            "--audio-driver","Dummy","--fixed-fps","60","--quit-after","160",
                            "--log-file",str(godot_project/"atlas-preview.log"),
                            "--script",str(ROOT/"tools/check_sprites.gd"),"--","res://explosion-layers.tscn"])
        frames=[s.removeprefix("VFX_SPRITES ") for s in log.splitlines() if s.startswith("VFX_SPRITES ")]
        require(len(frames)==1,log)
        atlas=json.loads(frames[0])
        for record in next(r["source_images"] for r in sha if "source_images" in r):
            data=atlas[record["layer"]]
            require(data["rgba_sha256"]==record["rgba_sha256"] and data["grid"]==record["grid"]
                    and data["dimensions"]==[2048,2048] and data["blend"]==1,"rendered atlas differs from author source")
            samples=data["samples"]
            require(len(samples)==2 and all(abs(s["phase"]-(s["tick"]-59)/60)<0.036 for s in samples)
                    and samples[1]["cell"]>samples[0]["cell"],"animated shader UV cell or clock mismatch")
        report["atlas_render"]=atlas
    report["result"]="passed"
    write(out/"report.json",json_text(report))
    print(json_text(report))


if __name__=="__main__":
    main()

