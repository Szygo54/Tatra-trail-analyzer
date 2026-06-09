import urllib.parse

import httpx
import streamlit as st
from maplibre import Map, MapOptions
from maplibre.controls import NavigationControl, ScaleControl
from maplibre.layer import Layer, LayerType
from maplibre.sources import RasterTileSource, VectorTileSource
from maplibre.streamlit import st_maplibre

from config import settings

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


def build_map(visible_layers: set[str], items: list[dict]) -> Map:
    m = Map(MapOptions(center=TATRY_CENTER, zoom=10, style=CARTO_POSITRON))
    m.add_control(NavigationControl())
    m.add_control(ScaleControl())

    # TiTiler - dynamiczne ładowanie zasobów rastrowych (hillshade i slope)
    for item in items:
        item_id = item["id"]
        
        for asset_name, asset_data in item.get("assets", {}).items():
            if asset_name not in ["hillshade", "slope"]:
                continue

            layer_id = f"{item_id}-{asset_name}"
            cog_url = urllib.parse.quote(asset_data["href"], safe="")
            
            # POPRAWKA: Różne traktowanie spadków i cieniowania
            if asset_name == "slope":
                params = "colormap_name=spectral_r&rescale=0,90"
            else:
                # Cieniowanie to 1 kanał, wystarczy rescale, BEZ colormap (to powodowało błąd!)
                params = "rescale=0,255"

            # POPRAWKA: Wymuszamy format .png na końcu ścieżki
            titiler_tiles = (
                f"{settings.public_titiler_url}"
                f"/cog/tiles/WebMercatorQuad/{{z}}/{{x}}/{{y}}.png"
                f"?url={cog_url}&{params}"
            )
            
            m.add_source(layer_id, RasterTileSource(tiles=[titiler_tiles], tile_size=256))
            m.add_layer(Layer(
                type=LayerType.RASTER,
                id=f"{layer_id}-layer",
                source=layer_id,
                paint={"raster-opacity": 0.7 if asset_name == "slope" else 0.8},
                layout=_visibility(layer_id in visible_layers),
            ))

    # tipg - schroniska
    tipg_schroniska = (
        f"{settings.public_tipg_url}"
        "/collections/app.schroniska/tiles/WebMercatorQuad/{z}/{x}/{y}"
    )
    m.add_source("schroniska", VectorTileSource(tiles=[tipg_schroniska]))
    m.add_layer(Layer(
        type=LayerType.CIRCLE,
        id="schroniska-layer",
        source="schroniska",
        source_layer="default",
        paint={"circle-color": "#e63946", "circle-radius": 8, "circle-opacity": 0.9},
        layout=_visibility("schroniska" in visible_layers),
    ))

    # tipg - szlaki
    tipg_szlaki = (
        f"{settings.public_tipg_url}"
        "/collections/app.szlaki/tiles/WebMercatorQuad/{z}/{x}/{y}"
    )
    m.add_source("szlaki", VectorTileSource(tiles=[tipg_szlaki]))
    m.add_layer(Layer(
        type=LayerType.LINE,
        id="szlaki-layer",
        source="szlaki",
        source_layer="default",
        paint={"line-color": "#2a9d8f", "line-width": 2, "line-opacity": 0.8},
        layout=_visibility("szlaki" in visible_layers),
    ))

    # tipg - góry
    tipg_gory = (
        f"{settings.public_tipg_url}"
        "/collections/app.gory/tiles/WebMercatorQuad/{z}/{x}/{y}"
    )
    m.add_source("gory", VectorTileSource(tiles=[tipg_gory]))
    m.add_layer(Layer(
        type=LayerType.CIRCLE,
        id="gory-layer",
        source="gory",
        source_layer="default",
        paint={"circle-color": "#f4a261", "circle-radius": 6, "circle-opacity": 0.9},
        layout=_visibility("gory" in visible_layers),
    ))

    return m


def render_legend(items: list[dict]) -> set[str]:
    st.markdown("**Legenda**")

    visible: set[str] = set()

    if st.checkbox("Schroniska", value=True, key="layer_schroniska"):
        visible.add("schroniska")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:14px;height:14px;border-radius:50%;background:#e63946"></div>'
        "<small>punkty &rarr; tipg (MVT)</small></div>",
        unsafe_allow_html=True,
    )

    if st.checkbox("Szlaki", value=True, key="layer_szlaki"):
        visible.add("szlaki")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:14px;height:3px;background:#2a9d8f"></div>'
        "<small>linie &rarr; tipg (MVT)</small></div>",
        unsafe_allow_html=True,
    )

    if st.checkbox("Góry", value=True, key="layer_gory"):
        visible.add("gory")
    st.markdown(
        '<div style="display:flex;align-items:center;gap:6px;margin:2px 0 4px 24px">'
        '<div style="width:14px;height:14px;border-radius:50%;background:#f4a261"></div>'
        "<small>punkty &rarr; tipg (MVT)</small></div>",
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
    st.subheader("Mapa")
    items = fetch_stac_items("sample-imagery")
    col1, col2 = st.columns([3, 1])
    with col2:
        visible_layers = render_legend(items)
    with col1:
        st_maplibre(build_map(visible_layers, items), height=650)


# --- Tab: FastAPI --------------------------------------------------------------


def render_fastapi_tab() -> None:
    st.header("FastAPI - zapytania przestrzenne do PostGIS")
    
    # --- SEKCJA 1: BBOX (Istniejący kod) ---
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

    st.divider() # Oddzielenie sekcji linią poziomą

    # --- SEKCJA 2: WYSZUKIWANIE W PROMIENIU ---
    st.subheader("2. Wyszukiwanie wokół punktu (Schroniska, Góry, Szlaki)")
    st.markdown("Wybierz punkt na mapie (lon/lat), promień wyszukiwania i kliknij czego szukasz.")

    # Jedno wspólne wprowadzanie współrzędnych
    c1, c2, c3 = st.columns(3)
    lon = c1.number_input("Długość (lon)", value=19.98, format="%.4f")
    lat = c2.number_input("Szerokość (lat)", value=49.23, format="%.4f")
    promien = c3.number_input("Promień (m)", value=5000, step=100)

    # Ustawiamy trzy przyciski obok siebie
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
                # Wyciągamy tylko ID i nazwę do ładnej tabeli (bez współrzędnych węzłów)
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
        
    # Tworzymy bezpośredni link do jednego z kafelków na zoomie 11, który leży w Tatrach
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