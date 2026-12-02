extends Node3D
# vfxbridge particle timing v1

var _tracks: Array[Dictionary] = []
var _elapsed := 0.0

func _ready() -> void:
	for node in get_children():
		if node.has_meta("vfxbridge_timing"):
			var timing: PackedFloat64Array = node.get_meta("vfxbridge_timing")
			_tracks.append({"node": node, "timing": timing, "next": timing[0] + timing[4]})
	set_process(not _tracks.is_empty())

func _process(delta: float) -> void:
	_elapsed += delta
	for i in range(_tracks.size() - 1, -1, -1):
		var track := _tracks[i]
		if _elapsed < float(track.next):
			continue
		var timing: PackedFloat64Array = track.timing
		var period := timing[1] + timing[2]
		var cycles := 1
		var needs_restart := float(track.node.get("explosiveness")) == 1.0 or timing[2] > 0.0
		if timing[3] != 0.0 and needs_restart:
			cycles += floori((_elapsed - float(track.next)) / period)
			track.next += cycles * period
		else:
			_tracks.remove_at(i)
		for j in range(cycles):
			_launch(track.node, timing)
	if _tracks.is_empty():
		set_process(false)

func _launch(template: Node3D, timing: PackedFloat64Array) -> void:
	var burst := float(template.get("explosiveness")) == 1.0
	var count := int(template.get("amount"))
	if burst and timing[5] >= 0:
		count = randi_range(int(timing[5]), count)
	if count == 0:
		return
	# Each burst has its own node so a later cycle can overlap living particles.
	var particles := template.duplicate(0) as Node3D
	particles.remove_meta("vfxbridge_timing")
	particles.name = str(template.name) + "_live"
	particles.set("one_shot", burst)
	particles.set("amount", count)
	add_child(particles, true)
	if burst:
		particles.connect("finished", particles.queue_free, CONNECT_ONE_SHOT)
	particles.call("restart")
	particles.set("emitting", true)
	if not burst:
		if timing[3] != 0.0 and timing[2] == 0.0:
			return
		await get_tree().create_timer(timing[1], false).timeout
		if is_instance_valid(particles):
			particles.set("emitting", false)
			await get_tree().create_timer(float(particles.get("lifetime")) + 0.1, false).timeout
			if is_instance_valid(particles):
				particles.queue_free()
