"""Start the service: ``python3 -m todo_api`` serves on 127.0.0.1:8000 until Ctrl-C."""

from todo_api.server import make_server
from todo_api.storage import data_path

HOST = "127.0.0.1"
PORT = 8000


def main():
    path = data_path()
    server = make_server(HOST, PORT, path)
    print(f"todo-api listening on http://{HOST}:{PORT}, items in {path}. Press Ctrl-C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
