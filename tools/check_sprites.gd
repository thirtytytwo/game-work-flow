extends SceneTree

func _initialize() -> void:
	call_deferred("verify")

func verify() -> void:
	var args := OS.get_cmdline_user_args()
	var scene := (load(args[0]) as PackedScene).instantiate()
	var camera := Camera3D.new()
	camera.position = Vector3(0, 0.5, 15)
	root.add_child(camera)
	camera.current = true
	root.add_child(scene)
	var result := {}
	for node in scene.get_children():
		var label: String = node.get_meta("vfxbridge_layer")[1]
		if label not in ["Explosion", "Smoke"]:
			continue
		var mat: StandardMaterial3D = node.mesh.material
		var tex := mat.albedo_texture
		if not tex:
			quit(2)
			return
		var img := tex.get_image()
		if img == null or img.is_empty():
			quit(3)
			return
		img.convert(Image.FORMAT_RGBA8)
		var digest := HashingContext.new()
		digest.start(HashingContext.HASH_SHA256)
		digest.update(img.get_data())
		result[label] = {"rgba_sha256":digest.finish().hex_encode(),
			"grid":[mat.particles_anim_h_frames, mat.particles_anim_v_frames],
			"dimensions":[img.get_width(), img.get_height()], "blend":mat.blend_mode, "samples":[]}
	var first: Image
	for tick in range(115):
		await RenderingServer.frame_post_draw
		if tick not in [74, 94]:
			continue
		var shot := root.get_texture().get_image()
		if shot.save_png("res://atlas-preview_%d.png" % tick) != OK:
			quit(4)
			return
		if tick == 74:
			first = shot
		elif first.get_data() == shot.get_data():
			quit(5)
			return
		for live in scene.get_children():
			if not live is CPUParticles3D or live.has_meta("vfxbridge_timing"):
				continue
			var layer: String = live.get_meta("vfxbridge_layer")[1]
			if layer not in result:
				continue
			var buf := RenderingServer.multimesh_get_buffer(live.get_base())
			# Transform3D (12), color (4), particle CUSTOM (4). CUSTOM.z drives the UV cell.
			if buf.size() < 20:
				quit(6)
				return
			var phase: float = buf[18]
			var grid: Array = result[layer].grid
			result[layer].samples.append({"tick":tick, "phase":phase,"cell":floori(phase * grid[0] * grid[1])})
	print("VFX_SPRITES ",JSON.stringify(result))
	quit()
