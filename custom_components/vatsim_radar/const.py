"""Constants for the VATSIM Radar integration."""

DOMAIN = "vatsim_radar"
CONF_ACCESS_TOKEN = "access_token"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LIST_REFRESH_INTERVAL = "list_refresh_interval"
DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 3600
DEFAULT_LIST_REFRESH_INTERVAL = 86400
MIN_LIST_REFRESH_INTERVAL = 300
MAX_LIST_REFRESH_INTERVAL = 86400
REQUEST_TIMEOUT = 15

RADAR_LISTS_URL = "https://vatsim-radar.com/api/user/lists"
RADAR_USER_URL = "https://vatsim-radar.com/api/user"
VATSIM_DATA_URL = "https://data.vatsim.net/v3/vatsim-data.json"
