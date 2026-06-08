import json
import os
from pathlib import Path

import psycopg
from pypgstac.db import PgstacDB
from pypgstac.load import Loader, Methods

DATA_DIR = Path("/data")


class DataIngester:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def run(self) -> None:
        self._setup_tables()
        self._load_schroniska()
        self._load_szlaki()
        self._load_gory()
        self._load_stac_catalog()
        print("Ingestion complete.")

    def _setup_tables(self) -> None:
        with psycopg.connect(self._url) as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS app;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app.schroniska (
                    id             SERIAL PRIMARY KEY,
                    osm_id         TEXT,
                    name           TEXT,
                    ele            INTEGER,
                    tourism        TEXT,
                    opening_hours  TEXT,
                    website        TEXT,
                    shower         TEXT,
                    addr_city      TEXT,
                    addr_postcode  TEXT,
                    geom           GEOMETRY(Point, 4326)
                );
                CREATE INDEX IF NOT EXISTS schroniska_geom_idx
                    ON app.schroniska USING GIST (geom);
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app.szlaki (
                    id          SERIAL PRIMARY KEY,
                    osm_id      TEXT,
                    name        TEXT,
                    colour      TEXT,
                    route       TEXT,
                    network     TEXT,
                    osmc_symbol TEXT,
                    description TEXT,
                    geom        GEOMETRY(Geometry, 4326)
                );
                CREATE INDEX IF NOT EXISTS szlaki_geom_idx
                    ON app.szlaki USING GIST (geom);
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app.gory (
                    id          SERIAL PRIMARY KEY,
                    osm_id      TEXT,
                    name        TEXT,
                    name_pl     TEXT,
                    name_de     TEXT,
                    ele         INTEGER,
                    prominence  INTEGER,
                    "natural"   TEXT,
                    wikidata    TEXT,
                    wikipedia   TEXT,
                    geom        GEOMETRY(Point, 4326)
                );
                CREATE INDEX IF NOT EXISTS gory_geom_idx
                    ON app.gory USING GIST (geom);
            """)
        print("Tables ready.")

    def _load_schroniska(self) -> None:
        features = self._read_features("schroniska.geojson")
        with psycopg.connect(self._url) as conn:
            conn.execute("TRUNCATE app.schroniska RESTART IDENTITY")
            for f in features:
                p = f["properties"]
                lon, lat = f["geometry"]["coordinates"]
                conn.execute(
                    """
                    INSERT INTO app.schroniska
                        (osm_id, name, ele, tourism, opening_hours, website,
                         shower, addr_city, addr_postcode, geom)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_MakePoint(%s, %s), 4326))
                    """,
                    (
                        p.get("@id"),
                        p.get("name"),
                        self._int(p.get("ele")),
                        p.get("tourism"),
                        p.get("opening_hours"),
                        p.get("website"),
                        p.get("shower"),
                        p.get("addr:city"),
                        p.get("addr:postcode"),
                        lon, lat,
                    ),
                )
        print(f"Loaded {len(features)} schroniska.")

    def _load_szlaki(self) -> None:
        features = self._read_features("szlaki.geojson")
        with psycopg.connect(self._url) as conn:
            conn.execute("TRUNCATE app.szlaki RESTART IDENTITY")
            for f in features:
                if f["geometry"]["type"] not in ("LineString", "MultiLineString"):
                    continue
                p = f["properties"]
                conn.execute(
                    """
                    INSERT INTO app.szlaki
                        (osm_id, name, colour, route, network, osmc_symbol, description, geom)
                    VALUES (%s, %s, %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326))
                    """,
                    (
                        p.get("@id"),
                        p.get("name"),
                        p.get("colour"),
                        p.get("route"),
                        p.get("network"),
                        p.get("osmc:symbol"),
                        p.get("description"),
                        json.dumps(f["geometry"]),
                    ),
                )
        print(f"Loaded szlaki (z {len(features)} features, pominięto punkty).")

    def _load_gory(self) -> None:
        features = self._read_features("gory.geojson")
        with psycopg.connect(self._url) as conn:
            conn.execute("TRUNCATE app.gory RESTART IDENTITY")
            for f in features:
                p = f["properties"]
                lon, lat = f["geometry"]["coordinates"]
                conn.execute(
                    """
                    INSERT INTO app.gory
                        (osm_id, name, name_pl, name_de, ele, prominence,
                         natural_type, wikidata, wikipedia, geom) 
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s,
                            ST_SetSRID(ST_MakePoint(%s, %s), 4326))
                    """,
                    (
                        p.get("@id"),
                        p.get("name"),
                        p.get("name:pl"),
                        p.get("name:de"),
                        self._int(p.get("ele")),
                        self._int(p.get("prominence")),
                        p.get("natural"),  # To zostaje bez zmian
                        p.get("wikidata"),
                        p.get("wikipedia"),
                        lon, lat,
                    ),
                )
        print(f"Loaded {len(features)} gory.")

    def _load_stac_catalog(self) -> None:
        collection = json.loads((DATA_DIR / "stac_collection.json").read_text())
        items = json.loads((DATA_DIR / "stac_items.json").read_text())

        with psycopg.connect(self._url, autocommit=True) as conn:
            conn.execute("DELETE FROM pgstac.items WHERE collection = %s", (collection["id"],))

        with PgstacDB(dsn=self._url) as pgdb:
            loader = Loader(db=pgdb)
            loader.load_collections(iter([collection]), insert_mode=Methods.upsert)
            loader.load_items(iter(items), insert_mode=Methods.upsert)
        print(f"Loaded STAC collection '{collection['id']}' with {len(items)} item(s).")

    def _read_features(self, filename: str) -> list:
        return json.loads((DATA_DIR / filename).read_text())["features"]

    @staticmethod
    def _int(value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None


if __name__ == "__main__":
    DataIngester(os.environ["DATABASE_URL"]).run()