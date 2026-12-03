"""Uncooked UE 5.1 tagged Niagara packages. Resolve exports, then decode typed parameter stores."""
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from .model import effect, emitter, merge_drift, normalized
from .niagara_graph import Graph, class_name, props
from .ue_material import Sprites
from .niagara_package import relocate

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "samples/ue5/SimpleBurst.uasset"
SEED_HASH = "903f3348e822f84e75d40498e90391630043b46bafbf19de2ef0a8fdd8c421a3"
FOUNTAIN = SEED.with_name("FirstNiagaraSystem.uasset")
FOUNTAIN_HASH = "be2b3819bdb48d3e7fb8f7c37dc8e133652254f9fd898c4b3e22c00e240313e8"
LAYERED = SEED.parent/"Content/CH_10/CH_10_03_Explosion/ExplosionSystem.uasset"
LAYERED_HASH = "5697060cca92e20478862514d3cd646bb2b75fc9cdd1bcab97dfc8e39587d4a6"
TYPES = {"NiagaraFloat":"f","NiagaraInt32":"i","NiagaraBool":"i",
         "Vector3f":"3f","Vector2f":"2f","LinearColor":"4f"}


def decoder(tool):
    tool = tool or os.getenv("UASSETGUI") or shutil.which("UAssetGUI") or ROOT/".work/UAssetGUI.exe"
    if not Path(tool).is_file():
        raise ValueError("请指定 --uasset-tool 或运行 tools/setup-decoder.ps1 获取 UAssetGUI")
    return str(Path(tool).resolve())


def package(path, tool):
    data = path.read_bytes()
    if data[:4] != bytes.fromhex("c1832a9e"):
        raise ValueError("需要未烘焙的 UE5 .uasset 原始包")
    tool = decoder(tool)
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory)/"asset.json"
        subprocess.run([tool,"tojson",str(path.resolve()),str(target),"VER_UE5_1"],
                       check=True, timeout=120, capture_output=True,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if not target.is_file():
            raise ValueError("UAssetGUI 未能解码该包")
        info = json.loads(target.read_text(encoding="utf-8-sig"))
    v = info["RecordedEngineVersion"]
    if (v["Major"],v["Minor"]) != (5,1) or info["IsFilterEditorOnly"]:
        raise ValueError("离线 Niagara 提取当前支持 UE 5.1 编辑器资产，请检查保存版本")
    return data,info


def slots(raw, info):
    """Yield (owning script, name, scalar/vector layout, absolute offset).

    UE 5.1 stores an FName and a tagged type definition per variable, followed
    by its byte offset. The byte array is independent of the sorted name order.
    """
    names = info["NameMap"]
    indices = {s:i for i,s in enumerate(names)}
    def tag(s):
        return struct.pack("<ii",indices[s],0)
    def integer(blob,p):
        return struct.unpack_from("<i",blob,p)[0]
    if "RapidIterationParameters" not in indices:
        return
    for script in info["Exports"]:
        if class_name(info,script) != "NiagaraScript":
            continue
        base = script["SerialOffset"]
        buf = raw[base:base+script["SerialSize"]]
        start = buf.find(tag("RapidIterationParameters")+tag("StructProperty"))
        if start < 0:
            continue
        stop = start + 49 + integer(buf,start+16)
        if stop > len(buf):
            raise ValueError("Niagara 参数区越界")
        offsets = buf.find(tag("SortedParameterOffsets")+tag("ArrayProperty"),start+49,stop)
        if offsets < 0:
            continue
        data = buf.find(tag("ParameterData")+tag("ArrayProperty"),offsets+33,stop)
        if data < 0 or buf[data+24:data+32] != tag("ByteProperty"):
            raise ValueError("无法定位 Niagara 参数字节数组")
        count = integer(buf, offsets+33)
        begin, end = offsets+86, offsets+33+integer(buf,offsets+16)
        if end > data or count < 0 or end-begin != count*110:
            raise ValueError("Niagara 参数类型布局不在 UE 5.1 支持范围内")
        length = integer(buf,data+33)
        if length < 0 or data+37+length > stop:
            raise ValueError("Niagara 参数数组长度无效")
        for entry in range(begin,end,110):
            if (buf[entry+8:entry+24] != tag("ClassStructOrEnum")+tag("ObjectProperty")
                    or buf[entry+98:entry+106] != tag("None")):
                raise ValueError("无法识别 Niagara 参数描述")
            name, suffix = struct.unpack_from("<ii",buf,entry)
            typ = integer(buf,entry+33)
            if not 0 <= name < len(names) or not -len(info["Imports"]) <= typ < 0:
                raise ValueError("Niagara 变量引用无效")
            fmt = TYPES.get(info["Imports"][-typ-1]["ObjectName"])
            if not fmt:
                continue
            offset = integer(buf,entry+106)
            if offset < 0 or offset+struct.calcsize("<"+fmt) > length:
                raise ValueError("Niagara 参数值超出范围")
            yield script, names[name]+(f"_{suffix-1}" if suffix else ""), fmt, base+data+37+offset


def from_ue(vec, scale=1.0):
    x, y, z = vec
    return [y*scale, z*scale, -x*scale]


def to_ue(vec, scale=1.0):
    x, y, z = vec
    return [-z*scale, x*scale, y*scale]


def alpha_ramp(info, graph, values):
    color=graph.dynamic("Color.Color","ColorFromCurve")
    if color:
        pin=graph.binding(color+".ColorCurve")
        if pin and graph.kinds[pin.owner]=="NiagaraNodeInput":
            ref=props(info["Exports"][pin.owner-1].get("Data")).get("DataInterface",0)
            if 0<ref<=len(info["Exports"]) and class_name(info,info["Exports"][ref-1])=="NiagaraDataInterfaceColorCurve":
                data=props(info["Exports"][ref-1].get("Data"))
                rgba=[float(v["Value"]) for v in data.get("ShaderLUT",[])]
                if len(rgba)>=8 and len(rgba)%4==0 and float(data.get("LUTMinTime",0))==0 and float(data.get("LUTMaxTime",1))==1:
                    return [[i/(len(rgba)-4),*rgba[i:i+4]] for i in range(0,len(rgba),4)]
    function = graph.dynamic("ScaleColor.Scale Alpha", "FloatFromCurve")
    pin = graph.binding(function + ".FloatCurve") if function else None
    if not pin or graph.kinds[pin.owner] != "NiagaraNodeInput":
        return []
    ref = props(info["Exports"][pin.owner-1].get("Data")).get("DataInterface", 0)
    if not 0 < ref <= len(info["Exports"]):
        return []
    di = info["Exports"][ref-1]
    if class_name(info, di) != "NiagaraDataInterfaceCurve":
        return []
    data = props(di.get("Data"))
    lut = [float(entry["Value"]) for entry in data.get("ShaderLUT", [])]
    start, end = float(data.get("LUTMinTime", 0)), float(data.get("LUTMaxTime", 1))
    if len(lut) < 2 or end <= start:
        return []
    rgb = values.get("ScaleColor.Scale RGB", [1, 1, 1])
    def sample(t):
        u = min(1, max(0, (t-start)/(end-start))) * (len(lut)-1)
        left = int(u)
        return lut[left] + (u-left) * (lut[min(left+1,len(lut)-1)]-lut[left])
    times = [start + (end-start)*j/(len(lut)-1) for j in range(len(lut))]
    return [[t, *rgb, sample(t)] for t in [0, *(t for t in times if 0 < t < 1), 1]]


def appearance_and_motion(e, info, graph, values):
    def value(key, fallback):
        return values.get("InitializeParticle." + key, fallback)
    def interval(field, fallback):
        return [value(field + " Min", fallback), value(field + " Max", fallback)]
    if graph.enum("InitializeParticle", "Lifetime Mode") == 1:
        e["lifetime"] = interval("Lifetime", 1)
    else:
        e["lifetime"] = [value("Lifetime", 1)] * 2
    if graph.enum("InitializeParticle", "Color Mode") == 1:
        e["color"] = value("Color", e["color"])
    size_mode = graph.enum("InitializeParticle", "Sprite Size Mode")
    if size_mode == 1 and "InitializeParticle.Uniform Sprite Size Min" in values:
        e["size"] = [cm/100 for cm in interval("Uniform Sprite Size", 10)]
    else:
        e["size"] = [value("Uniform Sprite Size", 10)/100] * 2
        if "InitializeParticle.Uniform Sprite Size" not in values:
            e["notes"].append("面片宽度按 0.1 m 处理")

    e["gradient"] = alpha_ramp(info, graph, values)
    if "ShapeLocation.Sphere Radius" in values and graph.enum("ShapeLocation", "Shape Primitive") == 0:
        surface = values.get("ShapeLocation.Sphere Surface Distribution", 0)
        e["shape"] = {"kind": "shell" if surface == 1 else "sphere",
                      "radius": values["ShapeLocation.Sphere Radius"]/100}
        if 0 < surface < 1:
            e["notes"].append("球体与球壳之间的分布按实体球处理")
    random_vector = graph.dynamic("AddVelocity.Velocity", "RandomVector")
    random_range = (graph.dynamic(random_vector+".Vector Scale", "RandomRangeFloat") if random_vector
                    else graph.dynamic("AddVelocity.Velocity Speed", "RandomRangeFloat"))
    if random_range and all(random_range+"."+k in values for k in ("Minimum","Maximum")):
        e["speed"] = [values[random_range+"."+k]/100 for k in ("Minimum","Maximum")]
    elif "AddVelocity.Velocity Speed" in values:
        e["speed"] = [values["AddVelocity.Velocity Speed"]/100] * 2
    if random_vector:
        e["spread"] = 180
    elif "AddVelocity.Cone Axis" in values:
        e["direction"] = normalized(from_ue(values["AddVelocity.Cone Axis"]))
        angle = values.get("AddVelocity.Cone Angle", 0)
        e["spread"] = angle * 180 if graph.enum("AddVelocity", "Cone Angle Mode") == 1 else angle
        if values.get("AddVelocity.Speed Falloff From Cone Axis"):
            e["notes"].append("锥内速度衰减和方向权重在目标引擎中近似")
    forces = [values[k] for k in ("AccelerationForce.Acceleration", "GravityForce.Gravity") if k in values]
    e["gravity"] = from_ue([sum(v[i] for v in forces) for i in range(3)], 0.01)
    if values.get("Drag.Drag"):
        e["notes"].append(f"Niagara 阻力系数 {values['Drag.Drag']:g} 未应用于 Godot")
    e["notes"].append("粒子材质、渲染器及未映射的模块参数需复核")


def extract(path, tool=None, *, loaded=None, trace=None, selected=None, resolve=None):
    raw, info = loaded if loaded is not None else package(path,tool)
    exports = info["Exports"]
    systems = [x for x in exports if class_name(info,x)=="NiagaraSystem"]
    if len(systems) != 1:
        raise ValueError("输入需要包含一个 NiagaraSystem")
    handles = props(systems[0]["Data"]).get("EmitterHandles",[])
    params = list(slots(raw,info))
    system_id = next(i for i,x in enumerate(exports,1) if x is systems[0])
    system_graph = Graph(info,raw,system_id)
    system_values = {name:struct.unpack_from("<"+fmt,raw,off)[0] for script,name,fmt,off in params
                     if script["OuterIndex"]==system_id and name.startswith("Constants.SystemState.")}
    result = []
    sprites = Sprites(path,tool,resolve)
    for handle in handles:
        h = props(handle["Value"])
        if not h.get("bIsEnabled",True) or selected and h.get("Name") not in selected:
            continue
        owner = props(h.get("VersionedInstance",[])).get("Emitter",h.get("Instance"))
        if not isinstance(owner,int) or owner<=0 or owner>len(exports):
            raise ValueError("外部 NiagaraEmitter 需要嵌入系统后再提取")
        ed = props(exports[owner-1]["Data"])
        e = emitter(h["Name"])
        prefix = "Constants."+ed.get("UniqueEmitterName",h["Name"])+"."
        v = {}
        for script,name,fmt,off in params:
            if script["OuterIndex"]==owner and name.startswith(prefix):
                value=struct.unpack_from("<"+fmt,raw,off)
                v[name[len(prefix):]]=value[0] if len(value)==1 else list(value)
        if not v:
            raise ValueError(f"{e['name']} 缺少可读的 Rapid Iteration 参数")
        version = ed.get("VersionData",[])
        if len(version)!=1:
            raise ValueError("离线提取目前需要单版本 NiagaraEmitter")
        local = props(version[0]["Value"]).get("bLocalSpace",False)
        e["space"] = "local" if local else "world"
        dur = v.get("EmitterState.Loop Duration",1.0)
        graph = Graph(info,raw,owner)
        cycle_mode = graph.enum("EmitterState","Life Cycle Mode")
        if cycle_mode == 0:
            dur = system_values.get("Constants.SystemState.Loop Duration",dur)
            behavior = system_graph.enum("SystemState","Loop Behavior")
        else:
            behavior = graph.enum("EmitterState","Loop Behavior")
        e["loop"] = behavior != 1
        if behavior not in (0,1) or cycle_mode not in (0,1):
            e["notes"].append("循环策略或有限重复次数需在编辑器中复核")
        e["duration"]=max(dur,0.001)
        state, timing_graph = ("SystemState",system_graph) if cycle_mode == 0 else ("EmitterState",graph)
        state_prefix = state+"." if cycle_mode == 0 else prefix.removeprefix("Constants.")+state+"."
        state_values = {k.removeprefix("Constants."):val for k,val in system_values.items()} if cycle_mode == 0 else v
        if timing_graph.boolean(state,"UseLoopDelay"):
            delay = state_values.get(state+".Loop Delay",0)
            if delay:
                e["delay"] = delay
                if e["loop"] and not timing_graph.boolean(state,"Delay First Loop Only"):
                    e["repeat_delay"] = delay
        burst_bindings = []
        rate_bindings = []
        for fn, module in graph.function_names.items():
            if graph.scripts[fn]=="SpawnBurst_Instantaneous":
                key = module+".Spawn Count"
                random = graph.dynamic(key,"RandomRangeInt")
                count = v.get(random+".Maximum") if random else v.get(key)
                if type(count) is not int or count <= 0:
                    continue
                time = v.get(module+".Spawn Time",0)
                if time>=e["duration"]:
                    e["duration"]=time+0.001
                    e["notes"].append("周期延长以容纳延迟爆发")
                event = dict(time=time,count=count)
                if random:
                    event["min_count"] = v[random+".Minimum"]
                e["bursts"].append(event)
                burst_bindings.append((module,random))
            if graph.scripts[fn]=="SpawnRate":
                key = next((module+"."+suffix for suffix in ("SpawnRate","Spawn Rate") if module+"."+suffix in v),None)
                if key:
                    e["rate"] += v[key]
                    rate_bindings.append(key)
        if not e["bursts"] and not e["rate"]:
            raise ValueError(f"{e['name']} 的发射模块没有可映射的常量速率或爆发数量")
        offsets = []
        if graph.boolean("InitializeParticle","UsePositionOffset") and "InitializeParticle.Position Offset" in v:
            offsets.append("InitializeParticle.Position Offset")
        if graph.enum("ShapeLocation","Offset Mode")==0 and "ShapeLocation.Offset" in v:
            offsets.append("ShapeLocation.Offset")
        e["position"]=from_ue([sum(v[k][i] for k in offsets) for i in range(3)], 0.01)
        appearance_and_motion(e, info, graph, v)
        sprites.resolve_material(info,owner,graph,e)
        if any(r["OuterIndex"]==owner and class_name(info,r)=="NiagaraMeshRendererProperties" for r in exports):
            e["notes"].append("Niagara 网格渲染器在 Godot 中使用面片预览，几何及顶点动画需重建")
        e["niagara_parameters"]=v
        result.append(e)
        if trace is not None:
            trace[e["name"]] = dict(prefix=prefix.removeprefix("Constants."),state=state_prefix,
                graph=graph,bursts=burst_bindings,rates=rate_bindings,offsets=offsets)
    fx=effect(path,"ue5",result)
    if sprites.textures:
        fx["textures"]=sprites.textures
    return fx


def write_parameters(raw, info, changes):
    out = bytearray(raw)
    seen = set()
    for _, name, fmt, offset in slots(raw, info):
        key = name.removeprefix("Constants.")
        if key in changes:
            value = changes[key]
            args = value if isinstance(value, (list, tuple)) else (value,)
            struct.pack_into("<"+fmt, out, offset, *args)
            seen.add(key)
    if seen != changes.keys():
        raise ValueError("模板缺少所需的 Niagara 模块参数")
    return out


def native_burst(fx,tool=None,*,loaded=None):
    """Change typed, fixed-width values in all copies of the MIT burst's parameter store."""
    if len(fx["emitters"])!=1:
        raise ValueError("原生快速导出需要单个爆发发射器，多发射器请导出 .py 编辑器脚本")
    e=fx["emitters"][0]
    if e["rate"] or len(e["bursts"])!=1 or e["bursts"][0]["count"]>2147483647:
        raise ValueError("原生快速导出需要单次爆发且无连续发射，其他效果请导出 .py")
    raw,info = loaded if loaded is not None else package(SEED,tool)
    if hashlib.sha256(raw).hexdigest()!=SEED_HASH:
        raise ValueError("SimpleBurst 模板与已验证版本不符")
    changes={"Empty.SpawnBurst_Instantaneous.Spawn Count":e["bursts"][0]["count"],
             "Empty.SpawnBurst_Instantaneous.Spawn Time":e["bursts"][0]["time"]+e.get("delay",0),
             "Empty.InitializeParticle.Lifetime":sum(e["lifetime"])/2,
             "Empty.RandomRangeFloat.Minimum":100*e["speed"][0],
             "Empty.RandomRangeFloat.Maximum":100*e["speed"][1],
             "SystemState.Loop Duration":e["duration"]+e.get("delay",0)}
    out=write_parameters(raw,info,changes)
    notes=["原生爆发模板保留自身的循环策略、世界空间、球面速度分布、原点和面片尺寸。"
           "源发射体积、重力、渐变及寿命随机范围需在 Niagara 中复核。"]
    if "min_count" in e["bursts"][0]:
        notes.append("单爆发模板采用数量上限，随机范围需使用含随机数量模块的基底资产")
    if e.get("delay",0) != e.get("repeat_delay",0) and e["loop"]:
        notes.append("模板在每个周期使用相同的爆发延迟")
    return bytes(out),notes


def interpolate(keys, t):
    if t <= keys[0][0]:
        return keys[0][1]
    for (a, x), (b, y) in zip(keys, keys[1:]):
        if t <= b:
            return x + (y-x) * (t-a)/(b-a)
    return keys[-1][1]


def fit_alpha(gradient):
    source = [(k[0], k[4]) for k in gradient] or [(0, 1), (1, 1)]
    fitted = [(0, source[0][1]), (1, source[-1][1])]
    error = 0
    while True:
        error, index = max((abs(v-interpolate(fitted,t)), i) for i,(t,v) in enumerate(source))
        if error <= 1e-6 or len(fitted) == 6:
            break
        fitted.append(source[index])
        fitted.sort()
    # Six 27-byte keys plus 27 LUT samples occupy exactly the original export
    # budget of two keys plus 54 floats. Redundant linear keys preserve the curve.
    if len(fitted) > 2:
        while len(fitted) < 6:
            a,b = max(zip(fitted,fitted[1:]), key=lambda pair: pair[1][0]-pair[0][0])
            fitted.append(((a[0]+b[0])/2,(a[1]+b[1])/2))
            fitted.sort()
    return fitted, error


def native_alpha(out, info, gradient, notes):
    """Rebuild editor RichCurve keys and the compiled float LUT in the pinned fountain."""
    names = info["NameMap"]
    def position(blob, name, kind):
        tag = struct.pack("<iiii",names.index(name),0,names.index(kind),0)
        if blob.count(tag) != 1:
            raise ValueError("喷泉曲线属性布局与模板不符")
        return blob.index(tag)

    fitted, error = fit_alpha(gradient)
    edits = 0
    for export in info["Exports"]:
        if class_name(info,export) != "NiagaraDataInterfaceCurve":
            continue
        data = props(export["Data"])
        # Preserve an unedited authored cubic, including tangents and out-of-range keys.
        original = [float(k["Value"]) for k in data["ShaderLUT"]]
        start, end = float(data["LUTMinTime"]), float(data["LUTMaxTime"])
        authored = [(start + (end-start)*j/(len(original)-1), a) for j,a in enumerate(original)]
        requested = [(k[0],k[4]) for k in gradient] or [(0,1),(1,1)]
        times = {0,1,*(t for t,_ in requested),*(t for t,_ in authored if 0<t<1)}
        if all(abs(interpolate(requested,t)-interpolate(authored,t)) < 1e-6 for t in times):
            continue
        base, size = export["SerialOffset"], export["SerialSize"]
        blob = bytearray(out[base:base+size])
        curve = position(blob,"Curve","StructProperty")
        array = position(blob,"Keys","ArrayProperty")
        lut = position(blob,"ShaderLUT","ArrayProperty")
        count = len(fitted)
        samples = 54 - (count-2)*27//4
        if struct.unpack_from("<i",blob,array+33)[0] != 2 or len(original) != 54:
            raise ValueError("喷泉曲线容量与模板不符")
        for name,value in (("LUTMinTime",0),("LUTMaxTime",1),("LUTInvTimeRange",1),
                           ("LUTNumSamplesMinusOne",samples-1)):
            struct.pack_into("<f",blob,position(blob,name,"FloatProperty")+25,value)
        # Work backwards so offsets before the LUT remain valid.
        struct.pack_into("<i",blob,lut+16,4+4*samples)
        buf = [interpolate(fitted,j/(samples-1)) for j in range(samples)]
        blob[lut+33:lut+37+4*54] = struct.pack("<i"+"f"*samples,samples,*buf)
        delta = (count-2)*27
        for offset in (curve+16,array+16,array+53):
            old = struct.unpack_from("<i",blob,offset)[0]
            struct.pack_into("<i",blob,offset,old+delta)
        struct.pack_into("<i",blob,array+33,count)
        # RCIM_Linear, auto tangents, unweighted, time/value and four zero tangents.
        blob[array+86:array+86+54] = b"".join(struct.pack("<BBB6f",0,0,0,t,a,0,0,0,0) for t,a in fitted)
        if len(blob) != size:
            raise ValueError("曲线写入后包大小异常")
        out[base:base+size] = blob
        edits += 1
    if edits and error > 1e-6:
        notes.append(f"透明度曲线简化为六键，源关键点处最大绝对误差为 {error:.4g}")


def native_continuous(fx, tool=None, *, loaded=None):
    if len(fx["emitters"]) != 1:
        raise ValueError("连续发射模板需要单个发射器，多发射器请导出 .py")
    e = fx["emitters"][0]
    if e["bursts"] or e["rate"] <= 0:
        raise ValueError("连续发射模板需要正发射率且无爆发事件")
    raw,info = loaded if loaded is not None else package(FOUNTAIN,tool)
    if hashlib.sha256(raw).hexdigest() != FOUNTAIN_HASH:
        raise ValueError("FirstNiagaraSystem 模板与已验证版本不符")
    notes = []
    direction, speed, angle = merge_drift(e,notes)
    s = e["shape"]
    radius = s.get("radius",0)
    if s["kind"] == "box":
        radius = math.hypot(*s["half_extents"])
        notes.append("盒状区域转换为外接球")
    rgb = [k[1:4] for k in e["gradient"]]
    scale = rgb[0] if rgb and all(c == rgb[0] for c in rgb) else [1,1,1]
    if rgb and any(c != rgb[0] for c in rgb):
        notes.append("喷泉图保留起始颜色和透明度曲线，随寿命变化的 RGB 需在编辑器中重建")
    changes = {
        "SpawnRate.SpawnRate":e["rate"], "EmitterState.Loop Duration":e["duration"],
        "InitializeParticle.Lifetime Min":e["lifetime"][0], "InitializeParticle.Lifetime Max":e["lifetime"][1],
        "InitializeParticle.Uniform Sprite Size Min":100*e["size"][0],
        "InitializeParticle.Uniform Sprite Size Max":100*e["size"][1],
        "InitializeParticle.Color":e["color"], "ScaleColor.Scale RGB":scale,
        "AddVelocity.Cone Angle":angle, "AddVelocity.Cone Axis":to_ue(normalized(direction)),
        "RandomRangeFloat.Minimum":100*speed[0], "RandomRangeFloat.Maximum":100*speed[1],
        "GravityForce.Gravity":to_ue(e["gravity"],100), "ShapeLocation.Sphere Radius":100*radius,
        "ShapeLocation.Sphere Surface Distribution":int(s["kind"] == "shell")
    }
    out = write_parameters(raw,info,{"Fountain."+key:value for key,value in changes.items()})
    native_alpha(out,info,e["gradient"],notes)
    if any(e["position"]):
        notes.append("位置由 UE 场景中的 NiagaraComponent 放置，资产本身使用原点")
    if not e["loop"] or e["space"] != "world":
        notes.append("喷泉模板使用循环播放及世界坐标模拟")
    if e.get("delay") or e.get("repeat_delay"):
        notes.append("连续模板从启动时开始发射，初始等待和周期间隔需使用兼容基底或编辑器脚本")
    notes.append("原生连续模板保留其质量、阻力和锥内速度分布")
    return bytes(out),notes


def native_asset(fx, output, tool=None, *, material=None):
    if len(fx["emitters"]) != 1:
        source = fx.get("source",{})
        origin = source.get("sha256") if source.get("engine")=="ue5" else source.get("niagara_sha256")
        if origin == LAYERED_HASH and hashlib.sha256(LAYERED.read_bytes()).hexdigest()==origin:
            from .niagara_base import encode
            return encode(LAYERED,fx,output,tool)
        raise ValueError("多发射器单包请选择 --base 指定原系统图，或导出 .py 创建新的 Niagara 图")
    e = fx["emitters"][0]
    continuous = e["rate"] > 0 and not e["bursts"]
    template, encode = (FOUNTAIN,native_continuous) if continuous else (SEED,native_burst)
    tool = decoder(tool)
    raw, info = package(template,tool)
    converted, notes = encode(fx,tool,loaded=(raw,info))
    if material:
        from .ue_sprite_assets import bind_system
        bind_system(info,material)
    elif e.get("sprite"):
        notes.append("单个模板系统沿用默认材质，导出 UE 场景 ZIP 可写出贴图及材质依赖")
    return relocate(converted,info,output,tool), notes

