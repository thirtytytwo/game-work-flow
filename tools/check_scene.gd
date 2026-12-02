extends SceneTree

# Probe a native PackedScene through the engine API. Args: scene path, node path or ".".
func _initialize() -> void:
    call_deferred("check")

func check() -> void:
    var args := OS.get_cmdline_user_args()
    var packed := load(args[0]) as PackedScene
    if packed == null:
        quit(2)
        return
    var scene := packed.instantiate()
    root.add_child(scene)
    await process_frame
    await process_frame
    if args[1] == "*":
        var manifest := {}
        var nodes := scene.find_children("*", "CPUParticles3D", true, false)
        nodes.append_array(scene.find_children("*", "GPUParticles3D", true, false))
        for item in nodes:
            var label := str(scene.get_path_to(item))
            if item.has_meta("vfxbridge_layer"):
                label = item.get_meta("vfxbridge_layer")[1]
            var pos: Vector3 = item.get("global_position")
            var ratio: float = item.get("amount_ratio") if item is GPUParticles3D else 1.0
            var amount: float = item.get("amount") * ratio
            var burst := float(item.get("explosiveness")) == 1.0
            manifest[label] = {"position":[pos.x,pos.y,pos.z],
                "burst":roundi(amount) if burst else 0, "mean_rate":0.0 if burst else amount/float(item.get("lifetime"))}
        print("VFX_PROBE ", JSON.stringify(manifest))
        quit()
        return
    var particle: Node
    if args[1] == ".":
        var candidates := scene.find_children("*", "CPUParticles3D", true, false)
        candidates.append_array(scene.find_children("*", "GPUParticles3D", true, false))
        if not candidates.is_empty():
            particle = candidates[0]
    else:
        particle = scene.get_node(args[1])
    var gpu := particle is GPUParticles3D
    if not gpu and not particle is CPUParticles3D:
        quit(3)
        return
    var process: Object = particle.get("process_material") if gpu else particle
    var mesh: Mesh = particle.get("draw_pass_1") if gpu else particle.get("mesh")
    if not process or not mesh:
        quit(3)
        return
    var ratio: float = particle.get("amount_ratio") if gpu else 1.0
    var life: float = particle.get("lifetime")
    var ramp: Gradient
    if gpu:
        var tex := process.get("color_ramp") as GradientTexture1D
        ramp = tex.gradient if tex else null
    else:
        ramp = process.get("color_ramp") as Gradient
    var gravity: Vector3 = process.get("gravity")
    var direction: Vector3 = process.get("direction")
    var color: Color = process.get("color")
    print("VFX_PROBE ", JSON.stringify({
        "engine": Engine.get_version_info()["string"],
        "class": particle.get_class(), "amount": particle.get("amount"), "capacity_ratio": ratio,
        "mean_rate": particle.get("amount") * ratio / life if particle.get("explosiveness") == 0 else 0,
        "lifetime": life, "lifetime_min": life*(1.0-float(process.get("lifetime_randomness"))),
        "speed_min": process.get("initial_velocity_min"), "speed_max": process.get("initial_velocity_max"),
        "size_min": process.get("scale_min" if gpu else "scale_amount_min"),
        "size_max": process.get("scale_max" if gpu else "scale_amount_max"),
        "explosiveness": particle.get("explosiveness"), "spread": process.get("spread"),
        "gravity": [gravity.x,gravity.y,gravity.z], "direction": [direction.x,direction.y,direction.z],
        "color": [color.r,color.g,color.b,color.a], "alpha": [ramp.sample(0).a,ramp.sample(0.5).a,ramp.sample(1).a] if ramp else [],
        "emitting": particle.get("emitting"), "mesh_class": mesh.get_class()
    }))
    quit()

