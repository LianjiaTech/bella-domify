from typing import Dict, Optional

from settings.ini_config import config


def get_service_client_headers(ak_code: Optional[str]) -> Optional[Dict[str, str]]:
    token = config.get('OCR', 'service_client_token', fallback='').strip()
    client_code = config.get('OCR', 'service_client_code', fallback='').strip()
    if not token and not client_code:
        return None
    if not token or not client_code:
        raise ValueError("service_client_token and service_client_code must be configured together")
    if not ak_code:
        raise ValueError("ServiceClient call requires task AK code")
    return {
        "Authorization": f"Bearer {token}",
        "X-Service-Client": client_code,
        "X-Effective-Api-Key-Code": ak_code,
    }
