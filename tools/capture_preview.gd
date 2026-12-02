extends SceneTree

# Run the verification preview with --fixed-fps 30 and a real rendering driver.
func _initialize() -> void:
    call_deferred("capture")

func capture() -> void:
    var args := OS.get_cmdline_user_args()
    var name := args[0] if not args.is_empty() else "preview"
    var scene := load("res://%s.tscn" % name) as PackedScene
    if scene == null:
        quit(2)
        return
    root.add_child(scene.instantiate())
    var first: Image
    for i in range(36):
        await RenderingServer.frame_post_draw
        if i == 18 or i == 35:
            var frame := root.get_texture().get_image()
            if frame == null or frame.is_empty() or frame.save_png("res://%s_%d.png" % [name,i]) != OK:
                quit(3)
                return
            if i == 18:
                first = frame
            else:
                var changed := 0
                var foreground := 0
                var background := frame.get_pixel(0, 0)
                for y in frame.get_height():
                    for x in frame.get_width():
                        if frame.get_pixel(x, y) != first.get_pixel(x, y):
                            changed += 1
                        if frame.get_pixel(x, y) != background:
                            foreground += 1
                if changed == 0 or foreground == 0:
                    quit(4)
                    return
                print("VFX_RENDER ", JSON.stringify({"frames": [18, 35], "changed_pixels": changed,
                    "foreground_pixels_last_frame": foreground, "width": frame.get_width(),
                    "height": frame.get_height()}))
    quit()

