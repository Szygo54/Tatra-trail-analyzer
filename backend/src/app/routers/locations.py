import json

from fastapi import APIRouter, Depends, HTTPException, Query

from ..database import Database
from ..dependencies import get_db
from ..models import Location, LocationCollection

router = APIRouter()

def _row_to_location(row) -> Location:
    return Location(
        id=row["id"],
        geometry=json.loads(row["geometry"]),
        properties={"name": row["name"], "category": row["category"]},
    )

@router.get("/", response_model=LocationCollection)
async def list_locations(db: Database = Depends(get_db)) -> LocationCollection:
    # Przywrócono Twoją domyślną tabelę app.locations
    rows = await db.fetch("""
        SELECT id, name, category, ST_AsGeoJSON(geom) AS geometry
        FROM app.locations
    """)
    return LocationCollection(features=[_row_to_location(r) for r in rows])

@router.get("/within", response_model=LocationCollection)
async def locations_within_bbox(
    minx: float = Query(..., description="Min longitude"),
    miny: float = Query(..., description="Min latitude"),
    maxx: float = Query(..., description="Max longitude"),
    maxy: float = Query(..., description="Max latitude"),
    db: Database = Depends(get_db),
) -> LocationCollection:
    rows = await db.fetch(
        """
        SELECT id, name, category, ST_AsGeoJSON(geom) AS geometry
        FROM app.locations
        WHERE ST_Within(geom, ST_MakeEnvelope($1, $2, $3, $4, 4326))
        """,
        minx, miny, maxx, maxy,
    )
    return LocationCollection(features=[_row_to_location(r) for r in rows])

@router.get("/schroniska_w_poblizu")
async def schroniska_w_poblizu(
    lon: float = Query(..., description="Długość geograficzna punktu (np. 20.0)"),
    lat: float = Query(..., description="Szerokość geograficzna punktu (np. 49.2)"),
    promien: int = Query(5000, description="Promień wyszukiwania w metrach"),
    db: Database = Depends(get_db)
):
    rows = await db.fetch(
        """
        SELECT name, ROUND(ST_Distance(geom::geography, ST_MakePoint($1, $2)::geography)) as dystans_m, ST_AsGeoJSON(geom) AS geometry
        FROM app.schroniska
        WHERE ST_DWithin(geom::geography, ST_MakePoint($1, $2)::geography, $3)
        ORDER BY dystans_m ASC;
        """,
        lon, lat, promien
    )
    features = [
        {
            "type": "Feature",
            "properties": {"name": r["name"], "dystans_m": r["dystans_m"]},
            "geometry": json.loads(r["geometry"])
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "features": features}

@router.get("/gory_w_poblizu")
async def gory_w_poblizu(
    lon: float = Query(..., description="Długość geograficzna (np. 19.98)"),
    lat: float = Query(..., description="Szerokość geograficzna (np. 49.23)"),
    promien: int = Query(5000, description="Promień w metrach"),
    db: Database = Depends(get_db)
):
    rows = await db.fetch(
        """
        SELECT name, ROUND(ST_Distance(geom::geography, ST_MakePoint($1, $2)::geography)) as dystans_m, ST_AsGeoJSON(geom) AS geometry
        FROM app.gory
        WHERE ST_DWithin(geom::geography, ST_MakePoint($1, $2)::geography, $3)
        ORDER BY dystans_m ASC
        LIMIT 10;
        """,
        lon, lat, promien
    )
    features = [
        {
            "type": "Feature",
            "properties": {"name": r["name"], "dystans_m": r["dystans_m"]},
            "geometry": json.loads(r["geometry"])
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "features": features}


@router.get("/szlaki_w_poblizu")
async def szlaki_w_poblizu(
    lon: float = Query(..., description="Długość geograficzna (np. 19.98)"),
    lat: float = Query(..., description="Szerokość geograficzna (np. 49.23)"),
    promien: int = Query(2000, description="Promień w metrach"),
    db: Database = Depends(get_db)
):
    rows = await db.fetch(
        """
        SELECT id, name, ST_AsGeoJSON(geom) AS geometry
        FROM app.szlaki
        WHERE ST_DWithin(geom::geography, ST_MakePoint($1, $2)::geography, $3)
        LIMIT 50;
        """,
        lon, lat, promien
    )
    features = [
        {
            "type": "Feature",
            "properties": {"id": r["id"], "name": r["name"]},
            "geometry": json.loads(r["geometry"])
        }
        for r in rows
    ]
    return {"type": "FeatureCollection", "features": features}

@router.get("/{location_id}", response_model=Location)
async def get_location(location_id: int, db: Database = Depends(get_db)) -> Location:
    row = await db.fetchrow(
        """
        SELECT id, name, category, ST_AsGeoJSON(geom) AS geometry
        FROM app.locations WHERE id = $1
        """,
        location_id,
    )
    if not row:
        raise HTTPException(status_code=404, detail="Location not found")
    return _row_to_location(row)