import urllib.parse

import httpx
import streamlit as st
from maplibre import Map, MapOptions
from maplibre.controls import NavigationControl, ScaleControl
from maplibre.layer import Layer, LayerType
from maplibre.sources import RasterTileSource, VectorTileSource,GeoJSONSource, RasterDEMSource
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
def fetch_stac_collections() -> list[dict]:
    try:
        return httpx.get(f"{settings.stac_api_url}/collections", timeout=5).json().get("collections", [])
    except httpx.RequestError:
        return []


@st.cache_data(ttl=60)
def fetch_stac_items(collection_id: str) -> list[dict]:
    try:
        return httpx.get(
            f"{settings.stac_api_url}/collections/{collection_id}/items", timeout=5
        ).json().get("features", [])
    except httpx.RequestError:
        return []


# --- Tab: Mapa -----------------------------------------------------------------


def _visibility(visible: bool) -> dict:
    return {"visibility": "visible" if visible else "none"}




def build_map(visible_layers: set[str], items: list[dict], search_point: dict = None, search_szlaki: list = None, search_schroniska: list = None, search_gory: list = None, route_data: dict = None) -> Map:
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
            
            # Kolorowanie modelu wysokościowego za pomocą TiTilera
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
    
    # 1. NA SAMYM SPODZIE: Szlaki (Linie)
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

    # 2. ŚRODEK: Góry (Kropki)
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

    # 3. NA SAMEJ GÓRZE: Schroniska (Główne punkty z obwódką)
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

    # --- DYNAMICZNE WYNIKI ANALIZY PRZESTRZENNEJ ---
    if search_point:
        # 1. Środek analizy (Niebieski punkt)
        m.add_source("search_center", GeoJSONSource(data={
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [search_point["lon"], search_point["lat"]]}}]
        }))
        m.add_layer(Layer(
            type=LayerType.CIRCLE, id="search_center-layer", source="search_center",
            paint={"circle-color": "#0000FF", "circle-radius": 10, "circle-stroke-width": 2, "circle-stroke-color": "#FFFFFF"},
        ))
        
        # 2. Szlaki w pobliżu (Pogrubione jaskrawożółte linie)
        if search_szlaki:
            m.add_source("search_szlaki_res", GeoJSONSource(data={"type": "FeatureCollection", "features": search_szlaki}))
            m.add_layer(Layer(
                type=LayerType.LINE, id="search_szlaki-lines", source="search_szlaki_res",
                paint={"line-color": "#FFFF00", "line-width": 5, "line-opacity": 0.9},
            ))
            
        # 3. Schroniska w pobliżu (Duże turkusowe kropki z czarną obwódką)
        if search_schroniska:
            m.add_source("search_schroniska_res", GeoJSONSource(data={"type": "FeatureCollection", "features": search_schroniska}))
            m.add_layer(Layer(
                type=LayerType.CIRCLE, id="search_schroniska-pts", source="search_schroniska_res",
                paint={"circle-color": "#00FFFF", "circle-radius": 12, "circle-stroke-width": 2, "circle-stroke-color": "#000000"},
            ))
            
        # 4. Góry w pobliżu (Duże fioletowe kropki z czarną obwódką)
        if search_gory:
            m.add_source("search_gory_res", GeoJSONSource(data={"type": "FeatureCollection", "features": search_gory}))
            m.add_layer(Layer(
                type=LayerType.CIRCLE, id="search_gory-pts", source="search_gory_res",
                paint={"circle-color": "#FF00FF", "circle-radius": 10, "circle-stroke-width": 2, "circle-stroke-color": "#000000"},
            ))

    # --- WYZNACZONA TRASA (ROUTING DIJKSTRA + TOBLER) ---
    if route_data:
        # 1. Główna linia trasy stylizowana dynamicznie na podstawie atrybutu nachylenia ('abs_slope')
        m.add_source("routing_result", GeoJSONSource(data=route_data["geojson"]))
        m.add_layer(Layer(
            type=LayerType.LINE, 
            id="routing_result-layer", 
            source="routing_result",
            paint={
                # Interpolacja kolorów: płasko (0°) = zielony, średnio (15°) = żółty, ostro (30°+) = czerwony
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

        # 2. Wyraźne punkty Start (Czarny) oraz Koniec (Niebieski)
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

    if items:
        st.markdown("---")
        st.markdown("**Modele Terenu (COG &rarr; TiTiler):**", unsafe_allow_html=True)
        for item in items:
            item_id = item["id"]
            
            for asset_name, asset_data in item.get("assets", {}).items():
                if asset_name not in ["hillshade", "slope"]:
                    continue
                    
                layer_id = f"{item_id}-{asset_name}"
                title = asset_data.get("title", f"{item_id} ({asset_name})")
                is_default_on = (asset_name == "hillshade")
                
                if st.checkbox(title, value=is_default_on, key=f"layer_{layer_id}"):
                    visible.add(layer_id)
                
                colormap_class = "spectral_grad" if asset_name == "slope" else "greys_grad"
                st.markdown(
                    '<div style="display:flex;align-items:center;gap:6px;margin:-4px 0 4px 24px">'
                    f'<div class="raster-legend {colormap_class}" style="width:14px;height:9px;'
                    'border:1px solid #aaa"></div>'
                    f"<small>Raster TiTiler</small></div>",
                    unsafe_allow_html=True,
                )
    else:
        st.caption("Brak warstw rastrowych w STAC.")

    return visible

def render_map_tab() -> None:
    st.subheader("Mapa Interaktywna")
    
    if "map_lon" not in st.session_state: st.session_state.map_lon = 19.9800
    if "map_lat" not in st.session_state: st.session_state.map_lat = 49.2300

    if "search_szlaki" not in st.session_state: st.session_state.search_szlaki = None
    if "search_schroniska" not in st.session_state: st.session_state.search_schroniska = None
    if "search_gory" not in st.session_state: st.session_state.search_gory = None
    if "search_active" not in st.session_state: st.session_state.search_active = False
    
    # Zmienna na trasę z Dijkstry
    if "route_data" not in st.session_state: st.session_state.route_data = None

    def reset_search():
        st.session_state.search_szlaki = None
        st.session_state.search_schroniska = None
        st.session_state.search_gory = None
        st.session_state.route_geojson = None # Resetujemy też trasę

    # --- POBRANIE DANYCH STAC (Przesunięte wyżej, żeby pobrać URL rastra) ---
    items = fetch_stac_items("sample-imagery")
    
    # Automatyczne szukanie linku do modelu wysokościowego
    nmt_url = None
    for item in items:
        if "nmt_baza" in item.get("assets", {}):
            nmt_url = item["assets"]["nmt_baza"]["href"]
            break

    # --- EXPANDER 1: WYSZUKIWARKA (BUFOR) ---
    with st.expander("🌐 Wyszukiwarka Przestrzenna (Bufor)", expanded=True):
        c1, c2, c3 = st.columns(3)

        lon = c1.number_input("Długość (lon)", value=st.session_state.map_lon, format="%.4f", step=0.01)
        lat = c2.number_input("Szerokość (lat)", value=st.session_state.map_lat, format="%.4f", step=0.01)
        promien = c3.number_input("Promień analizy (m)", value=5000, step=500)
        
        if lon != st.session_state.map_lon or lat != st.session_state.map_lat:
            st.session_state.map_lon = lon
            st.session_state.map_lat = lat
        
        b1, b2, b3, b4 = st.columns(4)
        
        if b1.button("🏠 Tylko Schroniska"):
            reset_search()
            try:
                with st.spinner("Szukam schronisk..."):
                    r = httpx.get(f"{settings.backend_url}/locations/schroniska_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_schroniska = r.json().get("features", [])
                    st.session_state.search_active = True
            except Exception as e: st.error(f"Błąd połączenia API: {e}")

        if b2.button("⛰️ Tylko Szczyty"):
            reset_search()
            try:
                with st.spinner("Szukam gór..."):
                    r = httpx.get(f"{settings.backend_url}/locations/gory_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_gory = r.json().get("features", [])
                    st.session_state.search_active = True
            except Exception as e: st.error(f"Błąd połączenia API: {e}")

        if b3.button("🥾 Tylko Szlaki"):
            reset_search()
            try:
                with st.spinner("Szukam szlaków..."):
                    r = httpx.get(f"{settings.backend_url}/locations/szlaki_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_szlaki = r.json().get("features", [])
                    st.session_state.search_active = True
            except Exception as e: st.error(f"Błąd połączenia API: {e}")

        if b4.button("🚀 Pełna Analiza"):
            try:
                with st.spinner("Pełna analiza terenu..."):
                    r_szlaki = httpx.get(f"{settings.backend_url}/locations/szlaki_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_szlaki = r_szlaki.json().get("features", [])
                    
                    r_schroniska = httpx.get(f"{settings.backend_url}/locations/schroniska_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_schroniska = r_schroniska.json().get("features", [])
                    
                    r_gory = httpx.get(f"{settings.backend_url}/locations/gory_w_poblizu", params={"lon": lon, "lat": lat, "promien": promien}, timeout=5)
                    st.session_state.search_gory = r_gory.json().get("features", [])
                    st.session_state.search_active = True
            except Exception as e: st.error(f"Błąd połączenia API: {e}")

    # --- EXPANDER 2: WYZNACZANIE TRASY (ROUTING) ---
    with st.expander("🧭 Wyznaczanie trasy (Routing A*/Dijkstra)", expanded=False):
        if not nmt_url:
            st.warning("Nie znaleziono rastra wysokościowego. Funkcja wymaga włączonego STAC-a z plikiem 'nmt_baza'.")
        else:
            # Graf ładuje się z cache'a - zajmie to czas tylko za pierwszym razem!
            trail_graph = build_trail_graph(settings.tipg_url, nmt_url)
            nodes_list = list(trail_graph.nodes)
            
            st.markdown("Wybierz punkty początkowe i końcowe:")
            col_r1, col_r2, col_r3 = st.columns([2, 2, 1])
            
            # Tworzymy tłumaczy układów współrzędnych
            transformer_to_metric = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)
            transformer_to_wgs = Transformer.from_crs("EPSG:2180", "EPSG:4326", always_xy=True)
            
            # 1. Zdefiniowane miejsca (współrzędne GPS - Lon, Lat)
            miejsca_wgs = {
                "🏠 Kuźnice (Start)": [19.9806, 49.2694],
                "🏠 Schronisko Murowaniec": [20.0075, 49.2436],
                "💧 Morskie Oko": [20.0709, 49.2014],
                "💧 Dolina Pięciu Stawów": [20.0486, 49.2136], # <-- TUTAJ POPRAWKA! Wreszcie jest na swoim miejscu
                "⛰️ Kasprowy Wierch": [19.9818, 49.2324],
                "⛰️ Rysy": [20.0880, 49.1795],
                "⛰️ Giewont": [19.9340, 49.2510]
            }

            pozycje_w_menu = {}

            # 2. Dociągamy zdefiniowane miejsca do grafu (przeliczając na metry!)
            for nazwa, (lon, lat) in miejsca_wgs.items():
                target_x, target_y = transformer_to_metric.transform(lon, lat)
                best_node = None
                min_dist = float('inf')
                for node in nodes_list:
                    nx_x, nx_y = node # Węzły z grafu są w metrach
                    dist = ((nx_x - target_x)**2 + (nx_y - target_y)**2)**0.5
                    if dist < min_dist:
                        min_dist = dist
                        best_node = node
                pozycje_w_menu[nazwa] = best_node

            # 3. Doklejamy wszystkie surowe węzły (przeliczając je w drugą stronę na Lon/Lat, by ładnie wyglądały na ekranie)
            for i, node in enumerate(nodes_list):
                nx_x, nx_y = node
                lon, lat = transformer_to_wgs.transform(nx_x, nx_y)
                nazwa_wezla = f"📍 Węzeł {i} (Lon: {lon:.4f}, Lat: {lat:.4f})"
                pozycje_w_menu[nazwa_wezla] = node

            # Wyświetlanie list rozwijanych
            start_name = col_r1.selectbox("Start", options=list(pozycje_w_menu.keys()), index=0)
            end_name = col_r2.selectbox("Koniec", options=list(pozycje_w_menu.keys()), index=3)

            if col_r3.button("Dijkstra 🚀", use_container_width=True):
                with st.spinner("Obliczanie najszybszej drogi z uwzględnieniem stromizn..."):
                    try:
                        start_node = pozycje_w_menu[start_name]
                        end_node = pozycje_w_menu[end_name]
                        
                        # TARCZA OBRONNA: Blokujemy błąd z pustą geometrią!
                        if start_node == end_node:
                            st.warning("⚠️ Start i Koniec znajdują się w tym samym punkcie na szlaku! Wybierz inny cel.")
                        else:
                            st.session_state.route_data = get_route_geojson(trail_graph, start_node, end_node)
                            
                            dist = st.session_state.route_data["distance_km"]
                            czas = st.session_state.route_data["time_min"]
                            st.success(f"🏔️ Wyznaczono trasę! Długość: **{dist:.2f} km**, Szacowany czas: **{czas:.0f} min**.")
                            
                    except nx.NetworkXNoPath:
                        st.error("Brak fizycznego połączenia szlakami między tymi punktami.")
                    except Exception as e:
                        st.error(f"Błąd routingu: {e}")

    # --- RENDEROWANIE MAPY ---
    col1, col2 = st.columns([3, 1])
    
    with col2:
        visible_layers = render_legend(items)
        if st.session_state.search_szlaki is not None:
            st.markdown("### 🥾 Szlaki")
            if st.session_state.search_szlaki:
                suma_metrow = sum(f["properties"].get("dlugosc_m", 0) for f in st.session_state.search_szlaki)
                st.success(f"Odcinków: {len(st.session_state.search_szlaki)} ({suma_metrow / 1000:.1f} km)")
                
                # --- FUZJA WEKTOR-RASTER (Zonal Statistics) ---
                if st.button("⚠️ Analizuj nachylenie (>30°)"):
                    slope_url = None
                    for item in items:
                        if "slope" in item.get("assets", {}):
                            slope_url = item["assets"]["slope"]["href"]
                            break
                    
                    if not slope_url:
                        st.error("Nie znalazłem rastra 'slope' w metadanych STAC.")
                    else:
                        with st.spinner("Przecinanie szlaków z rastrem (TiTiler)..."):
                            try:
                                stats_url = "http://titiler:80/cog/statistics"
                                payload = {
                                    "type": "FeatureCollection", 
                                    "features": st.session_state.search_szlaki
                                }
                                resp = httpx.post(
                                    stats_url, 
                                    params={"url": slope_url, "categorical": True}, 
                                    json=payload, 
                                    timeout=20.0
                                )
                                stats_data = resp.json()
                                
                                stromizny = []
                                debug_wszystkie = []
                                
                                for f in stats_data.get("features", []):
                                    nazwa = f["properties"].get("name", "Nieznany odcinek")
                                    stats = f.get("properties", {}).get("statistics", {})
                                    
                                    b1_stats = stats.get("b1", stats.get("1", {}))
                                    max_slope = b1_stats.get("max", 0)
                                    
                                    debug_wszystkie.append({"Szlak": nazwa, "Zwrócona wartość (Max)": max_slope})
                                    
                                    if max_slope >= 30:
                                        stromizny.append({
                                            "Szlak": nazwa, 
                                            "Max Nachylenie": f"{max_slope:.1f}°"
                                        })
                                        
                                if stromizny:
                                    st.warning(f"Znalazłem {len(stromizny)} odcinków o niebezpiecznym nachyleniu (>30°)!")
                                    st.dataframe(stromizny, use_container_width=True)
                                else:
                                    st.warning("Brak wyników > 30. Analizujemy surowe dane z rastra:")
                                    debug_wszystkie = sorted(debug_wszystkie, key=lambda x: x["Zwrócona wartość (Max)"], reverse=True)
                                    st.dataframe(debug_wszystkie[:10], use_container_width=True)
                            except Exception as e:
                                st.error(f"Błąd analityki TiTiler: {e}")
            else:
                st.caption("Brak w podanym promieniu.")

    with col1:
        search_pt = {"lon": st.session_state.map_lon, "lat": st.session_state.map_lat} if st.session_state.search_active else None
        
        # PRZEKAZANIE st.session_state.route_geojson DO FUNKCJI MAPY
        st_maplibre(
            build_map(
                visible_layers=visible_layers, 
                items=items, 
                search_point=search_pt, 
                search_szlaki=st.session_state.search_szlaki, 
                search_schroniska=st.session_state.search_schroniska, 
                search_gory=st.session_state.search_gory,
                route_data=st.session_state.route_data  # NOWY PARAMETR
            ), 
            height=650
        )
        if st.session_state.route_data and "profile" in st.session_state.route_data:
            st.markdown("---")
            st.markdown("### ⛰️ Profil wysokościowy trasy")
            
            # 1. Wczytujemy dane
            df_profile = pd.DataFrame(st.session_state.route_data["profile"])
            
            # 2. KLUCZOWA NAPRAWA: Bezpieczne nazwy kolumn bez kropek i znaków specjalnych!
            df_profile = df_profile.rename(columns={
                "Dystans (km)": "dystans",
                "Wysokość (m n.p.m.)": "wysokosc"
            })
            
            # Wymuszamy typ liczbowy
            df_profile["dystans"] = pd.to_numeric(df_profile["dystans"], errors="coerce")
            df_profile["wysokosc"] = pd.to_numeric(df_profile["wysokosc"], errors="coerce")
            
            # Filtrujemy szumy (np. błędy NoData z krawędzi rastra)
            df_profile = df_profile[
                (df_profile["wysokosc"] > 300) & 
                (df_profile["wysokosc"] < 3500)
            ]
            
            # 3. PROFESJONALNY WYKRES ALTAIR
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
                    scale=alt.Scale(zero=False, padding=10) # Skala dopasowana do szczytów, a nie zera!
                ),
                tooltip=[
                    alt.Tooltip("dystans:Q", title="Dystans (km)", format=".2f"),
                    alt.Tooltip("wysokosc:Q", title="Wysokość (m n.p.m.)", format=".1f")
                ]
            )
            
            # Wyświetlamy wykres
            st.altair_chart(chart, use_container_width=True)
                    
# --- Tab: FastAPI --------------------------------------------------------------


def render_fastapi_tab() -> None:
    st.header("FastAPI - zapytania przestrzenne do PostGIS")
    
    # --- SEKCJA 1: BBOX ---
    st.subheader("1. Wyszukiwanie w obszarze (BBox)")
    st.markdown("Backend przyjmuje bbox i odpytuje PostGIS funkcją `ST_Within`.")

    col1, col2, col3, col4 = st.columns(4)
    with col1: minx = st.number_input("Min lon", value=19.85, format="%.4f")
    with col2: miny = st.number_input("Min lat", value=50.02, format="%.4f")
    with col3: maxx = st.number_input("Max lon", value=20.10, format="%.4f")
    with col4: maxy = st.number_input("Max lat", value=50.09, format="%.4f")

    if st.button("Wykonaj zapytanie bbox"):
        try:
            resp = httpx.get(
                f"{settings.backend_url}/locations/within",
                params={"minx": minx, "miny": miny, "maxx": maxx, "maxy": maxy},
                timeout=5,
            )
            data = resp.json()
            features = data.get("features", [])
            st.success(f"Znaleziono **{len(features)}** lokalizacji w bbox.")
            if features:
                rows = [{"id": f["id"], "name": f["properties"]["name"], "category": f["properties"]["category"]} for f in features]
                st.table(rows)
        except httpx.RequestError as e:
            st.error(f"Błąd połączenia: {e}")

    st.divider() 

    # --- SEKCJA 2: WYSZUKIWANIE W PROMIENIU ---
    st.subheader("2. Wyszukiwanie wokół punktu (Schroniska, Góry, Szlaki)")
    st.markdown("Wybierz punkt na mapie (lon/lat), promień wyszukiwania i kliknij czego szukasz.")

    c1, c2, c3 = st.columns(3)
    lon = c1.number_input("Długość (lon)", value=19.98, format="%.4f")
    lat = c2.number_input("Szerokość (lat)", value=49.23, format="%.4f")
    promien = c3.number_input("Promień (m)", value=5000, step=100)

    btn1, btn2, btn3 = st.columns(3)

    # Akcja dla schronisk
    if btn1.button("Szukaj schronisk"):
        try:
            resp = httpx.get(
                f"{settings.backend_url}/locations/schroniska_w_poblizu",
                params={"lon": lon, "lat": lat, "promien": promien},
                timeout=5,
            )
            data = resp.json()
            schroniska = data.get("schroniska", [])
            
            if schroniska:
                st.success(f"Znaleziono {len(schroniska)} schronisk w promieniu {promien}m:")
                st.table(schroniska)
            else:
                st.warning("Brak schronisk w podanym promieniu.")
        except httpx.RequestError as e:
            st.error(f"Błąd połączenia z backendem: {e}")

    # Akcja dla szczytów górskich
    if btn2.button("Szukaj gór"):
        try:
            resp = httpx.get(
                f"{settings.backend_url}/locations/gory_w_poblizu",
                params={"lon": lon, "lat": lat, "promien": promien},
                timeout=5,
            )
            data = resp.json()
            gory = data.get("gory", [])
            
            if gory:
                st.success(f"Znaleziono {len(gory)} szczytów górskich w promieniu {promien}m:")
                st.table(gory)
            else:
                st.warning("Brak szczytów w podanym promieniu.")
        except httpx.RequestError as e:
            st.error(f"Błąd połączenia z backendem: {e}")

    # Akcja dla szlaków
    if btn3.button("Szukaj szlaków"):
        try:
            resp = httpx.get(
                f"{settings.backend_url}/locations/szlaki_w_poblizu",
                params={"lon": lon, "lat": lat, "promien": promien},
                timeout=5,
            )
            data = resp.json()
            features = data.get("features", [])
            
            if features:
                st.success(f"Znaleziono {len(features)} odcinków szlaków w promieniu {promien}m:")
                rows = [{"id": f["properties"]["id"], "nazwa": f["properties"]["name"]} for f in features]
                st.table(rows)
            else:
                st.warning("Brak szlaków w podanym promieniu.")
        except httpx.RequestError as e:
            st.error(f"Błąd połączenia z backendem: {e}")


# --- Tab: TiTiler --------------------------------------------------------------


def render_titiler_tab() -> None:
    st.subheader("TiTiler - metadane i statystyki rastra (COG)")

    items = fetch_stac_items("sample-imagery")
    if not items:
        st.warning("Brak itemow w STAC.")
        return

    col_sel1, col_sel2 = st.columns(2)
    with col_sel1:
        item_ids = [item["id"] for item in items]
        selected_id = st.selectbox("Wybierz kafel z STAC", item_ids)
        item = next(i for i in items if i["id"] == selected_id)
    
    with col_sel2:
        asset_names = list(item.get("assets", {}).keys())
        selected_asset = st.selectbox("Wybierz zasób rastrowy", asset_names)

    cog_url = urllib.parse.quote(item["assets"][selected_asset]["href"], safe="")
    
    col1, col2 = st.columns(2)

    with col1:
        if st.button("Pobierz metadane (/cog/info)"):
            try:
                resp = httpx.get(
                    f"{settings.titiler_url}/cog/info",
                    params={"url": urllib.parse.unquote(cog_url)},
                    timeout=15,
                )
                info = resp.json()
                st.json({
                    "bounds": info.get("bounds"),
                    "crs": info.get("crs"),
                    "width": info.get("width"),
                    "height": info.get("height"),
                    "dtype": info.get("dtype"),
                    "nodata_type": info.get("nodata_type"),
                    "band_descriptions": info.get("band_descriptions"),
                })
            except httpx.RequestError as e:
                st.error(str(e))

    with col2:
        if st.button("Pobierz statystyki (/cog/statistics)"):
            try:
                resp = httpx.get(
                    f"{settings.titiler_url}/cog/statistics",
                    params={"url": urllib.parse.unquote(cog_url)},
                    timeout=15,
                )
                st.json(resp.json())
            except httpx.RequestError as e:
                st.error(str(e))

    st.markdown("---")
    st.markdown("### Diagnostyka - Sprawdź surowy obraz")
    
    if selected_asset == "slope":
        params = "colormap_name=spectral_r&rescale=0,90"
    else:
        params = "rescale=0,255"
        
    test_url = f"{settings.public_titiler_url}/cog/tiles/WebMercatorQuad/11/1138/701.png?url={cog_url}&{params}"
    
    st.markdown(f"Jeśli mapa na pierwszej zakładce nadal jest pusta, **kliknij w poniższy link**. Powinien otworzyć się obrazek 256x256 pikseli. Jeśli zamiast obrazka zobaczysz błąd w przeglądarce, skopiuj jego treść – to rozwiąże zagadkę!")
    st.markdown(f"👉 **[Kliknij tutaj, aby otworzyć przykładowy kafelek]({test_url})**")


# --- Tab: STAC -----------------------------------------------------------------


def render_stac_tab() -> None:
    st.subheader("STAC API - katalog danych przestrzennych")

    tab_browse, tab_search = st.tabs(["Przegladarka", "Wyszukiwanie przestrzenne"])

    with tab_browse:
        collections = fetch_stac_collections()
        if not collections:
            st.warning("Brak polaczenia z STAC API lub brak kolekcji.")
            return
        for collection in collections:
            with st.expander(f"Kolekcja: **{collection['id']}**"):
                st.write(collection.get("description", ""))
                items = fetch_stac_items(collection["id"])
                st.write(f"Liczba itemow: **{len(items)}**")
                for item in items:
                    with st.expander(f"Item: {item['id']}"):
                        st.json(item)

    with tab_search:
        st.markdown("STAC `POST /search` - wyszukiwanie po bbox i przedziale czasowym:")
        col1, col2 = st.columns(2)
        with col1:
            bbox_str = st.text_input("bbox (minx,miny,maxx,maxy)", "18.0,49.0,21.0,51.5")
        with col2:
            datetime_str = st.text_input("datetime", "2020-01-01T00:00:00Z/..")

        if st.button("Szukaj w STAC"):
            try:
                bbox = [float(x) for x in bbox_str.split(",")]
                resp = httpx.post(
                    f"{settings.stac_api_url}/search",
                    json={"bbox": bbox, "datetime": datetime_str},
                    timeout=10,
                )
                result = resp.json()
                features = result.get("features", [])
                st.success(f"Znaleziono **{len(features)}** itemow.")
                for feat in features:
                    st.json({"id": feat["id"], "bbox": feat.get("bbox"),
                             "datetime": feat["properties"].get("datetime"),
                             "assets": list(feat.get("assets", {}).keys())})
            except Exception as e:
                st.error(str(e))


# --- Tab: tipg -----------------------------------------------------------------


def render_tipg_tab() -> None:
    st.subheader("tipg - OGC API Features + kafle wektorowe MVT")

    st.markdown(
        "tipg automatycznie odkrywa tabele PostGIS i udostepnia je jako "
        "**OGC API Features** (GeoJSON) i **MVT tiles**."
    )

    col1, col2 = st.columns(2)

    with col1:
        st.markdown("**Kolekcje odkryte w PostGIS:**")
        try:
            resp = httpx.get(f"{settings.tipg_url}/collections", timeout=5)
            colls = resp.json().get("collections", [])
            for c in colls:
                st.write(f"- `{c['id']}`")
        except httpx.RequestError as e:
            st.error(str(e))

    with col2:
        st.markdown("**Featury z OGC API Features (`/items`):**")
        try:
            resp = httpx.get(
                f"{settings.tipg_url}/collections/app.locations/items",
                params={"limit": 5},
                timeout=5,
            )
            features = resp.json().get("features", [])
            for f in features:
                coords = f["geometry"]["coordinates"]
                props = f["properties"]
                st.write(f"- **{props['name']}** ({props['category']}) @ {coords[0]:.4f}, {coords[1]:.4f}")
        except httpx.RequestError as e:
            st.error(str(e))

    st.markdown("---")
    st.markdown("**Format kafla MVT** (uzywany przez MapLibre na mapie):")
    st.code(
        f"{settings.public_tipg_url}"
        "/collections/app.locations/tiles/WebMercatorQuad/{z}/{x}/{y}"
    )
    st.caption("Warstwa w kaflu MVT zawsze nazywa sie `default` (niezaleznie od nazwy tabeli).")


# --- Main ----------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Geoinformatics App", layout="wide")
    st.title("Geoinformatics App")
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

    tabs = st.tabs(["Mapa", "FastAPI", "TiTiler", "STAC", "tipg"])

    with tabs[0]:
        render_map_tab()
    with tabs[1]:
        render_fastapi_tab()
    with tabs[2]:
        render_titiler_tab()
    with tabs[3]:
        render_stac_tab()
    with tabs[4]:
        render_tipg_tab()


if __name__ == "__main__":
    main()