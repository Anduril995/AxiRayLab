"""录制真实应用窗口，通过停止标记正常封装 MP4。"""
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
output = Path(sys.argv[1])
stop = output.with_suffix('.stop')
ffmpeg = root / '.venv/recording-tools/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe'
proc = subprocess.Popen([
    str(ffmpeg), '-hide_banner', '-loglevel', 'warning', '-f', 'gdigrab',
    '-framerate', '15', '-i', 'title=AxiRayLab — 光学设计与装调工作台',
    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '20',
    '-pix_fmt', 'yuv420p', '-y', str(output),
], stdin=subprocess.PIPE)
try:
    while not stop.exists() and proc.poll() is None:
        time.sleep(0.2)
finally:
    if proc.poll() is None:
        proc.communicate(b'q', timeout=20)
sys.exit(proc.returncode)
