import requests
from config import TOKEN_URL, TRUCK_INFO_URL, TRUCK_ID

def get_token(truck_id: int = TRUCK_ID) -> str:
    r = requests.post(TOKEN_URL, json={"truckId": truck_id}, timeout=20)
    r.raise_for_status()
    token = r.json().get("id_token", "")
    if not token:
        raise RuntimeError(f"id_token topilmadi: {r.json()}")
    return token

def get_truck_vin(token: str) -> str:
    r = requests.get(TRUCK_INFO_URL, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()
    vin = r.json().get("truckVin", "")
    if not vin:
        raise RuntimeError(f"truckVin topilmadi: {r.json()}")
    return vin
