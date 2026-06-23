import os
import psycopg

url = os.environ.get("DATABASE_URL")

with psycopg.connect(url, autocommit=True) as conn:
    print("Łączenie z bazą...")
    try:
        conn.execute('ALTER TABLE app.gory RENAME COLUMN "natural" TO natural_type;')
        print("SUKCES: Kolumna 'natural' została pomyślnie zmieniona na 'natural_type'!")
    except Exception as e:
        print(f"BŁĄD (być może kolumna już nie istnieje lub ma inną nazwę?): {e}")