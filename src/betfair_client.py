"""
Betfair Exchange API client.
Handles cert-based login and pulls racecards + live prices.
"""
import os
import base64
from pathlib import Path
import requests
from datetime import datetime, timedelta
from typing import Optional

BETFAIR_IDENTITY_URL = "https://identitysso-cert.betfair.com/api/certlogin"
BETFAIR_API_URL = "https://api.betfair.com/exchange/betting/rest/v1.0"

CERT_DIR = Path("/app/certs")
CERT_PATH = CERT_DIR / "client.crt"
KEY_PATH = CERT_DIR / "client.key"


def _materialise_certs_from_env() -> None:
    """
    Decode base64-encoded cert+key from env vars and write them to disk.
    Railway (and similar platforms) don't offer easy file uploads, so we
    ship certs as env vars and rehydrate at startup. Files are written
    with 0600 perms and the dir is created if absent.
    """
    cert_b64 = os.environ.get("BETFAIR_CERT_B64")
    key_b64 = os.environ.get("BETFAIR_KEY_B64")
    if not (cert_b64 and key_b64):
        # Fall back to filesystem — useful for local dev where certs
        # already exist on disk.
        return
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    CERT_PATH.write_bytes(base64.b64decode(cert_b64))
    KEY_PATH.write_bytes(base64.b64decode(key_b64))
    os.chmod(CERT_PATH, 0o600)
    os.chmod(KEY_PATH, 0o600)


class BetfairClient:
    def __init__(self):
        _materialise_certs_from_env()
        self.username = os.environ["BETFAIR_USERNAME"]
        self.password = os.environ["BETFAIR_PASSWORD"]
        self.app_key = os.environ["BETFAIR_APP_KEY"]
        # Allow override for local dev; default is the materialised path.
        self.cert_path = os.environ.get("BETFAIR_CERT_PATH", str(CERT_PATH))
        self.key_path = os.environ.get("BETFAIR_KEY_PATH", str(KEY_PATH))
        self.session_token: Optional[str] = None
        self.session_expires_at: Optional[datetime] = None

    def login(self) -> None:
        """Non-interactive cert login. Session lasts ~4 hours."""
        resp = requests.post(
            BETFAIR_IDENTITY_URL,
            data={"username": self.username, "password": self.password},
            cert=(self.cert_path, self.key_path),
            headers={"X-Application": self.app_key},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("loginStatus") != "SUCCESS":
            raise RuntimeError(f"Betfair login failed: {data.get('loginStatus')}")
        self.session_token = data["sessionToken"]
        self.session_expires_at = datetime.utcnow() + timedelta(hours=3, minutes=45)

    def _headers(self) -> dict:
        if not self.session_token or datetime.utcnow() > self.session_expires_at:
            self.login()
        return {
            "X-Application": self.app_key,
            "X-Authentication": self.session_token,
            "Content-Type": "application/json",
        }

    def _post(self, endpoint: str, payload: dict) -> dict:
        resp = requests.post(
            f"{BETFAIR_API_URL}/{endpoint}",
            json=payload,
            headers=self._headers(),
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()

    def list_todays_uk_ire_races(self) -> list[dict]:
        """Return all GB+IE horse racing WIN markets starting today."""
        now = datetime.utcnow()
        end = now.replace(hour=23, minute=59, second=59)
        payload = {
            "filter": {
                "eventTypeIds": ["7"],              # 7 = Horse Racing
                "marketCountries": ["GB", "IE"],
                "marketTypeCodes": ["WIN"],
                "marketStartTime": {
                    "from": now.isoformat() + "Z",
                    "to": end.isoformat() + "Z",
                },
            },
            "marketProjection": [
                "RUNNER_DESCRIPTION", "EVENT", "MARKET_START_TIME",
                "MARKET_DESCRIPTION", "COMPETITION",
            ],
            "maxResults": 200,
            "sort": "FIRST_TO_START",
        }
        return self._post("listMarketCatalogue/", payload)

    def get_place_market_for(self, event_id: str) -> Optional[dict]:
        """Find the PLACE market that matches a given WIN market's event."""
        payload = {
            "filter": {
                "eventIds": [event_id],
                "marketTypeCodes": ["PLACE"],
            },
            "marketProjection": ["RUNNER_DESCRIPTION", "MARKET_DESCRIPTION"],
            "maxResults": 10,
        }
        results = self._post("listMarketCatalogue/", payload)
        return results[0] if results else None

    def get_live_prices(self, market_ids: list[str]) -> list[dict]:
        """Pull current best back/lay prices and traded volume per runner."""
        payload = {
            "marketIds": market_ids,
            "priceProjection": {
                "priceData": ["EX_BEST_OFFERS", "EX_TRADED"],
                "virtualise": True,
            },
        }
        return self._post("listMarketBook/", payload)
