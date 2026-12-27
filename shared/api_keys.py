import hashlib
import secrets
import sqlite3
from enum import Enum
from abc import ABC, abstractmethod
from datetime import datetime, timezone

from .users import UserField


# IMPORTANT: ordering needs to align with table create
class ApiKeyField(Enum):
    KEY = 'key'  # Internal technical key (shortuuid PK)
    USER_KEY = 'user_key'  # Foreign key referencing the owning user
    KEY_HASH = 'key_hash'  # SHA-256 hex digest of the raw API key (unique, indexed)
    SCOPE = 'scope'  # Comma-separated scopes, e.g. 'create_event'
    STATUS = 'status'  # active | revoked | expired
    EXPIRES_AT = 'expires_at'  # ISO timestamp or NULL (never expires)
    CREATED_TIMESTAMP = 'created_timestamp'
    LAST_UPDATED_TIMESTAMP = 'last_updated_timestamp'
    KEY_ID = 'key_id'  # Public identifier, independent of the secret and internal PK

    def __str__(self):
        return self.value


class ApiKeyStatus(Enum):
    ACTIVE = 'active'
    REVOKED = 'revoked'
    EXPIRED = 'expired'

    @classmethod
    def get_description(cls, status):
        return {
            cls.ACTIVE.value: 'Active',
            cls.REVOKED.value: 'Revoked',
            cls.EXPIRED.value: 'Expired',
        }.get(status, 'Unknown Status')


class ApiKeyScope(Enum):
    CREATE_EVENT = 'create_event'


API_KEY_DEFAULT_VALUES = {
    ApiKeyField.SCOPE.value: ApiKeyScope.CREATE_EVENT.value,
    ApiKeyField.STATUS.value: ApiKeyStatus.ACTIVE.value,
}


class ApiKeys(ABC):
    @staticmethod
    def nameStr(api_key):
        return (f"API key '{api_key.get(ApiKeyField.KEY_ID.value)}' for user "
                f"'{api_key.get(ApiKeyField.USER_KEY.value)}' "
                f"({api_key.get(ApiKeyField.SCOPE.value)}, {api_key.get(ApiKeyField.STATUS.value)})")

    @staticmethod
    def now(api_key=None):
        return datetime.now(timezone.utc)

    @staticmethod
    def clean(api_key):
        clean_key = {}
        for field in ApiKeyField:
            if field.value in api_key:
                clean_key[field.value] = api_key[field.value]
        return clean_key

    @staticmethod
    def set_missing_defaults(api_key):
        for fieldname, default_value in API_KEY_DEFAULT_VALUES.items():
            if fieldname not in api_key or api_key[fieldname] is None:
                api_key[fieldname] = default_value
        if ApiKeyField.EXPIRES_AT.value not in api_key:
            api_key[ApiKeyField.EXPIRES_AT.value] = None
        return api_key

    @staticmethod
    def generate_raw_key():
        """Generate a new raw API key. Only its hash is ever stored."""
        return 'zr_' + secrets.token_urlsafe(32)

    @staticmethod
    def hash_key(raw_key):
        return hashlib.sha256(raw_key.encode('utf-8')).hexdigest()

    @staticmethod
    def has_scope(api_key, scope):
        scopes = [s.strip() for s in str(api_key.get(ApiKeyField.SCOPE.value, '')).split(',')]
        return scope in scopes

    @staticmethod
    def _parse_expiry(value):
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    @staticmethod
    def effective_status(api_key):
        """Stored status, with active-but-past-expiry reported as expired."""
        status = api_key.get(ApiKeyField.STATUS.value)
        if status == ApiKeyStatus.REVOKED.value:
            return status
        expires_at = ApiKeys._parse_expiry(api_key.get(ApiKeyField.EXPIRES_AT.value))
        if expires_at is not None and expires_at <= ApiKeys.now():
            return ApiKeyStatus.EXPIRED.value
        if status == ApiKeyStatus.EXPIRED.value:
            return status
        return ApiKeyStatus.ACTIVE.value

    @staticmethod
    def validate(api_key):
        if ApiKeyField.USER_KEY.value in api_key and api_key[ApiKeyField.USER_KEY.value] != '':
            pass
        else:
            raise ValueError(f"Missing or empty mandatory attribute {ApiKeyField.USER_KEY.value}.")

        if ApiKeyField.KEY_HASH.value in api_key and api_key[ApiKeyField.KEY_HASH.value] != '':
            pass
        else:
            raise ValueError(f"Missing or empty mandatory attribute {ApiKeyField.KEY_HASH.value}.")

        if ApiKeyField.SCOPE.value in api_key and str(api_key[ApiKeyField.SCOPE.value]).strip() != '':
            pass
        else:
            raise ValueError(f"Missing or empty mandatory attribute {ApiKeyField.SCOPE.value}.")

        if ApiKeyField.STATUS.value in api_key and api_key[ApiKeyField.STATUS.value] is not None:
            if api_key[ApiKeyField.STATUS.value] not in {s.value for s in ApiKeyStatus}:
                raise ValueError(f"Invalid {ApiKeyField.STATUS.value}: '{api_key[ApiKeyField.STATUS.value]}'. "
                                 f"Must be one of {[s.value for s in ApiKeyStatus]}.")

        expires_at = api_key.get(ApiKeyField.EXPIRES_AT.value)
        if expires_at:
            if ApiKeys._parse_expiry(expires_at) is None:
                raise ValueError(f"Invalid {ApiKeyField.EXPIRES_AT.value} format: '{expires_at}'. Must be ISO format.")
        return api_key

    @abstractmethod
    def create(self, api_key):
        pass

    @abstractmethod
    def get(self, filters=None):
        pass

    @abstractmethod
    def update(self, api_key):
        pass

    @abstractmethod
    def delete(self, key):
        pass


class SQLLiteApiKeys(ApiKeys):
    def __init__(self, db_path, stateChanged=None):
        self.db_path = db_path
        self.stateChanged = stateChanged
        self._initialize_db()

    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute('PRAGMA foreign_keys = ON;')
        return conn

    def _get_schema(self):
        return {
            ApiKeyField.KEY.value: ('TEXT', 'NOT NULL'),
            ApiKeyField.USER_KEY.value: ('TEXT', 'NOT NULL'),
            ApiKeyField.KEY_HASH.value: ('TEXT', 'NOT NULL UNIQUE'),
            ApiKeyField.SCOPE.value: ('TEXT', 'NOT NULL'),
            ApiKeyField.STATUS.value: ('TEXT', 'NOT NULL'),
            ApiKeyField.EXPIRES_AT.value: ('TIMESTAMP', 'NULL'),
            ApiKeyField.CREATED_TIMESTAMP.value: ('TIMESTAMP', 'DEFAULT CURRENT_TIMESTAMP'),
            ApiKeyField.LAST_UPDATED_TIMESTAMP.value: ('TIMESTAMP', 'DEFAULT CURRENT_TIMESTAMP'),
            ApiKeyField.KEY_ID.value: ('TEXT', "NOT NULL DEFAULT ''"),
        }

    def _get_constraints(self):
        return [
            f"FOREIGN KEY ({ApiKeyField.USER_KEY.value}) REFERENCES users({UserField.KEY.value}) ON DELETE CASCADE",
            f"PRIMARY KEY ({ApiKeyField.KEY.value})"
        ]

    def _initialize_db(self):
        from shared.db_migration import initialize_table

        with self._get_connection() as conn:
            initialize_table(conn, 'api_keys', self._get_schema(), self._get_constraints())
            # SQLite requires a constant default when adding a column to an existing table.
            conn.execute("UPDATE api_keys SET key_id = lower(hex(randomblob(8))) WHERE key_id = ''")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_api_keys_key_id ON api_keys(key_id)")
            # key_hash equality lookup is served by its UNIQUE index; also index the owner FK
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_api_keys_{ApiKeyField.USER_KEY.value} "
                         f"ON api_keys({ApiKeyField.USER_KEY.value})")
            conn.commit()

    def create(self, api_key):
        import shortuuid

        api_key = ApiKeys.clean(api_key)
        api_key = ApiKeys.set_missing_defaults(api_key)
        ApiKeys.validate(api_key)

        if not api_key.get(ApiKeyField.KEY.value):
            api_key[ApiKeyField.KEY.value] = shortuuid.uuid()
        api_key[ApiKeyField.KEY_ID.value] = secrets.token_hex(8)
        api_key[ApiKeyField.CREATED_TIMESTAMP.value] = ApiKeys.now().isoformat()
        api_key[ApiKeyField.LAST_UPDATED_TIMESTAMP.value] = api_key[ApiKeyField.CREATED_TIMESTAMP.value]

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                INSERT INTO api_keys (
                {", ".join(api_key.keys())}
            ) VALUES ({", ".join("?" for _ in api_key)})
            ''', list(api_key.values()))
            conn.commit()

        if self.stateChanged:
            self.stateChanged(None, api_key)
        return api_key

    def get(self, filters=None):
        with self._get_connection() as conn:
            cursor = conn.cursor()
            conditions = []
            parameters = []
            if filters:
                for entry in filters:
                    if len(entry) == 3:
                        attribute, operator, value = entry
                        if attribute and value is not None:
                            if attribute not in {f.value for f in ApiKeyField}:
                                raise ValueError(f"Invalid filter field name: '{attribute}'")
                            if operator not in {'=', '!=', '<', '>', '<=', '>=', 'LIKE', 'NOT LIKE', 'IN', 'NOT IN', 'IS', 'IS NOT'}:
                                raise ValueError(f"Invalid filter operator: '{operator}'")
                            conditions.append(f"{attribute} {operator} ?")
                            parameters.append(value)
                    else:
                        raise ValueError(f"Invalid filter format: {filters}")
            sql_query = 'SELECT * FROM api_keys'
            if conditions:
                sql_query += ' WHERE ' + ' AND '.join(conditions)
            cursor.execute(sql_query, parameters)
            field_names = [column[0] for column in cursor.description]
            return [dict(zip(field_names, row)) for row in cursor.fetchall()]

    def get_by_key_hash(self, key_hash):
        matches = self.get(filters=[[ApiKeyField.KEY_HASH.value, '=', key_hash]])
        return matches[0] if len(matches) == 1 else None

    def revoke(self, key_id, user_key):
        """Revoke only the owner's key, including on repeated requests."""
        with self._get_connection() as conn:
            cursor = conn.execute(
                '''UPDATE api_keys SET status = ?, last_updated_timestamp = ?
                   WHERE key_id = ? AND user_key = ?''',
                (ApiKeyStatus.REVOKED.value, ApiKeys.now().isoformat(), key_id, user_key))
            return cursor.rowcount == 1

    def validate_api_key(self, raw_key):
        """Return the api key record for a raw key if it exists and is currently active, else None."""
        if not raw_key:
            return None
        record = self.get_by_key_hash(ApiKeys.hash_key(raw_key))
        if not record:
            return None
        if ApiKeys.effective_status(record) != ApiKeyStatus.ACTIVE.value:
            # persist the active -> expired transition for reporting
            if record.get(ApiKeyField.STATUS.value) == ApiKeyStatus.ACTIVE.value:
                try:
                    record = dict(record)
                    record[ApiKeyField.STATUS.value] = ApiKeyStatus.EXPIRED.value
                    self.update(record, expected_status=ApiKeyStatus.ACTIVE.value)
                except Exception:
                    pass
            return None
        return record

    def update(self, api_key, expected_status=None):
        api_key = ApiKeys.clean(api_key)
        api_key = ApiKeys.set_missing_defaults(api_key)
        ApiKeys.validate(api_key)

        old_records = self.get(filters=[[ApiKeyField.KEY.value, '=', api_key[ApiKeyField.KEY.value]]])
        if not old_records:
            raise ValueError(f"API key record not found for key: '{api_key.get(ApiKeyField.KEY.value)}'")
        old_record = old_records[0]
        api_key[ApiKeyField.KEY_ID.value] = old_record[ApiKeyField.KEY_ID.value]

        api_key[ApiKeyField.LAST_UPDATED_TIMESTAMP.value] = ApiKeys.now().isoformat()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            set_clause = ", ".join([f"{key} = ?" for key in api_key.keys()])
            query = f"UPDATE api_keys SET {set_clause} WHERE {ApiKeyField.KEY.value} = ?"
            parameters = list(api_key.values()) + [api_key[ApiKeyField.KEY.value]]
            if expected_status is not None:
                # An expiry check must not overwrite a concurrent revocation.
                query += f" AND {ApiKeyField.STATUS.value} = ?"
                parameters.append(expected_status)
            cursor.execute(query, parameters)
            if cursor.rowcount == 0:
                return old_record
            conn.commit()

        if self.stateChanged:
            self.stateChanged(old_record, api_key)
        return api_key

    def delete(self, key):
        if not key:
            raise ValueError(f"{ApiKeyField.KEY.value} is required")

        old_records = self.get(filters=[[ApiKeyField.KEY.value, '=', key]])
        if not old_records:
            raise ValueError(f"API key record not found for key: '{key}'")
        old_record = old_records[0]

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f'DELETE FROM api_keys WHERE {ApiKeyField.KEY.value} = ?', (key,))
            conn.commit()

        if cursor.rowcount == 0:
            raise RuntimeError(f"Failed to delete api key record for key: '{key}'")

        if self.stateChanged:
            self.stateChanged(old_record, None)
        return True
