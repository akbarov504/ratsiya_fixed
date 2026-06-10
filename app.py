from pathlib import Path
from webrtc_task import WebRTCManager
import json, time, asyncio, threading
import urllib3
urllib3.disable_warnings()

from config import (
    WS_BASE, DISABLE_SSL_VERIFY, SEND_DEST,
    PING_INTERVAL, PING_TIMEOUT,
    ENABLE_AUDIO, ENABLE_WEBRTC, RECONNECT,
)
from auth_api import get_token, get_truck_vin
from stomp_sockjs import SockJSTompClient, build_sockjs_ws_url
from audio_task import start_audio_worker, handle_audio_message

BASE_DIR = Path(__file__).resolve().parent

class App:
    def __init__(self, token: str, vin: str, ws_url: str, ws_session_id: str):
        self.token = token
        self.vin = vin
        self.ws_url = ws_url
        self.ws_session_id = ws_session_id

        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self.loop_thread.start()

        self.client: SockJSTompClient | None = None
        self.webrtc = WebRTCManager(self.loop, self._send_signal_payload) if ENABLE_WEBRTC else None

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _send_signal_payload(self, payload: dict):
        if not self.client:
            return
        body = json.dumps(payload, ensure_ascii=False)
        self.client.send(SEND_DEST, body=body, content_type="application/json")
        print("SIGNAL OUT:", payload.get("type"))

    def on_connected(self, cli: SockJSTompClient):
        if ENABLE_AUDIO:
            aud_dest = f"/topic/audio/message/stream/{self.vin}/{self.ws_session_id}"
            cli.subscribe(aud_dest, "sub-audio")
            print("SUB audio:", aud_dest)

        if ENABLE_WEBRTC:
            sig_dest = f"/topic/signal/{self.vin}/{self.ws_session_id}"
            cli.subscribe(sig_dest, "sub-signal")
            print("SUB signal:", sig_dest)

        err_dest = f"/topic/error/{self.vin}/{self.ws_session_id}"
        cli.subscribe(err_dest, "sub-err")
        print("SUB error:", err_dest)

        print("\n" + "="*60)
        print(">>> HTML ga quyidagilarni kiriting:")
        print(f"    Truck VIN        = {self.vin}")
        print(f"    MiniPC SESSION_ID = {self.ws_session_id}")
        print("="*60)
        print(">>> Keyin: 1) Connect  2) START CALL\n")

    def on_message(self, dest: str, headers: dict, body: str):
        print(f"\n[MSG] dest={dest}")

        if dest.startswith("/topic/error/"):
            print("[ERROR TOPIC]:", body[:300])
            return

        if ENABLE_AUDIO and dest.startswith("/topic/audio/message/stream/"):
            try:
                payload = json.loads(body)
            except Exception as e:
                print("Audio JSON parse error:", e)
                return
            if payload.get("success") is True:
                handle_audio_message(payload, BASE_DIR)
            else:
                print("Audio success=false")
            return

        if ENABLE_WEBRTC and dest.startswith("/topic/signal/"):
            print("[SIGNAL] body:", body[:200])
            try:
                raw = json.loads(body)
            except Exception as e:
                print("Signal JSON parse error:", e)
                return

            if isinstance(raw, dict) and "data" in raw and isinstance(raw["data"], dict):
                signal = raw["data"]
            else:
                signal = raw

            sig_type = signal.get("type")
            print(f"[SIGNAL TYPE]: {sig_type}")
            print(f"[ROUTING]: from={signal.get('fromSessionId')} to={signal.get('toSessionId')} fromUser={signal.get('fromUsername')} toUser={signal.get('toUsername')}")

            if not sig_type:
                print("Signal type yo'q:", signal)
                return

            self.webrtc.handle_signal(signal)
            return

        print("[MSG OTHER]:", dest, body[:200])

    def on_error_frame(self, headers: dict, body: str):
        print("[STOMP ERROR FRAME]:", headers, body[:300])

    def run_once(self):
        self.client = SockJSTompClient(
            ws_url=self.ws_url,
            token=self.token,
            host="dev-gw.tracksafe365.com",
            disable_ssl_verify=DISABLE_SSL_VERIFY,
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
            on_connected=self.on_connected,
            on_message=self.on_message,
            on_error_frame=self.on_error_frame,
        )
        self.client.connect()

def main():
    if ENABLE_AUDIO:
        start_audio_worker()

    token = get_token()
    vin = get_truck_vin(token)

    while True:
        ws_url, ws_session_id = build_sockjs_ws_url(WS_BASE)
        print(f"\nWS URL: {ws_url}")
        print(f"SESSION: {ws_session_id}")
        print(f"VIN: {vin}")
        print("Token:", token)

        app = App(token=token, vin=vin, ws_url=ws_url, ws_session_id=ws_session_id)
        app.run_once()

        if not RECONNECT:
            break

        print("Reconnect in 3s...")
        time.sleep(3)

if __name__ == "__main__":
    main()
