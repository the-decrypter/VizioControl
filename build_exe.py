"""Build a portable Windows x64 executable in dist/."""

import platform
import struct
from pathlib import Path

import PyInstaller.__main__

from viziocontrol import VERSION


if __name__ == "__main__":
    if platform.system() != "Windows" or platform.machine().upper() != "AMD64" or struct.calcsize("P") != 8:
        raise SystemExit("Build VizioControl on Windows with x64 Python.")

    metadata = ("aiohappyeyeballs", "aiohttp", "aiosignal", "attrs", "frozenlist",
                "idna", "ifaddr", "multidict", "propcache", "vizaio", "yarl", "zeroconf")
    root = Path(__file__).resolve().parent
    icon = root / "VizioControl.ico"
    build = root / "build"
    build.mkdir(exist_ok=True)
    file_version = tuple(map(int, VERSION.split("."))) + (0,)
    version_info = build / "windows-version.txt"
    version_info.write_text(
        f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={file_version}, prodvers={file_version}, mask=0x3f,
                      flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904b0', [
        StringStruct('CompanyName', 'The Decrypter'),
        StringStruct('FileDescription', 'VizioControl for Windows'),
        StringStruct('FileVersion', '{VERSION}'),
        StringStruct('OriginalFilename', 'VizioControl.exe'),
        StringStruct('ProductName', 'VizioControl'),
        StringStruct('ProductVersion', '{VERSION}'),
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
""",
        encoding="utf-8",
    )
    args = ["--clean", "--noconfirm", "--onefile", "--windowed", "--name", "VizioControl",
            "--specpath", "build", "--icon", str(icon), "--add-data", f"{icon}:.",
            "--add-data", f"{root / 'viziocontrol' / 'assets'}:viziocontrol/assets",
            "--version-file", str(version_info), "--collect-data", "vizaio", "--collect-submodules", "zeroconf"]
    for dependency in metadata:
        args.extend(("--copy-metadata", dependency))
    PyInstaller.__main__.run([*args, str(root / "viziocontrol" / "__main__.py")])
