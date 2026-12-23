"""Safe Agent Skills manager with GitHub import and progressive disclosure.

Imported scripts are stored as inert text. This application never executes skill scripts.
"""
from __future__ import annotations

import io
import json
import os
import re
import stat
import zipfile
import shutil
import tempfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import requests
import yaml

_RESERVED_NAMES = {"activate", "import"}
_ALLOWED_FRONTMATTER_FIELDS = {
    "name", "description", "license", "compatibility", "metadata", "allowed-tools",
}
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
_TEXT_SUFFIXES = {
    ".md", ".txt", ".py", ".sh", ".js", ".mjs", ".json", ".yaml", ".yml",
    ".csv", ".tsv", ".html", ".css", ".xml", ".toml", ".sql",
}
_MAX_SKILL_MD = 128 * 1024
_MAX_FILE = 512 * 1024
_MAX_TOTAL = 4 * 1024 * 1024
_MAX_FILES = 80
_MAX_SKILLS = 100
_MAX_SKILL_ZIP_RATIO = 100
_MAX_BODY_CONTEXT = 12_000
_MAX_REFERENCE_CONTEXT = 6_000
def _tokens(value: str) -> set[str]:
    return set(re.findall(
        r"[a-z0-9\u00c0-\u02af\u0400-\u04ff]{2,}",
        value.lower(),
    ))


_SKILL_ALIASES = {
    "pdf": {"pdf", "sənəd", "sənədlər", "pdf-i", "pdfdə"},
    "docx": {"docx", "word", "sənəd", "hesabat", "məktub"},
    "pptx": {"pptx", "powerpoint", "slayd", "slaydlar", "təqdimat"},
    "xlsx": {"xlsx", "excel", "cədvəl", "cədvəllər", "spreadsheet"},
    "frontend-design": {"ui", "interfeys", "dizayn", "frontend", "veb"},
    "webapp-testing": {"test", "sınaq", "yoxla", "brauzer", "browser"},
    "skill-creator": {"skill", "bacarıq", "təlimat", "workflow"},
}


def _valid_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 64
        and value == value.lower()
        and not value.startswith("-")
        and not value.endswith("-")
        and "--" not in value
        and all(char.isalnum() or char == "-" for char in value)
    )


class SkillError(ValueError):
    """Invalid, unsafe, or unavailable skill."""


def _safe_relative(path: str) -> str:
    candidate = PurePosixPath(path)
    if candidate.is_absolute() or not candidate.parts or any(
        part in {"", ".", ".."} for part in candidate.parts
    ):
        raise SkillError("Skill contains an unsafe file path.")
    return candidate.as_posix()


def _read_skill(path: Path, *, require_folder_match: bool = True) -> tuple[dict[str, Any], str]:
    skill_file = path / "SKILL.md"
    if not skill_file.is_file() or skill_file.is_symlink():
        raise SkillError("SKILL.md is missing or is not a regular file.")
    raw = skill_file.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if len(raw.encode("utf-8")) > _MAX_SKILL_MD:
        raise SkillError("SKILL.md exceeds the 128 KiB limit.")
    if not raw.startswith("---\n"):
        raise SkillError("SKILL.md must begin with YAML frontmatter.")
    end = raw.find("\n---\n", 4)
    if end < 0:
        raise SkillError("YAML frontmatter closing delimiter is missing.")
    try:
        metadata = yaml.safe_load(raw[4:end]) or {}
    except yaml.YAMLError as exc:
        raise SkillError("SKILL.md frontmatter is not valid YAML.") from exc
    if not isinstance(metadata, dict):
        raise SkillError("Skill frontmatter must be a YAML mapping.")
    unknown_fields = set(metadata) - _ALLOWED_FRONTMATTER_FIELDS
    if unknown_fields:
        raise SkillError("Unsupported frontmatter field(s): " + ", ".join(sorted(unknown_fields)))
    name = metadata.get("name")
    description = metadata.get("description")
    if not _valid_name(name) or name in _RESERVED_NAMES:
        raise SkillError("Skill name must be 1–64 lowercase letters, digits and single hyphens.")
    if require_folder_match and name != path.name:
        raise SkillError("Skill name must match its containing directory.")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise SkillError("Skill description must contain 1–1024 characters.")
    extra_metadata = metadata.get("metadata")
    if extra_metadata is not None and (
        not isinstance(extra_metadata, dict)
        or any(not isinstance(key, str) or not isinstance(value, str)
               for key, value in extra_metadata.items())
    ):
        raise SkillError("Skill metadata must be a mapping of string keys and values.")
    allowed_tools = metadata.get("allowed-tools")
    if allowed_tools is not None and (
        not isinstance(allowed_tools, str) or not allowed_tools.strip()
    ):
        raise SkillError("Skill allowed-tools must be a space-separated string.")
    compatibility = metadata.get("compatibility")
    if compatibility is not None and (
        not isinstance(compatibility, str) or not compatibility.strip()
        or len(compatibility) > 500
    ):
        raise SkillError("Skill compatibility must be a string of at most 500 characters.")
    license_value = metadata.get("license")
    if license_value is not None and (
        not isinstance(license_value, str) or not license_value.strip()
    ):
        raise SkillError("Skill license must be a string.")
    return metadata, raw[end + 5:].strip()


class SkillsManager:
    def __init__(self, root: str | Path, *, private: bool = False):
        root_path = Path(root).expanduser()
        if private and root_path.is_symlink():
            raise SkillError("Private Skills directory must not be a symbolic link.")
        root_path.mkdir(parents=True, exist_ok=True, mode=0o700 if private else 0o777)
        if private:
            if root_path.is_symlink():
                raise SkillError("Private Skills directory must not be a symbolic link.")
            os.chmod(root_path, 0o700)
        self.root = root_path.resolve()

    def list_skills(self) -> list[dict[str, Any]]:
        result = []
        for folder in sorted(self.root.iterdir()):
            if not folder.is_dir() or folder.is_symlink():
                continue
            try:
                metadata, body = _read_skill(folder)
                state_path = folder / ".skill-state.json"
                state = {}
                if state_path.is_file() and not state_path.is_symlink():
                    try:
                        state = json.loads(state_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        state = {}
                result.append({
                    "name": metadata["name"],
                    "description": metadata["description"],
                    "license": metadata.get("license", ""),
                    "compatibility": metadata.get("compatibility", ""),
                    "enabled": state.get("enabled", True) is True,
                    "instruction_chars": len(body),
                })
            except (OSError, SkillError):
                continue
        return result

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        folder = self._folder(name)
        metadata, _ = _read_skill(folder)
        temp = folder / ".skill-state.json.tmp"
        temp.write_text(json.dumps({"enabled": enabled}), encoding="utf-8")
        temp.replace(folder / ".skill-state.json")
        return {"name": metadata["name"], "enabled": enabled}

    def remove(self, name: str) -> bool:
        folder = self._folder(name)
        if not folder.exists():
            return False
        if folder.is_symlink():
            raise SkillError("Refusing to remove a symbolic link.")
        shutil.rmtree(folder)
        return True

    def _folder(self, name: str) -> Path:
        if not _valid_name(name) or name in _RESERVED_NAMES:
            raise SkillError("Invalid or reserved skill name.")
        folder = self.root / name
        if folder.parent != self.root:
            raise SkillError("Invalid skill path.")
        if folder.is_symlink():
            raise SkillError("Symbolic links are not valid installed skills.")
        return folder

    def import_github(self, repository: str, path: str, ref: str = "main") -> dict[str, Any]:
        """Import one skill directory from a public GitHub repository; never execute files."""
        if not isinstance(repository, str) or not _REPO.fullmatch(repository):
            raise SkillError("Repository must use owner/repository format.")
        if (not isinstance(ref, str) or not ref or len(ref) > 120
                or ref.startswith("-") or any(ord(char) < 32 for char in ref)
                or any(part in {"", ".", ".."} for part in ref.split("/"))):
            raise SkillError("Invalid Git ref.")
        if not isinstance(path, str):
            raise SkillError("Skill path must be a string.")
        path = _safe_relative(path.strip("/"))
        if len(path) > 300:
            raise SkillError("Skill path is too long.")
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "personal-ai-server-skills"}
        tree_url = (
            "https://api.github.com/repos/" + repository +
            "/git/trees/" + quote(ref, safe="")
        )
        try:
            response = requests.get(
                tree_url, headers=headers, params={"recursive": "1"}, timeout=(5, 20)
            )
            if response.status_code == 404:
                raise SkillError("GitHub repository, ref or tree was not found.")
            response.raise_for_status()
            tree_data = response.json()
        except requests.RequestException as exc:
            raise SkillError("Could not read the GitHub repository tree.") from exc
        except ValueError as exc:
            raise SkillError("GitHub returned invalid tree JSON.") from exc
        if not isinstance(tree_data, dict):
            raise SkillError("GitHub returned an invalid Git tree.")
        entries = tree_data.get("tree")
        if not isinstance(entries, list) or tree_data.get("truncated"):
            raise SkillError("GitHub tree is missing or truncated; import a smaller repository path.")
        prefix = path + "/"
        selected = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item_path = entry.get("path", "")
            if not isinstance(item_path, str) or not item_path.startswith(prefix):
                continue
            relative = _safe_relative(item_path[len(prefix):])
            if entry.get("type") != "blob" or entry.get("mode") == "120000":
                continue
            suffix = Path(relative).suffix.lower()
            if relative not in {"SKILL.md", "LICENSE", "LICENSE.txt", "NOTICE", "NOTICE.md"} and suffix not in _TEXT_SUFFIXES:
                continue
            size = entry.get("size", 0)
            if not isinstance(size, int) or size < 0 or size > _MAX_FILE:
                raise SkillError("A skill resource exceeds the 512 KiB per-file limit.")
            selected.append((relative, size))
        selected.sort(key=lambda item: (item[0] != "SKILL.md", item[0]))
        if not selected or selected[0][0] != "SKILL.md":
            raise SkillError("The selected directory does not contain SKILL.md.")
        if len(selected) > _MAX_FILES or sum(size for _, size in selected) > _MAX_TOTAL:
            raise SkillError("Skill bundle exceeds the file-count or 4 MiB size limit.")

        destination_name = path.rsplit("/", 1)[-1]
        if not _valid_name(destination_name) or destination_name in _RESERVED_NAMES:
            raise SkillError("Skill directory name must use lowercase kebab-case.")
        if len(self.list_skills()) >= _MAX_SKILLS and not self._folder(destination_name).exists():
            raise SkillError("The skill library is full (100 skills maximum).")
        raw_base = "https://raw.githubusercontent.com/" + repository + "/" + quote(ref, safe="")
        staging = Path(tempfile.mkdtemp(prefix=".skill-import-", dir=self.root))
        try:
            for relative, expected_size in selected:
                safe_path = _safe_relative(relative)
                target = staging.joinpath(*PurePosixPath(safe_path).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                url = raw_base + "/" + "/".join(quote(part, safe="") for part in PurePosixPath(safe_path).parts)
                download = requests.get(url, headers={"User-Agent": headers["User-Agent"]}, timeout=(5, 20))
                download.raise_for_status()
                content = download.content
                if len(content) != expected_size or len(content) > _MAX_FILE:
                    raise SkillError(
                        f"GitHub resource size changed during import: {safe_path} "
                        f"({len(content)} != {expected_size})."
                    )
                try:
                    text = content.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                target.write_text(text, encoding="utf-8")
            metadata, _ = _read_skill(staging, require_folder_match=False)
            if metadata["name"] != destination_name:
                raise SkillError("Skill name must match the selected GitHub directory.")
            destination = self._folder(destination_name)
            if destination.exists():
                raise SkillError("This skill is already installed. Remove it before importing an update.")
            staging.replace(destination)
        except (requests.RequestException, OSError, UnicodeError, ValueError) as exc:
            raise SkillError("Could not safely import this GitHub skill: " + str(exc)[:200]) from exc
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
        metadata, body = _read_skill(self._folder(destination_name))
        return {
            "name": metadata["name"], "description": metadata["description"],
            "license": metadata.get("license", ""), "enabled": True,
            "instruction_chars": len(body), "files": len(selected),
        }


    def install_recommended(self, repository: str = "anthropics/skills", ref: str = "main") -> dict[str, Any]:
        """Install a curated set of portable skills; safe to call repeatedly."""
        catalog = ("skills/frontend-design", "skills/webapp-testing", "skills/pdf",
                   "skills/docx", "skills/pptx", "skills/xlsx", "skills/skill-creator")
        installed, skipped, failed = [], [], []
        existing = {item["name"] for item in self.list_skills()}
        for path in catalog:
            name = path.rsplit("/", 1)[-1]
            if name in existing:
                skipped.append(name)
                continue
            try:
                result = self.import_github(repository, path, ref)
                installed.append(result["name"])
                existing.add(result["name"])
            except SkillError as exc:
                failed.append({"name": name, "error": str(exc)[:240]})
        return {"installed": installed, "skipped": skipped, "failed": failed}

    def export_zip(self) -> bytes:
        """Export the complete installed skill library as a portable ZIP."""
        selected = sorted(item["name"] for item in self.list_skills())
        if not selected:
            raise SkillError("No installed skills are available to export.")
        buffer = io.BytesIO()
        total = 0
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name in selected:
                folder = self._folder(name)
                for item in folder.rglob("*"):
                    if item.is_symlink():
                        raise SkillError("Refusing to export symbolic links.")
                    if not item.is_file() or item.name.endswith(".tmp"):
                        continue
                    relative = _safe_relative(item.relative_to(folder).as_posix())
                    data = item.read_bytes()
                    if len(data) > _MAX_FILE:
                        raise SkillError("A skill resource exceeds the export file limit.")
                    total += len(data)
                    if total > 2 * 1024 * 1024:
                        raise SkillError("Skill export exceeds the 2 MiB limit.")
                    archive.writestr(name + "/" + relative, data)
        result = buffer.getvalue()
        if len(result) > 2 * 1024 * 1024:
            raise SkillError("ZIP export exceeds the 2 MiB download limit.")
        return result

    def import_zip(self, data: bytes) -> dict[str, Any]:
        """Import skills from ZIP without extracting arbitrary paths or executing scripts."""
        if not isinstance(data, (bytes, bytearray)) or not data or len(data) > 2 * 1024 * 1024:
            raise SkillError("ZIP upload must be between 1 byte and 2 MiB.")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, OSError) as exc:
            raise SkillError("Uploaded file is not a valid ZIP archive.") from exc
        with archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if not infos or len(infos) > _MAX_SKILLS * _MAX_FILES:
                raise SkillError("ZIP archive is empty or contains too many files.")
            grouped: dict[str, list[tuple[str, zipfile.ZipInfo]]] = {}
            total = 0
            seen_paths: set[str] = set()
            for info in infos:
                normalized_name = info.filename.replace("\\", "/")
                parts = PurePosixPath(_safe_relative(normalized_name)).parts
                if len(parts) < 2:
                    raise SkillError("Each skill must be inside its own named directory.")
                name = parts[0]
                if not _valid_name(name) or name in _RESERVED_NAMES:
                    raise SkillError("ZIP contains an invalid skill directory name.")
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise SkillError("ZIP symbolic links are not allowed.")
                if info.flag_bits & 0x1:
                    raise SkillError("Encrypted skill ZIP entries are not allowed.")
                if info.file_size < 0 or info.file_size > _MAX_FILE:
                    raise SkillError("A ZIP resource exceeds the 512 KiB file limit.")
                if info.file_size and info.compress_size == 0:
                    raise SkillError("ZIP contains an invalid compressed entry.")
                if (info.compress_size
                        and info.file_size / info.compress_size > _MAX_SKILL_ZIP_RATIO):
                    raise SkillError("ZIP compression ratio exceeds the 100:1 safety limit.")
                relative = _safe_relative(PurePosixPath(*parts[1:]).as_posix())
                full_path = (name + "/" + relative).casefold()
                if full_path in seen_paths:
                    raise SkillError("ZIP contains duplicate resource paths.")
                seen_paths.add(full_path)
                suffix = Path(relative).suffix.lower()
                if relative not in {"SKILL.md", "LICENSE", "LICENSE.txt", "NOTICE", "NOTICE.md", ".skill-state.json"} and suffix not in _TEXT_SUFFIXES:
                    raise SkillError("ZIP contains an unsupported resource type.")
                total += info.file_size
                if total > 2 * 1024 * 1024:
                    raise SkillError("ZIP uncompressed content exceeds the 2 MiB limit.")
                grouped.setdefault(name, []).append((relative, info))
            existing = {item["name"] for item in self.list_skills()}
            duplicates = existing.intersection(grouped)
            if duplicates:
                raise SkillError("Already installed: " + ", ".join(sorted(duplicates)))
            if len(grouped) > _MAX_SKILLS or len(existing) + len(grouped) > _MAX_SKILLS:
                raise SkillError("The skill library is limited to 100 skills.")
            staged: list[tuple[Path, Path]] = []
            promoted: list[Path] = []
            try:
                for name, entries in grouped.items():
                    if len(entries) > _MAX_FILES or sum(info.file_size for _, info in entries) > _MAX_TOTAL:
                        raise SkillError("Skill exceeds its file-count or 4 MiB limit: " + name)
                    staging = Path(tempfile.mkdtemp(prefix=".skill-zip-", dir=self.root))
                    staged.append((staging, self._folder(name)))
                    for relative, info in entries:
                        try:
                            content = archive.read(info)
                        except (RuntimeError, NotImplementedError, zipfile.BadZipFile, OSError, zlib.error) as exc:
                            raise SkillError("ZIP resource could not be read safely.") from exc
                        if len(content) != info.file_size:
                            raise SkillError("ZIP resource size mismatch.")
                        try:
                            decoded = content.decode("utf-8")
                        except UnicodeDecodeError:
                            continue
                        target = staging.joinpath(*PurePosixPath(relative).parts)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(decoded, encoding="utf-8")
                    metadata, _ = _read_skill(staging, require_folder_match=False)
                    if metadata["name"] != name:
                        raise SkillError("Skill name must match ZIP directory: " + name)
                for staging, destination in staged:
                    staging.replace(destination)
                    promoted.append(destination)
            except Exception:
                for staging, _ in staged:
                    if staging.exists():
                        shutil.rmtree(staging, ignore_errors=True)
                for destination in promoted:
                    shutil.rmtree(destination, ignore_errors=True)
                raise
        return {"imported": sorted(grouped), "count": len(grouped)}

    def activate(self, query: str, *, limit: int = 2) -> dict[str, Any]:
        """Select enabled skills by lightweight lexical relevance and load their instructions."""
        query = (query or "")[:4000]
        query_lower = query.lower()
        words = _tokens(query)
        ranked = []
        for item in self.list_skills():
            if not item["enabled"]:
                continue
            name = item["name"]
            name_terms = _tokens(name.replace("-", " "))
            description_terms = _tokens(item["description"])
            alias_terms = set()
            for alias in _SKILL_ALIASES.get(name, set()):
                alias_terms.update(_tokens(alias))
            name_score = 5 * len(words & name_terms)
            description_score = 2 * len(words & description_terms)
            alias_score = len(words & alias_terms)
            phrase_score = 4 if name.replace("-", " ") in query_lower else 0
            score = name_score + description_score + alias_score + phrase_score
            if score:
                ranked.append((score, name_score, name))
        ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
        activated = []
        for _, _, name in ranked[:max(1, min(limit, 3))]:
            folder = self._folder(name)
            metadata, body = _read_skill(folder)
            if len(body) > _MAX_BODY_CONTEXT:
                body = body[:_MAX_BODY_CONTEXT] + "\\n\\n[Skill instructions truncated to fit the model context.]"
            references = []
            candidates = []
            root_markdown = [
                item for item in folder.glob("*.md")
                if item.name.lower() not in {"skill.md", "readme.md", "license.md"}
            ]
            ref_dir = folder / "references"
            reference_files = root_markdown[:]
            if ref_dir.is_dir() and not ref_dir.is_symlink():
                reference_files.extend(ref_dir.glob("*.md"))
            for ref_file in sorted(set(reference_files)):
                if ref_file.is_file() and not ref_file.is_symlink():
                    text = ref_file.read_text(encoding="utf-8", errors="replace")
                    ref_terms = set(re.findall(
                        r"[a-z0-9\u00c0-\u02af\u0400-\u04ff]{2,}",
                        (ref_file.name + " " + text[:4000]).lower(),
                    ))
                    relevance = 2 * len(words & ref_terms)
                    relative_name = ref_file.relative_to(folder).as_posix()
                    candidates.append((relevance, relative_name, text))
            candidates.sort(key=lambda item: (-item[0], item[1]))
            remaining = _MAX_REFERENCE_CONTEXT
            for _, filename, text in candidates[:2]:
                if remaining <= 0:
                    break
                excerpt = text[:remaining]
                references.append({"path": filename, "content": excerpt})
                remaining -= len(excerpt)
            activated.append({
                "name": metadata["name"], "description": metadata["description"],
                "instructions": body, "references": references,
            })
        return {"skills": activated}
