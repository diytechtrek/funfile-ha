"""Constants for the FunFile integration."""

DOMAIN = "funfile"

CONF_SECRET = "secret"
CONF_UPDATE_MODE = "update_mode"
CONF_REMOVE_PREVIOUS = "remove_previous"
CONF_KEEP_IPS = "keep_ips"
CONF_IP_SOURCE = "ip_source"
CONF_IP_ENTITY = "ip_entity"
CONF_INCLUDE_IPV6 = "include_ipv6"
CONF_CHECK_INTERVAL = "check_interval"
CONF_AUTO_UPDATE = "auto_update"
CONF_LIST_REFRESH = "list_refresh"

MODE_ADD = "add"
MODE_REPLACE = "replace"
SOURCE_AUTO = "auto"
SOURCE_ENTITY = "entity"

DEFAULT_OPTIONS = {
    CONF_AUTO_UPDATE: True,
    CONF_UPDATE_MODE: MODE_ADD,
    CONF_REMOVE_PREVIOUS: True,
    CONF_KEEP_IPS: "",
    CONF_IP_SOURCE: SOURCE_AUTO,
    CONF_INCLUDE_IPV6: False,
    CONF_CHECK_INTERVAL: 10,
    CONF_LIST_REFRESH: "6",
}

BASE_URL = "https://www.funfile.org/api"
ALLOWED_HOSTS = {"www.funfile.org"}

# Independent lookup services. Two of them must agree before an address is
# trusted, so one wrong or compromised service cannot put a stranger's IP on
# your FunFile list.
IPV4_SERVICES = (
    "https://api.ipify.org",
    "https://ipv4.icanhazip.com",
    "https://checkip.amazonaws.com",
    "https://v4.ident.me",
)
IPV6_SERVICES = (
    "https://api6.ipify.org",
    "https://ipv6.icanhazip.com",
    "https://v6.ident.me",
)
LOOKUPS_THAT_MUST_AGREE = 2

# Safety limits.
MAX_IPS_PER_ACTION = 20     # IPs accepted by one add/remove/replace action
MAX_IPS_FROM_ENTITY = 4     # IPs taken from the IP entity's state
RATE_LIMIT_REQUESTS = 20    # FunFile requests allowed ...
RATE_LIMIT_WINDOW = 60      # ... per this many seconds
# If the IP is still missing from the list after we pushed it (FunFile kept
# refusing it, e.g. because the list is full), wait this long before trying again.
RETRY_HOLD_MINUTES = 60
# After consecutive FunFile errors the check interval doubles up to this many minutes.
MAX_BACKOFF_MINUTES = 60

# How often (hours) to re-read the list from FunFile while the IP stays the same,
# so edits made on the website are noticed. "0" means never.
LIST_REFRESH_CHOICES = ["0", "1", "6", "12", "24"]

EVENT_IP_UPDATED = "funfile_ip_updated"

SERVICE_UPDATE_IP = "update_ip"
SERVICE_REFRESH_LIST = "refresh_list"
SERVICE_ADD_IPS = "add_ips"
SERVICE_REMOVE_IPS = "remove_ips"
SERVICE_REPLACE_IPS = "replace_ips"
ATTR_IPS = "ips"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
