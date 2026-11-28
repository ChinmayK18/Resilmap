"""
ResilMap 2.0 - Step 3b: typed dependency graph.

Loads the Step 1 files (data/normalized/) into a directed graph and VALIDATES them:
  * every edge endpoint must be a known asset (no dangling edges)
  * edge ids and asset ids are unique, no self-loops
  * evidence_status must be verified / inferred / scenario (kept on every edge, never altered)
  * a 'verified' edge must name a source

Real and scenario data stay distinguishable: scenario nodes/edges carry is_scenario=True.
Cycles are allowed in the data; traversals never loop forever.

Pure Python + pandas (no networkx, no web framework).
"""
from collections import deque
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NORMALIZED_DIR = PROJECT_ROOT / "data" / "normalized"

EVIDENCE_STATUSES = ("verified", "inferred", "scenario")
EVIDENCE_RANK = {"scenario": 0, "inferred": 1, "verified": 2}  # lower = weaker evidence
EVIDENCE_LEGEND = {
    "verified": "Confirmed by authoritative or operator evidence.",
    "inferred": "Derived from data (e.g. proximity); NOT a confirmed connection.",
    "scenario": "Defined by the scenario author; illustrative, not real.",
}
ASSET_COLUMNS = ["asset_id", "name", "asset_type", "sector", "latitude", "longitude",
                 "data_quality", "source"]
EDGE_COLUMNS = ["edge_id", "from_asset_id", "to_asset_id", "dependency_type", "direction",
                "impact_rule", "evidence_status", "source", "confidence"]


class GraphValidationError(ValueError):
    """The nodes/edges violate a graph rule; nothing is loaded."""


def _clean(value):
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return value.item() if hasattr(value, "item") else value


def _records(df):
    return [{k: _clean(v) for k, v in row.items()} for row in df.to_dict("records")]


class DependencyGraph:
    def __init__(self, nodes, edges):
        self.nodes = nodes                      # asset_id -> dict
        self.edges = edges                      # list of dict (all original attributes kept)
        self._edge_by_id = {e["edge_id"]: e for e in edges}
        self._out, self._in = {}, {}
        for e in edges:
            self._out.setdefault(e["from_asset_id"], []).append(e)
            self._in.setdefault(e["to_asset_id"], []).append(e)

    # ---- lookup
    def edge(self, edge_id):
        return self._edge_by_id[edge_id]

    def out_edges(self, asset_id, evidence_status=None):
        return [e for e in self._out.get(asset_id, []) if evidence_status in (None, e["evidence_status"])]

    def in_edges(self, asset_id, evidence_status=None):
        return [e for e in self._in.get(asset_id, []) if evidence_status in (None, e["evidence_status"])]

    # ---- traversal (cycle-safe)
    def downstream(self, start_id, max_depth=None):
        """Assets reachable from start_id by following edges, with the SHORTEST tier and path.
        Each asset appears once, so cycles terminate."""
        if start_id not in self.nodes:
            raise KeyError(start_id)
        seen = {start_id}
        queue = deque([(start_id, [start_id], [], 0)])
        found = []
        while queue:
            node, path, eids, tier = queue.popleft()
            if max_depth is not None and tier >= max_depth:
                continue
            for e in self._out.get(node, []):
                nxt = e["to_asset_id"]
                if nxt in seen:
                    continue
                seen.add(nxt)
                p, ids = path + [nxt], eids + [e["edge_id"]]
                weakest = min((self._edge_by_id[i]["evidence_status"] for i in ids), key=EVIDENCE_RANK.get)
                found.append({"asset_id": nxt, "tier": tier + 1, "path": p, "edge_ids": ids,
                              "weakest_evidence": weakest})
                queue.append((nxt, p, ids, tier + 1))
        return found

    def simple_paths(self, start_id, target_id, max_depth=6):
        """Every cycle-free path from start to target (used to show ALL causal routes)."""
        results = []

        def walk(node, path, eids):
            if len(eids) >= max_depth:
                return
            for e in self._out.get(node, []):
                nxt = e["to_asset_id"]
                if nxt in path:
                    continue
                if nxt == target_id:
                    ids = eids + [e["edge_id"]]
                    weakest = min((self._edge_by_id[i]["evidence_status"] for i in ids), key=EVIDENCE_RANK.get)
                    results.append({"path": path + [nxt], "edge_ids": ids, "weakest_evidence": weakest})
                else:
                    walk(nxt, path + [nxt], eids + [e["edge_id"]])

        walk(start_id, [start_id], [])
        return results

    # ---- reporting
    def summary(self):
        by_status, by_type = {}, {}
        for e in self.edges:
            by_status[e["evidence_status"]] = by_status.get(e["evidence_status"], 0) + 1
            by_type[e["dependency_type"]] = by_type.get(e["dependency_type"], 0) + 1
        connected = {e["from_asset_id"] for e in self.edges} | {e["to_asset_id"] for e in self.edges}
        return {"nodes": len(self.nodes), "edges": len(self.edges), "connected_nodes": len(connected),
                "edges_by_evidence_status": by_status, "edges_by_dependency_type": by_type,
                "scenario_nodes": sum(1 for n in self.nodes.values() if n["is_scenario"])}

    def to_dict(self, evidence_status=None, sector=None, connected_only=True):
        edges = [e for e in self.edges if evidence_status in (None, e["evidence_status"])]
        if sector:
            edges = [e for e in edges if self.nodes[e["from_asset_id"]]["sector"] == sector
                     or self.nodes[e["to_asset_id"]]["sector"] == sector]
        keep = {e["from_asset_id"] for e in edges} | {e["to_asset_id"] for e in edges}
        nodes = [n for n in self.nodes.values() if (n["asset_id"] in keep or not connected_only)]
        return {"nodes": nodes, "edges": edges, "evidence_legend": EVIDENCE_LEGEND, "summary": self.summary()}


# ---------------------------------------------------------------- building + validation
def _require_columns(df, required, label):
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise GraphValidationError(f"{label} is missing required columns: {missing}")


def build_graph(assets_df, edges_df, scenario_assets_df=None, scenario_edges_df=None):
    _require_columns(assets_df, ASSET_COLUMNS, "assets")
    _require_columns(edges_df, EDGE_COLUMNS, "edges")
    nodes, edges = {}, []

    def add_nodes(df, is_scenario):
        for rec in _records(df):
            aid = rec["asset_id"]
            if not aid:
                raise GraphValidationError("asset with empty asset_id")
            if aid in nodes:
                raise GraphValidationError(f"duplicate asset_id {aid!r}")
            rec["is_scenario"] = is_scenario
            nodes[aid] = rec

    add_nodes(assets_df, False)
    if scenario_assets_df is not None:
        _require_columns(scenario_assets_df, ASSET_COLUMNS, "scenario assets")
        add_nodes(scenario_assets_df, True)

    all_edges = _records(edges_df)
    if scenario_edges_df is not None:
        _require_columns(scenario_edges_df, EDGE_COLUMNS, "scenario edges")
        all_edges += _records(scenario_edges_df)

    seen_ids = set()
    for e in all_edges:
        eid = e["edge_id"]
        if not eid or eid in seen_ids:
            raise GraphValidationError(f"missing or duplicate edge_id {eid!r}")
        seen_ids.add(eid)
        for end in ("from_asset_id", "to_asset_id"):
            if e[end] not in nodes:
                raise GraphValidationError(f"edge {eid}: {end} {e[end]!r} is not a known asset (dangling edge)")
        if e["from_asset_id"] == e["to_asset_id"]:
            raise GraphValidationError(f"edge {eid}: self-loop on {e['from_asset_id']!r}")
        if e["evidence_status"] not in EVIDENCE_STATUSES:
            raise GraphValidationError(f"edge {eid}: evidence_status {e['evidence_status']!r} "
                                       f"must be one of {EVIDENCE_STATUSES}")
        if e["evidence_status"] == "verified" and not e["source"]:
            raise GraphValidationError(f"edge {eid}: a 'verified' edge must name its source")
        if not e["dependency_type"]:
            raise GraphValidationError(f"edge {eid}: dependency_type is empty")
        if e["direction"] != "from_to":
            raise GraphValidationError(f"edge {eid}: unsupported direction {e['direction']!r}")
        strength = e.get("strength")
        if strength is not None and not (0.0 <= strength <= 1.0):
            raise GraphValidationError(f"edge {eid}: strength {strength} outside 0-1")
        e["is_scenario"] = e["evidence_status"] == "scenario"
        edges.append(e)

    return DependencyGraph(nodes, edges)


def load_graph(include_scenario=True, data_dir=NORMALIZED_DIR):
    d = Path(data_dir)
    needed = ["assets_normalized.csv", "dependency_edges.csv"] + (
        ["scenario_assets.csv", "scenario_edges.csv"] if include_scenario else [])
    absent = [n for n in needed if not (d / n).exists()]
    if absent:
        raise FileNotFoundError(f"missing {absent} in {d}. Run: python scripts/normalize_data.py")
    return build_graph(
        pd.read_csv(d / "assets_normalized.csv"), pd.read_csv(d / "dependency_edges.csv"),
        pd.read_csv(d / "scenario_assets.csv") if include_scenario else None,
        pd.read_csv(d / "scenario_edges.csv") if include_scenario else None)
