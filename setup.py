"""Install the upstream CLI locally; inspect upstream source before use."""
from pathlib import Path
import subprocess,sys
root=Path(__file__).resolve().parent; target=root/'vendor'/'12306-train-assistant'; target.parent.mkdir(exist_ok=True)
if not target.exists(): subprocess.run(['git','clone','https://github.com/tensor-x/12306-train-assistant.git',str(target)],check=True)
subprocess.run([sys.executable,'-m','pip','install','requests'],check=True)
subprocess.run(['git','-C',str(target),'rev-parse','HEAD'],check=True)
print('安装完成。执行 python app.py，默认模拟模式。')

# Optional timetable index; build continues if public release is unavailable.
from timetable import fetch
fetch()
