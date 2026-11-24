"""
重新打包 Windows 单文件 exe。

依赖：pip install flet pyinstaller pillow
用法：python build_exe.py        （或双击 build_exe.cmd）
产物：dist/CarConnect.exe（单文件，带图标）；device_record.json 和 log.txt
      会生成在 exe 同目录，升级时直接替换 exe 即可，不要删这两个文件。
"""
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent

cmd = [
    "flet", "pack", "main.py",
    "-n", "CarConnect",
    "-i", "logo.ico",
    "--product-name", "辰龙AI教育机器人WIFI批量配网工具",
    "--file-description", "小车机器人 WiFi 批量配网工具",
    "--company-name", "辰龙教育",
    "--add-data", "logo.ico:.",
    "-y",
]

print(">", " ".join(cmd))
raise SystemExit(subprocess.call(cmd, cwd=HERE))
