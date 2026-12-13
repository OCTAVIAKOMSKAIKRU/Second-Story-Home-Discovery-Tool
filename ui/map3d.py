"""The discovery map (pydeck / deck.gl, already shipped with Streamlit: no new dependency, no API key).

Basemap: CARTO Voyager, a light road map with avenues, street names and rail, so the map reads like the
maps people already use. On it, in Second Story colours:
- each suburb's OpenStreetMap outline, raised by its number of listings and coloured by the share within the
  buyer's ceiling; a suburb OSM has no outline for keeps a column on its centre (never a borrowed outline);
- a ring for suburbs where we have seen asking prices cut (a negotiation signal, not a valuation);
- Gautrain stations, and an arc from the selected suburb to the buyer's work-hub station;
- a ring for the 'surrounding areas' radius.
"""
import pandas as pd
import pydeck as pdk

LAYER_ID = "suburbs"      # columns, for suburbs without an outline
SHAPES_ID = "shapes"      # outlines
ELEVATION_SCALE = 180     # column metres per listing
SHAPE_SCALE = 45          # outline metres per listing: low blocks, so streets stay readable
SHAPE_ALPHA = 150         # see-through fill: the road map shows beneath
# Brand tokens (ui/web/tokens.css) as RGBA.
SAGE, SAND, CLAY, DARK, MUTED = [143, 153, 84, 235], [196, 172, 128, 235], [204, 88, 51, 235], [51, 59, 48, 245], [150, 155, 140, 200]
INK, CREAM = [42, 46, 39, 255], [247, 248, 242, 255]
LEGEND = [("#8f9954", "Most homes fit"), ("#c4ac80", "Some fit"), ("#CC5833", "None fit"), ("#969b8c", "No prices"),
          ("#333b30", "Selected"), ("ring:#CC5833", "Asking price cut seen"), ("dot:#2a2e27", "Gautrain station")]


def _colour(row, selected):
    if row["suburb_key"] == selected:
        return DARK
    if row["priced"] == 0:
        return MUTED
    if row["fit_share"] >= 0.75:
        return SAGE
    return SAND if row["fit_share"] > 0 else CLAY


def _r0(v):
    return "–" if pd.isna(v) else "R " + f"{int(round(v)):,}".replace(",", " ")


def moves_text(row):
    cuts, rises = int(row.get("price_cuts", 0) or 0), int(row.get("price_rises", 0) or 0)
    parts = ([f"{cuts} asking price cut{'s' if cuts != 1 else ''}"] if cuts else []) + \
            ([f"{rises} rise{'s' if rises != 1 else ''}"] if rises else [])
    return " · ".join(parts) or "No price changes seen"


def deck(suburbs, selected=None, radius_km=5, stations=None, hub=None, shapes=None):
    """hub: (name, lat, lon) of the buyer's work-hub station, or None. shapes: logic.area.load_shapes() or None."""
    pts = suburbs.dropna(subset=["lat", "lon"]).copy()
    pts["colour"] = [_colour(r, selected) for _, r in pts.iterrows()]
    pts["elevation"] = pts["listings"].astype(float)
    pts["median_label"] = pts["median_price"].map(_r0)
    pts["lowest_label"] = pts["lowest_price"].map(_r0)
    pts["moves_label"] = [moves_text(r) for _, r in pts.iterrows()]
    pts["approx_label"] = [f" · approximate, placed at {p}" if isinstance(p, str) and p else ""
                           for p in pts.get("placed_at", pd.Series("", index=pts.index))]

    layers = []
    cuts = pts[pts.get("price_cuts", pd.Series(0, index=pts.index)) > 0]
    if not cuts.empty:
        layers.append(pdk.Layer(
            "ScatterplotLayer", cuts, id="cuts", get_position=["lon", "lat"], get_radius=720, filled=False,
            stroked=True, get_line_color=CLAY, line_width_min_pixels=3, pickable=False))
    shapes = shapes or {}
    has_shape = pts["suburb_key"].isin(shapes.keys())
    if has_shape.any():
        rows = []
        for _, r in pts[has_shape].iterrows():
            fill = list(r["colour"][:3]) + [245 if r["suburb_key"] == selected else SHAPE_ALPHA]
            rows += [dict(r.drop(["colour"]).to_dict(), polygon=ring, fill=fill) for ring in shapes[r["suburb_key"]]]
        layers.append(pdk.Layer(
            "PolygonLayer", pd.DataFrame(rows), id=SHAPES_ID, get_polygon="polygon", get_fill_color="fill",
            extruded=True, get_elevation="elevation", elevation_scale=SHAPE_SCALE, wireframe=True,
            get_line_color=[42, 46, 39, 120], pickable=True, auto_highlight=True, highlight_color=[204, 88, 51, 120],
        ))
    cols = pts[~has_shape]
    layers.append(pdk.Layer(
        "ColumnLayer", cols, id=LAYER_ID, get_position=["lon", "lat"], get_elevation="elevation",
        elevation_scale=ELEVATION_SCALE, radius=420, get_fill_color="colour", pickable=True, auto_highlight=True,
        highlight_color=[204, 88, 51, 140], extruded=True, coverage=1,
    ))
    if stations is not None and not stations.empty:
        layers += [
            pdk.Layer("ScatterplotLayer", stations, id="stations", get_position=["lon", "lat"], get_radius=170,
                      radius_min_pixels=5, filled=True, get_fill_color=INK, stroked=True, get_line_color=CREAM,
                      line_width_min_pixels=2, pickable=False),
            pdk.Layer("TextLayer", stations, id="station_names", get_position=["lon", "lat"], get_text="name",
                      get_size=11, get_color=INK, get_pixel_offset=[0, 16], get_text_anchor='"middle"',
                      font_family='"IBM Plex Mono", monospace', font_weight=500, outline_width=3,
                      outline_color=CREAM, font_settings={"sdf": True}, pickable=False),
        ]
    centre = pts.loc[pts["suburb_key"] == selected]
    if not centre.empty and hub is not None:
        # The commute: selected suburb to the work-hub station, straight line (not a route).
        lat0, lon0 = float(centre["lat"].iloc[0]), float(centre["lon"].iloc[0])
        arc = pd.DataFrame([dict(src=[lon0, lat0], dst=[float(hub[2]), float(hub[1])])])
        layers.append(pdk.Layer("ArcLayer", arc, id="commute", get_source_position="src", get_target_position="dst",
                                get_source_color=CLAY, get_target_color=INK, get_width=4, get_height=0.35,
                                great_circle=False, pickable=False))
    # Name the suburbs worth looking at (most homes in budget) and the selected one, above the columns.
    lab = pts[(pts["suburb_key"] == selected) | pts["suburb_key"].isin(pts.nlargest(8, "within_budget")["suburb_key"])].copy()
    lab = lab[(lab["within_budget"] > 0) | (lab["suburb_key"] == selected)]
    lab["z"] = lab["elevation"] * [SHAPE_SCALE if k in shapes else ELEVATION_SCALE for k in lab["suburb_key"]] + 260
    layers.append(pdk.Layer(
        "TextLayer", lab, id="labels", get_position=["lon", "lat", "z"], get_text="suburb", get_size=13,
        get_color=CREAM, background=True, get_background_color=[42, 46, 39, 225],
        background_padding=[6, 3], get_text_anchor='"middle"', get_alignment_baseline='"bottom"',
        font_family='"Poppins", sans-serif', billboard=True, pickable=False,
    ))
    if not centre.empty:
        layers.append(pdk.Layer(
            "ScatterplotLayer", centre, id="radius", get_position=["lon", "lat"], get_radius=radius_km * 1000,
            filled=True, get_fill_color=[204, 88, 51, 22], stroked=True, get_line_color=[204, 88, 51, 220],
            line_width_min_pixels=2, pickable=False,
        ))
        lat, lon, zoom = float(centre["lat"].iloc[0]), float(centre["lon"].iloc[0]), 11.4
    else:
        lat, lon, zoom = float(pts["lat"].median()), float(pts["lon"].median()), 10.2

    view = pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom, pitch=50 if not centre.empty else 38, bearing=-18)
    # Tested 13 Dec 2026: Streamlit applies a new view without deck.gl's transition (and has no FlyToInterpolator),
    # so the camera jumps to a selected suburb rather than gliding. Motion lives in the demo instead.
    return pdk.Deck(
        layers=layers, initial_view_state=view,
        map_provider="carto", map_style=pdk.map_styles.CARTO_ROAD,
        tooltip={"html": "<b>{suburb}</b>, {town}{approx_label}<br/>{listings} listings · {within_budget} within budget"
                         "<br/>Median {median_label} · from {lowest_label}<br/><i>{moves_label}</i>",
                 "style": {"background": "#2a2e27", "color": "#F7F8F2", "fontFamily": "Poppins, sans-serif",
                           "fontSize": "12px", "borderRadius": "12px", "padding": "10px 12px"}},
    )


def selected_key(event):
    """The suburb_key the user tapped, from st.pydeck_chart's selection state, or None."""
    try:
        found = event.selection["objects"]
        objs = (found.get(SHAPES_ID) or []) + (found.get(LAYER_ID) or [])
    except (AttributeError, KeyError, TypeError):
        return None
    return objs[0].get("suburb_key") if objs else None
