"""Forward Streamable HTTP from Nexent's Docker bridge to Windows loopback."""

import ipaddress
import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Bridge(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        if self.path != "/mcp":
            self.send_error(404)
            return
        authorization = self.headers.get_all("Authorization", [])
        if len(authorization) != 1 or not authorization[0].startswith("Bearer "):
            self.send_error(401)
            return
        token = authorization[0][len("Bearer "):]
        if not token.isascii() or not token.isalnum() or len(token) > 128:
            self.send_error(401)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                self.send_error(413)
                return
            body = json.dumps(json.loads(self.rfile.read(length)))
        except ValueError:
            self.send_error(400)
            return

        options = (
            'url = "http://127.0.0.1:8021/mcp"\n'
            'header = "Content-Type: application/json"\n'
            'header = "Accept: application/json, text/event-stream"\n'
            f'header = "Authorization: Bearer {token}"\n'
            'header = "Expect:"\n'
            f'data-binary = {json.dumps(body)}\n'
        )
        try:
            result = subprocess.run(
                ["/mnt/c/Windows/System32/curl.exe", "--noproxy", "*", "-si", "--max-time", "20", "--config", "-"],
                input=options.encode("ascii"), capture_output=True, check=True, timeout=24,
            )
            header, payload = result.stdout.split(b"\r\n\r\n", 1)
            status = int(header.splitlines()[0].split()[1])
            content_type = next((line.partition(b":")[2].strip().decode("ascii")
                                 for line in header.splitlines()[1:] if line.lower().startswith(b"content-type:")),
                                "application/json")
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            self.send_error(502, "Local pathology MCP unavailable")
            return
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.send_error(405)


class DockerBridgeServer(ThreadingHTTPServer):
    daemon_threads = True

    def verify_request(self, _socket, address):
        return ipaddress.ip_address(address[0]) in self.subnet


if __name__ == "__main__":
    network = json.loads(subprocess.check_output(["docker", "network", "inspect", "nexent_network"]))
    config = next(item for item in network[0]["IPAM"]["Config"] if "." in item.get("Gateway", ""))
    with DockerBridgeServer((config["Gateway"], 11436), Bridge) as server:
        server.subnet = ipaddress.ip_network(config["Subnet"])
        server.serve_forever()
