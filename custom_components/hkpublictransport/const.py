"""Constants for the HK Public Transport integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "hkpublictransport"

# Polling
DEFAULT_SCAN_INTERVAL_SECONDS = 50
MIN_SCAN_INTERVAL_SECONDS = 30
MAX_SCAN_INTERVAL_SECONDS = 300
DEFAULT_SCAN_INTERVAL = timedelta(seconds=DEFAULT_SCAN_INTERVAL_SECONDS)
MIN_SCAN_INTERVAL = timedelta(seconds=MIN_SCAN_INTERVAL_SECONDS)

# Cache TTLs
STATIC_CACHE_TTL = timedelta(hours=24)
STATIC_CACHE_TTL_SECONDS = int(STATIC_CACHE_TTL.total_seconds())
ETA_CACHE_TTL = timedelta(seconds=120)

# Operators
# The KMB API serves KMB and LWB routes together and always reports
# company "KMB", so both are handled under the single "kmb" operator.
OPERATOR_KMB = "kmb"
OPERATOR_CTB = "ctb"
OPERATOR_NLB = "nlb"

# Legacy alias kept so existing config entries that stored "lwb" keep
# resolving to the shared KMB/LWB provider.
OPERATOR_LWB = "lwb"

OPERATORS = {
    OPERATOR_KMB: "KMB",
    OPERATOR_CTB: "Citybus",
    OPERATOR_NLB: "NLB",
}

# Status reasons
STATUS_OK = "ok"
STATUS_NO_SERVICE = "no_service"
STATUS_CACHED = "cached"
STATUS_API_ERROR = "api_error"
STATUS_API_TIMEOUT = "api_timeout"

# Attribute keys
ATTR_ROUTE = "route"
ATTR_OPERATOR = "operator"
ATTR_DIRECTION = "direction"
ATTR_SERVICE_TYPE = "service_type"
ATTR_DESTINATION = "destination"
ATTR_STOP_ID = "stop_id"
ATTR_STOP_NAME = "stop_name"
ATTR_STOP_SEQ = "stop_seq"
ATTR_NEXT_ARRIVAL = "next_arrival"
ATTR_SECOND_ARRIVAL = "second_arrival"
ATTR_THIRD_ARRIVAL = "third_arrival"
ATTR_IS_SCHEDULED = "is_scheduled"
ATTR_UPCOMING_ARRIVALS = "upcoming_arrivals"
ATTR_REMARK = "remark"
ATTR_LAST_UPDATED = "last_updated"
ATTR_DATA_SOURCE = "data_source"
ATTR_STATUS_REASON = "status_reason"

# Config flow
CONF_ROUTE = "route"
CONF_ROUTE_ID = "route_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_STOP_ID = "stop_id"
CONF_STOP_NAME = "stop_name"
CONF_OPERATOR = "operator"
CONF_DIRECTION = "direction"
CONF_SERVICE_TYPE = "service_type"
CONF_DESTINATION = "destination"
CONF_STOP_SEQ = "stop_seq"

# API base URLs
KMB_API_BASE = "https://data.etabus.gov.hk/v1/transport/kmb"
CTB_API_BASE = "https://rt.data.gov.hk/v2/transport/citybus"
NLB_API_BASE = "https://rt.data.gov.hk/v2/transport/nlb"

# Defaults
MAX_ARRIVALS = 5
REQUEST_TIMEOUT = 12  # seconds

# Stop picker route preview (Add by Bus Stop)
STOP_PREVIEW_CONCURRENCY = 6
STOP_PREVIEW_STOP_TIMEOUT = 5.0  # seconds per stop
STOP_PREVIEW_BUDGET = 3.0  # seconds for the whole preview
STOP_PREVIEW_MAX_ROUTES = 8
CITYBUS_ROUTE_HINT = "enter route after selecting"
BIS_ROUTE_PREFIX = "Bis Route: "
