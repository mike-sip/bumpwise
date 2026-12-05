import urllib3
from urllib3 import Retry

retry = Retry(total=3, method_whitelist=["GET"])  # BREAK method_whitelist renamed allowed_methods
http = urllib3.PoolManager(retries=retry)


def fetch(url):
    return http.request("GET", url, timeout=5.0)
