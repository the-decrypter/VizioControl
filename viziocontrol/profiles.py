import base64
import ctypes
import ipaddress
import json
import os
import tempfile
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "VizioControl"
LEGACY_FILE = Path(os.environ.get("APPDATA", Path.home())) / "VizioControl" / "profiles.json"


def tv_address(value):
    value = value.strip()
    address, sep, port = value.partition(":")
    try:
        ip = ipaddress.IPv4Address(address)
        if not (ip.is_private or ip.is_link_local) or ip.is_unspecified or ip.is_reserved:
            raise ValueError
        if ip.is_loopback or (sep and (not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535)):
            raise ValueError
    except ValueError:
        raise ValueError("Enter a local TV IPv4 address, with an optional port.") from None
    return f"{ip}:{int(port)}" if sep else str(ip)


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protect(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    operation = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


@dataclass
class Profile:
    name: str
    address: str
    token: str


class Profiles:
    def __init__(self, directory=DATA_DIR, legacy_file=LEGACY_FILE):
        self.path = directory / "settings.json"
        self.devices = []
        self.active = ""
        self.auto_updates = True
        self.device_id = f"vizio-control-{uuid.uuid4().hex[:12]}"
        self.notice = ""
        self.writable = True
        if self.path.exists():
            try:
                self.load()
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.notice = "Saved profiles could not be opened."
                self.writable = False
        elif legacy_file.is_file():
            try:
                self.migrate(legacy_file)
                self.save()
                if self.devices:
                    self.notice = "Imported saved TVs from VizioControl 1.x."
            except (OSError, ValueError, TypeError, AttributeError):
                self.notice = "Old TV profiles could not be imported."

    def load(self):
        record = json.loads(self.path.read_text(encoding="utf-8"))
        devices = []
        skipped = False
        for entry in record["devices"]:
            try:
                token = protect(base64.b64decode(entry["token"], validate=True), decrypt=True).decode()
                devices.append(Profile(entry["name"], tv_address(entry["address"]), token))
            except (OSError, ValueError, KeyError, TypeError):
                skipped = True
        self.devices = devices
        self.active = record.get("active", "")
        self.auto_updates = record.get("auto_updates", True)
        self.device_id = record.get("device_id", self.device_id)
        if skipped:
            self.notice = "Some pairing tokens could not be opened. Pair those TVs again."

    def migrate(self, path):
        old = json.loads(path.read_text(encoding="utf-8-sig"))
        for name, item in old.get("tvs", {}).items():
            if not isinstance(item, dict) or not isinstance(item.get("token"), str) or not item["token"]:
                continue
            try:
                address = tv_address(item["host"])
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            self.devices.append(Profile(name, address, item["token"]))
            if name == old.get("last"):
                self.active = address
        old_id = old.get("device_id")
        if isinstance(old_id, str) and old_id:
            self.device_id = old_id

    def save(self):
        if not self.writable:
            raise OSError("Could not open the existing settings file.")
        record = {
            "device_id": self.device_id,
            "active": self.active,
            "auto_updates": self.auto_updates,
            "devices": [
                {"name": p.name, "address": p.address, "token": base64.b64encode(protect(p.token.encode())).decode()}
                for p in self.devices
            ],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
            temporary = Path(file.name)
            try:
                json.dump(record, file, indent=2)
                file.close()
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def set_device(self, profile):
        old_devices, old_active = self.devices, self.active
        self.devices = [item for item in self.devices if item.address != profile.address] + [profile]
        self.active = profile.address
        try:
            self.save()
        except OSError:
            self.devices, self.active = old_devices, old_active
            raise
