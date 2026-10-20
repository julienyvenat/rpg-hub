from dataclasses import dataclass
import ipaddress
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
    trusted_proxies: tuple = ()
    invitations_enabled: bool = True

    def __post_init__(self):
        for item in self.trusted_proxies:
            try:
                ipaddress.ip_network(item,strict=True) if "/" in item else ipaddress.ip_address(item)
            except ValueError:
                raise ValueError("Invalid HUB_TRUSTED_PROXIES entry: "+repr(item)+" (expected IP or CIDR without host bits, comma-separated)") from None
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
        invitations=os.environ.get("HUB_INVITATIONS_ENABLED","true")
        if mode not in ("true","false") or registration not in ("true","false") or invitations not in ("true","false"):
            raise ValueError("Invalid hub boolean configuration")
        data=Path(os.environ.get("HUB_DATA_DIR","./var/hub"))
        return cls(data,os.environ.get("HUB_DATABASE_URL","sqlite:///"+str(data/"hub.sqlite")),
                   os.environ.get("HUB_ORIGIN","https://hub.jdr.yvenat.eu"),mode=="true",registration=="true",
                   parse_trusted_proxies(os.environ.get("HUB_TRUSTED_PROXIES","")),invitations=="true")

    def uvicorn_proxy_options(self):
        """Uvicorn keyword options: forwarded headers honoured only from trusted proxies."""
        if not self.trusted_proxies:
            return {"proxy_headers":False}
        return {"proxy_headers":True,"forwarded_allow_ips":",".join(self.trusted_proxies)}


def parse_trusted_proxies(value):
    if not value.strip():
        return ()
    items=tuple(item.strip() for item in value.split(","))
    if "" in items:
        raise ValueError("Invalid HUB_TRUSTED_PROXIES: empty entry")
    return items
