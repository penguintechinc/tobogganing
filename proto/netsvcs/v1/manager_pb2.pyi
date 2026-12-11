from typing import ClassVar as _ClassVar
from typing import Iterable as _Iterable
from typing import Mapping as _Mapping
from typing import Optional as _Optional
from typing import Union as _Union

from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from google.protobuf.internal import containers as _containers

DESCRIPTOR: _descriptor.FileDescriptor

class RegisterServerRequest(_message.Message):
    __slots__ = ("api_version", "hostname", "version")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    HOSTNAME_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    hostname: str
    version: str
    def __init__(
        self,
        api_version: _Optional[str] = ...,
        hostname: _Optional[str] = ...,
        version: _Optional[str] = ...,
    ) -> None: ...

class RegisterServerResponse(_message.Message):
    __slots__ = ("jwt", "server_id", "config", "config_version", "refresh_token")
    JWT_FIELD_NUMBER: _ClassVar[int]
    SERVER_ID_FIELD_NUMBER: _ClassVar[int]
    CONFIG_FIELD_NUMBER: _ClassVar[int]
    CONFIG_VERSION_FIELD_NUMBER: _ClassVar[int]
    REFRESH_TOKEN_FIELD_NUMBER: _ClassVar[int]
    jwt: str
    server_id: str
    config: ServerConfig
    config_version: int
    refresh_token: str
    def __init__(
        self,
        jwt: _Optional[str] = ...,
        server_id: _Optional[str] = ...,
        config: _Optional[_Union[ServerConfig, _Mapping]] = ...,
        config_version: _Optional[int] = ...,
        refresh_token: _Optional[str] = ...,
    ) -> None: ...

class RefreshTokenRequest(_message.Message):
    __slots__ = ("api_version", "server_id")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    SERVER_ID_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    server_id: str
    def __init__(
        self, api_version: _Optional[str] = ..., server_id: _Optional[str] = ...
    ) -> None: ...

class RefreshTokenResponse(_message.Message):
    __slots__ = ("jwt",)
    JWT_FIELD_NUMBER: _ClassVar[int]
    jwt: str
    def __init__(self, jwt: _Optional[str] = ...) -> None: ...

class ServerConfig(_message.Message):
    __slots__ = ("zones", "cache_settings", "settings", "ioc_filtering")
    class SettingsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...

    ZONES_FIELD_NUMBER: _ClassVar[int]
    CACHE_SETTINGS_FIELD_NUMBER: _ClassVar[int]
    SETTINGS_FIELD_NUMBER: _ClassVar[int]
    IOC_FILTERING_FIELD_NUMBER: _ClassVar[int]
    zones: _containers.RepeatedCompositeFieldContainer[DNSZone]
    cache_settings: CacheSettings
    settings: _containers.ScalarMap[str, str]
    ioc_filtering: bool
    def __init__(
        self,
        zones: _Optional[_Iterable[_Union[DNSZone, _Mapping]]] = ...,
        cache_settings: _Optional[_Union[CacheSettings, _Mapping]] = ...,
        settings: _Optional[_Mapping[str, str]] = ...,
        ioc_filtering: bool = ...,
    ) -> None: ...

class DNSZone(_message.Message):
    __slots__ = ("id", "name", "visibility", "records", "allowed_teams")
    ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    VISIBILITY_FIELD_NUMBER: _ClassVar[int]
    RECORDS_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_TEAMS_FIELD_NUMBER: _ClassVar[int]
    id: str
    name: str
    visibility: str
    records: _containers.RepeatedCompositeFieldContainer[DNSRecord]
    allowed_teams: _containers.RepeatedScalarFieldContainer[str]
    def __init__(
        self,
        id: _Optional[str] = ...,
        name: _Optional[str] = ...,
        visibility: _Optional[str] = ...,
        records: _Optional[_Iterable[_Union[DNSRecord, _Mapping]]] = ...,
        allowed_teams: _Optional[_Iterable[str]] = ...,
    ) -> None: ...

class DNSRecord(_message.Message):
    __slots__ = ("name", "type", "value", "ttl", "priority", "weight", "port")
    NAME_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    VALUE_FIELD_NUMBER: _ClassVar[int]
    TTL_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    WEIGHT_FIELD_NUMBER: _ClassVar[int]
    PORT_FIELD_NUMBER: _ClassVar[int]
    name: str
    type: str
    value: str
    ttl: int
    priority: int
    weight: int
    port: int
    def __init__(
        self,
        name: _Optional[str] = ...,
        type: _Optional[str] = ...,
        value: _Optional[str] = ...,
        ttl: _Optional[int] = ...,
        priority: _Optional[int] = ...,
        weight: _Optional[int] = ...,
        port: _Optional[int] = ...,
    ) -> None: ...

class CacheSettings(_message.Message):
    __slots__ = ("ttl", "enabled", "max_entries")
    TTL_FIELD_NUMBER: _ClassVar[int]
    ENABLED_FIELD_NUMBER: _ClassVar[int]
    MAX_ENTRIES_FIELD_NUMBER: _ClassVar[int]
    ttl: int
    enabled: bool
    max_entries: int
    def __init__(
        self, ttl: _Optional[int] = ..., enabled: bool = ..., max_entries: _Optional[int] = ...
    ) -> None: ...

class GetConfigRequest(_message.Message):
    __slots__ = ("api_version", "server_id")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    SERVER_ID_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    server_id: str
    def __init__(
        self, api_version: _Optional[str] = ..., server_id: _Optional[str] = ...
    ) -> None: ...

class GetConfigResponse(_message.Message):
    __slots__ = ("config", "version")
    CONFIG_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    config: ServerConfig
    version: int
    def __init__(
        self, config: _Optional[_Union[ServerConfig, _Mapping]] = ..., version: _Optional[int] = ...
    ) -> None: ...

class StreamConfigUpdatesRequest(_message.Message):
    __slots__ = ("api_version", "server_id")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    SERVER_ID_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    server_id: str
    def __init__(
        self, api_version: _Optional[str] = ..., server_id: _Optional[str] = ...
    ) -> None: ...

class ConfigUpdate(_message.Message):
    __slots__ = ("config", "version", "update_type")
    CONFIG_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    UPDATE_TYPE_FIELD_NUMBER: _ClassVar[int]
    config: ServerConfig
    version: int
    update_type: str
    def __init__(
        self,
        config: _Optional[_Union[ServerConfig, _Mapping]] = ...,
        version: _Optional[int] = ...,
        update_type: _Optional[str] = ...,
    ) -> None: ...

class SendHeartbeatRequest(_message.Message):
    __slots__ = ("api_version", "server_id", "timestamp", "metrics")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    SERVER_ID_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    METRICS_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    server_id: str
    timestamp: int
    metrics: ServerMetrics
    def __init__(
        self,
        api_version: _Optional[str] = ...,
        server_id: _Optional[str] = ...,
        timestamp: _Optional[int] = ...,
        metrics: _Optional[_Union[ServerMetrics, _Mapping]] = ...,
    ) -> None: ...

class SendHeartbeatResponse(_message.Message):
    __slots__ = ("config_version", "should_sync")
    CONFIG_VERSION_FIELD_NUMBER: _ClassVar[int]
    SHOULD_SYNC_FIELD_NUMBER: _ClassVar[int]
    config_version: int
    should_sync: bool
    def __init__(self, config_version: _Optional[int] = ..., should_sync: bool = ...) -> None: ...

class ServerMetrics(_message.Message):
    __slots__ = ("queries_total", "cache_hits", "errors", "avg_response_ms", "queries_by_type")
    class QueriesByTypeEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...

    QUERIES_TOTAL_FIELD_NUMBER: _ClassVar[int]
    CACHE_HITS_FIELD_NUMBER: _ClassVar[int]
    ERRORS_FIELD_NUMBER: _ClassVar[int]
    AVG_RESPONSE_MS_FIELD_NUMBER: _ClassVar[int]
    QUERIES_BY_TYPE_FIELD_NUMBER: _ClassVar[int]
    queries_total: int
    cache_hits: int
    errors: int
    avg_response_ms: float
    queries_by_type: _containers.ScalarMap[str, int]
    def __init__(
        self,
        queries_total: _Optional[int] = ...,
        cache_hits: _Optional[int] = ...,
        errors: _Optional[int] = ...,
        avg_response_ms: _Optional[float] = ...,
        queries_by_type: _Optional[_Mapping[str, int]] = ...,
    ) -> None: ...

class ValidateTokenRequest(_message.Message):
    __slots__ = ("api_version", "token", "domain")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    TOKEN_FIELD_NUMBER: _ClassVar[int]
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    token: str
    domain: str
    def __init__(
        self,
        api_version: _Optional[str] = ...,
        token: _Optional[str] = ...,
        domain: _Optional[str] = ...,
    ) -> None: ...

class ValidateTokenResponse(_message.Message):
    __slots__ = ("valid", "reason", "allowed_zone_ids")
    VALID_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_ZONE_IDS_FIELD_NUMBER: _ClassVar[int]
    valid: bool
    reason: str
    allowed_zone_ids: _containers.RepeatedScalarFieldContainer[str]
    def __init__(
        self,
        valid: bool = ...,
        reason: _Optional[str] = ...,
        allowed_zone_ids: _Optional[_Iterable[str]] = ...,
    ) -> None: ...

class CheckIOCRequest(_message.Message):
    __slots__ = ("api_version", "domain", "ip")
    API_VERSION_FIELD_NUMBER: _ClassVar[int]
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    IP_FIELD_NUMBER: _ClassVar[int]
    api_version: str
    domain: str
    ip: str
    def __init__(
        self,
        api_version: _Optional[str] = ...,
        domain: _Optional[str] = ...,
        ip: _Optional[str] = ...,
    ) -> None: ...

class CheckIOCResponse(_message.Message):
    __slots__ = ("blocked", "reason", "feed_source", "severity")
    BLOCKED_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    FEED_SOURCE_FIELD_NUMBER: _ClassVar[int]
    SEVERITY_FIELD_NUMBER: _ClassVar[int]
    blocked: bool
    reason: str
    feed_source: str
    severity: str
    def __init__(
        self,
        blocked: bool = ...,
        reason: _Optional[str] = ...,
        feed_source: _Optional[str] = ...,
        severity: _Optional[str] = ...,
    ) -> None: ...
