"""ECharts options built from an ``EpisodeView`` (pure functions)."""

from __future__ import annotations

from typing import Any

from dashboard.view import EpisodeView, Incident

DOMAIN_COLORS = {
    "ran": "#3b82f6",
    "transport": "#8b5cf6",
    "core": "#0d9488",
    "subdata": "#d97706",
}
HYPOTHESIS_COLORS = {"F1": "#dc2626", "F2": "#7c3aed", "F3": "#d97706", "F6": "#2563eb"}
OK, WARN, BAD = "#16a34a", "#eab308", "#dc2626"

# Layout of the default topology (x, y); unknown elements are placed on a grid.
POSITIONS: dict[str, tuple[float, float]] = {
    "gnb-1": (0, 40),
    "gnb-2": (0, 140),
    "gnb-3": (0, 240),
    "amf": (260, 80),
    "upf": (260, 230),
    "smf": (420, 230),
    "nssf": (420, 0),
    "ausf": (420, 80),
    "pcf": (580, 230),
    "udm": (580, 80),
    "nrf": (580, 0),
    "udr": (740, 150),
}


def health_color(cpu: float, drop: float) -> str:
    if drop > 0.05 or cpu > 0.9:
        return BAD
    if drop > 0.005 or cpu > 0.7:
        return WARN
    return OK


def kpi_option(view: EpisodeView, show_truth: bool = False) -> dict[str, Any]:
    reg = [[k["t"], round(k["reg_sr"], 4)] for k in view.kpi]
    pdu = [[k["t"], round(k["pdu_sr"], 4)] for k in view.kpi]
    marks: list[dict[str, Any]] = []
    for a in view.actions:
        marks.append(
            {
                "xAxis": a["sim_time"],
                "name": f"{a['domain']}: {a['action']}",
                "lineStyle": {"color": "#475569", "type": "dashed"},
                "label": {"formatter": f"{a['action']}", "position": "insideEndTop"},
            }
        )
    if show_truth:
        for f in view.faults.values():
            marks.append(
                {
                    "xAxis": f["started_at"],
                    "name": f"{f['fault_id']} injected",
                    "lineStyle": {"color": BAD, "type": "dotted"},
                    "label": {"formatter": f["fault_id"], "position": "insideEndBottom"},
                }
            )
    areas = []
    for inc in view.incidents.values():
        end = inc.closed_at if inc.closed_at is not None else view.t
        areas.append(
            [
                {
                    "xAxis": inc.opened_at,
                    "name": inc.incident_id,
                    "itemStyle": {"color": "rgba(220,38,38,0.08)"},
                    "label": {"position": "insideTop", "color": "#991b1b", "fontSize": 10},
                },
                {"xAxis": end},
            ]
        )
    return {
        "animation": False,
        "grid": {"left": 45, "right": 20, "top": 30, "bottom": 42},
        "tooltip": {"trigger": "axis"},
        "legend": {"data": ["registration SR", "PDU session SR"], "top": 0, "left": 0},
        "xAxis": {
            "type": "value",
            "name": "simulated time (s)",
            "min": "dataMin",
            "max": "dataMax",
            "nameLocation": "middle",
            "nameGap": 24,
        },
        "yAxis": {"type": "value", "min": 0, "max": 1},
        "series": [
            {
                "name": "registration SR",
                "type": "line",
                "showSymbol": False,
                "data": reg,
                "lineStyle": {"width": 2},
                "markLine": {"symbol": "none", "data": marks, "silent": True},
                "markArea": {"data": areas, "silent": True},
            },
            {"name": "PDU session SR", "type": "line", "showSymbol": False, "data": pdu},
        ],
    }


def belief_option(inc: Incident | None) -> dict[str, Any]:
    stages = [s for s, _, _ in inc.beliefs] if inc else []
    hyps = sorted({h for _, _, b in inc.beliefs for h in b}) if inc else []
    series = [
        {
            "name": h,
            "type": "line",
            "data": [round(b.get(h, 0.0), 3) for _, _, b in inc.beliefs] if inc else [],
            "itemStyle": {"color": HYPOTHESIS_COLORS.get(h)},
            "symbolSize": 7,
        }
        for h in hyps
    ]
    return {
        "animation": False,
        "grid": {"left": 40, "right": 15, "top": 30, "bottom": 55},
        "tooltip": {"trigger": "axis"},
        "legend": {"data": hyps, "top": 0},
        "xAxis": {
            "type": "category",
            "data": [s.replace("q_", "") for s in stages],
            "axisLabel": {"rotate": 30, "fontSize": 10},
        },
        "yAxis": {"type": "value", "min": 0, "max": 1},
        "series": series,
    }


def topology_option(view: EpisodeView, show_truth: bool = False) -> dict[str, Any]:
    topo = view.header.get("topology") or {}
    nfs = {n["name"]: n for n in topo.get("nfs", [])}
    gnbs = [g["name"] for g in topo.get("gnbs", [])]
    alarms = view.active_alarm_targets()
    faulty: set[str] = set()
    if show_truth:
        for f in view.faults.values():
            if f.get("cleared_at") is None:
                faulty |= set(f.get("targets") or [])
    nodes = []
    names = gnbs + list(nfs)
    for i, name in enumerate(names):
        x, y = POSITIONS.get(name, (900 + 120 * (i % 2), 60 * i))
        status = view.nfs.get(name, {})
        cpu, drop = float(status.get("cpu", 0.0)), float(status.get("drop", 0.0))
        domain = "ran" if name in gnbs else str(nfs[name]["domain"])
        label = name.upper() if name not in gnbs else name
        detail = f"{cpu:.0%}" + (f" drop {drop:.0%}" if drop >= 0.01 else "")
        border = BAD if name in alarms else DOMAIN_COLORS.get(domain, "#64748b")
        nodes.append(
            {
                "name": name,
                "x": x,
                "y": y,
                "symbol": "roundRect",
                "symbolSize": [74, 40],
                "value": detail,
                "category": domain,
                "itemStyle": {
                    "color": health_color(cpu, drop),
                    "borderColor": border,
                    "borderWidth": 4 if name in alarms else 2,
                    "shadowBlur": 18 if name in faulty else 0,
                    "shadowColor": BAD,
                },
                "label": {
                    "show": True,
                    "formatter": f"{label}\n{detail}",
                    "color": "#0f172a",
                    "fontSize": 11,
                    "fontWeight": "bold",
                },
                "tooltip": {
                    "formatter": f"{name} ({domain})<br/>cpu {cpu:.0%}, drop {drop:.1%}, "
                    f"replicas {status.get('replicas', '-')}, version {status.get('version', '-')}"
                    + ("<br/><b>ground truth: faulty</b>" if name in faulty else "")
                },
            }
        )
    links = []
    for lk in topo.get("links", []):
        resets = int(view.links.get(lk["name"], {}).get("ng_resets_recent", 0))
        bad = lk["name"] in alarms or resets > 0 or (show_truth and lk["name"] in faulty)
        links.append(
            {
                "source": lk["gnb"],
                "target": lk["peer"],
                "lineStyle": {
                    "color": BAD if bad else DOMAIN_COLORS["transport"],
                    "width": 3 if bad else 1.5,
                    "type": "solid" if lk["interface"] == "N2" else "dashed",
                },
                "tooltip": {
                    "formatter": f"{lk['name']} ({lk['interface']}), NG resets 60 s: {resets}"
                },
            }
        )
    for n in nfs.values():
        for dep in n.get("depends_on", []):
            links.append(
                {
                    "source": n["name"],
                    "target": dep,
                    "lineStyle": {"color": "#94a3b8", "width": 1, "curveness": 0.1},
                }
            )
    return {
        "animation": False,
        "tooltip": {},
        "legend": {"data": list(DOMAIN_COLORS), "top": 0},
        "series": [
            {
                "type": "graph",
                "layout": "none",
                "roam": False,
                "data": nodes,
                "links": links,
                "categories": [
                    {"name": d, "itemStyle": {"color": c}} for d, c in DOMAIN_COLORS.items()
                ],
                "edgeSymbol": ["none", "arrow"],
                "edgeSymbolSize": 6,
                "top": 40,
                "bottom": 20,
                "left": 50,
                "right": 50,
            }
        ],
    }
