from dataclasses import dataclass
import os
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    origin: str = "https://hub.jdr.yvenat.eu"
    development: bool = False
    registration: bool = False

    def __post_init__(self):
        parsed=urlsplit(self.origin)
        if (parsed.path or parsed.query or parsed.fragment or parsed.username or not parsed.hostname
                or parsed.scheme not in ("http","https")):
            raise ValueError("Invalid hub origin")
        if parsed.scheme!="https" and not (self.development and parsed.hostname in ("localhost","127.0.0.1","::1")):
            raise ValueError("HTTPS required outside local development")

    @property
    def cookie_name(self):
        return "rpg-dev-session" if self.development else "__Host-rpg-session"

    @classmethod
    def from_env(cls):
        mode=os.environ.get("HUB_DEVELOPMENT","false")
        registration=os.environ.get("HUB_REGISTRATION_ENABLED","false")
        if mode not in ("true","false") or registration not in ("true","false"):
            raise ValueError("Invalid hub boolean configuration")
        data=Path(os.environ.get("HUB_DATA_DIR","./var/hub"))
        return cls(data,os.environ.get("HUB_DATABASE_URL","sqlite:///"+str(data/"hub.sqlite")),
                   os.environ.get("HUB_ORIGIN","https://hub.jdr.yvenat.eu"),mode=="true",registration=="true")
