import importlib.util
import json
import socket
import sys
import threading
import types
import unittest
from pathlib import Path


def load_addrindexrs():
    config = types.ModuleType("dogepartylib.lib.config")
    config.BACKEND_RAW_TRANSACTIONS_CACHE_SIZE = 10

    util = types.ModuleType("dogepartylib.lib.util")
    util.DictCache = lambda size: {}

    address = types.ModuleType("dogepartylib.lib.address")
    lib = types.ModuleType("dogepartylib.lib")
    lib.config = config
    lib.util = util
    lib.address = address

    bitcoin = types.ModuleType("bitcoin")
    bitcoin.wallet = types.ModuleType("bitcoin.wallet")

    requests = types.ModuleType("requests")
    requests_exceptions = types.ModuleType("requests.exceptions")
    requests_exceptions.Timeout = type("Timeout", (Exception,), {})
    requests_exceptions.ReadTimeout = type("ReadTimeout", (Exception,), {})
    requests_exceptions.ConnectionError = type("ConnectionError", (Exception,), {})
    requests.exceptions = requests_exceptions

    modules = {
        "dogepartylib": types.ModuleType("dogepartylib"),
        "dogepartylib.lib": lib,
        "dogepartylib.lib.config": config,
        "dogepartylib.lib.util": util,
        "dogepartylib.lib.address": address,
        "bitcoin": bitcoin,
        "bitcoin.wallet": bitcoin.wallet,
        "requests": requests,
        "requests.exceptions": requests_exceptions,
    }
    sys.modules.update(modules)

    module_path = (
        Path(__file__).parents[1]
        / "dogepartylib"
        / "lib"
        / "backend"
        / "addrindexrs.py"
    )
    spec = importlib.util.spec_from_file_location("addrindexrs_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


addrindexrs = load_addrindexrs()


class AddrIndexRsThreadTest(unittest.TestCase):
    def test_concurrent_calls_receive_their_own_response_when_server_reorders(self):
        request_count = 8
        client_socket, server_socket = socket.socketpair()
        self.addCleanup(client_socket.close)
        self.addCleanup(server_socket.close)
        client_socket.settimeout(0.5)
        server_socket.settimeout(0.03)

        backend = addrindexrs.AddrIndexRsThread("unused", 0)
        connected = threading.Event()

        def connect():
            backend.sock = client_socket
            connected.set()

        backend.connect = connect
        backend.daemon = True
        backend.start()
        self.assertTrue(connected.wait(1))

        server_errors = []

        def serve():
            buffer = b""
            pending = []
            responses_sent = 0
            try:
                while responses_sent < request_count:
                    timed_out = False
                    try:
                        buffer += server_socket.recv(65536)
                    except socket.timeout:
                        timed_out = True

                    while b"\n" in buffer:
                        raw_request, buffer = buffer.split(b"\n", 1)
                        pending.append(json.loads(raw_request.decode("utf8")))

                    if len(pending) > 1 or timed_out and pending:
                        for request in reversed(pending):
                            response = {
                                "id": request["id"],
                                "result": request["params"][0],
                            }
                            server_socket.sendall(json.dumps(response).encode("utf8"))
                            responses_sent += 1
                        pending = []
            except Exception as exc:
                server_errors.append(exc)

        server_thread = threading.Thread(target=serve, daemon=True)
        server_thread.start()

        barrier = threading.Barrier(request_count)
        results = {}

        def call_backend(value):
            barrier.wait()
            request = {"method": "lookup", "params": [value]}
            response = backend.send(request)
            results[value] = (request["id"], response)

        callers = [
            threading.Thread(target=call_backend, args=(value,), daemon=True)
            for value in range(request_count)
        ]
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(2)

        self.assertFalse(server_errors)
        self.assertTrue(all(not caller.is_alive() for caller in callers))
        self.assertTrue(all(response is not None for _, response in results.values()))
        self.assertEqual(
            {
                value: (request_id, response["id"], response["result"])
                for value, (request_id, response) in results.items()
            },
            {
                value: (request_id, request_id, value)
                for value, (request_id, _) in results.items()
            },
        )


if __name__ == "__main__":
    unittest.main()
