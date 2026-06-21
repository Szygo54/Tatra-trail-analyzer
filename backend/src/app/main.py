import requests
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import Database
from .routers import health, locations, routing
from .services.routing_engine import build_trail_graph


@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- 1. POŁĄCZENIE Z BAZĄ DANYCH ---
    db = Database(settings.database_url)
    await db.connect()
    app.state.db = db
    
    # --- 2. INICJALIZACJA GRAFU PRZESTRZENNEGO ---
    print("Trwa budowanie grafu szlaków w pamięci backendu...", flush=True)
    try:
        nmt_url = None
        
        # Pobieramy adres STAC API z ustawień. 
        # Jeśli go nie ma w settings, użyje domyślnego wewnątrz sieci Dockera.
        stac_url = getattr(settings, 'stac_api_url', "http://stac:8080") 
        
        print(f"Odpytuję STAC API pod adresem: {stac_url}...", flush=True)
        stac_response = requests.get(f"{stac_url}/collections/sample-imagery/items", timeout=10)
        
        if stac_response.status_code == 200:
            items = stac_response.json().get("features", [])
            for item in items:
                if "nmt_baza" in item.get("assets", {}):
                    nmt_url = item["assets"]["nmt_baza"]["href"]
                    break
        
        if not nmt_url:
            raise ValueError(f"Nie znaleziono adresu nmt_baza w odpowiedzi ze STAC API ({stac_url}).")

        print(f"Znaleziono NMT URL: {nmt_url}. Odpalam algorytm budowy grafu...", flush=True)
        app.state.trail_graph = build_trail_graph(settings.tipg_url, nmt_url)
        print("Graf zainicjalizowany pomyślnie!", flush=True)
        
    except Exception as e:
        print(f"Błąd przy budowaniu grafu: {e}", flush=True)
        # W razie błędu ustawiamy None, żeby serwer i tak wystartował
        app.state.trail_graph = None

    yield
    
    # --- 3. CZYSZCZENIE ZASOBÓW PRZY ZAMYKANIU SERWERA ---
    await db.disconnect()


app = FastAPI(title="Geoinformatics API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(locations.router, prefix="/locations", tags=["locations"])

app.include_router(routing.router, prefix="/routing", tags=["routing"])