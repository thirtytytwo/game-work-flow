"""Apply portable edits to an existing NiagaraSystem while retaining its authored graph."""
import math

from . import niagara
from .model import emitter
from .niagara_package import relocate


def equivalent(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys()==b.keys() and all(equivalent(v,b[k]) for k,v in a.items())
    if isinstance(a,list) and isinstance(b,list):
        return len(a)==len(b) and all(equivalent(x,y) for x,y in zip(a,b))
    if type(a) in (int,float) and type(b) in (int,float):
        return a == b if type(a) is type(b) is int else math.isclose(a,b,rel_tol=1e-7,abs_tol=1e-9)
    return a==b


def portable(e):
    return {k:e[k] for k in emitter("") if k != "notes"} | {k:e.get(k,0) for k in ("delay","repeat_delay")}


def encode(base, fx, output, tool):
    tool = niagara.decoder(tool)
    raw, info = niagara.package(base,tool)
    trace = {}
    original = niagara.extract(base,tool,loaded=(raw,info),trace=trace)
    old = {e["name"]:e for e in original["emitters"]}
    requested = {e["name"]:e for e in fx["emitters"]}
    if len(old)!=len(original["emitters"]) or len(requested)!=len(fx["emitters"]) or old.keys()!=requested.keys():
        raise ValueError("基底与 IR 需要具有相同且唯一的启用发射器名称，才能保留原生图")
    changes = {}
    has_edits = False
    for name, target in requested.items():
        source = old[name]
        if "sprite" in target and not equivalent(source.get("sprite"),target["sprite"]):
            raise ValueError(f"{name} 的贴图或图集参数已改动，单个系统包不能改写外部材质依赖")
        a,b = portable(source),portable(target)
        changed = {k for k in a if not equivalent(a[k],b[k])}
        has_edits |= bool(changed)
        v, tr = source["niagara_parameters"], trace[name]
        graph = tr["graph"]
        def put(key,value):
            if key not in v:
                raise ValueError(f"{name} 的基底没有可编辑的常量 {key}")
            changes[tr["prefix"]+key] = value
        def interval(field, keys, scale=1):
            if field not in changed:
                return
            data = [x*scale for x in b[field]]
            if len(keys)==1 and not equivalent(*data):
                raise ValueError(f"{name} 的 {field} 需要基底具有随机区间输入")
            for key,value in zip(keys,data):
                put(key,value)
        if "rate" in changed and len(tr["rates"])==1:
            put(tr["rates"][0],b["rate"])
        if "duration" in changed:
            changes[tr["state"]+"Loop Duration"]=b["duration"]
        if {"delay","repeat_delay"} & changed:
            changes[tr["state"]+"Loop Delay"]=b["delay"]
        if "bursts" in changed:
            if len(tr["bursts"])!=len(b["bursts"]):
                raise ValueError(f"{name} 的爆发模块数量与基底图不同")
            for event,(module,random) in zip(b["bursts"],tr["bursts"]):
                put(module+".Spawn Time",event["time"])
                if random:
                    put(random+".Minimum",event.get("min_count",event["count"]))
                    put(random+".Maximum",event["count"])
                else:
                    put(module+".Spawn Count",event["count"])
        if "position" in changed and tr["offsets"]:
            key = tr["offsets"][0]
            delta = niagara.to_ue([y-x for x,y in zip(a["position"],b["position"])],100)
            put(key,[x+y for x,y in zip(v[key],delta)])
        init = "InitializeParticle."
        interval("lifetime",[init+"Lifetime Min",init+"Lifetime Max"]
                 if graph.enum("InitializeParticle","Lifetime Mode")==1 else [init+"Lifetime"])
        interval("size",[init+"Uniform Sprite Size Min",init+"Uniform Sprite Size Max"]
                 if graph.enum("InitializeParticle","Sprite Size Mode")==1 and init+"Uniform Sprite Size Min" in v
                 else [init+"Uniform Sprite Size"],100)
        if "speed" in changed:
            vector = graph.dynamic("AddVelocity.Velocity","RandomVector")
            speed = graph.dynamic(vector+".Vector Scale" if vector else "AddVelocity.Velocity Speed","RandomRangeFloat")
            interval("speed",[speed+".Minimum",speed+".Maximum"] if speed else ["AddVelocity.Velocity Speed"],100)
        if "color" in changed:
            put(init+"Color",b["color"])
        if "direction" in changed:
            put("AddVelocity.Cone Axis",niagara.to_ue(b["direction"]))
        if "spread" in changed:
            put("AddVelocity.Cone Angle",b["spread"]/(180 if graph.enum("AddVelocity","Cone Angle Mode")==1 else 1))
        if "gravity" in changed:
            key = "GravityForce.Gravity" if "GravityForce.Gravity" in v else "AccelerationForce.Acceleration"
            delta = niagara.to_ue([y-x for x,y in zip(a["gravity"],b["gravity"])],100)
            put(key,[x+y for x,y in zip(v.get(key,[0,0,0]),delta)])
        if "shape" in changed and b["shape"]["kind"] in ("sphere","shell"):
            put("ShapeLocation.Sphere Radius",b["shape"]["radius"]*100)
            if a["shape"]["kind"]!=b["shape"]["kind"]:
                put("ShapeLocation.Sphere Surface Distribution",int(b["shape"]["kind"]=="shell"))

    edited = bytes(niagara.write_parameters(raw,info,changes)) if changes else raw
    # Verify *all* emitters together. A shared system setting may affect layers
    # other than the one the user edited, or a static switch may disable a slot.
    actual = niagara.extract(base,tool,loaded=(edited,info)) if has_edits else original
    for result in actual["emitters"]:
        expected = portable(requested[result["name"]])
        unmatched = [k for k,v in portable(result).items() if not equivalent(v,expected[k])]
        if unmatched:
            raise ValueError(f"{result['name']} 的基底图不能表达这些改动：" + ", ".join(unmatched))
    deps = [i["ObjectName"] for i in info["Imports"] if i["ObjectName"].startswith("/Game/")]
    notes = ["基底保留原模型、材质与图，目标工程需要原路径依赖 " + ", ".join(deps)] if deps else []
    return relocate(edited,info,output,tool),notes
