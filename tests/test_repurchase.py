from __future__ import annotations

import pandas as pd

from app import segment_color, total_by_type_figure


def _per_type(segments: list[str]) -> pd.DataFrame:
    rows = [
        {"segmento": seg, "dias": day, "taxa_pct": rate}
        for seg in segments
        for day, rate in ((7, 1.0), (30, 2.0), (90, 3.0))
    ]
    return pd.DataFrame(rows)


def test_total_by_type_figure_is_total_plus_one_line_per_type():
    per_type = _per_type(["Perfumaria", "Farmácia", "Sem segmento"])
    total = pd.DataFrame({"dias": [7, 30, 90], "taxa_pct": [2.0, 2.5, 3.0]})
    fig = total_by_type_figure(
        total,
        per_type,
        x="dias",
        y="taxa_pct",
        type_col="segmento",
        title="t",
        x_title="x",
        y_title="y",
        hover="%{y:.1f}%<extra></extra>",
        label_map={"Perfumaria": "Perfumery"},
    )
    names = [trace.name for trace in fig.data]
    assert names[0] == "Total"
    assert names.count("Total") == 1
    assert len(fig.data) == 4  # Total + three segments
    assert "Perfumery" in names  # label_map applied
    assert fig.data[0].line.width == 3
    assert fig.data[1].line.width == 1.5


def test_segment_color_is_stable_and_greys_the_unclassified():
    assert segment_color("Sem segmento") == "#9aa0a6"
    assert segment_color("Perfumaria") == segment_color("Perfumaria")
    assert segment_color("Perfumaria") != segment_color("Farmácia")
