"""IR v1 uses Godot axes (+X right, +Y up, -Z forward), metres and seconds."""
import hashlib
import math
import re
from .textures import png_bytes


def emitter(name):
    return dict(name=name, duration=1.0, loop=True, space="world", rate=0.0,
                bursts=[], lifetime=[1.0, 1.0], speed=[0.0, 0.0], size=[1.0, 1.0],
                position=[0, 0, 0], direction=[0, 1, 0], spread=0.0, gravity=[0, 0, 0],
                drift=[0, 0, 0], color=[1, 1, 1, 1], gradient=[],
                shape={"kind": "point"}, notes=[])


def effect(path, engine, emitters):
    return {"format": "vfxbridge/1", "name": path.stem,
            "source": {"engine": engine, "file": path.name,
                       "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
            "emitters": emitters}


def label(name):
    return re.sub(r"[^\w-]+", "_", name).strip("_") or "Effect"


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def vector(value, n):
    return isinstance(value, list) and len(value) == n and all(map(number, value))


def validate(fx, *, check_texture_bytes=True):
    if not isinstance(fx, dict) or fx.get("format") != "vfxbridge/1":
        raise ValueError("需要 vfxbridge/1 格式的 JSON")
    if not isinstance(fx.get("name"), str) or not fx["name"].strip():
        raise ValueError("特效名称为空")
    if not isinstance(fx.get("emitters"), list) or not fx["emitters"]:
        raise ValueError("没有可转换的粒子发射器")
    textures=fx.get("textures",{})
    if not isinstance(textures,dict):
        raise ValueError("textures 需要为纹理字典")
    if check_texture_bytes:
        for key,record in textures.items():
            png_bytes(key,record)
    for i, e in enumerate(fx["emitters"]):
        def require(test, field):
            if not test:
                raise ValueError(f"emitters[{i}].{field} 的值无效")
        require(isinstance(e, dict) and isinstance(e.get("name"), str) and e["name"], "name")
        require(type(e.get("loop")) is bool, "loop")
        if "sprite" in e:
            s=e["sprite"]
            require(isinstance(s,dict) and isinstance(s.get("texture"),str) and s["texture"] in textures,"sprite.texture")
            require(all(type(s.get(k))==int and 1<=s[k]<=2147483647 for k in ("columns","rows")),"sprite.grid")
            require(s.get("blend") in ("mix","add","sub","mul") and s.get("clock") in ("seconds","lifetime"),"sprite.blend/clock")
            require(type(s.get("loop"))==bool and all(vector(s.get(k),2) and s[k][0]<=s[k][1] for k in ("speed","offset")),"sprite.animation")
        require(e.get("space") in ("local", "world"), "space")
        for k in ("duration", "rate", "spread"):
            require(number(e.get(k)), k)
        require(e["duration"] > 0 and e["rate"] >= 0 and 0 <= e["spread"] <= 180, "timing/spread")
        for k in ("delay","repeat_delay"):
            require(number(e.get(k,0)) and e.get(k,0) >= 0, k)
        for k in ("speed", "size", "lifetime"):
            v = e.get(k)
            require(vector(v, 2) and 0 <= v[0] <= v[1], k)
        require(e["lifetime"][0] > 0, "lifetime")
        for k in ("gravity", "direction", "position", "drift", "color"):
            require(vector(e.get(k), 4 if k == "color" else 3), k)
        require(math.hypot(*e["direction"]) > 0, "direction")
        require(isinstance(e.get("bursts"), list), "bursts")
        for b in e["bursts"]:
            require(isinstance(b, dict) and number(b.get("time")) and 0 <= b["time"] < e["duration"]
                    and type(b.get("count")) is int and b["count"] >= 1, "bursts")
            require(type(b.get("min_count",b["count"])) is int and 0 <= b.get("min_count",b["count"]) <= b["count"], "bursts.min_count")
        s = e.get("shape")
        require(isinstance(s, dict) and s.get("kind") in ("point", "box", "sphere", "shell"), "shape")
        if s["kind"] == "box":
            require(vector(s.get("half_extents"), 3) and min(s["half_extents"]) >= 0, "half_extents")
        if s["kind"] in ("sphere", "shell"):
            require(number(s.get("radius")) and s["radius"] >= 0, "radius")
        require(isinstance(e.get("gradient"), list), "gradient")
        last = -1
        for key in e["gradient"]:
            require(vector(key, 5) and 0 <= key[0] <= 1 and last < key[0], "gradient")
            last = key[0]
        require(isinstance(e.get("notes"), list) and all(isinstance(n, str) for n in e["notes"]), "notes")
    return fx


def normalized(v):
    length = math.hypot(*v)
    return [x / length for x in v] if length else [0, 1, 0]


def merge_drift(e, notes):
    """Targets with one initial velocity can exactly represent a lone constant drift."""
    v = e["drift"]
    if not any(v):
        return e["direction"], e["speed"], e["spread"]
    length = math.hypot(*v)
    if not any(e["speed"]):
        return normalized(v), [length, length], 0
    notes.append("定向漂移与锥形初速合成为中心速度")
    mean = sum(e["speed"]) / 2
    combined = [a * mean + b for a, b in zip(normalized(e["direction"]), v)]
    return normalized(combined), [math.hypot(*combined)] * 2, e["spread"]

