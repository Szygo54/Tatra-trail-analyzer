# Tatra Trail Analyzer - Bezpieczna Nawigacja Górska

Interaktywna aplikacja geoinformatyczna zaprojektowana z myślą o turystach odwiedzających Tatrzański Park Narodowy (po stronie polskiej i słowackiej). Głównym celem projektu jest wspomaganie planowania wędrówek poprzez analizę przewyższeń oraz wizualizację stromości poszczególnych odcinków szlaku.

**Autorzy:** Amelia Mikulska, Szymon Piecuch, Geoinformatyka (AGH)

## Główne Funkcjonalności

* **Routing i Wyznaczanie Trasy:** Użytkownik wybiera punkt początkowy i końcowy, a aplikacja automatycznie wyznacza przebieg trasy i wizualizuje ją na mapie 3D.
* **Kolorystyczna Analiza Stromości:** Dynamiczne kolorowanie wyznaczonego szlaku na mapie – odcienie płynnie zmieniają się od zielonego (odcinki łagodne) do czerwonego (bardzo strome podejścia).
* **Interaktywny Profil Wysokościowy:** Aplikacja generuje szczegółowy wykres liniowy przedstawiający profil wysokościowy na całej długości wybranej trasy.

## Wykorzystane Dane

* **Dane Wektorowe (OpenStreetMap):** Szlaki turystyczne (`LineString`), schroniska górskie (`Point`) oraz wyselekcjonowane szczyty górskie (`Point`, filtrowane po wybitności/wysokości).
* **Dane Rastrowe:** Numeryczny Model Terenu (DEM) i inne.

## Technologie

| Technologia | Rola w projekcie |
|-------------|------------------|
| **FastAPI** | REST API obsługujące logikę przestrzenną (np. dzielenie szlaków, bufory) |
| **PostGIS** | Relacyjna baza danych przestrzennych (dane wektorowe) |
| **pgSTAC** | Rozszerzenie PostgreSQL do obsługi katalogu danych STAC |
| **stac-fastapi** | Serwer STAC API (OGC STAC 1.0) przechowujący metadane map spadków/ekspozycji |
| **TiTiler** | W locie serwuje kafle rastrowe z plików COG i wykonuje Zonal Statistics |
| **tipg** | Automatyczne serwowanie kafli wektorowych (MVT) z tabel PostGIS |
| **Streamlit** | Główny interfejs z mapą 3D opartą na MapLibre GL JS |
| **Docker + UV** | Konteneryzacja całego środowiska |

## Architektura Systemu

```text
Przeglądarka
    |
    +-- MapLibre JS (kafle MVT) --> tipg :8083 --> PostGIS
    +-- MapLibre JS (kafle XYZ) --> TiTiler :8082 --> COG (URL ze STAC)
    |
Streamlit :8501
    |
    +-- httpx (logika) --> FastAPI :8000 --> PostGIS
    +-- httpx (zonal stats) --> TiTiler :8082
    +-- httpx (wyszukiwanie) --> STAC API :8080 --> PostGIS (pgSTAC)
```

## Start Aplikacji
Uruchomienie kompletnego środowiska odbywa się za pomocą przygotowanych komend:
```bash
# 1. Sklonuj repozytorium i przejdź do katalogu projektu
git clone <url_repozytorium>
cd python1-project

# 2. Skopiuj plik konfiguracyjny
cp .env.example .env

# 3. Zbuduj i uruchom serwisy w tle
make build
make up

# 4. Poczekaj ~30 sekund (skrypt db-init ładuje dane wektorowe i STAC), sprawdź status
make ps

# 5. Otwórz poszczególne panele w przeglądarce:
# Streamlit (UI):     http://localhost:8505
# FastAPI (Logika):   http://localhost:8005/docs
# STAC API:           http://localhost:8080
# TiTiler:            http://localhost:8082/docs
# tipg:               http://localhost:8083
```

## Dostepne komendy Make

```bash
make up        # Uruchom serwisy w tle
make down      # Zatrzymaj serwisy
make build     # Zbuduj obrazy Dockera
make logs      # Sledz logi (Ctrl+C aby wyjsc)
make ps        # Status serwisow
make reset     # Zatrzymaj i usun dane (volumes) - UWAGA: kasuje baze
make shell-db  # Otworz powloke psql
```

## Struktura projektu

```
python1-project/
|
|- docker-compose.yml          # Definicja wszystkich serwisow
|- .env.example                # Przykladowe zmienne srodowiskowe
|- Makefile                    # Skroty do czesto uzywanych komend
|
|- data/                       # Dane przykladowe (zastap swoimi!)
|   |- sample_features.geojson # Punkty Krakowa -> PostGIS
|   |- stac_collection.json    # Definicja kolekcji STAC
|   +- stac_items.json         # Itemy STAC z linkami do COG
|
|- scripts/                    # Jednorazowe ladowanie danych (db-init)
|   |- ingest_data.py          # Glowny skrypt ingestion
|   |- Dockerfile
|   +- pyproject.toml
|
|- backend/                    # FastAPI - tu piszesz logike biznesowa
|   |- src/app/
|   |   |- main.py             # Konfiguracja aplikacji
|   |   |- config.py           # Zmienne srodowiskowe (pydantic-settings)
|   |   |- database.py         # Klasa Database (asyncpg)
|   |   |- models.py           # Modele danych (Pydantic)
|   |   |- dependencies.py     # Dependency injection (get_db)
|   |   +- routers/
|   |       |- health.py       # GET /health
|   |       +- locations.py    # CRUD dla lokalizacji
|   |- Dockerfile
|   +- pyproject.toml
|
|- frontend/                   # Streamlit - tu piszesz UI
|   |- src/
|   |   |- app.py              # Glowna aplikacja Streamlit
|   |   +- config.py           # Adresy serwisow
|   |- Dockerfile
|   +- pyproject.toml
|
|- stac-api/                   # stac-fastapi-pgstac (minimalna konfiguracja)
|   |- main.py
|   |- Dockerfile
|   +- pyproject.toml
|
+- tipg/                       # tipg - serwer kafli wektorowych
    |- Dockerfile
    +- pyproject.toml
```
