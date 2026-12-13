import importlib.util
spec = importlib.util.spec_from_file_location("tray", r"C:\llama\llama-tray.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
print("states (llama, slate):", m.port_states())
print("pid8082:", m.pid_by_port(8082))
print("pid8080:", m.pid_by_port(8080))
print("tooltip:", m.tooltip_text().replace("\n", " | "))
print("autostart_enabled:", m.autostart_enabled())
for st in ("ok", "part", "down"):
    img = m.make_icon_image(st)
    img.resize((128, 128)).save(rf"C:\Users\<redacted>\AppData\Local\Temp\opencode\icon-{st}.png")
print("icons ok")
print("vbs content:\n" + m.vbs_content())
