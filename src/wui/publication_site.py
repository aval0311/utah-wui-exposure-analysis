"""Read the reviewed static site as one unit. Never derive it from a Folium export."""

import hashlib
import json
import posixpath
import re
from html.parser import HTMLParser
from pathlib import PureWindowsPath
from urllib.parse import unquote, urlsplit

from .dashboard import INVENTORY, LAYERS, TABLES, check_dashboard
from .ml_manifest import hosted_manifest

PAGES = ("", "ml/", "history/", "forecasting/")
BUNDLES = ("assets/app.js", "assets/performance.css", "assets/vendor/leaflet.js",
           "assets/vendor/leaflet.css", "assets/vendor/leaflet.markercluster.js",
           "assets/vendor/MarkerCluster.css", "assets/vendor/MarkerCluster.Default.css")
MANIFESTS = ("ml/release_manifest.json", "history/manifest.json",
             "forecasting/manifest.json", "assets/vendor/SOURCES.json")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_png(data, name):
    if (not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or b"IDAT" not in data
            or not data.endswith(b"IEND\xaeB\x60\x82")):
        raise ValueError(f"Invalid or truncated PNG {name}")


def read_file(root, name):
    """Only read ordinary files under the selected root, including on Windows."""
    if PureWindowsPath(name).anchor or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe path {name!r}")
    path = root
    for part in name.split("/"):
        path /= part
        if part in ("", ".", "..") or path.is_symlink() or path.is_junction():
            raise ValueError(f"Unsafe path {name!r}")
    if not path.is_file():
        raise ValueError(f"Missing file {name}")
    return path.read_bytes()


class Page(HTMLParser):
    """Collect actual navigation links, local resources and fragment targets."""

    def __init__(self, content):
        super().__init__()
        self.nav = False
        self.menus = self.current = 0
        self.links = []
        self.resources = set()
        self.ids = set()
        self.inputs = {}
        self.feed(content.decode("utf-8"))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if "id" in attrs:
            if attrs["id"] in self.ids and attrs["id"].startswith(("wui-", "map_")):
                raise ValueError(f"Duplicate dashboard id {attrs['id']}")
            self.ids.add(attrs["id"])
            if tag == "input":
                self.inputs[attrs["id"]] = attrs
        if tag == "nav" and "portfolio-phase-nav" in attrs.get("class", "").split():
            self.menus += 1
            self.nav = True
        if self.nav and tag == "span" and attrs.get("aria-current") == "page":
            self.current += 1
        if self.nav and tag == "a":
            self.links.append(attrs.get("href", ""))
        for key in ("src", "href"):
            if attrs.get(key):
                self.resources.add(attrs[key])

    def handle_endtag(self, tag):
        if tag == "nav":
            self.nav = False


def check_pages(site):
    pages = {p + "index.html": Page(site[p + "index.html"]) for p in PAGES}
    for path, page in pages.items():
        expected = [("../" if "/" in path else "./") + p
                    for p in PAGES if p + "index.html" != path]
        if (page.menus, page.current, page.nav) != (1, 1, False) or sorted(page.links) != sorted(expected):
            raise ValueError(f"Check the four project routes in {path}")
        for link in page.resources:
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = path
            if url.path:
                target = posixpath.join(posixpath.dirname(path), unquote(url.path))
                if target.endswith("/"):
                    target += "index.html"
                target = posixpath.normpath(target)
            if target not in site:
                raise ValueError(f"Missing local resource in {path}: {link}")
            if url.fragment and target in pages and unquote(url.fragment) not in pages[target].ids:
                raise ValueError(f"Missing anchor in {path}: {link}")

    home = pages["index.html"]
    if set(BUNDLES) - {urlsplit(link).path for link in home.resources}:
        raise ValueError("Missing dashboard script or stylesheet reference")
    app = site["assets/app.js"].decode("utf-8")
    maps = [key for key in home.ids if re.fullmatch(r"map_[0-9a-f]+", key)]
    if len(maps) != 1 or maps[0] not in app:
        raise ValueError("The dashboard and split asset loader do not match")
    return home


def reviewed_site(repository, *, ml_index=None, inventory=None):
    """Verify all four pages, optionally using a freshly rendered ML entry page."""
    docs = repository / "docs"
    if docs.is_symlink() or docs.is_junction():
        raise ValueError("Expected a local docs directory")
    names = (".nojekyll", "index.html", "assets/app.js", "assets/performance.css", "assets/hazard.png")
    site = {name: read_file(docs, name) for name in names}
    check_png(site["assets/hazard.png"], "assets/hazard.png")
    if not site["assets/performance.css"].strip():
        raise ValueError("Empty dashboard stylesheet")

    for name in MANIFESTS:
        site[name] = read_file(docs, name)
        if name == "ml/release_manifest.json":
            manifest = hosted_manifest(site[name])
        else:
            manifest = json.loads(site[name])
        records = manifest.get("files", manifest)
        entries = records.items() if isinstance(records, dict) else ((r["path"], r) for r in records)
        for relative, record in entries:
            path = posixpath.dirname(name) + "/" + relative
            if path == "ml/index.html" and ml_index is not None:
                data = ml_index
            else:
                data = read_file(docs, path)
            if path in site or len(data) != record["bytes"] or digest(data) != record["sha256"]:
                raise ValueError(f"Duplicate or mismatched site file {path}")
            site[path] = data

    # These ten layers are fetched on demand and invisible to an HTML link checker.
    for layer in LAYERS:
        name = f"assets/data/{layer}.json"
        site[name] = read_file(docs, name)
    # A changed release layout requires review. Never silently drop or copy extra files.
    actual = {p.relative_to(docs).as_posix() for p in docs.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts}
    if ml_index is not None:
        # A rebuild must also work when the generated file is absent.
        actual.add("ml/index.html")
    if actual != site.keys():
        raise ValueError(f"Unreviewed site inventory: {sorted(actual ^ site.keys())}")
    home = check_pages(site)
    if inventory is None:
        inventory = json.loads(read_file(repository, INVENTORY))
    tables = {key: read_file(repository, "outputs/tables/" + key) for key in TABLES}
    check_dashboard(site, home, inventory, tables)
    return {"docs/" + name: data for name, data in site.items()}
