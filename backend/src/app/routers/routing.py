from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
import networkx as nx
from pyproj import Transformer
from ..services.routing_engine import get_route_geojson

router = APIRouter()

class RouteRequest(BaseModel):
    nodes_sequence: list[tuple[float, float]]

@router.post("/calculate")
async def calculate_route(request: RouteRequest, app_request: Request):
    # flush=True wymusza natychmiastowe wyrzucenie tekstu do konsoli Dockera
    print("\n" + "="*40, flush=True)
    print("====== START ZAPYTANIA ======", flush=True)
    
    trail_graph = app_request.app.state.trail_graph
    
    if not trail_graph:
        print("DIAGNOZA: Graf szlaków to None (nie zbudował się przy starcie)!", flush=True)
        raise HTTPException(status_code=500, detail="Graf szlaków nie został załadowany.")
    
    print(f"DIAGNOZA: Rozmiar grafu -> Węzły: {len(trail_graph.nodes)}, Krawędzie: {len(trail_graph.edges)}", flush=True)
    
    try:
        transformer = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)
        graph_nodes = list(trail_graph.nodes)
        
        snapped_nodes = []
        for idx, (lon, lat) in enumerate(request.nodes_sequence):
            target_x, target_y = transformer.transform(lon, lat)
            best_node = None
            min_dist = float('inf')
            for node in graph_nodes:
                nx_x, nx_y = node
                dist = ((nx_x - target_x)**2 + (nx_y - target_y)**2)**0.5
                if dist < min_dist: 
                    min_dist = dist
                    best_node = node
            snapped_nodes.append(best_node)
            print(f"DIAGNOZA: Punkt {idx} dociągnięto do węzła z odległości {min_dist:.2f} m", flush=True)

        print("DIAGNOZA: Uruchamiam funkcję get_route_geojson...", flush=True)
        route_data = get_route_geojson(trail_graph, snapped_nodes, request.nodes_sequence)
        
        if not route_data:
            print("DIAGNOZA: get_route_geojson zwróciło None!", flush=True)
            raise HTTPException(status_code=404, detail="Nie można wyznaczyć trasy pomiędzy punktami.")
            
        print("DIAGNOZA: SUKCES - Trasa policzona!", flush=True)
        return route_data
        
    except nx.NetworkXNoPath:
        print("DIAGNOZA: BŁĄD! Algorytm Dijkstry odbił się od ściany (NetworkXNoPath).", flush=True)
        raise HTTPException(status_code=404, detail="Brak fizycznego połączenia w grafie.")
    except Exception as e:
        print(f"DIAGNOZA KRYTYCZNA: {e}", flush=True)
        raise HTTPException(status_code=500, detail=str(e))