"""Read current main refs and compare them to the Atlas using the agent's own Git access."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

OWNER = "https://github.com/Ndyspleasure/"
ATLAS = OWNER + "vanillate-agent-hub"
CATALOG_FILE = Path(__file__).with_name("catalog") / "vanillate.json"
PIN = re.compile(
    re.escape(OWNER) + r"([A-Za-z0-9][A-Za-z0-9_.-]*)/(?:blob|tree)/([0-9a-f]{40})/(.+)"
)


def git(directory, *args):
    return subprocess.run(
        ["git", *args],
        cwd=directory,
        capture_output=True,
        check=True,
        timeout=60,
        env=os.environ | {"GIT_TERMINAL_PROMPT": "0"},
    ).stdout


def fetch(directory, url, ref):
    git(
        directory,
        "fetch",
        "--quiet",
        "--no-tags",
        "--depth=1",
        "--filter=blob:none",
        url,
        ref,
    )
    return git(directory, "rev-parse", "FETCH_HEAD").decode().strip()


def changes(paths, tracked):
    impacted = {
        scope + "/" + node
        for path in paths
        for scope, node, location in tracked
        if path == location or path.startswith(location + "/")
    }
    return {
        "changed_path_count": len(paths),
        "paths_sample": paths[:30],
        "review_nodes": sorted(impacted),
    }


def rank_nodes(nodes, query, limit=5, kind=None, authority=None):
    phrase = " ".join(query.casefold().split())
    terms = list(dict.fromkeys(phrase.split()))
    if not terms:
        return []
    full_matches = []
    partial_matches = []
    for node in nodes:
        if kind and node.get("kind") != kind:
            continue
        if authority and node.get("authority") != authority:
            continue
        rid = str(node.get("id", "")).casefold()
        name = str(node.get("name", "")).casefold()
        locator = str(node.get("locator", "")).casefold()
        summary = str(node.get("summary", "")).casefold()
        source = str(node.get("source", "")).casefold()
        rkind = str(node.get("kind", "")).casefold()
        rauth = str(node.get("authority", "")).casefold()
        haystack = f"{rid} {name} {locator} {summary} {source} {rkind} {rauth}"
        matched = [term for term in terms if term in haystack]
        if not matched:
            continue
        score = 0
        if rid == phrase:
            score += 120
        if name == phrase:
            score += 90
        if phrase in rid or phrase in name or phrase in locator:
            score += 50
        elif phrase in summary or phrase in source:
            score += 30
        for term in matched:
            if term in rid:
                score += 16
            if term in name:
                score += 12
            if term in locator:
                score += 10
            if term in summary:
                score += 6
            if term in source or term in rkind or term in rauth:
                score += 4
        if len(matched) == len(terms):
            full_matches.append((-score, rid, node))
        else:
            partial_matches.append((-len(matched), -score, rid, node))
    if full_matches:
        full_matches.sort(key=lambda entry: (entry[0], entry[1]))
        return [entry[2] for entry in full_matches[:limit]]
    if len(terms) > 1 and partial_matches:
        partial_matches.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        return [entry[3] for entry in partial_matches[:limit]]
    return []


def load_local_catalog():
    if not CATALOG_FILE.is_file():
        raise FileNotFoundError("Bundled Vanillate catalog not found")
    return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))


def list_catalog_projects():
    return [
        {"id": entry["id"], "name": entry["name"], "context_source": "local_catalog"}
        for entry in load_local_catalog()
    ]


def catalog_map(project, kind=None):
    for entry in load_local_catalog():
        if entry["id"] == project:
            nodes = [
                node for node in entry["nodes"] if not kind or node.get("kind") == kind
            ]
            node_ids = {node["id"] for node in nodes}
            links = [
                edge
                for edge in entry["links"]
                if not kind or edge["origin"] in node_ids or edge["target"] in node_ids
            ]
            return {
                "context_source": "local_catalog",
                "name": entry["name"],
                "nodes": nodes,
                "links": links,
                "events": [],
            }
    raise ValueError("Project has no versioned Git catalog")


def catalog_resource(project, resource_id):
    for entry in load_local_catalog():
        if entry["id"] != project:
            continue
        nodes_by_id = {node["id"]: node for node in entry["nodes"]}
        node = nodes_by_id.get(resource_id)
        if not node:
            raise KeyError(resource_id)
        links = []
        for edge in entry["links"]:
            if edge["origin"] == resource_id or edge["target"] == resource_id:
                outgoing = edge["origin"] == resource_id
                related_id = edge["target"] if outgoing else edge["origin"]
                related = nodes_by_id.get(related_id, {})
                evidence = nodes_by_id.get(edge["evidence"], {})
                links.append(
                    {
                        "kind": edge["kind"],
                        "origin": edge["origin"],
                        "target": edge["target"],
                        "direction": "outgoing" if outgoing else "incoming",
                        "related_id": related_id,
                        "related_name": related.get("name", related_id),
                        "related_locator": related.get("locator", ""),
                        "evidence": evidence.get("locator", edge["evidence"]),
                    }
                )
        return {
            "context_source": "local_catalog",
            "project": project,
            "resource": {
                **node,
                "changes": [],
                "freshness": "unverified_catalog",
                "validation": "catalog",
                "links": links,
                "inferences": [],
            },
        }
    raise ValueError("Project has no versioned Git catalog")


def inspect(root, repo, baseline, tracked):
    directory = root / repo
    directory.mkdir()
    git(directory, "init", "--bare", "--quiet")
    url = OWNER + repo + ".git"
    head = fetch(directory, url, "refs/heads/main")
    report = {
        "repository": repo,
        "branch": "main",
        "mapped_commit": baseline,
        "head": head,
    }
    if head == baseline:
        return report | {"state": "current"}
    report["state"] = "changed"
    try:
        fetch(directory, url, baseline)
        raw = git(
            directory,
            "diff",
            "--name-only",
            "-z",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            baseline,
            head,
            "--",
        )
        paths = [os.fsdecode(path) for path in raw.split(b"\0") if path]
        report.update(changes(paths, tracked))
    except (subprocess.SubprocessError, OSError):
        report["detail"] = "diff_unavailable"
    return report


def check(project=None, query=None, *, limit=5, kind=None, authority=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        atlas = root / "catalog"
        atlas.mkdir()
        git(atlas, "init", "--bare", "--quiet")
        catalog_source = "git_main"
        commit = None
        try:
            commit = fetch(atlas, ATLAS + ".git", "refs/heads/main")
            catalog = json.loads(
                git(atlas, "show", commit + ":hub/catalog/vanillate.json")
            )
        except (OSError, subprocess.SubprocessError):
            catalog = load_local_catalog()
            catalog_source = "local_checkout"
        selected = [m for m in catalog if not project or m["id"] == project]
        if not selected:
            raise ValueError("Project has no versioned Git catalog")
        tracked = {}
        for entry in selected:
            for node in entry["nodes"]:
                for value in {node["source"], node["locator"]}:
                    match = PIN.fullmatch(value)
                    if match:
                        repo, sha, location = match.groups()
                        tracked.setdefault((repo, sha), []).append(
                            (entry["id"], node["id"], location)
                        )
        items = list(enumerate(sorted(tracked.items())))

        def _inspect_one(item):
            index, ((repo, sha), nodes) = item
            work = root / str(index)
            work.mkdir()
            try:
                return inspect(work, repo, sha, nodes)
            except (OSError, subprocess.SubprocessError):
                return {
                    "repository": repo,
                    "mapped_commit": sha,
                    "state": "unverified",
                }

        max_workers = max(1, min(4, len(items)))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            results = list(pool.map(_inspect_one, items))

        report = {
            "context_source": "git_snapshot",
            "catalog_source": catalog_source,
            "catalog_commit": commit,
            "repositories": results,
        }
        if query is not None:
            all_nodes = [n for m in selected for n in m["nodes"]]
            matches = rank_nodes(
                all_nodes, query, limit=limit, kind=kind, authority=authority
            )
            report["resources"] = matches
            ids = {n["id"] for n in matches}
            report["links"] = [
                edge
                for m in selected
                for edge in m["links"]
                if edge["origin"] in ids or edge["target"] in ids
            ][:20]
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", help="Optional versioned Atlas project ID")
    args = parser.parse_args()
    try:
        report = check(args.project)
    except (ValueError, OSError, subprocess.SubprocessError):
        parser.exit(
            1, "Catalog main unavailable or project not mapped. Freshness unverified.\n"
        )
    print(json.dumps(report, ensure_ascii=True, indent=2))
    if any(
        r["state"] == "unverified" or r.get("detail") for r in report["repositories"]
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
