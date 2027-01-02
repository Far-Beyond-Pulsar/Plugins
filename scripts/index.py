#!/usr/bin/env python3
"""Write index.json, the one file the editor reads, from packages/*.json.

A person writes only where a package is. Everything else is read from the files
of its newest release. This script only reads files over the GitHub API: it
never clones, builds or runs anything of a package, since anyone can ask to be
listed.

    python3 -I scripts/index.py            write index.json (needs GITHUB_TOKEN)
    python3 -I scripts/index.py --check    check packages/*.json only, offline
"""

import base64
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request

FOLDER = "packages"
INDEX = "index.json"
CATEGORIES = ("languages", "rendering", "gameplay", "assets", "editor-tools")
ICON_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
KEYS = {"id", "repo_url", "folder", "replaced_by", "withdrawn"}

MAX_ENTRY = 16 * 1024
MAX_TOML = 256 * 1024
MAX_ICON = 32 * 1024
MAX_PLUGINS = 16
MAX_NAME = 100
MAX_DESCRIPTION = 500

ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
REPO = re.compile(r"(?:https://github\.com/)?([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?")


class Invalid(Exception):
    """A listing or a package that cannot be listed. Only it is left out."""


class Unreachable(Exception):
    """GitHub did not answer. What was read before is kept."""


def check_path(path):
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts):
        raise Invalid(f"`{path}` is not a folder of the repository")
    return path


def entry_of(data):
    """A hand-written file of packages/, checked."""
    if len(data) > MAX_ENTRY:
        raise Invalid("it is too large")
    try:
        entry = json.loads(data)
    except ValueError as error:
        raise Invalid(f"it is no JSON: {error}") from None
    if not isinstance(entry, dict):
        raise Invalid("it is no object")
    unknown = sorted(set(entry) - KEYS)
    if unknown:
        raise Invalid(f"unknown keys {unknown}: the rest is read from the package")
    for key in ("id", "repo_url"):
        if not isinstance(entry.get(key), str):
            raise Invalid(f"it needs `{key}`")
    if not ID.fullmatch(entry["id"]):
        raise Invalid("`id` is not a package id")
    if not REPO.fullmatch(entry["repo_url"]):
        raise Invalid("`repo_url` is not a GitHub repository")
    if "folder" in entry:
        if not isinstance(entry["folder"], str):
            raise Invalid("`folder` is not text")
        check_path(entry["folder"])
    other = entry.get("replaced_by")
    if other is not None and not (isinstance(other, str) and ID.fullmatch(other) and other != entry["id"]):
        raise Invalid("`replaced_by` is not the id of another package")
    withdrawn = entry.get("withdrawn", [])
    if not isinstance(withdrawn, list) or not all(isinstance(v, str) and VERSION.fullmatch(v) for v in withdrawn):
        raise Invalid("`withdrawn` is a list of versions like 1.4.0")
    return entry


def newest(tags, package, withdrawn):
    """The (version, commit) of the newest release, as the engine chooses it:
    the `<id>-v1.0.0` tags when the repository has them, else the `v1.0.0` ones."""
    own, plain = [], []
    for tag, commit in tags:
        if tag.startswith("v"):
            found, version = plain, tag[1:]
        else:
            name, _, version = tag.rpartition("-v")
            if name != package:
                continue
            found = own
        match = VERSION.fullmatch(version)
        if match:
            order = tuple(int(match.group(n)) for n in (1, 2, 3))
            found.append((order, match.group(4) is None, version, commit))
    releases = [r for r in (own or plain) if r[1] and r[2] not in withdrawn]
    if not releases:
        raise Invalid("it has no release: a tag like v1.0.0")
    _, _, version, commit = max(releases)
    return version, commit


class GitHub:
    def __init__(self, token):
        self.token = token

    def get(self, path, most, accept="application/vnd.github+json"):
        """The body of an API path, or None when there is nothing there."""
        request = urllib.request.Request(f"https://api.github.com/{path}")
        request.add_header("Accept", accept)
        request.add_header("User-Agent", "pulsar-package-index")
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read(most + 1)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise Unreachable(f"GitHub answered {error.code} for {path}") from None
        except OSError as error:
            raise Unreachable(f"GitHub did not answer: {error}") from None
        if len(data) > most:
            raise Invalid(f"{path} is too large")
        return data

    def tags(self, repo):
        tags = []
        for page in range(1, 11):
            data = self.get(f"repos/{repo}/tags?per_page=100&page={page}", 4 * 1024 * 1024)
            if data is None:
                raise Invalid(f"there is no public repository {repo}")
            found = json.loads(data)
            tags += [(tag["name"], tag["commit"]["sha"]) for tag in found]
            if len(found) < 100:
                break
        return tags

    def date(self, repo, commit):
        data = self.get(f"repos/{repo}/commits/{commit}", 16 * 1024 * 1024)
        return None if data is None else json.loads(data)["commit"]["committer"]["date"][:10]

    def file(self, repo, commit, path, most):
        path = urllib.parse.quote(path)
        return self.get(f"repos/{repo}/contents/{path}?ref={commit}", most, "application/vnd.github.raw+json")


def line(value, most=MAX_NAME):
    if not isinstance(value, str):
        return ""
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text if len(text) <= most else text[:most].rstrip() + "…"


def https(value):
    ok = isinstance(value, str) and value.startswith("https://") and len(value) <= MAX_DESCRIPTION
    ok = ok and len(value) > 8 and value[8] != "/" and not any(c.isspace() or not c.isprintable() for c in value)
    return value if ok else None


def toml_of(github, repo, commit, path):
    data = github.file(repo, commit, path, MAX_TOML)
    if data is None:
        return None
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise Invalid(f"{path} cannot be read: {error}") from None


def listing_of(github, entry):
    """Everything the index says about one package."""
    match = REPO.fullmatch(entry["repo_url"])
    repo = f"{match.group(1)}/{match.group(2)}"
    folder = entry.get("folder")
    base = f"{folder}/" if folder else ""
    withdrawn = entry.get("withdrawn", [])
    version, commit = newest(github.tags(repo), entry["id"], set(withdrawn))

    manifest = toml_of(github, repo, commit, f"{base}pulsar-package.toml")
    if manifest is None:
        raise Invalid(f"release {version} has no pulsar-package.toml")
    if manifest.get("id") != entry["id"]:
        raise Invalid(f"release {version} holds `{line(manifest.get('id'))}`, not `{entry['id']}`")
    plugins = manifest.get("plugins", [])
    if not isinstance(plugins, list) or len(plugins) > MAX_PLUGINS:
        raise Invalid("`plugins` is not a short list of folders")

    name = line(manifest.get("name"))
    description = line(manifest.get("description"), MAX_DESCRIPTION)
    license_ = line(manifest.get("license"))
    links, extensions, icon = {}, [], None
    for plugin in plugins:
        if not isinstance(plugin, str):
            raise Invalid("`plugins` is not a short list of folders")
        at = base + check_path(plugin)
        descriptor = toml_of(github, repo, commit, f"{at}/pulsar-plugin.toml") or {}
        cargo = (toml_of(github, repo, commit, f"{at}/Cargo.toml") or {}).get("package", {})
        name = name or line(descriptor.get("name"))
        description = description or line(descriptor.get("description"), MAX_DESCRIPTION)
        license_ = license_ or line(cargo.get("license"))
        for key in ("documentation", "homepage", "repository", "issues"):
            link = https(descriptor.get(key)) or (key in ("homepage", "repository") and https(cargo.get(key)))
            if link:
                links.setdefault(key, link)
        contributes = descriptor.get("contributes", {})
        for extension in contributes.get("extensions", []) if isinstance(contributes, dict) else []:
            extension = line(extension).lstrip(".").lower()
            if re.fullmatch(r"[a-z0-9._+-]{1,32}", extension) and extension not in extensions:
                extensions.append(extension)
        icon = icon or icon_of(github, repo, commit, at, descriptor.get("icon"))

    # As on the plugin's page: Cargo has no field for problems, and a homepage
    # that is the repository is not one of its own.
    address = links.get("repository", "").rstrip("/")
    if "issues" not in links and address.startswith("https://github.com/"):
        links["issues"] = f"{address.removesuffix('.git')}/issues"
    if links.get("homepage", "").rstrip("/") == address:
        links.pop("homepage", None)

    categories = manifest.get("categories", [])
    listing = {
        "id": entry["id"],
        "name": name or entry["id"],
        "description": description,
        "author": repo.split("/")[0],
        "repo_url": f"https://github.com/{repo}",
        "folder": folder,
        "license": license_,
        "version": version,
        "released": github.date(repo, commit),
        "engine": line(manifest.get("engine")),
        "has_code": bool(plugins),
        "categories": [c for c in CATEGORIES if isinstance(categories, list) and c in categories],
        "contributes": {"extensions": extensions} if extensions else None,
        "links": links,
        "icon": icon,
        "replaced_by": entry.get("replaced_by"),
        "withdrawn": withdrawn,
    }
    return {key: value for key, value in listing.items() if value not in (None, "", [], {})}


def icon_of(github, repo, commit, folder, name):
    if not isinstance(name, str):
        return None
    form = ICON_FORMATS.get(os.path.splitext(name)[1].lower())
    if form is None:
        return None
    try:
        data = github.file(repo, commit, f"{folder}/{check_path(name)}", MAX_ICON)
    except Invalid as why:
        print(f"warning: icon left out: {why}", file=sys.stderr)
        return None
    return None if data is None else {"format": form, "data": base64.b64encode(data).decode("ascii")}


def read_entries(root):
    """The hand-written files, and what is wrong with the ones left out."""
    entries, problems, seen = [], [], set()
    folder = os.path.join(root, FOLDER)
    names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                raise Invalid("it is a link")
            with open(path, "rb") as file:
                entry = entry_of(file.read(MAX_ENTRY + 1))
            if entry["id"] in seen:
                raise Invalid(f"`{entry['id']}` is listed already")
            seen.add(entry["id"])
            entries.append(entry)
        except Invalid as why:
            problems.append(f"{FOLDER}/{name}: {why}")
    return entries, problems


def bare(entry):
    """What is said of a package whose releases cannot be listed, so that the
    editor still knows which of them are withdrawn."""
    match = REPO.fullmatch(entry["repo_url"])
    listing = {
        "id": entry["id"],
        "name": entry["id"],
        "author": match.group(1),
        "repo_url": f"https://github.com/{match.group(1)}/{match.group(2)}",
        "folder": entry.get("folder"),
        "replaced_by": entry.get("replaced_by"),
        "withdrawn": entry["withdrawn"],
    }
    return {key: value for key, value in listing.items() if value is not None}


def index_of(github, entries, before):
    """The new index. A package GitHub could not be asked about keeps what
    `before`, the last index by id, says of it."""
    packages, problems = [], []
    for entry in sorted(entries, key=lambda entry: entry["id"]):
        try:
            packages.append(listing_of(github, entry))
        except Invalid as why:
            problems.append(f"{entry['id']}: {why}")
            if entry.get("withdrawn"):
                packages.append(bare(entry))
        except Exception as why:
            # GitHub did not answer, or a package's files are odd in a way that
            # is not checked for: one package must not stop the index.
            problems.append(f"{entry['id']}: {why!r}")
            if entry["id"] in before:
                kept = dict(before[entry["id"]])
                for key in ("replaced_by", "withdrawn"):
                    # These are the list's to say, also while GitHub does not answer.
                    kept.pop(key, None)
                    if entry.get(key):
                        kept[key] = entry[key]
                packages.append(kept)
            elif entry.get("withdrawn"):
                packages.append(bare(entry))
    return {"packages": packages}, problems


def main(argv):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    entries, problems = read_entries(root)
    if "--check" in argv:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1 if problems else 0
    path = os.path.join(root, INDEX)
    try:
        with open(path, "rb") as file:
            before = {package["id"]: package for package in json.load(file)["packages"]}
    except (OSError, ValueError, KeyError, TypeError):
        before = {}
    index, more = index_of(GitHub(os.environ.get("GITHUB_TOKEN")), entries, before)
    for problem in problems + more:
        print(f"warning: left out or kept as before: {problem}", file=sys.stderr)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(index, file, indent=1, ensure_ascii=False)
        file.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
