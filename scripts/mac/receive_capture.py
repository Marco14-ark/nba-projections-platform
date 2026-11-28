"""Local receiver for a browser capture (plan B when nba.com blocks the cloud runner).

  python scripts/mac/receive_capture.py OUT.json [--port 8766]

Listens on 127.0.0.1 only, accepts ONE POST /capture from a https://www.nba.com page
(captureBundle(..., postUrl="http://127.0.0.1:8766/capture")), checks the bundle shape, writes OUT.json and exits.
Nothing is fetched here and nothing is modified: the bytes are exactly what the browser captured."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

OUT = sys.argv[1]
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8766
ALLOWED = {"https://www.nba.com", "https://nba.com"}
REQUIRED = ("captured_at", "schedule", "pregame_box", "finals")
MAX_BYTES = 200 * 1024 * 1024


def check(c: dict) -> list[str]:
    bad = [k for k in REQUIRED if k not in c]
    if not bad and not c["schedule"]:
        bad.append("empty schedule")
    return bad


class H(BaseHTTPRequestHandler):
    done = False

    def _cors(self):
        o = self.headers.get("Origin", "")
        if o in ALLOWED:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self):
        self.send_response(204 if self.headers.get("Origin", "") in ALLOWED else 403)
        self._cors()
        self.end_headers()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if self.path != "/capture" or self.headers.get("Origin", "") not in ALLOWED or not 0 < n <= MAX_BYTES:
            self.send_response(403); self._cors(); self.end_headers(); return
        body = self.rfile.read(n)
        try:
            c = json.loads(body)
            bad = check(c)
        except ValueError:
            bad = ["invalid JSON"]
        if bad:
            self.send_response(422); self._cors(); self.end_headers(); self.wfile.write(", ".join(bad).encode())
            return
        with open(OUT, "wb") as f:
            f.write(body)
        self.send_response(200); self._cors(); self.end_headers(); self.wfile.write(b"ok")
        print(json.dumps({"saved": OUT, "bytes": n, "captured_at": c["captured_at"], "games": len(c["schedule"]),
                          "finals": len(c["finals"]), "pregame": len(c["pregame_box"]), "pdf": c.get("injury_pdf_url")}), flush=True)
        H.done = True

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    srv = HTTPServer(("127.0.0.1", PORT), H)
    print(f"listening on http://127.0.0.1:{PORT}/capture", flush=True)
    while not H.done:
        srv.handle_request()
