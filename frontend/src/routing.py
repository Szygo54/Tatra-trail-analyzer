import streamlit as st
import requests
import geopandas as gpd
import networkx as nx
import momepy
import rasterio
import math
from pyproj import Transformer
import json

def tobler_hiking_time(distance_m, slope_degrees):
    """Oblicza czas przejścia odcinka w sekundach na podstawie nachylenia."""
    if distance_m <= 0: return 0 
    dh = math.tan(math.radians(slope_degrees))
    velocity_kmh = 6 * math.exp(-3.5 * abs(dh + 0.05))
    velocity_ms = velocity_kmh * (1000 / 3600)
    return distance_m / velocity_ms

@st.cache_data(show_spinner="Budowanie grafu szlaków (to potrwa tylko raz)...")
def build_trail_graph(tipg_url: str, nmt_cog_url: str):
    """Pobiera szlaki, buduje graf, próbkuje NMT i wylicza czas przejścia."""
    
    # 1. Pobranie z tipg
    szlaki_url = f"{tipg_url}/collections/app.szlaki/items?limit=10000"
    data = requests.get(szlaki_url).json()
    gdf = gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:4326")
    gdf_metric = gdf.to_crs("EPSG:2180")
    
    # --- PANCERNE CZYSZCZENIE GEOMETRII I INDEKSÓW ---
    gdf_metric = gdf_metric.explode(index_parts=False)
    gdf_metric = gdf_metric.reset_index(drop=True)
    gdf_metric = gdf_metric[gdf_metric.geom_type == 'LineString']
    gdf_metric = gdf_metric.reset_index(drop=True)
    # ------------------------------------------------
    
    # 2. Budowa grafu
    G = momepy.gdf_to_nx(gdf_metric, approach='primal', length='length_m')
    nodes = list(G.nodes)
    
    # 3. Próbkowanie NMT
    with rasterio.open(nmt_cog_url) as src:
        transformer = Transformer.from_crs("EPSG:2180", src.crs, always_xy=True)
        nodes_for_raster = [transformer.transform(x, y) for x, y in nodes]
        elevations = list(src.sample(nodes_for_raster))
        for idx, node in enumerate(nodes):
            G.nodes[node]['z'] = elevations[idx][0]

    # 4. Wagi Toblera
    for u, v, data in G.edges(data=True):
        z_start = G.nodes[u]['z']
        z_end = G.nodes[v]['z']
        distance_m = data['length_m']
        
        slope_rad = math.atan2((z_end - z_start), distance_m)
        slope_degrees = math.degrees(slope_rad)
        
        time_forward = tobler_hiking_time(distance_m, slope_degrees)
        time_backward = tobler_hiking_time(distance_m, -slope_degrees)
        
        data['time_forward'] = time_forward
        data['time_backward'] = time_backward
        data['weight_time'] = max(time_forward, time_backward)

    return G

def get_route_geojson(G, start_node, end_node):
    """Szuka najszybszej ścieżki i zwraca GeoJSON, statystyki oraz dane do profilu wysokościowego."""
    path = nx.dijkstra_path(G, source=start_node, target=end_node, weight='weight_time')
    
    features = []
    total_distance_m = 0
    total_time_s = 0
    
    # NOWOŚĆ: Lista na dane do wykresu
    profile_data = []
    
    # Dodajemy pierwszy punkt startowy do wykresu (dystans 0)
    z_start_initial = G.nodes[path[0]]['z']
    profile_data.append({"Dystans (km)": 0.0, "Wysokość (m n.p.m.)": round(z_start_initial, 1)})
    
    for i in range(len(path) - 1):
        u = path[i]
        v = path[i + 1]
        edge_data = G[u][v][0] 
        
        geom = edge_data['geometry']
        dist = edge_data['length_m']
        time_s = edge_data['weight_time']
        
        z_start = G.nodes[u]['z']
        z_end = G.nodes[v]['z']
        
        if dist > 0:
            slope_deg = math.degrees(math.atan2((z_end - z_start), dist))
        else:
            slope_deg = 0
            
        total_distance_m += dist
        total_time_s += time_s
        
        # NOWOŚĆ: Zapisujemy narastający dystans i wysokość dla każdego kolejnego węzła
        profile_data.append({
            "Dystans (km)": round(total_distance_m / 1000, 3),
            "Wysokość (m n.p.m.)": round(z_end, 1)
        })
        
        features.append({
            "geometry": geom,
            "distance_m": round(dist, 1),
            "abs_slope": round(abs(slope_deg), 1)
        })
        
    route_gdf = gpd.GeoDataFrame(features, crs="EPSG:2180")
    route_gdf_wgs = route_gdf.to_crs("EPSG:4326")
    
    start_pt = route_gdf_wgs.geometry.iloc[0].coords[0]
    end_pt = route_gdf_wgs.geometry.iloc[-1].coords[-1]
    
    return {
        "geojson": json.loads(route_gdf_wgs.to_json()),
        "distance_km": total_distance_m / 1000,
        "time_min": total_time_s / 60,
        "start_point": start_pt,
        "end_point": end_pt,
        "profile": profile_data  
    }