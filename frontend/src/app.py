import urllib.parse
import httpx
import streamlit as st
from maplibre import Map, MapOptions
from maplibre.controls import NavigationControl, ScaleControl
from maplibre.layer import Layer, LayerType
from maplibre.sources import RasterTileSource, VectorTileSource, GeoJSONSource, RasterDEMSource
from maplibre.streamlit import st_maplibre
import pandas as pd
import altair as alt
from pyproj import Transformer
from config import settings
from routing import build_trail_graph, get_route_geojson
import networkx as nx

TATRY_CENTER = [19.98, 49.23]
CARTO_POSITRON = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"

# --- Helpers -------------------------------------------------------------------

@st.cache_data(ttl=60)
def fetch_stac_items(collection_id: str) -> list[dict]:
    try:
        return httpx.get(
            f"{settings.stac_api_url}/collections/{collection_id}/items", timeout=5
        ).json().get("features", [])
    except httpx.RequestError:
        return []


def _visibility(visible: bool) -> dict:
    return {"visibility": "visible" if visible else "none"}

# --- Map Builder ---------------------------------------------------------------

def build_map(visible_layers: set[str], items: list[dict], route_data: dict = None) -> Map:
    m = Map(
        MapOptions(
            center=TATRY_CENTER, 
            zoom=12, 
            style=CARTO_POSITRON,
            pitch=65,       
            bearing=-20     
        )
    )
    m.add_control(NavigationControl())
    m.add_control(ScaleControl())

    # --- TEREN 3D (Zewnętrzny model AWS Terrarium) ---
    m.add_source(
        "terrain-3d", 
        RasterDEMSource(
            tiles=["https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"],
            encoding="terrarium",
            tile_size=256
        )
    )
    m.set_terrain("terrain-3d", exaggeration=1.2)

    # --- NATYWNY, DYNAMICZNY HILLSHADE 3D ---
    m.add_layer(Layer(
        type="hillshade", 
        id="native-hillshade", 
        source="terrain-3d", 
        paint={
            "hillshade-exaggeration": 0.8,            
            "hillshade-shadow-color": "#1e293b",       
            "hillshade-highlight-color": "#ffffff",    
            "hillshade-illumination-direction": 315    
        }
    ))

    # --- Warstwy podkładowe i rastrowe z TiTilera ---
    asset_order = ["dem", "elevation", "nmt_baza", "slope"] 
    
    for item in items:
        item_id = item["id"]
        assets = item.get("assets", {})
        
        for asset_name in asset_order:
            if asset_name not in assets: 
                continue
                
            layer_id = f"{item_id}-{asset_name}"
            cog_url = urllib.parse.quote(assets[asset_name]["href"], safe="")
            
            if asset_name in ["dem", "elevation", "nmt_baza"]:
                params = "colormap_name=terrain&rescale=-200,3200" 
                opacity = 0.65
            elif asset_name == "slope":
                params = "colormap_name=spectral_r&rescale=0,90"
                opacity = 0.6
            else:
                params = "rescale=0,255"
                opacity = 0.7

            if asset_name == "nmt_baza":
                docelowy_layout = {"visibility": "visible"}
            else:
                docelowy_layout = _visibility(layer_id in visible_layers)

            titiler_tiles = f"{settings.public_titiler_url}/cog/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}.png?url={cog_url}&{params}"
            m.add_source(layer_id, RasterTileSource(tiles=[titiler_tiles], tile_size=256))
            m.add_layer(Layer(
                type=LayerType.RASTER, 
                id=f"{layer_id}-layer", 
                source=layer_id,
                paint={"raster-opacity": opacity},
                layout=docelowy_layout,
            ))

    # --- Globalne warstwy wektorowe z tipg ---
    tipg_szlaki = f"{settings.public_tipg_url}/collections/app.szlaki/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}"
    m.add_source("szlaki", VectorTileSource(tiles=[tipg_szlaki]))
    m.add_layer(Layer(
        type=LayerType.LINE, 
        id="szlaki-layer", 
        source="szlaki", 
        source_layer="default",
        paint={
            "line-color": "#e63946",      
            "line-width": 2.5,            
            "line-dasharray": [3, 2],     
            "line-opacity": 0.9
        },
        layout=_visibility("szlaki" in visible_layers),
    ))

    tipg_gory = f"{settings.public_tipg_url}/collections/app.gory/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}"
    m.add_source("gory", VectorTileSource(tiles=[tipg_gory]))
    m.add_layer(Layer(
        type=LayerType.CIRCLE,
        id="gory-layer",
        source="gory",
        source_layer="default",
        filter=[">", "prominence", 50],
        paint={
            "circle-color": "#cf914b",      
            "circle-radius": 2,              
            "circle-stroke-width": 1,        
            "circle-stroke-color": "#1e293b",
            "circle-opacity": 0.9
        },
        layout=_visibility("gory" in visible_layers),
    ))

    tipg_schroniska = f"{settings.public_tipg_url}/collections/app.schroniska/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}"
    m.add_source("schroniska", VectorTileSource(tiles=[tipg_schroniska]))
    m.add_layer(Layer(
        type=LayerType.CIRCLE, 
        id="schroniska-layer", 
        source="schroniska", 
        source_layer="default",
        paint={
            "circle-color": "#ffffff",       
            "circle-radius": 7,              
            "circle-stroke-width": 2.5,      
            "circle-stroke-color": "#e63946", 
            "circle-opacity": 0.95
        },
        layout=_visibility("schroniska" in visible_layers),
    ))

    # --- WYZNACZONA TRASA (ROUTING DIJKSTRA + TOBLER) ---
    if route_data:
        m.add_source("routing_result", GeoJSONSource(data=route_data["geojson"]))
        m.add_layer(Layer(
            type=LayerType.LINE, 
            id="routing_result-layer", 
            source="routing_result",
            paint={
                "line-color": [
                    "interpolate", ["linear"], ["get", "abs_slope"],
                    0, "#22c55e",  
                    15, "#eab308", 
                    30, "#ef4444"  
                ],
                "line-width": 6,
                "line-opacity": 0.95
            }
        ))

        points_geojson = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"type": "Start"}, "geometry": {"type": "Point", "coordinates": route_data["start_point"]}},
                {"type": "Feature", "properties": {"type": "Koniec"}, "geometry": {"type": "Point", "coordinates": route_data["end_point"]}}
            ]
        }
        m.add_source("routing_points", GeoJSONSource(data=points_geojson))
        m.add_layer(Layer(
            type=LayerType.CIRCLE,
            id="routing_points-layer",
            source="routing_points",
            paint={
                "circle-radius": 8,
                "circle-stroke-width": 2,
                "circle-stroke-color": "#ffffff",
                "circle-color": [
                    "match", ["get", "type"],
                    "Start", "#000000",   
                    "Koniec", "#3b82f6",  
                    "#000000"
                ]
            }
        ))

    return m

# --- Interfejs użytkownika -----------------------------------------------------

def render_legend(items: list[dict]) -> set[str]:
    st.markdown("**Legenda**")
    visible: set[str] = set()

    if st.checkbox("Schroniska", value=True, key="layer_schroniska"):
        visible.add("schroniska")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:12px;height:12px;border-radius:50%;background:#ffffff;border:2.5px solid #e63946"></div>'
        "<small>punkty (obwódka) &rarr; tipg (MVT)</small></div>",
        unsafe_allow_html=True,
    )

    if st.checkbox("Szlaki", value=True, key="layer_szlaki"):
        visible.add("szlaki")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:16px;height:0px;border-top:3px dashed #e63946"></div>'
        "<small>linie &rarr; tipg (MVT)</small></div>",
        unsafe_allow_html=True,
    )

    if st.checkbox("Góry", value=True, key="layer_gory"):
        visible.add("gory")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:10px;height:10px;border-radius:50%;background:#d97706;border:1px solid #1e293b"></div>'
        "<small>kropka szczytu &rarr; tipg (MVT)</small></div>",
        unsafe_allow_html=True,
    )

    return visible


def render_map_view() -> None:
    st.subheader("Mapa Interaktywna")
    
    if "route_data" not in st.session_state: 
        st.session_state.route_data = None

    items = fetch_stac_items("sample-imagery")
    
    nmt_url = None
    for item in items:
        if "nmt_baza" in item.get("assets", {}):
            nmt_url = item["assets"]["nmt_baza"]["href"]
            break

    # --- EXPANDER: WYZNACZANIE TRASY (ROUTING) ---
    with st.expander("Wyznaczanie trasy", expanded=False):
        if not nmt_url:
            st.warning("Nie znaleziono rastra wysokościowego. Funkcja wymaga włączonego STAC-a z plikiem 'nmt_baza'.")
        else:
            trail_graph = build_trail_graph(settings.tipg_url, nmt_url)
            nodes_list = list(trail_graph.nodes)
            
            st.markdown("Wybierz punkty początkowe i końcowe:")
            col_r1, col_r2, col_r3 = st.columns([2, 2, 1])
            
            transformer_to_metric = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)
            transformer_to_wgs = Transformer.from_crs("EPSG:2180", "EPSG:4326", always_xy=True)
            
            miejsca_wgs = {
                "Kuźnice (Start)": [19.9806, 49.2694],
                "Schronisko Murowaniec": [20.0075, 49.2436],
                "Morskie Oko": [20.0709, 49.2014],
                "Dolina Pięciu Stawów": [20.0486, 49.2136], 
                "Kasprowy Wierch": [19.9818, 49.2324],
                "Rysy": [20.0880, 49.1795],
                "Giewont": [19.9340, 49.2510]
            }

            pozycje_w_menu = {}

            for nazwa, (lon, lat) in miejsca_wgs.items():
                target_x, target_y = transformer_to_metric.transform(lon, lat)
                best_node = None
                min_dist = float('inf')
                for node in nodes_list:
                    nx_x, nx_y = node
                    dist = ((nx_x - target_x)**2 + (nx_y - target_y)**2)**0.5
                    if dist < min_dist:
                        min_dist = dist
                        best_node = node
                pozycje_w_menu[nazwa] = best_node

            for i, node in enumerate(nodes_list):
                nx_x, nx_y = node
                lon, lat = transformer_to_wgs.transform(nx_x, nx_y)
                nazwa_wezla = f"📍 Węzeł {i} (Lon: {lon:.4f}, Lat: {lat:.4f})"
                pozycje_w_menu[nazwa_wezla] = node

            start_name = col_r1.selectbox("Start", options=list(pozycje_w_menu.keys()), index=0)
            end_name = col_r2.selectbox("Koniec", options=list(pozycje_w_menu.keys()), index=3)

            if col_r3.button("Dijkstra", use_container_width=True):
                with st.spinner("Obliczanie najszybszej drogi z uwzględnieniem stromizn..."):
                    try:
                        start_node = pozycje_w_menu[start_name]
                        end_node = pozycje_w_menu[end_name]
                        
                        if start_node == end_node:
                            st.warning("Start i Koniec znajdują się w tym samym punkcie na szlaku! Wybierz inny cel.")
                        else:
                            st.session_state.route_data = get_route_geojson(trail_graph, start_node, end_node)
                            
                            dist = st.session_state.route_data["distance_km"]
                            czas = st.session_state.route_data["time_min"]
                            st.success(f"Wyznaczono trasę! Długość: **{dist:.2f} km**, Szacowany czas: **{czas:.0f} min**.")
                            
                    except nx.NetworkXNoPath:
                        st.error("Brak fizycznego połączenia szlakami między tymi punktami.")
                    except Exception as e:
                        st.error(f"Błąd routingu: {e}")

    # --- RENDEROWANIE MAPY ---
    col1, col2 = st.columns([3, 1])
    
    with col2:
        visible_layers = render_legend(items)

    with col1:
        st_maplibre(
            build_map(
                visible_layers=visible_layers, 
                items=items, 
                route_data=st.session_state.route_data
            ), 
            height=650
        )
        if st.session_state.route_data and "profile" in st.session_state.route_data:
            st.markdown("---")
            st.markdown("Profil wysokościowy trasy")
            
            df_profile = pd.DataFrame(st.session_state.route_data["profile"])
            df_profile = df_profile.rename(columns={
                "Dystans (km)": "dystans",
                "Wysokość (m n.p.m.)": "wysokosc"
            })
            
            df_profile["dystans"] = pd.to_numeric(df_profile["dystans"], errors="coerce")
            df_profile["wysokosc"] = pd.to_numeric(df_profile["wysokosc"], errors="coerce")
            
            df_profile = df_profile[
                (df_profile["wysokosc"] > 300) & 
                (df_profile["wysokosc"] < 3500)
            ]
            
            chart = alt.Chart(df_profile).mark_area(
                line={'color': '#e63946', 'size': 3}, 
                color=alt.Gradient(
                    gradient='linear',
                    stops=[
                        alt.GradientStop(color='#e63946', offset=0),
                        alt.GradientStop(color='rgba(230, 57, 70, 0.1)', offset=1)
                    ],
                    x1=1, x2=1, y1=1, y2=0
                )
            ).encode(
                x=alt.X("dystans:Q", title="Dystans (km)"),
                y=alt.Y(
                    "wysokosc:Q", 
                    title="Wysokość (m n.p.m.)",
                    scale=alt.Scale(zero=False, padding=10) 
                ),
                tooltip=[
                    alt.Tooltip("dystans:Q", title="Dystans (km)", format=".2f"),
                    alt.Tooltip("wysokosc:Q", title="Wysokość (m n.p.m.)", format=".1f")
                ]
            )
            st.altair_chart(chart, use_container_width=True)

# --- Main ----------------------------------------------------------------------

def main() -> None:
    st.set_page_config(page_title="Tatra Trail Analyzer", layout="wide")
    st.title("Tatra Trail Analyzer")
    st.markdown("""
<style>
    .raster-legend.spectral_grad {
        background:linear-gradient(to right,#d53e4f,#f46d43,#fdae61,#fee08b,#ffffbf,#e6f598,#abdda4,#66c2a5,#3288bd);
    }
    .raster-legend.greys_grad {
        background:linear-gradient(to right,#ccc,#666,#333);
    }
</style>
""", unsafe_allow_html=True)


    render_map_view()

if __name__ == "__main__":
    main()