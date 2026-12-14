"""The event graph: events linked to their type, category, candidate channels, source and asset.

Built from already-classified event records on each request. Node ids are prefixed by kind so
they cannot collide. Channel edges are labelled ``candidate_channel``: they are hypotheses.
"""

from __future__ import annotations

from typing import Any


def build_graph(events: list[dict[str, Any]]) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []

    def node(node_id: str, kind: str, label: str) -> str:
        nodes.setdefault(node_id, {"id": node_id, "kind": kind, "label": label})
        return node_id

    for ev in events:
        eid = node(f"event:{ev['id']}", "event", ev["title"])
        etype = node(f"type:{ev['event_type']}", "event_type", ev["event_type"])
        edges.append({"source": eid, "target": etype, "kind": "is_type"})
        cls = ev.get("classification") or {}
        category = cls.get("category", "unclassified")
        cat = node(f"category:{category}", "category", category)
        edges.append({"source": etype, "target": cat, "kind": "classified_as"})
        for channel in cls.get("channels", []):
            ch = node(f"channel:{channel}", "channel", channel)
            edges.append({"source": cat, "target": ch, "kind": "candidate_channel"})
        src = node(f"source:{ev['source_code']}", "source", ev["source_code"])
        edges.append({"source": eid, "target": src, "kind": "from_source"})
        if ev.get("asset_id"):
            asset = node(f"asset:{ev['asset_id']}", "asset", ev["asset_id"])
            edges.append({"source": eid, "target": asset, "kind": "about_asset"})
        elif ev.get("cik"):
            cik = node(f"cik:{ev['cik']}", "cik", ev["cik"])
            edges.append({"source": eid, "target": cik, "kind": "about_cik"})

    kinds: dict[str, int] = {}
    for n in nodes.values():
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
    return {
        "nodes": list(nodes.values()),
        "edges": edges,
        "counts": {"nodes": len(nodes), "edges": len(edges), "events": len(events), **kinds},
        "note": "candidate_channel edges are hypotheses for testing, not established effects",
    }
