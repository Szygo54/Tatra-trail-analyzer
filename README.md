# Tatra Trail Analyzer - Bezpieczna Nawigacja Górska

Interaktywna aplikacja geoinformatyczna zaprojektowana z myślą o turystach odwiedzających Tatrzański Park Narodowy (po stronie polskiej i słowackiej). Głównym celem projektu jest wspomaganie planowania wędrówek poprzez analizę przewyższeń oraz wizualizację stromości poszczególnych odcinków szlaku.

**Autorzy:** Amelia Mikulska, Szymon Piecuch, Geoinformatyka (AGH)

## Główne Funkcjonalności

* **Routing i Wyznaczanie Trasy:** Użytkownik wybiera punkt początkowy i końcowy (z listy znanych miejsc lub węzłów), a aplikacja automatycznie wyznacza najszybszą trasę, biorąc pod uwagę ukształtowanie terenu.
* **Kolorystyczna Analiza Stromości:** Dynamiczne kolorowanie wyznaczonego szlaku na mapie 3D. Odcienie płynnie zmieniają się od zielonego (odcinki płaskie/łagodne), przez żółty, aż do czerwonego (bardzo strome i wymagające podejścia powyżej 30 stopni).
* **Interaktywny Profil Wysokościowy:** Aplikacja generuje szczegółowy, responsywny wykres obszarowy (oparty na bibliotece Altair) przedstawiający profil wysokościowy na całej długości wybranej trasy, co ułatwia ocenę trudności wyprawy.

## Wykorzystane Dane

* **Dane Wektorowe (OpenStreetMap)**: Pobrane i przetworzone dane dotyczące przebiegu szlaków turystycznych (LineString), lokalizacji schronisk górskich (Point) oraz wyselekcjonowanych szczytów górskich (przefiltrowanych po wybitności i wysokości). Dane te są przechowywane w bazie PostGIS.
* **Dane Rastrowe:** Dane Rastrowe (NMT i DEM): Numeryczny Model Terenu serwowany jako pliki Cloud Optimized GeoTIFF (COG) i katalogowany za pomocą specyfikacji STAC. Dodatkowo, do natywnego renderowania trójwymiarowego widoku mapy (Teren 3D i Hillshade) wykorzystywany jest zewnętrzny globalny model AWS Terrarium.

## Logika analityczna

Za płynnym działaniem aplikacji kryje się złożony proces przetwarzania danych przestrzennych:

1. **Szlaki jako Grafy Matematyczne:** Pobrane z bazy odcinki szlaków nie są traktowane tylko jako linie na mapie. Za pomocą bibliotek `momepy` i `NetworkX` sieć szlaków jest konwertowana na **graf topologiczny**. Skrzyżowania i charakterystyczne punkty stają się "węzłami" (nodes), a łączące je ścieżki "krawędziami" (edges).
2. **Próbkowanie Modelu Wysokościowego (NMT):** Aby trasa "rozumiała" góry, aplikacja odpytuje raster wysokościowy (NMT) za pomocą biblioteki `rasterio`. Każdy węzeł w grafie otrzymuje swoją dokładną współrzędną `Z` (wysokość m n.p.m.). Na tej podstawie precyzyjnie wyliczane jest nachylenie każdego, nawet najmniejszego odcinka szlaku.
3. **Inteligentny Routing (Funkcja Toblera):** Szukanie trasy odbywa się za pomocą algorytmu Dijkstry, ale tzw. "kosztem" przejścia nie jest sama odległość w metrach, lecz **czas**. Algorytm wykorzystuje matematyczną **Funkcję Toblera (Tobler's hiking function)**, która na podstawie różnicy wysokości i dystansu oblicza, jak bardzo nachylenie terenu spowolni turystę. Dzięki temu wyznaczana trasa jest najbardziej optymalna czasowo, a niekoniecznie najkrótsza fizycznie.
4. **Wykresy:** Po znalezieniu trasy, aplikacja zbiera przewyższenia węzeł po węźle. Wynik jest czyszczony z anomalii i szumów, a następnie przekazywany do modułu analitycznego, który rysuje elegancki profil wysokościowy dystans vs m n.p.m.


## Technologie

| Technologia | Rola w projekcie |
|-------------|------------------|
| **Streamlit** | Główny interfejs analityczny; interaktywne wykresy (`Altair`) i mapa 3D oparta na bibliotece `MapLibre GL JS` |
| **NetworkX & momepy** | Silnik routingu, budowa i analiza grafów przestrzennych na podstawie geometrii szlaków |
| **FastAPI** | REST API obsługujące backendową logikę przestrzenną |
| **PostGIS** | Relacyjna baza danych przestrzennych (dane wektorowe) |
| **pgSTAC & stac-fastapi**| Przechowywanie metadanych i obsługa zapytań przestrzenno-czasowych (STAC API) dla danych rastrowych |
| **TiTiler** | Serwer kafelkowy w locie renderujący dane z plików COG (NMT, spadki) oraz wykonujący analitykę zonalną |
| **tipg** | Automatyczne serwowanie szybkich kafli wektorowych (MVT) prosto z tabel PostGIS |
| **Docker + UV** | Konteneryzacja całego środowiska i zarządzanie pakietami Pythona |

## Architektura Systemu

```text
Przeglądarka (Użytkownik)
    |
    +-- MapLibre JS (kafle MVT) --> tipg :8083 --> PostGIS
    +-- MapLibre JS (kafle XYZ) --> TiTiler :8082 --> COG (URL ze STAC)
    |
Streamlit :8501 (UI & Grafy & Routing)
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
