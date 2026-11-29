from urllib3 import Retry

retry = Retry(total=3, method_whitelist=["GET"])
