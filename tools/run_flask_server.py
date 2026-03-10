import sys
import time
from pathlib import Path

if __name__ == "__main__":
    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root / "app" / "src" / "main" / "python"))

    import flask_server  # noqa: E402

    result = flask_server.start_server()
    print(result)
    # Keep the process alive so the server can accept requests.
    while True:
        time.sleep(1)
