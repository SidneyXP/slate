import importlib.util
spec = importlib.util.spec_from_file_location("tray", r"C:\llama\llama-tray.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
print("llama running:", m._service_process_running("llama"))
print("slate running:", m._service_process_running("slate"))
print("ports:", m.port_states())
