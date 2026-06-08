import os
import psycopg

url = os.environ.get("DATABASE_URL")

# Używamy autocommit=True, aby zmiana struktury tabeli od razu się zapisała
with psycopg.connect(url, autocommit=True) as conn:
    print("Łączenie z bazą...")
    try:
        # To jest komenda SQL, która zmienia nazwę kolumny
        conn.execute('ALTER TABLE app.gory RENAME COLUMN "natural" TO natural_type;')
        print("✅ SUKCES: Kolumna 'natural' została pomyślnie zmieniona na 'natural_type'!")
    except Exception as e:
        print(f"❌ BŁĄD (być może kolumna już nie istnieje lub ma inną nazwę?): {e}")