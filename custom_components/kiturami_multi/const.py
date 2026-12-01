"""Constants for Kiturami IoT Multi Manager."""

from homeassistant.const import Platform

DOMAIN = "kiturami_multi"
TITLE = "귀뚜라미"
MODEL = "IoT 멀티 매니저"
PLATFORMS: list[Platform] = [Platform.CLIMATE]

KITURAMI_API_URL = "https://igis.krb.co.kr/api"
DEFAULT_SCAN_INTERVAL = 1  # minutes

# Rooms whose controller also runs the boiler's hot water. Turning these off
# would cut hot water, so "off" lowers the target to MIN_TEMP instead.
CONF_KEEP_WARM_ROOMS = "keep_warm_rooms"
KEEP_WARM_NAME_HINT = "거실"
DEFAULT_HEAT_TEMP = 20
MAX_TEMP = 45
MIN_TEMP = 5
