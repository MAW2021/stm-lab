"""Build the floor plan of an application from its git repository.

    python tools/floorplan/floorplan.py                  # -> build/floorplan/<app>-floorplan.html
    python tools/floorplan/floorplan.py --github --tests # also open PRs (gh api) and a test run

The floor plan is one self-contained HTML page: every module of the code is a room, grouped in zones,
with its owner agent, size, last change and links to other rooms; plus the feature schedule, open work
and the revision history (merged PRs). Everything except the room list and the feature list is read
from the repo, so re-running the script after each change keeps the drawing current.

Nothing here is specific to one app: another app gets its own floor plan by copying this folder and
writing its own plan.json (see README.md next to this file). Standard library only.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import fnmatch
import html
import json
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
CODE_EXT = {".py", ".js", ".ts", ".yml", ".yaml", ".ps1", ".sh", ".toml"}
TEXT_EXT = CODE_EXT | {".html", ".md", ".json", ".txt", ".css", ".csv"}


def sh(args, cwd, check=True, timeout=60):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def git(root, *args, check=True):
    return sh(["git", *args], root, check=check)


# ---------------------------------------------------------------- rooms and files
def matches(path: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        return path.startswith(pattern)
    return fnmatch.fnmatch(path, pattern)


def room_of(path: str, rooms) -> str | None:
    """The room whose most specific pattern matches the path."""
    best, score = None, -1
    for r in rooms:
        for p in r["paths"]:
            if matches(path, p) and len(p) > score:
                best, score = r["id"], len(p)
    return best


def count_lines(f: pathlib.Path) -> int:
    if f.suffix.lower() not in TEXT_EXT:
        return 0
    try:
        with f.open("rb") as h:
            return sum(1 for _ in h)
    except OSError:
        return 0


# ---------------------------------------------------------------- AGENTS.md and agent files
def parse_agents(root: pathlib.Path, cfg) -> dict:
    agents = {}
    d = root / cfg.get("agents_dir", ".claude/agents")
    for f in sorted(d.glob("*.md")) if d.is_dir() else []:
        text = f.read_text(encoding="utf-8", errors="replace")
        m = re.match(r"---\s*\n(.*?)\n---", text, re.S)
        meta = {}
        for line in (m.group(1).splitlines() if m else []):
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        name = meta.get("name", f.stem)
        agents[name] = {"name": name, "description": meta.get("description", ""),
                        "model": meta.get("model", ""), "file": f.relative_to(root).as_posix(),
                        "group": "", "owns": "", "tasks": ""}
    am = root / cfg.get("agents_md", "AGENTS.md")
    if am.is_file():
        for line in am.read_text(encoding="utf-8", errors="replace").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 4:
                continue
            m = re.search(r"\[`([\w-]+)`\]", cells[1])
            if m and m.group(1) in agents:
                a = agents[m.group(1)]
                a["group"], a["owns"], a["tasks"] = cells[0], cells[2], cells[3]
    return agents


# ---------------------------------------------------------------- links between rooms
def py_imports(f: pathlib.Path, root: pathlib.Path) -> set[str]:
    """Repo files a Python file imports (relative imports and imports of top-level repo packages)."""
    try:
        tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return set()
    out = set()
    pkg = f.parent

    def resolve(base: pathlib.Path, dotted: str):
        parts = [p for p in dotted.split(".") if p]
        cand = base.joinpath(*parts)
        for c in (cand.with_suffix(".py"), cand / "__init__.py"):
            if c.is_file():
                out.add(c.relative_to(root).as_posix())
                return True
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = pkg
                for _ in range(node.level - 1):
                    base = base.parent
            else:
                base = root
            mod = node.module or ""
            if not (node.level or (root / mod.split(".")[0]).exists()):
                continue
            for alias in node.names:  # from . import x  -> x may be a module
                if not resolve(base, f"{mod}.{alias.name}" if mod else alias.name):
                    resolve(base, mod)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if (root / alias.name.split(".")[0]).exists():
                    resolve(root, alias.name)
    return out


def file_refs(f: pathlib.Path, names: dict) -> set[str]:
    """Repo files a code file names in its text (e.g. a build script naming app.html)."""
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    return {p for base, p in names.items() if base in text}


# ---------------------------------------------------------------- items listed in a room
def room_items(root, spec, files):
    if not spec:
        return None
    items = []
    if "json_names" in spec:
        try:
            data = json.loads((root / spec["json_names"]).read_text(encoding="utf-8"))
            items = [v.get("name", k) if isinstance(v, dict) else k for k, v in data.items()]
        except (OSError, ValueError):
            items = []
    elif "regex" in spec:
        rx = re.compile(spec["regex"])
        for p in files:
            try:
                items += rx.findall((root / p).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
    return {"label": spec.get("label", "items"), "list": items}


def md_status_table(root, spec):
    """Rows of the first markdown table in a file that has a Status column."""
    f = root / spec["file"]
    if not f.is_file():
        return None
    head, rows = None, []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("|"):
            if head and rows:
                break
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if head is None:
            if any(c.lower() == "status" for c in cells):
                head = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        rows.append(dict(zip(head, cells)))
    if not head:
        return None
    return {"title": spec.get("title", spec["file"]), "file": spec["file"], "room": spec.get("room"),
            "columns": head, "rows": rows}


# ---------------------------------------------------------------- GitHub (optional)
def open_prs(root, repo, rooms):
    try:
        raw = sh(["gh", "api", f"repos/{repo}/pulls?state=open&per_page=50"], root, timeout=30)
        prs = json.loads(raw)
    except Exception as e:  # gh missing, offline or no access: the plan still builds
        return None, f"Open pull requests not read ({type(e).__name__})."
    out = []
    for pr in prs:
        try:
            files = json.loads(sh(["gh", "api", f"repos/{repo}/pulls/{pr['number']}/files?per_page=100"],
                                  root, timeout=30))
            paths = [x["filename"] for x in files]
        except Exception:
            paths = []
        out.append({"number": pr["number"], "title": pr["title"], "branch": pr["head"]["ref"],
                    "draft": pr.get("draft", False), "updated": pr["updated_at"][:10],
                    "author": (pr.get("user") or {}).get("login", ""), "url": pr["html_url"],
                    "files": len(paths), "rooms": sorted({room_of(p, rooms) for p in paths} - {None})})
    return out, None


# ---------------------------------------------------------------- build
def build(root: pathlib.Path, cfg_path: pathlib.Path, use_github: bool, run_tests: bool) -> dict:
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    rooms_cfg = cfg["rooms"]
    ids = {r["id"] for r in rooms_cfg}
    warnings = []

    tracked = [p for p in git(root, "ls-files").splitlines() if p]
    ignore = cfg.get("ignore", [])
    files_by_room = {r["id"]: [] for r in rooms_cfg}
    for p in tracked:
        if any(matches(p, g) for g in ignore):
            continue
        rid = room_of(p, rooms_cfg)
        if rid is None:
            warnings.append(f"{p} is in no room: add it to a room in {cfg_path.name}.")
            continue
        files_by_room[rid].append(p)

    agents = parse_agents(root, cfg)

    # links: Python imports + file names in code + links declared in the config
    base_count = {}
    for p in tracked:
        b = pathlib.PurePosixPath(p).name
        base_count[b] = base_count.get(b, 0) + 1
    names = {pathlib.PurePosixPath(p).name: p for p in tracked   # distinctive file names only
             if base_count[pathlib.PurePosixPath(p).name] == 1 and "." in p and len(pathlib.PurePosixPath(p).name) > 6
             and not pathlib.PurePosixPath(p).name.startswith("__")}
    edges = {}

    def add_edge(a, b, kind, why):
        if a and b and a != b:
            e = edges.setdefault((a, b), {"from": a, "to": b, "kinds": set(), "why": []})
            e["kinds"].add(kind)
            if why not in e["why"]:
                e["why"].append(why)

    for rid, plist in files_by_room.items():
        for p in plist:
            f = root / p
            if f.suffix == ".py":
                for q in py_imports(f, root):
                    add_edge(rid, room_of(q, rooms_cfg), "imports", f"{p} imports {q}")
            if f.suffix in CODE_EXT:
                for q in file_refs(f, {b: x for b, x in names.items() if x != p}):
                    add_edge(rid, room_of(q, rooms_cfg), "uses", f"{p} names {q}")
    for l in cfg.get("links", []):
        if l["from"] in ids and l["to"] in ids:
            add_edge(l["from"], l["to"], "declared", l.get("label", ""))
        else:
            warnings.append(f"Link {l['from']} -> {l['to']} names a room that does not exist.")

    # rooms
    since30 = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    rooms = []
    for r in rooms_cfg:
        plist = files_by_room[r["id"]]
        gen = set(r.get("generated", []))
        flist = [{"path": p, "lines": count_lines(root / p), "generated": p in gen} for p in plist]
        last = None
        if plist:
            out = git(root, "log", "-1", "--format=%h|%ad|%s", "--date=short", "--", *plist, check=False).strip()
            if out:
                h, d, s = out.split("|", 2)
                last = {"hash": h, "date": d, "subject": s}
            n30 = git(root, "rev-list", "--count", f"--since={since30}", "HEAD", "--", *plist, check=False).strip()
        else:
            n30 = "0"
            warnings.append(f"Room '{r['name']}' has no files.")
        owner = r.get("owner", "")
        if owner and owner not in agents:
            warnings.append(f"Room '{r['name']}': owner {owner} has no agent file.")
        elif owner and agents[owner]["owns"]:
            owns = agents[owner]["owns"]
            hit = any(pathlib.PurePosixPath(p).name in owns or p.rstrip("/") in owns for p in r["paths"])
            if not hit:
                warnings.append(f"Room '{r['name']}': AGENTS.md does not list its files under {owner}.")
        rooms.append({
            "id": r["id"], "zone": r["zone"], "name": r["name"], "owner": owner, "shared": r.get("shared", []),
            "note": r.get("note", ""), "files": flist,
            "lines": sum(x["lines"] for x in flist if not x["generated"]),
            "generated_lines": sum(x["lines"] for x in flist if x["generated"]),
            "last": last, "commits30": int(n30 or 0),
            "items": room_items(root, r.get("items"), plist),
        })

    # revisions: merged PRs on the current branch, newest first
    revisions = []
    log = git(root, "log", "--merges", "--first-parent", "--format=%H|%h|%ad|%s|%b%x1e", "--date=short")
    for rec in log.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        full, h, d, subj, body = (rec.split("|", 4) + [""])[:5]
        m = re.match(r"Merge pull request #(\d+) from [^/]+/(\S+)", subj)
        changed = [p for p in git(root, "diff", "--name-only", f"{full}^1", full, check=False).splitlines() if p]
        revisions.append({"pr": int(m.group(1)) if m else None, "branch": m.group(2) if m else "",
                          "hash": h, "date": d, "title": (body.strip().splitlines() or [subj])[0],
                          "files": len(changed),
                          "rooms": sorted({room_of(p, rooms_cfg) for p in changed} - {None})})
    recent = []
    for line in git(root, "log", "-12", "--no-merges", "--format=%h|%ad|%s", "--date=short").splitlines():
        h, d, s = line.split("|", 2)
        changed = [p for p in git(root, "show", "--name-only", "--format=", h, check=False).splitlines() if p]
        recent.append({"hash": h, "date": d, "subject": s,
                       "rooms": sorted({room_of(p, rooms_cfg) for p in changed} - {None})})

    app = dict(cfg["app"])
    v = app.pop("version", None)
    app["version"] = ""
    if v:
        try:
            m = re.search(v["regex"], (root / v["file"]).read_text(encoding="utf-8", errors="replace"))
            app["version"] = m.group(1) if m else ""
        except OSError:
            pass
    head = git(root, "log", "-1", "--format=%h|%ad|%s", "--date=short").strip().split("|", 2)
    app.update({"branch": git(root, "rev-parse", "--abbrev-ref", "HEAD").strip(),
                "commit": head[0], "commit_date": head[1], "commit_subject": head[2],
                "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")})

    prs, note = (None, "Open pull requests not read (run with --github).")
    if use_github and app.get("repo"):
        prs, note = open_prs(root, app["repo"], rooms_cfg)
    if note:
        warnings.append(note)

    tests = None
    if run_tests and cfg.get("test_command"):
        r = subprocess.run(cfg["test_command"], cwd=root, shell=True, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        lines = [x for x in (r.stdout + r.stderr).strip().splitlines() if x.strip()]
        tests = {"command": cfg["test_command"], "ok": r.returncode == 0,
                 "summary": lines[-1].strip("= ") if lines else "", "commit": app["commit"]}

    return {
        "app": app, "groups": cfg.get("groups", []), "zones": cfg["zones"], "rooms": rooms,
        "agents": agents,
        "links": [{**e, "kinds": sorted(e["kinds"])} for e in edges.values()],
        "features": cfg.get("features", []),
        "status_tables": [t for t in (md_status_table(root, s) for s in cfg.get("status_tables", [])) if t],
        "revisions": revisions, "recent": recent, "open_prs": prs, "tests": tests, "warnings": warnings,
    }


def render(data: dict, standalone: bool) -> str:
    tpl = (HERE / "template.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = (tpl.replace("/*PLAN_DATA*/null", blob)
            .replace("__APP_NAME__", html.escape(data["app"]["name"])))
    if not standalone:  # body for a Claude artifact, which adds its own <html>/<head>
        return page.replace("<!--BODY-->", "")
    return ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\">\n"
            + page.replace("<!--BODY-->", "</head><body>") + "\n</body></html>\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=str(HERE / "plan.json"))
    ap.add_argument("--repo", default=None, help="repo root (default: git top level of the config)")
    ap.add_argument("--out", default=None, help="output folder (default: <repo>/build/floorplan)")
    ap.add_argument("--github", action="store_true", help="read open pull requests with gh api")
    ap.add_argument("--tests", action="store_true", help="run the config's test_command and show the result")
    a = ap.parse_args(argv)
    cfg = pathlib.Path(a.config).resolve()
    root = pathlib.Path(a.repo or sh(["git", "rev-parse", "--show-toplevel"], cfg.parent).strip()).resolve()
    data = build(root, cfg, a.github, a.tests)
    out = pathlib.Path(a.out) if a.out else root / "build" / "floorplan"
    out.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", data["app"]["name"].lower()).strip("-")
    (out / f"{slug}-floorplan.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / f"{slug}-floorplan.html").write_text(render(data, True), encoding="utf-8")   # offline file
    (out / f"{slug}-floorplan.embed.html").write_text(render(data, False), encoding="utf-8")  # artifact body
    print(f"floor plan: {out / (slug + '-floorplan.html')}  ({len(data['rooms'])} rooms, "
          f"{len(data['links'])} links, {len(data['warnings'])} notes)")
    for w in data["warnings"]:
        print("  note:", w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
