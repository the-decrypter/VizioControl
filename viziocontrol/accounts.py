"""Appwrite account sessions and encrypted TV backups."""
import json
import os
import re
import tempfile
import uuid
from dataclasses import asdict

import requests
from cryptography.fernet import Fernet, InvalidToken

from viziocontrol.profiles import DATA_DIR, Profile, protect, tv_address

CONFIG_URL = "https://the-decrypter.github.io/VizioControl/account.json"
SUPPORTERS_URL = "https://raw.githubusercontent.com/the-decrypter/VizioControl/main/docs/supporters.json"


class AccountError(Exception):
    pass


class SessionExpired(AccountError):
    pass


class Account:
    def __init__(self, directory=DATA_DIR):
        self.file = directory / "account-session.bin"
        self.sync_file = directory / "account-sync.bin"
        self.http = requests.Session()
        self.endpoint = ""
        self.project = ""

    def connect(self):
        if self.endpoint:
            return
        response = requests.get(CONFIG_URL, timeout=10, allow_redirects=False)
        if response.status_code != 200:
            raise AccountError("The account service is not configured yet.")
        config = response.json()
        endpoint, project = config.get("endpoint", ""), config.get("project", "")
        if not re.fullmatch(r"https://(?:[a-z0-9-]+\.)?cloud\.appwrite\.io/v1", endpoint) or not re.fullmatch(r"[A-Za-z0-9._-]{1,36}", project):
            raise AccountError("The published account service configuration is invalid.")
        self.endpoint, self.project = endpoint, project
        if self.file.is_file():
            try:
                stored = json.loads(protect(self.file.read_bytes(), decrypt=True))
                if stored["project"] == project and stored["endpoint"] == endpoint:
                    self.http.cookies.update(stored["cookies"])
            except (ValueError, KeyError, TypeError, OSError):
                self.http.cookies.clear()

    def call(self, method, path, body=None, *, client=None):
        self.connect()
        client = self.http if client is None else client
        response = client.request(method, self.endpoint + "/account" + path,
                                     headers={"X-Appwrite-Project": self.project}, json=body,
                                     timeout=15, allow_redirects=False)
        if response.status_code == 429:
            raise AccountError("Too many requests. Wait before trying again.")
        if response.status_code == 401:
            if path == "/sessions/email":
                raise AccountError("Email or password was rejected. Use Forgot password to recover your account.")
            if path == "/recovery/otp":
                raise AccountError("That recovery code is invalid or expired. Request a new code.")
            raise SessionExpired("Your session expired. Log in again or reset your password.")
        if response.status_code == 409 and method == "POST" and not path:
            raise AccountError("This email already has an account. Log in or use Forgot password.")
        if not 200 <= response.status_code < 300:
            try:
                kind = response.json().get("type", "")
            except ValueError:
                kind = ""
            if kind in {"user_invalid_token", "user_not_found"} and path == "/recovery/otp":
                raise AccountError("That recovery code is invalid or expired. Request a new code.")
            if "password" in kind:
                raise AccountError("Appwrite rejected that password. Use a longer, uncommon password and try again.")
            if path in {"", "/sessions/email", "/recovery/otp"} and response.status_code == 400:
                raise AccountError("Check your email, password, and any recovery code, then try again.")
            raise AccountError(f"The account service declined the request (HTTP {response.status_code}).")
        return response.json() if response.content else {}

    def request_code(self, email):
        token = self.call("POST", "/tokens/email", {"email": email.strip(), "userId": uuid.uuid4().hex})
        return token["$id"]

    def verify(self, token, code):
        self.call("POST", "/sessions/token", {"tokenId": token, "secret": code.strip()})
        return self.save_session()

    def password_login(self, email, password, create=False):
        if not email.strip() or not 8 <= len(password) <= 256:
            raise AccountError("Enter your email and a password of 8 to 256 characters.")
        credentials = {"email": email.strip(), "password": password}
        with requests.Session() as clean:
            if create:
                self.call("POST", "", {**credentials, "userId": uuid.uuid4().hex}, client=clean)
            self.call("POST", "/sessions/email", credentials, client=clean)
            return self.save_session(clean)

    def request_password_reset(self, email):
        email = email.strip()
        if not email or "@" not in email:
            raise AccountError("Enter your account email address.")
        with requests.Session() as clean:
            return self.call("POST", "/recovery/otp", {"email": email}, client=clean)["$id"]

    def reset_password(self, email, token, code, password):
        code = code.strip()
        if not re.fullmatch(r"[0-9]{6}", code):
            raise AccountError("Enter the six-digit recovery code.")
        if not 8 <= len(password) <= 256:
            raise AccountError("Use a password of 8 to 256 characters.")
        with requests.Session() as clean:
            self.call("PUT", "/recovery/otp", {"tokenId": token, "secret": code, "password": password}, client=clean)
        return self.password_login(email, password)

    def update_password(self, password, previous=""):
        if not 8 <= len(password) <= 256:
            raise AccountError("Use a password of 8 to 256 characters.")
        body = {"password": password}
        if previous:
            body["oldPassword"] = previous
        self.call("PATCH", "/password", body)

    def save_session(self, client=None):
        client = self.http if client is None else client
        user = self.call("GET", "", client=client)
        cookies = client.cookies.get_dict()
        self.file.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps({"project": self.project, "endpoint": self.endpoint,
                           "cookies": cookies}).encode()
        with tempfile.NamedTemporaryFile(dir=self.file.parent, delete=False) as f:
            temp = f.name
            f.write(protect(data))
        try:
            os.replace(temp, self.file)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        if client is not self.http:
            self.http.cookies.clear()
            self.http.cookies.update(cookies)
        return user["email"]

    def clear_session(self):
        self.http.cookies.clear()
        self.file.unlink(missing_ok=True)

    def sign_out(self):
        try:
            self.call("DELETE", "/sessions/current")
        finally:
            self.clear_session()

    def sync_settings(self, user):
        if self.sync_file.is_file():
            try:
                data = json.loads(protect(self.sync_file.read_bytes(), decrypt=True))
                if data["user"] == user and data["project"] == self.project:
                    return data["key"].encode()
            except (ValueError, TypeError, KeyError, OSError):
                pass
        return None

    def save_sync_settings(self, user, key):
        data = json.dumps({"user": user, "project": self.project, "key": key.decode()})
        self.sync_file.write_bytes(protect(data.encode()))

    def backup(self, devices, device_id, key):
        preferences = self.call("GET", "/prefs")
        if preferences.get("tvBackup"):
            self.decode(preferences["tvBackup"], key)
        payload = json.dumps({"version": 1, "client": device_id, "tvs": [asdict(p) for p in devices]}).encode()
        preferences["tvBackup"] = Fernet(key).encrypt(payload).decode()
        if len(json.dumps(preferences).encode()) > 60000:
            raise AccountError("This backup is too large for account storage.")
        self.call("PATCH", "/prefs", {"prefs": preferences})

    @staticmethod
    def decode(ciphertext, key):
        try:
            payload = json.loads(Fernet(key).decrypt(ciphertext.encode()))
            if payload["version"] != 1:
                raise ValueError
            return [Profile(str(p["name"])[:45], tv_address(p["address"]), str(p["token"])) for p in payload["tvs"]]
        except (ValueError, InvalidToken, KeyError, TypeError):
            raise AccountError("The recovery key does not open this backup.") from None

    def restore(self, key):
        backup = self.call("GET", "/prefs").get("tvBackup")
        if not backup:
            raise AccountError("There is no TV backup on this account.")
        return self.decode(backup, key)

    def claim_supporter(self, route):
        if route not in {"sharing", "donation"}:
            raise ValueError("Unknown supporter route")
        preferences = self.call("GET", "/prefs")
        preferences["supporter"] = route
        self.call("PATCH", "/prefs", {"prefs": preferences})

    def has_supporter(self):
        return self.call("GET", "/prefs").get("supporter") in {"sharing", "donation"}

    @staticmethod
    def supporter_count():
        response = requests.get(SUPPORTERS_URL, timeout=5)
        response.raise_for_status()
        value = response.json()["total"]
        if type(value) is not int or value < 0:
            raise AccountError("The supporter count is currently unavailable.")
        return value
