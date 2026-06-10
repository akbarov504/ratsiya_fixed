from queue import Queue
from pathlib import Path
from urllib.parse import urljoin
from config import AUDIO_BASE_URL
import uuid, requests, platform, subprocess, os, threading

audio_q = Queue()

def normalize_audio_url(audio_url: str) -> str:
    if audio_url.startswith("http://") or audio_url.startswith("https://"):
        return audio_url
    return urljoin(AUDIO_BASE_URL, audio_url.lstrip("/"))

def download_audio(url: str, base_dir: Path) -> str:
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://dev-gw.tracksafe365.com/"}
    r = requests.get(url, headers=headers, stream=True, timeout=30)
    r.raise_for_status()

    upload_dir = base_dir.joinpath("uploads")
    upload_dir.mkdir(exist_ok=True)

    ct = (r.headers.get("Content-Type") or "").lower()
    suffix = ".mp3"
    if "wav" in ct:
        suffix = ".wav"

    filename = f"audio_{uuid.uuid4().hex}{suffix}"
    path = upload_dir.joinpath(filename)

    with open(path, "wb") as f:
        for chunk in r.iter_content(8192):
            if chunk:
                f.write(chunk)

    return str(path)

def play_audio(path: str):
    system = platform.system()
    try:
        if system == "Darwin":
            subprocess.run(["afplay", path], check=True)
        elif system == "Windows":
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME)
        elif system == "Linux":
            if subprocess.call(["which", "ffplay"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                subprocess.run(["ffplay", "-nodisp", "-autoexit", path], check=True)

            elif subprocess.call(["which", "paplay"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                subprocess.run(["paplay", path], check=True)
                
            else:
                subprocess.run(["aplay", path], check=True)
        else:
            raise RuntimeError(f"Unsupported OS: {system}")
    finally:
        try:
            os.remove(path)
        except Exception:
            pass

def _audio_worker():
    while True:
        path = audio_q.get()
        try:
            play_audio(path)
        finally:
            audio_q.task_done()

def start_audio_worker():
    threading.Thread(target=_audio_worker, daemon=True).start()

def handle_audio_message(payload: dict, base_dir: Path):
    data = payload.get("data") or {}
    audio_url = data.get("audioUrl")
    if not audio_url:
        return
    full_url = normalize_audio_url(audio_url)
    print("AUDIO URL:", full_url)
    path = download_audio(full_url, base_dir)
    audio_q.put(path)
