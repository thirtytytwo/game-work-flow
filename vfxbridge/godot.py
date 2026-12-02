"""Godot 4 text scenes with CPU particles or an embedded ParticleProcessMaterial."""
import math
import re
import json
from pathlib import Path
from .model import effect, emitter, label, merge_drift
from . import textures

TIMELINE = Path(__file__).with_name("particle_timeline.gd")
LAYER = "metadata/vfxbridge_layer"
TIMING = "metadata/vfxbridge_timing"
PERIOD = "metadata/vfxbridge_loop_period_seconds"
CLOCK = "metadata/vfxbridge_atlas_clock"
BLENDS = ("mix","add","sub","mul")


def values(text):
    return [float(v.strip()) for v in text.partition("(")[2].rpartition(")")[0].split(",") if v.strip()]


def sections(text):
    current = None
    lines = iter(text.splitlines())
    for line in lines:
        if line.startswith("[") and line.endswith("]"):
            attrs = dict(re.findall(r'(\w+)="((?:\\.|[^"\\])*)"', line))
            current = (line[1:].split()[0], attrs, {})
            yield current
        elif current and " = " in line:
            k, v = line.split(" = ", 1)
            if v.startswith('"'):
                while not re.search(r'(?<!\\)(?:\\\\)*"$',v[1:]):
                    following = next(lines,None)
                    if following is None:
                        raise ValueError("Godot 字符串没有结束引号")
                    v += "\n" + following
            current[2][k] = v


def extract(path, select=None):
    selected = {select} if isinstance(select,str) else set(select or ())
    matched = set()
    data = list(sections(path.read_text(encoding="utf-8-sig")))
    resources = {a["id"]: (a["type"], p) for t, a, p in data if t == "sub_resource"}
    external = {a["id"]:a["path"] for t,a,_ in data if t=="ext_resource" and a.get("type")=="Texture2D" and "path" in a}
    project = next((p for p in path.resolve().parents if (p/"project.godot").is_file()),path.resolve().parent)
    texture_refs, library = {},{}
    def resource(ref):
        match = re.fullmatch(r'SubResource\("(.+)"\)', ref or "")
        return resources.get(match[1], ("", {})) if match else ("", {})
    emitters, transforms, groups = [], {}, {}
    has_timeline = False
    origin = None
    for tag, a, p in data:
        if tag != "node":
            continue
        node = "/".join(v for v in (a.get("parent", ""), a["name"]) if v not in ("", "."))
        if "parent" not in a:
            node = "."
            origin = p.get("metadata/vfxbridge_niagara_sha256","").strip('"')
            typ, script = resource(p.get("script"))
            body = script.get("script/source",'""')
            has_timeline = typ == "GDScript" and json.loads(body,strict=False).startswith("extends Node3D\n# vfxbridge particle timing v1\n")
        transform = values(p["transform"]) if "transform" in p else []
        pos = transform[9:] if transform else values(p.get("position", "Vector3(0,0,0)"))
        parent_pos, rotated = transforms.get(a.get("parent"), ([0, 0, 0], False))
        rotated |= bool((transform and transform[:9] != [1,0,0,0,1,0,0,0,1]) or "rotation" in p or "scale" in p)
        pos = [x + y for x, y in zip(parent_pos, pos)]
        transforms[node] = (pos, rotated)
        kind = a.get("type")
        layer = json.loads(p[LAYER]) if LAYER in p else None
        if layer is not None and not (isinstance(layer,list) and len(layer)==2 and
                                      type(layer[0])==int and isinstance(layer[1],str)):
            raise ValueError("Godot 粒子层标识无效")
        name = layer[1] if layer else node if node != "." else a["name"]
        if kind not in ("CPUParticles3D", "GPUParticles3D") or selected and node not in selected and name not in selected:
            continue
        matched.update((name,node))
        e = emitter(name)
        notes = e["notes"]
        if rotated:
            notes.append("节点或父节点含旋转或缩放，位置按平移合并")
        cpu = kind == "CPUParticles3D"
        material_type, m = resource(p.get("process_material"))
        if cpu:
            m = p
        elif material_type != "ParticleProcessMaterial":
            notes.append("外部或自定义粒子处理材质需要在目标工程重建")
        e["position"] = pos
        life = float(p.get("lifetime", 1))
        randomness = float((p if cpu else m).get("lifetime_randomness", 0))
        e.update(duration=life, lifetime=[max(0.00001, life*(1-randomness)), life],
                 space="local" if p.get("local_coords") == "true" else "world",
                 loop=p.get("one_shot") != "true")
        count = int(p.get("amount", 8)) * float(p.get("amount_ratio", 1))
        explosive = float(p.get("explosiveness", 0))
        scheduled = has_timeline and TIMING in p
        if p.get("emitting") == "false" and not scheduled:
            notes.append("源发射器初始关闭，导出为可独立播放的发射器")
        if explosive == 1 and count:
            e["bursts"] = [{"time": 0, "count": max(1, round(count))}]
            if count != round(count):
                notes.append("爆发的期望粒子数按整数取整")
        else:
            e["rate"] = count/life
            if 0 < explosive < 1:
                notes.append("周期内集中发射近似为平均速率")
        if PERIOD in p:
            e["duration"] = float(p[PERIOD])
        if scheduled:
            delay,duration,gap,loop,when,minimum = values(p[TIMING])
            e.update(duration=duration,loop=bool(loop))
            if delay:
                e["delay"] = delay
            if gap:
                e["repeat_delay"] = gap
            if e["bursts"]:
                e["bursts"][0]["time"] = when
                if minimum >= 0:
                    e["bursts"][0]["min_count"] = int(minimum)
        def pair(key, default):
            return [float(m.get(key + suffix, default)) for suffix in ("_min", "_max")]
        e["speed"] = pair("initial_velocity", 0)
        e["direction"] = values(m.get("direction", "Vector3(1,0,0)"))
        e["spread"] = float(m.get("spread", 45))
        e["gravity"] = values(m.get("gravity", "Vector3(0,-9.8,0)"))
        e["color"] = values(m.get("color", "Color(1,1,1,1)"))
        shape = int(m.get("emission_shape", 0))
        if shape == 3:
            e["shape"] = dict(kind="box", half_extents=values(m.get("emission_box_extents", "Vector3(1,1,1)")))
        elif shape in (1, 2):
            e["shape"] = dict(kind="sphere" if shape == 1 else "shell", radius=float(m.get("emission_sphere_radius",1)))
        elif shape:
            notes.append(f"发射形状 {shape} 近似为点")
        mesh_type, mesh = resource(p.get("mesh" if cpu else "draw_pass_1"))
        mesh_size = values(mesh.get("size", "Vector2(1,1)"))
        e["size"] = [v * mesh_size[0] for v in pair("scale_amount" if cpu else "scale", 1)]
        if mesh_type != "QuadMesh" or len(set(mesh_size)) > 1:
            notes.append(f"{mesh_type or '默认网格'} 近似为正方形面片")
        _, mat = resource(p.get("material_override") or mesh.get("material"))
        if "albedo_color" in mat:
            e["color"] = [v*c for v,c in zip(e["color"], values(mat["albedo_color"]))]
        tex=mat.get("albedo_texture")
        if tex:
            try:
                if tex not in texture_refs:
                    texture_type,tp=resource(tex)
                    if texture_type=="PortableCompressedTexture2D":
                        png=textures.from_godot(tp.get("_data",""))
                    else:
                        ext=re.fullmatch(r'ExtResource\("(.+)"\)',tex)
                        uri=external.get(ext[1],"") if ext else ""
                        if not uri.startswith("res://") or not uri.lower().endswith(".png"):
                            raise ValueError("纹理为程序生成或其他图像格式")
                        file=(project/uri[6:]).resolve()
                        if not file.is_relative_to(project):
                            raise ValueError("纹理引用超出 Godot 工程")
                        png=file.read_bytes()
                    texture_refs[tex]=textures.register(library,png)
                clock=p.get(CLOCK,'"lifetime"').strip('"')
                speed=pair("anim_speed",0)
                blend=int(mat.get("blend_mode",0))
                if not 0<=blend<len(BLENDS):
                    raise ValueError("尚未映射该材质混合方式")
                e["sprite"]={"texture":texture_refs[tex],"columns":int(mat.get("particles_anim_h_frames",1)),
                    "rows":int(mat.get("particles_anim_v_frames",1)),"blend":BLENDS[blend],"clock":clock,
                    "speed":[x/life for x in speed] if clock=="seconds" else speed,"offset":pair("anim_offset",0),
                    "loop":mat.get("particles_anim_loop","false")=="true"}
            except (ValueError,OSError) as exc:
                notes.append(f"面片贴图需复核：{exc}")
        if mat.get("shader"):
            notes.append("自定义材质着色器需在目标工程重建")
        grad_type, grad = resource(m.get("color_ramp"))
        if grad_type == "GradientTexture1D":
            grad_type, grad = resource(grad.get("gradient"))
        if grad_type == "Gradient" and "colors" in grad:
            colors = values(grad["colors"])
            offsets = values(grad.get("offsets", "PackedFloat32Array(0,1)"))
            e["gradient"] = [[t, *colors[i*4:i*4+4]] for i,t in enumerate(offsets)]
            if grad.get("interpolation_mode","0") != "0":
                notes.append("颜色渐变使用线性插值")
        common = set("amount amount_ratio lifetime lifetime_randomness local_coords one_shot explosiveness emitting transform position mesh process_material draw_pass_1 visibility_aabb fixed_fps interpolate".split())
        mapped = set("direction spread gravity color emission_shape emission_box_extents emission_sphere_radius color_ramp initial_velocity_min initial_velocity_max scale_amount_min scale_amount_max scale_min scale_max".split())
        extras = (p.keys() | m.keys()) - common - mapped - {PERIOD,LAYER,TIMING,CLOCK,
                    "anim_speed_min","anim_speed_max","anim_offset_min","anim_offset_max"}
        if extras:
            notes.append("需复核的 Godot 属性 " + ", ".join(sorted(extras)))
        prior = groups.get(tuple(layer)) if layer else None
        if prior and all(prior.get(k)==e.get(k) for k in e if k not in ("notes","bursts","rate")):
            prior["bursts"].extend(e["bursts"])
            prior["rate"] += e["rate"]
            prior["notes"] = list(dict.fromkeys(prior["notes"]+notes))
        else:
            emitters.append(e)
            if layer:
                groups[tuple(layer)] = e
    fx = effect(path, "godot", emitters)
    if library:
        fx["textures"]=library
    if origin and re.fullmatch(r"[a-f0-9]{64}",origin):
        fx["source"]["niagara_sha256"] = origin
    if selected - matched:
        raise ValueError("没有找到指定发射器：" + ", ".join(sorted(selected-matched)))
    if len(selected)==1:
        fx["name"] = next(iter(selected)).replace("/", "_")
    return fx


def render(fx):
    def fmt(x):
        return format(x, ".10g")
    def vec(name, items):
        return name + "(" + ", ".join(map(fmt, items)) + ")"
    resources = ['[sub_resource type="StandardMaterial3D" id="Mat"]',
                 "shading_mode = 0", "transparency = 1", "vertex_color_use_as_albedo = true",
                 "billboard_mode = 3", "billboard_keep_scale = true", "",
                 '[sub_resource type="QuadMesh" id="Quad"]', 'material = SubResource("Mat")', ""]
    texture_ids={}
    nodes = [f'[node name="{label(fx["name"])}" type="Node3D"]', ""]
    source = fx.get("source",{})
    origin = source.get("sha256") if source.get("engine")=="ue5" else source.get("niagara_sha256")
    if origin and re.fullmatch(r"[a-f0-9]{64}",origin):
        nodes.insert(1,f'metadata/vfxbridge_niagara_sha256 = "{origin}"')
    warnings = []
    timeline = False
    for i, e in enumerate(fx["emitters"]):
        notes = []
        direction, speed, spread = merge_drift(e, notes)
        sprite=e.get("sprite")
        quad="Quad"
        if sprite:
            key=sprite["texture"]
            if key not in texture_ids:
                texture_ids[key]=f"T{len(texture_ids)}"
                resources += [f'[sub_resource type="PortableCompressedTexture2D" id="{texture_ids[key]}"]',
                              "keep_compressed_buffer = true","_data = "+textures.godot_data(key,fx["textures"][key]),""]
            quad=f"Quad{i}"
            resources += [f'[sub_resource type="StandardMaterial3D" id="Sprite{i}"]',
                          "shading_mode = 0","transparency = 1","vertex_color_use_as_albedo = true",
                          "billboard_mode = 3","billboard_keep_scale = true",f'blend_mode = {BLENDS.index(sprite["blend"])}',
                          f'albedo_texture = SubResource("{texture_ids[key]}")',
                          f'particles_anim_h_frames = {sprite["columns"]}',f'particles_anim_v_frames = {sprite["rows"]}',
                          f'particles_anim_loop = {str(sprite["loop"]).lower()}',"",
                          f'[sub_resource type="QuadMesh" id="{quad}"]',f'material = SubResource("Sprite{i}")',""]
            if sprite["clock"]=="seconds" and e["lifetime"][0]!=e["lifetime"][1]:
                notes.append("图集秒速按最大寿命换算，随机寿命会改变每粒的播放速度")
        gradient = e["gradient"]
        if gradient:
            resources += [f'[sub_resource type="Gradient" id="G{i}"]',
                          "offsets = " + vec("PackedFloat32Array",[k[0] for k in gradient]),
                          "colors = " + vec("PackedColorArray",[c for k in gradient for c in k[1:]]), ""]
        life = e["lifetime"][1]
        streams = []
        if e["rate"] > 0:
            demand = e["rate"] * life
            fractional = not math.isclose(demand, round(demand), rel_tol=1e-7)
            amount = max(1, math.ceil(demand) if fractional else round(demand))
            streams.append((amount, None, demand/amount if fractional else None))
            if not fractional and not math.isclose(amount/life, e["rate"],rel_tol=1e-7):
                notes.append("连续速率按整数粒子容量取整")
        streams += [(b["count"], b, None) for b in e["bursts"]]
        if not streams:
            streams.append((0, None, None))
        for j,(count,event,ratio) in enumerate(streams):
            burst = event is not None
            when = event["time"] if event else 0
            minimum = event.get("min_count",-1) if event else -1
            delay, gap = e.get("delay",0), e.get("repeat_delay",0)
            scheduled = count and (delay or gap or when or minimum >= 0 or
                        (e["loop"] if burst else not e["loop"]) and e["duration"] != life)
            timeline |= bool(scheduled)
            gpu = ratio is not None
            particle_type = "GPUParticles3D" if gpu else "CPUParticles3D"
            nodes += [f'[node name="{label(e["name"])}_{i}_{j}" type="{particle_type}" parent="."]',
                      "position = " + vec("Vector3",e["position"]),
                      f"amount = {max(1,count)}", f"emitting = {str(count > 0 and not scheduled).lower()}",
                      f"one_shot = {str(not e['loop']).lower()}", f"lifetime = {fmt(life)}",
                      f"explosiveness = {int(burst)}", f"local_coords = {str(e['space']=='local').lower()}"]
            nodes.append(f"{LAYER} = "+json.dumps([i,e["name"]],ensure_ascii=False))
            if sprite and sprite["clock"]=="seconds":
                nodes.append(f'{CLOCK} = "seconds"')
            if scheduled:
                nodes.append(f"{TIMING} = "+vec("PackedFloat64Array",[delay,e["duration"],gap,int(e["loop"]),when,minimum]))
            elif e["duration"] != life:
                nodes.append(f"{PERIOD} = {fmt(e['duration'])}")
            if gpu:
                nodes += [f"amount_ratio = {fmt(ratio)}", f'draw_pass_1 = SubResource("{quad}")',
                          f'process_material = SubResource("Process{i}")']
                if gradient:
                    resources += [f'[sub_resource type="GradientTexture1D" id="Ramp{i}"]',
                                  f'gradient = SubResource("G{i}")', ""]
                resources.append(f'[sub_resource type="ParticleProcessMaterial" id="Process{i}"]')
                properties = resources
            else:
                nodes.append(f'mesh = SubResource("{quad}")')
                properties = nodes
            properties += [f"lifetime_randomness = {fmt(1-e['lifetime'][0]/life)}",
                           "direction = " + vec("Vector3",direction), f"spread = {fmt(spread)}",
                           "gravity = " + vec("Vector3",e["gravity"]), "color = " + vec("Color",e["color"])]
            for key, v in (("initial_velocity",speed),("scale" if gpu else "scale_amount",e["size"])):
                properties += [f"{key}_min = {fmt(v[0])}", f"{key}_max = {fmt(v[1])}"]
            if sprite:
                factor=life if sprite["clock"]=="seconds" else 1
                for j,suffix in enumerate(("min","max")):
                    properties += [f'anim_speed_{suffix} = {fmt(factor*sprite["speed"][j])}',
                                   f'anim_offset_{suffix} = {fmt(sprite["offset"][j])}']
            s = e["shape"]
            if s["kind"] == "box":
                properties += ["emission_shape = 3","emission_box_extents = " + vec("Vector3",s["half_extents"])]
            if s["kind"] in ("sphere", "shell"):
                properties += [f"emission_shape = {1 if s['kind']=='sphere' else 2}", f"emission_sphere_radius = {fmt(s['radius'])}"]
            if gradient:
                properties.append(f'color_ramp = SubResource("{"Ramp" if gpu else "G"}{i}")')
            if gpu:
                resources.append("")
            nodes.append("")
        warnings.extend(f"{e['name']} · {note}" for note in notes)
    if timeline:
        resources += ['[sub_resource type="GDScript" id="Timeline"]',
                      'script/source = '+json.dumps(TIMELINE.read_text(encoding="utf-8")),""]
        nodes.insert(1,'script = SubResource("Timeline")')
    return "\n".join(["[gd_scene format=3]", "", *resources, *nodes]), warnings

