"""A single internal endpoint for the publishing execution service."""
import os
import httpx


def base_url() -> str:
    return os.environ.get('INFOHUB_PUBLISHHUB_URL', 'http://host.docker.internal:8321').rstrip('/')


def daily_facts(day: str) -> dict:
    with httpx.Client(timeout=60, trust_env=False) as client:
        response = client.get(f'{base_url()}/api/reports/daily', params={'day': day})
        response.raise_for_status()
        return response.json()
