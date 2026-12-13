"""The 3D discovery map (pydeck / deck.gl, already shipped with Streamlit: no new dependency, no API key).

Columns stand on suburb centres, not listing addresses: height = listings in the
snapshot, colour = share of priced listings within the buyer's ceiling. A ring
marks the 'surrounding areas' radius around the selected suburb.
"""
import pandas as pd
import pydeck as pdk

LAYER_ID = "suburbs"
ELEVATION_SCALE = 180
# Brand tokens (ui/web/tokens.css) as RGBA.
SAGE, SAND, CLAY, CREAM, MUTED = [165, 174, 111, 235], [209, 190, 156, 235], [204, 88, 51, 235], [247, 248, 242, 255], [120, 126, 112, 200]
LEGEND = [("#A5AE6F", "Most homes fit"), ("#d1be9c", "Some fit"), ("#CC5833", "None fit"), ("#787e70", "No prices"), ("#F7F8F2", "Selected")]


def _colour(row, selected):
    if row["suburb_key"] == selected:
        return CREAM
    if row["priced"] == 0:
        return MUTED
    if row["fit_share"] >= 0.75:
        return SAGE
    return SAND if row["fit_share"] > 0 else CLAY


def _r0(v):
    return "–" if pd.isna(v) else "R " + f"{int(round(v)):,}".replace(",", " ")


def deck(suburbs, selected=None, radius_km=5):
    pts = suburbs.dropna(subset=["lat", "lon"]).copy()
    pts["colour"] = [_colour(r, selected) for _, r in pts.iterrows()]
    pts["elevation"] = pts["listings"].astype(float)
    pts["median_label"] = pts["median_price"].map(_r0)
    pts["lowest_label"] = pts["lowest_price"].map(_r0)

    layers = [pdk.Layer(
        "ColumnLayer", pts, id=LAYER_ID, get_position=["lon", "lat"], get_elevation="elevation",
        elevation_scale=ELEVATION_SCALE, radius=420, get_fill_color="colour", pickable=True, auto_highlight=True,
        highlight_color=[247, 248, 242, 120], extruded=True, coverage=1,
    )]
    # Name the suburbs worth looking at (most homes in budget) and the selected one, floating above the columns.
    lab = pts[(pts["suburb_key"] == selected) | pts["suburb_key"].isin(pts.nlargest(8, "within_budget")["suburb_key"])].copy()
    lab = lab[(lab["within_budget"] > 0) | (lab["suburb_key"] == selected)]
    lab["z"] = lab["elevation"] * ELEVATION_SCALE + 260
    layers.append(pdk.Layer(
        "TextLayer", lab, id="labels", get_position=["lon", "lat", "z"], get_text="suburb", get_size=13,
        get_color=[247, 248, 242, 255], background=True, get_background_color=[42, 46, 39, 215],
        background_padding=[6, 3], get_text_anchor='"middle"', get_alignment_baseline='"bottom"',
        font_family='"Poppins", sans-serif', billboard=True, pickable=False,
    ))
    centre = pts.loc[pts["suburb_key"] == selected]
    if not centre.empty:
        layers.append(pdk.Layer(
            "ScatterplotLayer", centre, id="radius", get_position=["lon", "lat"], get_radius=radius_km * 1000,
            filled=True, get_fill_color=[204, 88, 51, 28], stroked=True, get_line_color=[204, 88, 51, 220],
            line_width_min_pixels=2, pickable=False,
        ))
        lat, lon, zoom = float(centre["lat"].iloc[0]), float(centre["lon"].iloc[0]), 11.2
    else:
        lat, lon, zoom = float(pts["lat"].median()), float(pts["lon"].median()), 10.2

    return pdk.Deck(
        layers=layers,
        initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom, pitch=52 if not centre.empty else 40, bearing=-18),
        map_provider="carto", map_style=pdk.map_styles.CARTO_DARK,
        tooltip={"html": "<b>{suburb}</b>, {town}<br/>{listings} listings · {within_budget} within budget"
                         "<br/>Median {median_label} · from {lowest_label}",
                 "style": {"background": "#2a2e27", "color": "#F7F8F2", "fontFamily": "Poppins, sans-serif",
                           "fontSize": "12px", "borderRadius": "12px", "padding": "10px 12px"}},
    )


def selected_key(event):
    """The suburb_key the user tapped, from st.pydeck_chart's selection state, or None."""
    try:
        objs = event.selection["objects"].get(LAYER_ID) or []
    except (AttributeError, KeyError, TypeError):
        return None
    return objs[0].get("suburb_key") if objs else None
