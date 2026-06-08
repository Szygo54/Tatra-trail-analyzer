import os
import psycopg

url = os.environ.get("DATABASE_URL")

with psycopg.connect(url) as conn:
    print("\n--- STRUKTURA TABELI app.gory ---")
    try:
        # Sprawdzamy nazwy kolumn w tabeli app.gory
        columns = conn.execute("""
            SELECT column_name, data_type 
            FROM information_schema.columns 
            WHERE table_schema = 'app' AND table_name = 'gory';
        """).fetchall()
        
        for col in columns:
            print(f"- Kolumna: {col[0]} (Typ: {col[1]})")
            
        print("\n--- PRÓBKA DANYCH ---")
        # Wyciągamy 3 pierwsze góry
        sample_data = conn.execute("SELECT name, ele FROM app.gory LIMIT 3;").fetchall()
        for row in sample_data:
            print(f"Szczyt: {row[0]}, Wysokość: {row[1]}")
            
    except Exception as e:
        print(f"BŁĄD: {e}")