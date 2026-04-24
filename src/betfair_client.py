"""
Betfair Exchange API client.
Handles cert-based login and pulls racecards + live prices.
"""
import os
import requests
from datetime import datetime, timedelta
from typing import Optional

BETFAIR_IDENTITY_URL = "https://identitysso-cert.betfair.com/api/certlogin"
BETFAIR_API_URL = "https://api.betfair.com/exchange/betting/rest/v1.0"


class BetfairClient:
    def __init__(self):
        self.username = os.environ["BETFAIR_USERNAME"]
        self.password = os.environ["BETFAIR_PASSWORD"]
        self.app_key = os.environ["BETFAIR_APP_KEY"]
        self.cert_path = os.environ.get("BETFAIR_CERT_PATH", "/app/certs/client.crt")
        self.key_path = os.environ.get("BETFAIR_KEY_PATH", "/app/certs/client.key")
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
