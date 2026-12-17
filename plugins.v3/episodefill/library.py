from pathlib import Path
from urllib.parse import urlsplit

import requests


def directories(config):
    result = {}
    for entry in config:
        raw = entry.get("library_path")
        if not raw or entry.get("library_storage", "local") != "local":
            continue
        root = Path(raw)
        if not root.is_absolute() or root == Path("/") or ".." in root.parts:
            continue
        label = entry.get("name") or root.name
        result.setdefault(str(root), []).append(label)
    return {path: " / ".join(dict.fromkeys(names)) for path, names in result.items()}


def scopes(selected, folders, available):
    if not isinstance(selected, list):
        raise ValueError("请重新选择媒体库")
    paths = []
    for value in selected:
        if value not in available:
            raise ValueError("所选媒体库已经变更，请重新选择")
        paths.append(Path(value))
    for line in folders.splitlines():
        if line.strip():
            paths.append(Path(line.strip()))
    result = []
    for path in paths:
        if (
            not path.is_absolute()
            or ".." in path.parts
            or path.is_symlink()
            or not path.is_dir()
        ):
            raise ValueError("检查媒体库路径及挂载权限")
        path = path.resolve()
        if path == Path("/") or any(
            path.is_relative_to(Path(x))
            for x in ("/config", "/app", "/proc", "/sys", "/dev", "/etc", "/run")
        ):
            raise ValueError("请选择媒体文件夹")
        if any(path.is_relative_to(old) for old in result):
            continue
        result = [old for old in result if not old.is_relative_to(path)] + [path]
    if not result:
        raise ValueError("请选择媒体库或填写文件夹")
    return result


def client(config):
    host = config["host"].rstrip("/")
    if "://" not in host:
        host = "http://" + host
    u = urlsplit(host)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username
        or u.query
        or u.fragment
    ):
        raise ValueError("Emby 地址无效")
    if not host.endswith("/emby"):
        host += "/emby"
    session = requests.Session()
    session.trust_env = False

    def call(path="Items", method="GET", **params):
        r = session.request(
            method,
            host + "/" + path,
            params=params,
            headers={"X-Emby-Token": config["apikey"]},
            timeout=35,
            allow_redirects=False,
        )
        if not 200 <= r.status_code < 300:
            raise ValueError("Emby " + str(r.status_code))
        if method == "GET":
            return r.json() if path == "Library/VirtualFolders" else r.json()["Items"]

    return call


def bindings(libraries, available, roots):
    """Require unique folder mapping. Never infer the selected scope from a title."""
    candidates = []
    for lib in libraries:
        if lib.get("CollectionType") not in ("tvshows", "movies"):
            continue
        for location in lib.get("Locations", []):
            remote = Path(location)
            if not remote.is_absolute() or ".." in remote.parts:
                continue
            pool = {Path(p) for p in available} | set(roots)
            exact = [p for p in pool if p == remote]
            same = [p for p in pool if p.name == remote.name]
            local = exact or same
            if len(local) == 1:
                candidates.append((lib, remote, local[0]))
    for lib, remote, local in candidates:
        if sum(other == local for _, _, other in candidates) != 1:
            continue
        for scope in roots:
            if scope.is_relative_to(local) or local.is_relative_to(scope):
                yield lib, remote, local, scope


def translate(path, remote, local, scope):
    path = Path(path)
    if not path.is_relative_to(remote) or ".." in path.parts:
        return None
    f = local / path.relative_to(remote)
    if f.is_symlink() or not f.is_file():
        return None
    resolved = f.resolve()
    if not resolved.is_relative_to(local.resolve()) or not resolved.is_relative_to(
        scope
    ):
        return None
    return resolved
