import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .api_keys import ApiKeyField
from .constants import ROUTE_API_KEY
from .users import UserField


class ApiKeyAPI:
    def __init__(self, server_url, username=None, password=None, retries=3, backoff_factor=0.5):
        self.url = f"{server_url.rstrip('/')}{ROUTE_API_KEY}"
        self.session = requests.Session()
        if username and password:
            self.session.auth = (username, password)
        self.session.headers.update({"Connection": "keep-alive"})
        # A lost POST response must never cause a second key to be issued.
        retry = Retry(total=retries, backoff_factor=backoff_factor,
                      status_forcelist=[500, 502, 503, 504], allowed_methods=["GET", "PUT"],
                      raise_on_status=False)
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.session.close()

    def _make_request(self, method, url, **kwargs):
        response = self.session.request(method, url, timeout=15, **kwargs)
        if response.status_code == 204:
            return []
        response.raise_for_status()
        return response.json()

    def create(self, login, password, scope=None, expires_at=None):
        """Issue a key using the account's credentials. The secret is returned once."""
        data = {
            UserField.LOGIN.value: login,
            UserField.PASSWORD.value: password,
            ApiKeyField.SCOPE.value: scope,
            ApiKeyField.EXPIRES_AT.value: expires_at,
        }
        return self._make_request("POST", self.url, json=data)

    def get(self, filters=None):
        params = {}
        for index, (attribute, operator, value) in enumerate(filters or [], 1):
            params[f"Filter.{index}.Name"] = attribute
            params[f"Filter.{index}.Operator"] = operator
            params[f"Filter.{index}.Value"] = value
        return self._make_request("GET", self.url, params=params)

    def update(self, key, changes):
        return self._make_request("PUT", f"{self.url}/{key}", json=changes)

    def delete(self, key):
        return self._make_request("DELETE", f"{self.url}/{key}")

    def _telegram_request(self, method, chat_id, login, data=None):
        params = {"telegram_chat_id": chat_id, "login": login}
        return self._make_request(method, f"{self.url}/telegram", params=params, json=data)

    def create_for_telegram(self, chat_id, scope, login=None):
        return self._telegram_request("POST", chat_id, login, {ApiKeyField.SCOPE.value: scope})

    def get_for_telegram(self, chat_id, login=None):
        return self._telegram_request("GET", chat_id, login)

    def revoke_for_telegram(self, chat_id, key_id, login=None):
        return self._telegram_request("PUT", chat_id, login, {ApiKeyField.KEY_ID.value: key_id})
