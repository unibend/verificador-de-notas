import os
import subprocess
import sys
import shutil
import platform
from datetime import datetime

APP_NAME = "VerificadorNotas"
VERSION = "4.0.0"
DESCRIPTION = "Verificador de Notas UNETI - Universidad Nacional Experimental de las Telecomunicaciones e Informática"
AUTHOR = "UNETI Open Source"

def run_command(command, shell=True):
    print(f"Running: {command}")
    result = subprocess.run(command, shell=shell, text=True, capture_output=True)
    if result.returncode != 0:
        print(f"Error: {result.stderr}")
    return result

def clean_build():
    print("Cleaning build directories...")
    dirs_to_clean = ['build', 'dist']
    for d in dirs_to_clean:
        if os.path.exists(d):
            shutil.rmtree(d)

def build_exe():
    print("Building Windows Executable...")
    # Check if pyinstaller is installed
    res = run_command("pyinstaller --version")
    if res.returncode != 0:
        print("PyInstaller not found. Installing...")
        run_command(f"{sys.executable} -m pip install pyinstaller")

    cmd = [
        "pyinstaller",
        "--noconfirm",
        "--onefile",
        "--windowed",
        "--icon=icon.ico",
        "--name=" + APP_NAME,
        "--add-data=icon.ico;.",
        "--add-data=app;app",
        "main.py"
    ]
    if platform.system() == "Linux":
        # PyInstaller on Linux creates Linux binaries. 
        # For Windows .exe, it needs to be run on Windows.
        print("Note: Running on Linux, this will create a Linux binary instead of a Windows .exe")
        cmd[-3] = "--add-data=icon.ico:."
        cmd[-2] = "--add-data=app:app"
    
    run_command(" ".join(cmd))

def build_deb():
    if platform.system() != "Linux":
        print("Debian package can only be built on Linux.")
        return

    print("Building Debian Package...")
    pkg_dir = f"build/{APP_NAME}_{VERSION}"
    bin_dir = f"{pkg_dir}/usr/bin"
    apps_dir = f"{pkg_dir}/usr/share/applications"
    icons_dir = f"{pkg_dir}/usr/share/icons/hicolor/256x256/apps"
    
    os.makedirs(bin_dir, exist_ok=True)
    os.makedirs(apps_dir, exist_ok=True)
    os.makedirs(icons_dir, exist_ok=True)
    os.makedirs(f"{pkg_dir}/DEBIAN", exist_ok=True)

    # Copy binary (assumes pyinstaller already ran)
    binary_path = f"dist/{APP_NAME}"
    if not os.path.exists(binary_path):
        print("Binary not found. Run build_exe first.")
        return
    shutil.copy(binary_path, f"{bin_dir}/{APP_NAME}")
    
    # Copy icon
    if os.path.exists("icon.png"):
        shutil.copy("icon.png", f"{icons_dir}/{APP_NAME}.png")

    # Create Control File
    control_content = f"""Package: {APP_NAME.lower()}
Version: {VERSION}
Section: utils
Priority: optional
Architecture: amd64
Maintainer: {AUTHOR}
Description: {DESCRIPTION}
"""
    with open(f"{pkg_dir}/DEBIAN/control", "w") as f:
        f.write(control_content)

    # Create Desktop File
    desktop_content = f"""[Desktop Entry]
Name={APP_NAME}
Exec=/usr/bin/{APP_NAME}
Icon={APP_NAME}
Type=Application
Categories=Education;
Terminal=false
Comment={DESCRIPTION}
"""
    with open(f"{apps_dir}/{APP_NAME}.desktop", "w") as f:
        f.write(desktop_content)

    run_command(f"dpkg-deb --build {pkg_dir} dist/{APP_NAME}_{VERSION}.deb")

def build_appimage():
    if platform.system() != "Linux":
        print("AppImage can only be built on Linux.")
        return

    print("Building AppImage...")
    
    # Check for appimagetool
    if not shutil.which("appimagetool"):
        print("Error: 'appimagetool' is not in the PATH. Cannot create AppImage.")
        print("Please download it from https://github.com/AppImage/AppImageKit/releases/")
        return

    # Prepare AppDir structure
    app_dir = "build/AppDir"
    if os.path.exists(app_dir):
        shutil.rmtree(app_dir)
    
    bin_dir = os.path.join(app_dir, "usr", "bin")
    os.makedirs(bin_dir, exist_ok=True)
    
    # Copy main binary
    binary_source = f"dist/{APP_NAME}"
    binary_dest = os.path.join(bin_dir, APP_NAME)
    if not os.path.exists(binary_source):
        print(f"Error: Binary {binary_source} not found. Build it first.")
        return
    shutil.copy(binary_source, binary_dest)
    
    # Copy icon
    if os.path.exists("icon.png"):
        shutil.copy("icon.png", os.path.join(app_dir, f"{APP_NAME}.png"))
        shutil.copy("icon.png", os.path.join(app_dir, ".DirIcon"))

    # Create AppRun symlink
    os.symlink(f"usr/bin/{APP_NAME}", os.path.join(app_dir, "AppRun"))

    # Create Desktop File
    desktop_content = f"""[Desktop Entry]
Name={APP_NAME}
Exec={APP_NAME}
Icon={APP_NAME}
Type=Application
Categories=Education;
Terminal=false
Comment={DESCRIPTION}
"""
    with open(os.path.join(app_dir, f"{APP_NAME}.desktop"), "w") as f:
        f.write(desktop_content)

    # Run appimagetool
    # Note: validation often fails in docker/CI environments without FUSE, so we use ARCH=x86_64 and --appimage-extract-and-run if needed, 
    # but for the tool itself, we just run it on the dir.
    print("Running appimagetool...")
    env = os.environ.copy()
    env["ARCH"] = "x86_64"
    # --no-appstream is often needed if metainfo.xml is missing
    cmd = ["appimagetool", "--no-appstream", app_dir, f"dist/{APP_NAME}-{VERSION}-x86_64.AppImage"]
    
    res = subprocess.run(cmd, env=env, text=True)
    if res.returncode != 0:
        print("Error creating AppImage.")
    else:
        print(f"AppImage created: dist/{APP_NAME}-{VERSION}-x86_64.AppImage")

def main():
    start_time = datetime.now()
    print(f"Starting build process for {APP_NAME} v{VERSION} at {start_time}")
    
    clean_build()
    build_exe()
    
    if platform.system() == "Linux":
        build_deb()
        build_appimage()
    
    end_time = datetime.now()
    duration = end_time - start_time
    print(f"Build completed in {duration}")
    print(f"Outputs are available in the 'dist' directory.")

if __name__ == "__main__":
    main()
