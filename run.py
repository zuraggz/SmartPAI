"""Start the demo:  python run.py   then open http://127.0.0.1:8000"""
import logging
import sys

sys.stdout.reconfigure(encoding="utf-8")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

from app.server import serve  # noqa: E402

if __name__ == "__main__":
    serve()
