import numpy as np
from av import AudioFrame
from typing import Optional
from aiortc import (
    MediaStreamTrack,
    RTCPeerConnection,
    RTCSessionDescription,
    RTCIceCandidate,
    RTCConfiguration,
    RTCIceServer,
)
from fractions import Fraction
import json, asyncio, sounddevice
from aiortc.sdp import candidate_from_sdp
from config import ICE_SERVERS, ICE_USERNAME, ICE_CREDENTIAL

def make_rtc_config() -> RTCConfiguration:
    servers_raw = json.loads(ICE_SERVERS)
    ice_servers = []
    for url in servers_raw:
        if ICE_USERNAME or ICE_CREDENTIAL:
            ice_servers.append(RTCIceServer(urls=[url], username=ICE_USERNAME, credential=ICE_CREDENTIAL))
        else:
            ice_servers.append(RTCIceServer(urls=[url]))
    return RTCConfiguration(iceServers=ice_servers)

def candidate_from_payload(cand_payload: dict) -> Optional[RTCIceCandidate]:
    if not cand_payload:
        return None
    cand_str  = cand_payload.get("candidate")
    sdp_mid   = cand_payload.get("sdpMid")
    sdp_mline = cand_payload.get("sdpMLineIndex")

    if cand_str:
        try:
            cand = candidate_from_sdp(cand_str)
            cand.sdpMid = str(sdp_mid) if sdp_mid is not None else "0"
            cand.sdpMLineIndex = int(sdp_mline) if sdp_mline is not None else 0
            return cand
        except Exception as e:
            print("candidate_from_sdp xato:", e)
            return None

    host = cand_payload.get("host") or cand_payload.get("ip")
    port = cand_payload.get("port")
    if host and port:
        try:
            fake = f"candidate:1 1 udp 2122260223 {host} {int(port)} typ host"
            cand = candidate_from_sdp(fake)
            cand.sdpMid = "0"
            cand.sdpMLineIndex = 0
            return cand
        except Exception as e:
            print("fake candidate xato:", e)
            return None
    return None

class MicrophoneTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, loop: asyncio.AbstractEventLoop, rate=48000, device=0):
        super().__init__()
        self.rate = rate
        self.blocksize = 960 # MUST be exactly 960 for WebRTC Opus
        self._loop = loop
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=30)
        self._pts = 0
        self._stopped = False
        
        # --- CROSS-PLATFORM FIX ---
        # Query the hardware to see what the microphone actually supports
        device_info = sounddevice.query_devices(device, 'input')
        max_ch = device_info['max_input_channels']
        
        # If the mic supports Stereo (Linux), use 2 to bypass the Darth Vader bug.
        # If it only supports Mono (MacBook), fallback to 1 so it doesn't crash!
        self.hardware_channels = 2 if max_ch >= 2 else 1
        
        self.stream = sounddevice.InputStream(
            samplerate=self.rate,
            channels=self.hardware_channels,
            dtype="int16",
            blocksize=self.blocksize,
            latency="low",
            callback=self._sd_callback,
            device=device, # 'None' automatically uses the system's default mic!
        )
        self.stream.start()
        print(f"MicrophoneTrack started ✅ (Capturing {self.hardware_channels} ch, converting to Mono)")

    def _sd_callback(self, indata, frames, time_info, status):
        if self._stopped:
            return
        try:
            # 'indata' shape is (960, 1) on Mac, or (960, 2) on Linux.
            # indata[:, 0] safely grabs the First channel either way without crashing!
            # .reshape(1, -1) perfectly formats it as (1, 960) Mono for WebRTC.
            mono_data = indata[:, 0].copy().reshape(1, -1)
            
            def _put():
                try:
                    self._queue.put_nowait(mono_data)
                except asyncio.QueueFull:
                    pass
            self._loop.call_soon_threadsafe(_put)
        except Exception:
            pass

    def stop_mic(self):
        self._stopped = True
        try:
            self.stream.stop()
            self.stream.close()
        except Exception as e:
            print("MicrophoneTrack stop xato:", e)

    async def recv(self):
        data = await self._queue.get()
        # WebRTC strictly receives layout="mono"
        frame = AudioFrame.from_ndarray(data, format="s16", layout="mono")
        frame.sample_rate = self.rate
        frame.pts = self._pts
        frame.time_base = Fraction(1, self.rate)
        
        # Increment by exact sample length
        self._pts += frame.samples
        return frame

class SpeakerPlayer:
    def __init__(self, rate=48000, channels=2):
        self.rate = rate
        self.channels = channels
        self._stopped = False
        self.stream = sounddevice.OutputStream(
            samplerate=rate,
            channels=channels,
            dtype="int16",
            blocksize=0,
            latency="low", # Changed to low for better real-time interaction
        )
        self.stream.start()
        print(f"SpeakerPlayer started ✅ (rate={rate}, channels={channels})")

    def stop(self):
        self._stopped = True
        try:
            self.stream.stop()
            self.stream.close()
        except Exception as e:
            print("SpeakerPlayer stop xato:", e)

    def play(self, frame: AudioFrame):
        if self._stopped:
            return
        pcm = frame.to_ndarray()
        
        # CRITICAL: Reshape strictly to match the detected channels
        pcm = pcm.reshape(-1, self.channels)
        
        if pcm.dtype != np.int16:
            pcm = pcm.astype(np.int16)
        try:
            self.stream.write(pcm)
        except Exception as e:
            print("SpeakerPlayer write xato:", e)

class WebRTCSession:
    def __init__(self, loop: asyncio.AbstractEventLoop, send_signal_cb):
        self.loop = loop
        self.send_signal_cb = send_signal_cb
        self.pending_ice = []
        self.remote_set = False
        self.meta: dict | None = None
        self.pc: Optional[RTCPeerConnection] = None
        self.speaker: Optional[SpeakerPlayer] = None
        self._mic_track: Optional[MicrophoneTrack] = None
        self._disconnect_task: Optional[asyncio.Task] = None

    async def _reset(self):
        if self._disconnect_task and not self._disconnect_task.done():
            self._disconnect_task.cancel()
            self._disconnect_task = None

        if self._mic_track:
            self._mic_track.stop_mic()
            self._mic_track = None

        if self.speaker:
            self.speaker.stop()
            self.speaker = None

        if self.pc:
            try:
                await self.pc.close()
            except Exception:
                pass
            self.pc = None

        self.remote_set = False
        self.pending_ice = []
        self.meta = None
        print("PC reset — yangi call kutilmoqda")

    async def ensure_pc(self):
        if self.pc:
            return
        self.pc = RTCPeerConnection(make_rtc_config())
        mic = MicrophoneTrack(self.loop)
        self._mic_track = mic
        self.pc.addTrack(mic)

        @self.pc.on("track")
        def on_track(track):
            print(f"Remote track: {track.kind}")
            if track.kind != "audio":
                return
            
            async def pump():
                print("Audio pump boshlandi 🔊")
                speaker = None
                frame_count = 0
                while True:
                    try:
                        frame = await track.recv()
                        frame_count += 1
                        
                        if frame_count <= 3:
                            pcm = frame.to_ndarray()
                            print(f"FRAME #{frame_count}: sample_rate={frame.sample_rate}, "
                                f"samples={frame.samples}, shape={pcm.shape}, "
                                f"dtype={pcm.dtype}, format={frame.format.name}, "
                                f"layout={frame.layout.name}")
                        
                        if speaker is None:
                            # CRITICAL: Dynamically detect how many channels the laptop is sending
                            frame_channels = len(frame.layout.channels)
                            speaker = SpeakerPlayer(rate=frame.sample_rate, channels=frame_channels)
                            self.speaker = speaker
                        
                        # Use run_in_executor to avoid blocking the WebRTC loop
                        await self.loop.run_in_executor(None, speaker.play, frame)
                    except Exception as e:
                        print("pump xato:", e)
                        break
            
            self.loop.create_task(pump())

        @self.pc.on("connectionstatechange")
        async def on_state():
            if not self.pc:
                return
            
            state = self.pc.connectionState
            print(f"WebRTC connectionState = {state}")

            if state == "connected":
                if self._disconnect_task and not self._disconnect_task.done():
                    self._disconnect_task.cancel()
                    self._disconnect_task = None
                print("AUDIO ULANDI!")

            elif state == "disconnected":
                print("Disconnected — 5s kutilmoqda (vaqtinchalik bo'lishi mumkin)...")
                async def _delayed_reset():
                    try:
                        await asyncio.sleep(5)
                        if self.pc and self.pc.connectionState == "disconnected":
                            print("5s o'tdi, hali disconnected — reset")
                            await self._reset()
                    except asyncio.CancelledError:
                        print("Delayed reset bekor qilindi (qayta ulandi)")
                self._disconnect_task = self.loop.create_task(_delayed_reset())

            elif state in ("failed", "closed"):
                print(f"Connection {state} — PC tozalanmoqda...")
                await self._reset()

        @self.pc.on("icegatheringstatechange")
        async def on_ice_gathering():
            state = self.pc.iceGatheringState
            print(f"ICE gathering state = {state}")

        @self.pc.on("candidate")
        def on_candidate(candidate):
            print(f"ICE candidate event: {candidate}")

    def _send_ice_from_sdp(self, sdp: str):
        if not sdp or not self.meta:
            return
        count = 0
        for line in sdp.splitlines():
            if line.startswith("a=candidate:"):
                cand_str = line[2:]
                payload = {
                    "type":          "ICE_TO_WEB",
                    "fromUsername":  self.meta.get("fromUsername"),
                    "fromSessionId": self.meta.get("fromSessionId"),
                    "driverId":      self.meta.get("driverId"),
                    "toUsername":    self.meta.get("toUsername"),
                    "toSessionId":   self.meta.get("toSessionId"),
                    "candidate": {
                        "candidate":     cand_str,
                        "sdpMid":        "0",
                        "sdpMLineIndex": 0,
                    },
                }
                self.send_signal_cb(payload)
                count += 1
        print(f"ICE_TO_WEB sent from SDP: {count} ta kandidat")

    async def handle_offer(self, offer_sdp: str, meta: dict):
        self.meta = meta

        if self.pc:
            print("Yangi OFFER keldi — avvalgi PC reset qilinmoqda...")
            await self._reset()

        await self.ensure_pc()

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=offer_sdp, type="offer"))
        self.remote_set = True
        print("Remote description set")

        for c in self.pending_ice:
            try:
                await self.pc.addIceCandidate(c)
                print("Queued ICE added")
            except Exception as e:
                print("Queued ICE xato:", e)
        self.pending_ice.clear()

        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)
        print(f"ICE gathering state after setLocal: {self.pc.iceGatheringState}")

        answer_payload = {
            "type":          "ANSWER",
            "sdp":           self.pc.localDescription.sdp,
            "fromUsername":  meta.get("fromUsername"),
            "fromSessionId": meta.get("fromSessionId"),
            "driverId":      meta.get("driverId"),
            "toUsername":    meta.get("toUsername"),
            "toSessionId":   meta.get("toSessionId"),
        }
        self.send_signal_cb(answer_payload)
        print("ANSWER sent")
        print("ANSWER payload:", json.dumps(answer_payload, indent=2)[:400])

        self._send_ice_from_sdp(self.pc.localDescription.sdp)

    async def handle_ice_from_web(self, cand_payload: dict):
        await self.ensure_pc()
        cand = candidate_from_payload(cand_payload)
        if not cand:
            print("ICE parse bo'lmadi:", cand_payload)
            return

        if not self.remote_set:
            self.pending_ice.append(cand)
            print("ICE queued")
            return

        try:
            await self.pc.addIceCandidate(cand)
            print("ICE added")
        except Exception as e:
            print("addIceCandidate xato:", e)

class WebRTCManager:
    def __init__(self, loop: asyncio.AbstractEventLoop, send_signal_cb):
        self.loop = loop
        self.send_signal_cb = send_signal_cb
        self.sessions: dict[str, WebRTCSession] = {}

    def _get(self, key: str) -> WebRTCSession:
        if key not in self.sessions:
            self.sessions[key] = WebRTCSession(self.loop, self.send_signal_cb)
        return self.sessions[key]

    def handle_signal(self, signal: dict):
        if isinstance(signal, dict) and "data" in signal and isinstance(signal["data"], dict):
            signal = signal["data"]

        sig_type = signal.get("type")
        from_sid = signal.get("fromSessionId") or "unknown"

        meta = {
            "fromUsername":  signal.get("fromUsername"),
            "fromSessionId": signal.get("fromSessionId"),
            "driverId":      signal.get("driverId"),
            "toUsername":    signal.get("toUsername"),
            "toSessionId":   signal.get("toSessionId"),
        }

        sess = self._get(from_sid)

        if sig_type == "OFFER":
            offer_sdp = signal.get("sdp") or ""
            asyncio.run_coroutine_threadsafe(sess.handle_offer(offer_sdp, meta), self.loop)
            return

        if sig_type == "ICE_TO_MINIPC":
            cand_payload = signal.get("candidate") or {}
            asyncio.run_coroutine_threadsafe(sess.handle_ice_from_web(cand_payload), self.loop)
            return

        if sig_type in ("ANSWER", "ICE_TO_WEB"):
            return

        print("Unknown signal:", sig_type)
