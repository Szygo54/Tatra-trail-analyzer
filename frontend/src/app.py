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

        # Przygotowujemy listę punktów (Start + Koniec)
        features = [
            {"type": "Feature", "properties": {"type": "Start"}, "geometry": {"type": "Point", "coordinates": route_data["start_point"]}},
            {"type": "Feature", "properties": {"type": "Koniec"}, "geometry": {"type": "Point", "coordinates": route_data["end_point"]}}
        ]
        
        # Jeśli są punkty pośrednie, iterujemy po nich i dodajemy do mapy
        if route_data.get("via_points"):
            for pt in route_data["via_points"]:
                features.append({
                    "type": "Feature", 
                    "properties": {"type": "Przystanek"}, 
                    "geometry": {"type": "Point", "coordinates": pt}
                })

        points_geojson = {
            "type": "FeatureCollection",
            "features": features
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
                    "Przystanek", "#f97316",  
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

    with st.expander("Wyznaczanie trasy (Routing A*/Dijkstra)", expanded=False):
        if not nmt_url:
            st.warning("Nie znaleziono rastra wysokościowego. Funkcja wymaga włączonego STAC-a z plikiem 'nmt_baza'.")
        else:
            trail_graph = build_trail_graph(settings.tipg_url, nmt_url)
            nodes_list = list(trail_graph.nodes)

            if "dynamic_via_count" not in st.session_state:
                st.session_state.dynamic_via_count = 0  

            from pyproj import Transformer
            transformer_to_metric = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)
            transformer_to_wgs = Transformer.from_crs("EPSG:2180", "EPSG:4326", always_xy=True)
            
            miejsca_startowe_wgs = {
                "Kuźnice": [19.9806, 49.2694],
                "Palenica Białczańska": [20.1030, 49.2555],
                "Kiry (Dolina Kościeliska)": [19.8687, 49.2748],
                "Siwa Polana (Dolina Chochołowska)": [19.8291, 49.2828],
                "Dolina Strążyska": [19.9388, 49.2789],
                "Brzeziny": [20.0270, 49.2872],
                "Zazadnia": [20.0638, 49.2755],
                "Štrbské Pleso (Szczyrbskie Jezioro)": [20.0636, 49.1193],
                "Starý Smokovec (Stary Smokowiec)": [20.2215, 49.1412],
                "Tatranská Lomnica (Tatrzańska Łomnica)": [20.2798, 49.1668],
                "Biela Voda (Parking pod Zielonym Stawem)": [20.2917, 49.1866],
                "Lysá Poľana (Łysa Polana - Granica)": [20.1158, 49.2625]
            }

            miejsca_docelowe_wgs = {
                "Schronisko Murowaniec": [20.0075, 49.2436],
                "Schronisko Morskie Oko": [20.0709, 49.2014],
                "Schronisko w Dolinie Pięciu Stawów": [20.0486, 49.2136],
                "Schronisko na Hali Kondratowej": [19.9634, 49.2526],
                "Schronisko na Polanie Chochołowskiej": [19.7966, 49.2374],
                "Schronisko na Hali Ornak": [19.8569, 49.2319],
                "Schronisko w Dolinie Roztoki": [20.0869, 49.2307],
                "Kasprowy Wierch": [19.9818, 49.2324],
                "Rysy": [20.0880, 49.1795],
                "Giewont": [19.9340, 49.2510],
                "Świnica": [20.0094, 49.2195],
                "Kościelec": [20.0150, 49.2248],
                "Ciemniak (Czerwone Wierchy)": [19.8978, 49.2326],
                "Czarny Staw Gąsienicowy": [20.0163, 49.2300],
                "Czarny Staw pod Rysami": [20.0805, 49.1895],
                "Téryho chata (Dolina Pięciu Stawów Spiskich)": [20.1983, 49.1895],
                "Zbojnícka chata (Dolina Staroleśna)": [20.1659, 49.1764],
                "Chata pod Rysmi (Schronisko pod Rysami)": [20.0864, 49.1743],
                "Sliezsky dom (Dolina Wielicka)": [20.1558, 49.1561],
                "Chata pri Zelenom plese (Schronisko nad Zielonym Stawem)": [20.2218, 49.2096],
                "Popradské pleso (Schronisko nad Popradzkim Stawem)": [20.0799, 49.1506],
                "Skalnatá chata (Łomnicki Staw)": [20.2325, 49.1884],
                "Kriváň (Krywań)": [20.0000, 49.1626],
                "Slavkovský štít (Sławkowski Szczyt)": [20.1834, 49.1652],
                "Východná Vysoká (Mała Wysoka)": [20.1420, 49.1738],
                "Jahňací štít (Jagnięcy Szczyt)": [20.2036, 49.2210],
                "Kôprovský štít (Koprowy Wierch)": [20.0594, 49.1818],
                "Veľké Hincovo pleso (Wielki Staw Hińczowy)": [20.0607, 49.1751]
            }

            # --- DOCIĄGANIE OBU SŁOWNIKÓW DO GRAFU ---
            pozycje_startowe = {}
            pozycje_docelowe = {}

            def get_nearest_node(lon, lat, nodes_list):
                target_x, target_y = transformer_to_metric.transform(lon, lat)
                best_node = None
                min_dist = float('inf')
                for node in nodes_list:
                    nx_x, nx_y = node
                    dist = ((nx_x - target_x)**2 + (nx_y - target_y)**2)**0.5
                    if dist < min_dist: 
                        min_dist = dist
                        best_node = node
                return best_node

            for nazwa, coords in miejsca_startowe_wgs.items():
                pozycje_startowe[nazwa] = get_nearest_node(coords[0], coords[1], nodes_list)
                
            for nazwa, coords in miejsca_docelowe_wgs.items():
                pozycje_docelowe[nazwa] = get_nearest_node(coords[0], coords[1], nodes_list)

            for i, node in enumerate(nodes_list):
                nx_x, nx_y = node
                lon, lat = transformer_to_wgs.transform(nx_x, nx_y)
                nazwa_surowa = f"Węzeł {i} (Lon: {lon:.4f}, Lat: {lat:.4f})"
                pozycje_startowe[nazwa_surowa] = node
                pozycje_docelowe[nazwa_surowa] = node

            # --- GENEROWANIE DYNAMICZNEGO FORMULARZA ---
            st.markdown("#### Ustal plan trasy:")
            
            start_name = st.selectbox("Punkt początkowy (Start)", options=list(pozycje_startowe.keys()), index=0)
            
            chosen_via_names = []
            for i in range(st.session_state.dynamic_via_count):
                col_v1, col_v2 = st.columns([5, 1])
                via_name = col_v1.selectbox(f"Przystanek po drodze {i+1}", options=list(pozycje_docelowe.keys()), key=f"via_field_{i}")
                chosen_via_names.append(via_name)
                if col_v2.button("Usuń", key=f"del_field_{i}", help="Usuń ten przystanek"):
                    st.session_state.dynamic_via_count -= 1
                    st.rerun()

            col_btn1, col_btn2 = st.columns(2)
            if col_btn1.button("Dodaj punkt pośredni", use_container_width=True):
                st.session_state.dynamic_via_count += 1
                st.rerun()
            if st.session_state.dynamic_via_count > 0 and col_btn2.button("Usuń wszystkie przystanki", use_container_width=True):
                st.session_state.dynamic_via_count = 0
                st.rerun()

            end_name = st.selectbox("Punkt końcowy (Koniec)", options=list(pozycje_docelowe.keys()), index=0)

            if st.button("Wyznacz trasę", use_container_width=True):
                with st.spinner("Obliczanie optymalnego połączenia wielopunktowego..."):
                    try:
                        nodes_sequence = [pozycje_startowe[start_name]]
                        for v_name in chosen_via_names:
                            nodes_sequence.append(pozycje_docelowe[v_name])
                        nodes_sequence.append(pozycje_docelowe[end_name])
                        
                        st.session_state.route_data = get_route_geojson(trail_graph, nodes_sequence)
                        st.session_state.route_data["stop_names"] = [start_name] + chosen_via_names + [end_name]
                        
                        dist = st.session_state.route_data["distance_km"]
                        czas = st.session_state.route_data["time_min"]
                        st.success(f"Trasa wyznaczona! Liczba punktów: **{len(nodes_sequence)}**, Długość: **{dist:.2f} km**, Szacowany czas: **{czas:.0f} min**.")
                    except nx.NetworkXNoPath:
                        st.error("Brak fizycznego połączenia szlakami pomiędzy wybranymi punktami.")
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
            st.markdown("### Profil wysokościowy trasy")
            
            df_profile = pd.DataFrame(st.session_state.route_data["profile"])
            df_profile = df_profile.rename(columns={"Dystans (km)": "dystans", "Wysokość (m n.p.m.)": "wysokosc"})
            df_profile["dystans"] = pd.to_numeric(df_profile["dystans"], errors="coerce")
            df_profile["wysokosc"] = pd.to_numeric(df_profile["wysokosc"], errors="coerce")
            df_profile = df_profile[(df_profile["wysokosc"] > 300) & (df_profile["wysokosc"] < 3500)]
            
            area_chart = alt.Chart(df_profile).mark_area(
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
                y=alt.Y("wysokosc:Q", title="Wysokość (m n.p.m.)", scale=alt.Scale(zero=False, padding=10)),
                tooltip=[
                    alt.Tooltip("dystans:Q", title="Dystans (km)", format=".2f"),
                    alt.Tooltip("wysokosc:Q", title="Wysokość (m n.p.m.)", format=".1f")
                ]
            )
            
            final_chart = area_chart
            if "stops_km" in st.session_state.route_data and "stop_names" in st.session_state.route_data:
                stops_km = st.session_state.route_data["stops_km"]
                stop_names = st.session_state.route_data["stop_names"]
                
                df_stops = pd.DataFrame({
                    "dystans": stops_km,
                    "typ": stop_names
                })
                
                rules = alt.Chart(df_stops).mark_rule(
                    color='#3b82f6', 
                    size=2, 
                    strokeDash=[5, 5] 
                ).encode(
                    x='dystans:Q',
                    tooltip=[
                        alt.Tooltip('typ:N', title='Punkt'), 
                        alt.Tooltip('dystans:Q', title='Kilometr', format=".2f")
                    ]
                )
                
                final_chart = area_chart + rules
            
            st.altair_chart(final_chart, use_container_width=True)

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