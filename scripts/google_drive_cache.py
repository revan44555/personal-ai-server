"""Small Google Drive cache client for Kaggle, using OAuth refresh tokens and resumable uploads."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable

import requests


class DriveCacheError(RuntimeError):
    pass


class DriveCache:
    """Drive API v3 client restricted to files created by this OAuth app (drive.file scope)."""

    API = "https://www.googleapis.com/drive/v3"
    UPLOAD = "https://www.googleapis.com/upload/drive/v3"

    def __init__(self, client_id: str, client_secret: str, refresh_token: str,
                 root_folder_name: str = "personal-ai-server"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.session = requests.Session()
        self.access_token = ""
        self.expires_at = 0.0
        self.root_id = self.ensure_folder(root_folder_name, "root")
        self.model_folder_id = self.ensure_folder("model-cache", self.root_id)
        self.runtime_folder_id = self.ensure_folder("llama-runtime", self.root_id)

    @classmethod
    def from_kaggle_secrets(cls, root_folder_name: str = "personal-ai-server"):
        from kaggle_secrets import UserSecretsClient
        secrets = UserSecretsClient()
        keys = ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET",
                "GOOGLE_DRIVE_REFRESH_TOKEN")
        values = {key: secrets.get_secret(key) for key in keys}
        if not all(values.values()):
            raise DriveCacheError("Kaggle Secrets missing one or more Google Drive OAuth values.")
        return cls(values[keys[0]], values[keys[1]], values[keys[2]], root_folder_name)

    def _token(self, force: bool = False) -> str:
        if not force and self.access_token and time.time() < self.expires_at - 90:
            return self.access_token
        response = self.session.post(
            "https://oauth2.googleapis.com/token",
            data={"client_id": self.client_id, "client_secret": self.client_secret,
                  "refresh_token": self.refresh_token, "grant_type": "refresh_token"},
            timeout=30,
        )
        if not response.ok:
            raise DriveCacheError(f"Google OAuth token refresh failed ({response.status_code}): {response.text[:1000]}")
        payload = response.json()
        self.access_token = payload["access_token"]
        self.expires_at = time.time() + int(payload.get("expires_in", 3600))
        return self.access_token

    def _request(self, method: str, url: str, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        headers["Authorization"] = "Bearer " + self._token()
        response = self.session.request(method, url, headers=headers, timeout=kwargs.pop("timeout", 90), **kwargs)
        if response.status_code == 401:
            headers["Authorization"] = "Bearer " + self._token(force=True)
            response = self.session.request(method, url, headers=headers, timeout=kwargs.pop("timeout", 90), **kwargs)
        return response

    @staticmethod
    def _q(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def list_named(self, name: str, parent_id: str) -> list[dict]:
        query = f"name='{self._q(name)}' and '{self._q(parent_id)}' in parents and trashed=false"
        results, token = [], None
        while True:
            params = {"q": query, "pageSize": 100, "fields": "nextPageToken,files(id,name,size,mimeType,md5Checksum)"}
            if token:
                params["pageToken"] = token
            response = self._request("GET", self.API + "/files", params=params)
            if not response.ok:
                raise DriveCacheError(f"Drive list failed ({response.status_code}): {response.text[:1000]}")
            payload = response.json()
            results.extend(payload.get("files", []))
            token = payload.get("nextPageToken")
            if not token:
                return results

    def ensure_folder(self, name: str, parent_id: str) -> str:
        found = self.list_named(name, parent_id)
        if found:
            folders = [item for item in found if item.get("mimeType") == "application/vnd.google-apps.folder"]
            if folders:
                return folders[0]["id"]
        response = self._request(
            "POST", self.API + "/files",
            json={"name": name, "mimeType": "application/vnd.google-apps.folder",
                  "parents": [parent_id]},
            params={"fields": "id,name"},
        )
        if not response.ok:
            raise DriveCacheError(f"Drive folder creation failed ({response.status_code}): {response.text[:1000]}")
        return response.json()["id"]

    def download_named(self, name: str, parent_id: str, destination: str | Path) -> bool:
        matches = self.list_named(name, parent_id)
        files = [item for item in matches if item.get("mimeType") != "application/vnd.google-apps.folder"]
        if not files:
            return False
        item = max(files, key=lambda entry: int(entry.get("size", 0)))
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp = destination.with_suffix(destination.suffix + ".partial")
        response = self._request("GET", f"{self.API}/files/{item['id']}",
                                 params={"alt": "media"}, stream=True, timeout=180)
        if not response.ok:
            raise DriveCacheError(f"Drive download failed ({response.status_code}): {response.text[:1000]}")
        total = int(item.get("size", 0))
        done = 0
        with temp.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                if chunk:
                    handle.write(chunk)
                    done += len(chunk)
                    if total:
                        print(f"Drive download {name}: {done / total * 100:.1f}% ({done / 1024**3:.2f}/{total / 1024**3:.2f} GiB)", flush=True)
        if total and done != total:
            temp.unlink(missing_ok=True)
            raise DriveCacheError(f"Incomplete Drive download for {name}: {done}/{total} bytes")
        temp.replace(destination)
        return True

    def upload_file(self, source: str | Path, name: str, parent_id: str,
                    mime_type: str = "application/octet-stream") -> dict:
        source = Path(source)
        total = source.stat().st_size
        existing = self.list_named(name, parent_id)
        metadata = {"name": name, "mimeType": mime_type}
        if existing:
            file_id = existing[0]["id"]
            url = f"{self.UPLOAD}/files/{file_id}?uploadType=resumable"
            method = "PATCH"
        else:
            metadata["parents"] = [parent_id]
            url = f"{self.UPLOAD}/files?uploadType=resumable"
            method = "POST"
        init = self._request(
            method, url, json=metadata,
            headers={"Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": mime_type,
                     "X-Upload-Content-Length": str(total)},
            timeout=60,
        )
        if not init.ok:
            raise DriveCacheError(f"Drive upload init failed ({init.status_code}): {init.text[:1000]}")
        session_url = init.headers.get("Location")
        if not session_url:
            raise DriveCacheError("Drive resumable upload did not return a session URL.")

        chunk_size = 8 * 1024 * 1024  # multiple of 256 KiB
        offset = 0
        with source.open("rb") as handle:
            while offset < total:
                handle.seek(offset)
                block = handle.read(min(chunk_size, total - offset))
                end = offset + len(block) - 1
                try:
                    response = self.session.put(
                        session_url, data=block,
                        headers={"Content-Length": str(len(block)),
                                 "Content-Range": f"bytes {offset}-{end}/{total}"},
                        timeout=180,
                    )
                except requests.RequestException:
                    status = self.session.put(
                        session_url, headers={"Content-Range": f"bytes */{total}"},
                        timeout=60,
                    )
                    if status.status_code == 308:
                        received = status.headers.get("Range", "")
                        offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                        continue
                    if status.ok:
                        return status.json()
                    raise DriveCacheError(f"Could not resume Drive upload ({status.status_code}).")
                if response.status_code == 308:
                    received = response.headers.get("Range", "")
                    offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                elif response.status_code in (200, 201):
                    print(f"Drive upload {name}: 100%", flush=True)
                    return response.json()
                elif response.status_code >= 500:
                    status = self.session.put(
                        session_url, headers={"Content-Range": f"bytes */{total}"},
                        timeout=60,
                    )
                    if status.status_code == 308:
                        received = status.headers.get("Range", "")
                        offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                    elif status.status_code in (200, 201):
                        return status.json()
                    else:
                        raise DriveCacheError(f"Could not resume Drive upload after HTTP {response.status_code} ({status.status_code}).")
                else:
                    raise DriveCacheError(f"Drive upload failed ({response.status_code}): {response.text[:1000]}")
                print(f"Drive upload {name}: {offset / total * 100:.1f}% ({offset / 1024**3:.2f}/{total / 1024**3:.2f} GiB)", flush=True)
        raise DriveCacheError(f"Drive upload ended without a completion response for {name}.")
