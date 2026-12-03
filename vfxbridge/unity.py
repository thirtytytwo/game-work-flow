"""Import Unity's text-serialized, embedded Shuriken ParticleSystem components."""
from functools import lru_cache
import math
import re

from .model import effect, emitter, normalized
from . import textures


HEADER = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?\s*$", re.M)


def documents(path, kinds=None):
    if kinds is None:
        kinds = {"1", "4", "198", "199", "224", "1001"}
    try:
        import yaml
    except ImportError as exc:
        raise ValueError("Unity 文本导入需要 PyYAML，请安装 requirements-studio.txt") from exc
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("请在 Unity 中以 Force Text 保存预制体或场景") from exc
    headers = list(HEADER.finditer(text))
    if not headers:
        raise ValueError("需要 Unity 文本格式的 .prefab 或 .unity，请以 Force Text 保存")
    records = {}
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for i, match in enumerate(headers):
        kind, file_id, stripped = match.groups()
        if stripped or kind not in kinds:
            continue
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        try:
            obj = yaml.load(text[match.end():end], Loader=loader)
            records[int(file_id)] = next(iter(obj.items()))
        except (yaml.YAMLError, AttributeError, StopIteration) as exc:
            raise ValueError(f"Unity 对象 {file_id} 的 YAML 无效") from exc
    return records


def xyz(d, default=0):
    return [float(d.get(k, default)) for k in "xyz"]


def ref(record, field):
    return record.get(field, {}).get("fileID", 0)


def curve(value, default, notes, label):
    if not isinstance(value, dict):
        n = float(default if value is None else value)
        return [n, n]
    hi = float(value.get("scalar", default))
    lo = float(value.get("minScalar", hi))
    mode = value.get("minMaxState", 0)
    if mode == 0:
        return [hi, hi]
    if mode == 3:
        return sorted([lo, hi])
    samples = []
    for key in (["maxCurve", "minCurve"] if mode == 2 else ["maxCurve"]):
        samples.extend(float(p["value"]) * hi for p in value.get(key, {}).get("m_Curve", []))
    notes.append(f"{label}的动画曲线按键值范围近似")
    return [min(samples), max(samples)] if samples else sorted([lo, hi])


def rgba(record):
    if isinstance(record, dict) and "rgba" in record:
        n = int(record["rgba"])
        return [((n >> shift) & 255) / 255 for shift in (0, 8, 16, 24)]
    return [float(record.get(k, 1)) for k in "rgba"]


def gradient(record):
    def keys(prefix, count_key):
        return sorted((record.get(prefix + str(i), 0) / 65535, rgba(record[f"key{i}"]))
                      for i in range(min(int(record.get(count_key, 0)), 8)))
    rgb = keys("ctime", "m_NumColorKeys")
    alpha = keys("atime", "m_NumAlphaKeys")
    def at(points, t, channel):
        if not points:
            return 1
        if t <= points[0][0]:
            return points[0][1][channel]
        for (a, left), (b, right) in zip(points, points[1:]):
            if a < t <= b:
                return left[channel] + (right[channel] - left[channel]) * (t-a)/(b-a)
        return points[-1][1][channel]
    return [[t, *(at(rgb if i < 3 else alpha, t, i) for i in range(4))]
            for t in sorted({t for t, _ in rgb + alpha})]


def combine(a, b):
    """Hamilton product, with Unity (x, y, z, w) quaternion storage."""
    x, y, z, w = a
    i, j, k, s = b
    return (w*i+x*s+y*k-z*j, w*j-x*k+y*s+z*i, w*k+x*j-y*i+z*s, w*s-x*i-y*j-z*k)


def rotate(q, v):
    return combine(combine(q, (*v, 0)), (-q[0], -q[1], -q[2], q[3]))[:3]


def bridge_axes(v):
    return [v[0], v[1], -v[2]]


def bursts(module, duration, notes):
    events = []
    for event in module.get("m_Bursts") or []:
        count = curve(event.get("countCurve"), event.get("maxCount", 1), notes, "爆发数量")
        if "countCurve" not in event:
            count[0] = event.get("minCount", count[1])
        lo, hi = (max(0, round(x)) for x in count)
        if hi < 1 or event.get("probability", 1) <= 0:
            continue
        if event.get("probability", 1) < 1:
            notes.append("概率爆发在预览中按每次触发处理")
        t = float(event.get("time", 0))
        step = float(event.get("repeatInterval", 0))
        cycles = int(event.get("cycleCount", 1))
        repeats = min(cycles or 10001, max(0, math.ceil((duration-t)/step))) if step > 0 else 1
        if repeats > 10000:
            raise ValueError("单层爆发时间表超过 10000 个事件")
        for i in range(repeats):
            when = t + step*i
            if 0 <= when < duration:
                events.append(dict(time=when, count=hi, **({"min_count": lo} if lo != hi else {})))
    return events


class MaterialLibrary:
    """Resolve GUIDs inside the source Assets directory, indexing each extension once."""
    def __init__(self,path):
        self.assets = next((d for d in path.resolve().parents if d.name.casefold()=="assets"), None)
        self.parent = path.resolve().parent
        self.indices = {}
        self.images = {}
        self.library = {}

    def resolve(self,guid,ext):
        if not guid or guid.startswith("0000000000000000"):
            raise ValueError("内置或空资源引用")
        if ext not in self.indices:
            index = {}
            files = self.assets.rglob("*"+ext+".meta") if self.assets else self.parent.glob("*"+ext+".meta")
            for meta in files:
                with meta.open("rb") as stream:
                    match = re.search(rb"(?m)^guid:\s*([0-9a-fA-F]{32})",stream.read(2048))
                if match:
                    index[match[1].decode().lower()] = meta.with_suffix("")
            self.indices[ext] = index
        if guid.lower() not in self.indices[ext]:
            raise ValueError(f"在源工程中找不到 {ext} 资源 {guid}")
        return self.indices[ext][guid.lower()]

    def bind(self,e,refs,uv):
        ref = next((r for r in refs if r.get("fileID")), None)
        if ref is None:
            return
        mat = self.resolve(str(ref.get("guid","")), ".mat")
        obj = next((p for k,p in documents(mat,{"21"}).values() if k=="Material"),None)
        if obj is None:
            raise ValueError("需要文本序列化材质")
        props = obj.get("m_SavedProperties",{})
        env = {k:v for item in props.get("m_TexEnvs",[]) for k,v in item.items()}
        tex = next((env[k]["m_Texture"] for k in ("_BaseMap","_MainTex","_BaseColorMap")
                    if k in env and env[k].get("m_Texture",{}).get("guid")),None)
        if not tex:
            raise ValueError("材质没有可映射的主贴图")
        path = self.resolve(str(tex["guid"]),".png")
        if path not in self.images:
            self.images[path] = textures.register(self.library,path.read_bytes())
        colors = {k:v for item in props.get("m_Colors",[]) for k,v in item.items()}
        material_color = colors.get("_BaseColor",colors.get("_Color",{}))
        e["color"] = [a*b for a,b in zip(e["color"],rgba(material_color))]
        floats = {k:v for item in props.get("m_Floats",[]) for k,v in item.items()}
        blend = "add" if floats.get("_DstBlend") == 1 else "mix"
        s = dict(texture=self.images[path],columns=1,rows=1,blend=blend,clock="lifetime",
                 speed=[0,0],offset=[0,0],loop=False)
        e["sprite"] = s
        e["notes"].append("材质预览使用主 PNG 与颜色，自定义着色器需复核")
        if not uv.get("enabled"):
            return
        if uv.get("mode",0) or uv.get("animationType",0):
            e["notes"].append("独立 Sprite 或单行帧序列需复核")
            return
        s.update(columns=max(1,int(uv.get("tilesX",1))),rows=max(1,int(uv.get("tilesY",1))))
        speed = float(uv.get("cycles",1))
        if uv.get("timeMode")==2:
            s["clock"] = "seconds"
            speed = float(uv.get("fps",30))/(s["columns"]*s["rows"])
        s.update(speed=[speed,speed],loop=speed>1 or s["clock"]=="seconds",
                 offset=curve(uv.get("startFrame"),0,e["notes"],"起始帧"))
        e["notes"].append("图集按整张顺序线性播放，逐帧曲线与行序需复核")


def extract(path):
    objects = documents(path)
    by_go = {ref(p, "m_GameObject"): i for i, (kind, p) in objects.items()
             if kind in ("Transform", "RectTransform")}
    identity = (0, 0, 0, 1)
    @lru_cache(None)
    def transform(index):
        if not index:
            return "", [0, 0, 0], identity, [1, 1, 1]
        p = objects[index][1]
        parent, pos, rotation, scale = transform(ref(p, "m_Father"))
        name = str(objects[ref(p, "m_GameObject")][1].get("m_Name", "ParticleSystem"))
        q = p.get("m_LocalRotation", {})
        local = xyz(p.get("m_LocalPosition", {}))
        offset = rotate(rotation, [v*s for v, s in zip(local, scale)])
        return ("/".join(filter(None, (parent, name))), [a+b for a,b in zip(pos, offset)],
                combine(rotation, (*xyz(q), float(q.get("w", 1)))),
                [a*b for a,b in zip(scale, xyz(p.get("m_LocalScale", {}), 1))])
    result = []
    nested = any(kind == "PrefabInstance" for kind, _ in objects.values())
    renderers = {ref(p, "m_GameObject"): p for kind, p in objects.values() if kind == "ParticleSystemRenderer"}
    materials = MaterialLibrary(path)
    for kind, p in objects.values():
        if kind != "ParticleSystem":
            continue
        go = ref(p, "m_GameObject")
        name, pos, rotation, scale = transform(by_go.get(go, 0))
        e = emitter(name or f"ParticleSystem {go}")
        notes = e["notes"]
        def pair(module, field, default):
            return curve(module.get(field), default, notes, field)
        def mean(module, field, default):
            lo, hi = pair(module, field, default)
            if lo != hi:
                notes.append(f"{field} 取范围的均值")
            return (lo+hi)/2
        main = p.get("InitialModule", {})
        e.update(duration=float(p.get("lengthInSec", 5)), loop=bool(p.get("looping", 1)),
                 lifetime=pair(main, "startLifetime", 5), speed=pair(main, "startSpeed", 5),
                 size=pair(main, "startSize", 1), position=bridge_axes(pos),
                 space="world" if p.get("moveWithTransform", 0) == 1 else "local")
        e["direction"] = normalized(bridge_axes(rotate(rotation, [0, 0, 1])))
        if e["speed"][0] < 0:
            if e["speed"][1] <= 0:
                e["direction"] = [-x for x in e["direction"]]
            e["speed"] = sorted(abs(v) for v in e["speed"])
            notes.append("带符号的初速范围按单一方向处理")
        delay = mean(p, "startDelay", 0)
        if delay > 0:
            e["delay"] = delay
        gravity = mean(main, "gravityModifier", 0)
        e["gravity"] = [0, -9.81 * gravity, 0]
        if gravity:
            notes.append("重力基准采用 (0, -9.81, 0) m/s²")
        start = main.get("startColor", {})
        e["color"] = rgba(start.get("maxColor", {}))
        if start.get("minMaxState", 0):
            notes.append("随机起始色或起始渐变按单色近似")
        colors = p.get("ColorModule", {})
        if colors.get("enabled"):
            value = colors.get("gradient", {})
            if value.get("minMaxState", 1) == 0:
                e["gradient"] = [[0, *rgba(value.get("maxColor", {}))]]
            else:
                e["gradient"] = gradient(value.get("maxGradient", {}))
                if value.get("minMaxState", 1) != 1 or value.get("maxGradient", {}).get("m_Mode"):
                    notes.append("寿命颜色按单条线性渐变处理")
        emission = p.get("EmissionModule", {})
        if emission.get("enabled", 1):
            e["rate"] = max(0, mean(emission, "rateOverTime", 10))
            e["bursts"] = bursts(emission, e["duration"], notes)
            if any(pair(emission, "rateOverDistance", 0)):
                notes.append("按移动距离发射需要在 Unity 中播放")
        shape = p.get("ShapeModule", {})
        if shape.get("enabled"):
            typ = shape.get("type", 4)
            radius = shape.get("radius", 1)
            radius = radius.get("value", 1) if isinstance(radius, dict) else radius
            offset = rotate(rotation, [a*b for a,b in zip(scale, xyz(shape.get("m_Position", {})))])
            e["position"] = bridge_axes([a+b for a,b in zip(pos, offset)])
            if typ in (0, 1, 2, 3):
                shell = typ in (1, 3) or shape.get("radiusThickness", 1) == 0
                e["shape"] = {"kind": "shell" if shell else "sphere", "radius": radius}
                e["spread"] = 180 if typ in (0, 1) else 90
                notes.append("球面初速与出生位置分别采样")
            elif typ in (5, 15, 16):
                e["shape"] = {"kind":"box", "half_extents":[abs(v)/2 for v in xyz(shape.get("m_Scale", {}), 1)]}
                if typ != 5:
                    notes.append("盒状边缘按盒体采样")
            elif typ in (4, 7, 8, 9):
                e["spread"] = float(shape.get("angle", 25))
                if radius or typ != 4:
                    notes.append("圆锥起始截面近似为点，保留速度锥角")
            else:
                notes.append(f"Unity 发射形状 {typ} 近似为点")
            if any(xyz(shape.get("m_Rotation", {}))):
                notes.append("形状模块的附加旋转需复核")
        if scale != [1, 1, 1] or main.get("startSize3D"):
            notes.append("非单位变换缩放与独立三轴粒径需复核")
        mapped = {"InitialModule", "EmissionModule", "ShapeModule", "ColorModule"}
        if refs := renderers.get(go, {}).get("m_Materials"):
            try:
                materials.bind(e,refs,p.get("UVModule",{}))
                if "sprite" in e:
                    mapped.add("UVModule")
            except (ValueError, KeyError, OSError) as exc:
                notes.append(f"Unity 材质使用预览粒子：{exc}")
        extra = [k for k,v in p.items() if k.endswith("Module") and k not in mapped and v.get("enabled")]
        if extra:
            notes.append("待复核的 Unity 模块 " + ", ".join(extra))
        if nested:
            notes.append("场景含外部预制体实例；仅提取文件内完整序列化的粒子层")
        if p.get("prewarm") or p.get("simulationSpeed", 1) != 1:
            notes.append("预热与系统播放倍率需在 Unity 中复核")
        result.append(e)
    if not result:
        raise ValueError("文件中没有内嵌 Shuriken ParticleSystem。外部实例请打开源预制体；嵌套预制体可在副本中解包后保存。")
    fx = effect(path, "unity", result)
    if materials.library:
        fx["textures"] = materials.library
    return fx
