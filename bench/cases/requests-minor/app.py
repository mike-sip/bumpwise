import requests

session = requests.Session()


def fetch(url):
    response = session.get(url, timeout=5)
    response.raise_for_status()
    return requests.get(url, params={"q": "x"}, timeout=5).json()
