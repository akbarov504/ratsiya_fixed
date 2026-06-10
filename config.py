import os

TRUCK_ID = int(os.getenv("TRUCK_ID", "38"))

TOKEN_URL = os.getenv("TOKEN_URL", "https://dev-gw.tracksafe365.com/services/glsstream/api/truck/authenticate")
TRUCK_INFO_URL = os.getenv("TRUCK_INFO_URL", "https://dev-gw.tracksafe365.com/services/glsstream/api/truck/info")

WS_BASE = os.getenv("WS_BASE", "wss://dev-gw.tracksafe365.com/services/glsstream/stream")
DISABLE_SSL_VERIFY = os.getenv("DISABLE_SSL_VERIFY", "1") == "1"

SEND_DEST = os.getenv("SEND_DEST", "/app/send/signal")

AUDIO_BASE_URL = os.getenv("AUDIO_BASE_URL", "https://dev-gw.tracksafe365.com/")

ICE_SERVERS = os.getenv("ICE_SERVERS", '["stun:stun.l.google.com:19302"]')
ICE_USERNAME = os.getenv("ICE_USERNAME", "")
ICE_CREDENTIAL = os.getenv("ICE_CREDENTIAL", "")

PING_INTERVAL = int(os.getenv("PING_INTERVAL", "25"))
PING_TIMEOUT = int(os.getenv("PING_TIMEOUT", "10"))

ENABLE_AUDIO = os.getenv("ENABLE_AUDIO", "1") == "1"
ENABLE_WEBRTC = os.getenv("ENABLE_WEBRTC", "1") == "1"
RECONNECT = os.getenv("RECONNECT", "0") == "1"
