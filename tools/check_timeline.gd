extends SceneTree

var ticks := 0
var launches: Array = []

func _initialize() -> void:
	call_deferred("check")

func check() -> void:
	seed(48112)
	var args := OS.get_cmdline_user_args()
	var packed := load(args[0]) as PackedScene
	if not packed:
		quit(2)
		return
	var scene := packed.instantiate()
	var saved := PackedScene.new()
	if saved.pack(scene) != OK or ResourceSaver.save(saved,args[1]) != OK:
		quit(3)
		return
	root.add_child(scene)
	scene.child_entered_tree.connect(on_launch)
	var initial := {}
	for child in scene.get_children():
		var layer: Array = child.get_meta("vfxbridge_layer")
		initial[layer[1]] = child.get("emitting")
	for frame in range(149):
		ticks = frame
		await process_frame
	print("VFX_TIMELINE ", JSON.stringify({"initial":initial,"launches":launches}))
	quit()

func on_launch(node: Node) -> void:
	var layer: Array = node.get_meta("vfxbridge_layer")
	var p: Vector3 = node.get("position")
	launches.append({"layer":layer[1],"at":ticks/60.0,"count":node.get("amount"),
		"position":[p.x,p.y,p.z]})
