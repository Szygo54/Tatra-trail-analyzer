from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str
    
    tipg_url: str = "http://tipg:8083"
    nmt_url: str = "" 
    # Dodajemy adres STAC API (domyślnie celuje w kontener STAC wewnątrz sieci Dockera)
    stac_api_url: str = "http://stac:8080" 

    model_config = SettingsConfigDict(env_file=".env", extra='ignore')

settings = Settings()