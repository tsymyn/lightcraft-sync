import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig

name = "LightCraft Sync"
mac = sys.platform == "darwin"
licenses = Path("build/Notices")
shutil.copytree("notices", licenses, dirs_exist_ok=True)
for base in [Path(sysconfig.get_path("stdlib")),Path(sys.base_prefix)]:
    for f in base.glob("LICENSE*"):
        if f.is_file():
            shutil.copyfile(f, licenses/"Python.txt")
subprocess.run([sys.executable,"-m","PyInstaller","--noconfirm","--windowed","--onedir",
                "--name", name, "--osx-bundle-identifier","com.tsymyn.lightcraftsync",
                "--add-data",f"{licenses}:Notices","app.py"],check=True)
bundle = Path("dist")/(name+".app" if mac else name)
if mac:
    subprocess.run(["codesign","--force","--deep","-s","-",bundle],check=True)
    subprocess.run(["codesign","--verify","--deep","--strict",bundle],check=True)
exe = bundle/"Contents/MacOS"/name if mac else bundle/(name+".exe")
subprocess.run([exe,"--smoke"],env=dict(os.environ,QT_QPA_PLATFORM="offscreen"),timeout=60,check=True)
if mac:
    subprocess.run(["ditto","-c","-k","--keepParent",bundle,"LightCraft-Sync-Mac.zip"],check=True)
else:
    shutil.make_archive("LightCraft-Sync-Windows-x64","zip","dist",name)
