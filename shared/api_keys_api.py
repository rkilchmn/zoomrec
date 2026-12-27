import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .api_keys import ApiKeyField
from .constants import ROUTE_API_KEY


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

    def create(self, user_key, scope=None, expires_at=None):
        """Issue a key for the specified account. The secret is returned once."""
        data = {
            ApiKeyField.USER_KEY.value: user_key,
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

    def update(self, key, changes, user_key=None):
        params = {ApiKeyField.USER_KEY.value: user_key} if user_key is not None else None
        return self._make_request("PUT", f"{self.url}/{key}", json=changes, params=params)

    def delete(self, key):
        return self._make_request("DELETE", f"{self.url}/{key}")
