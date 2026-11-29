import requests


def fetch(url):
    session = requests.Session()
    session.get(url, timeout=5)
    return requests.get(url, timeout=5)
