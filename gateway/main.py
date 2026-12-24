"""Gateway entry script: ``python3 -I /srv/hearthgauge/current/gateway/main.py`` (03-api.md 3.1, 5.8).

``-I`` ignores the working directory and ``PYTHONPATH``, so the release root is put on ``sys.path`` here (same pattern as the worker).
Configuration: ``/etc/hearthgauge/gateway.env`` through systemd ``EnvironmentFile=`` plus systemd credentials; no ``--config`` flag.
SIGHUP re-reads ``RELEASE.json``; SIGTERM/SIGINT stop the server.
"""
import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, ROOT)


def main(argv=None) -> int:
    import signal
    import threading

    from gateway import errors
    import service.importer  # noqa: F401 - loaded now, not during the first visitor's upload
    from gateway.config import Config, ConfigError, check_runtime_secrets, load_release
    from gateway.flags import AdminServer
    from gateway.server import App, Server

    try:
        cfg = Config.from_env()
        check_runtime_secrets(cfg)
        release = load_release(cfg.release_dir)
        errors.check_engine_codes()
    except (ConfigError, RuntimeError) as exc:
        sys.stderr.write(f"error {exc}\n")
        return 78
    app = App(cfg, release)
    app.spool.ensure()
    app.spool.cleanup_stale()
    app.jobs.start(cfg.poll_ms)
    try:
        server = Server(app)
        admin = AdminServer(app) if cfg.admin_port else None
    except OSError as exc:
        sys.stderr.write(f"error cannot listen ({exc.__class__.__name__})\nFix: check that ports {cfg.listen_port} and {cfg.admin_port} are free.\n")
        return 78
    if admin is not None:
        threading.Thread(target=admin.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
    signal.signal(signal.SIGHUP, lambda *_: app.reload_release())
    stop = threading.Event()

    def shutdown(*_):
        if not stop.is_set():
            stop.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    app.log(event="start", release_id=release.release_id, listen=f"{cfg.listen_host}:{server.server_address[1]}", access_mode=cfg.access_mode, mode=app.effective_mode(), admin=bool(admin))
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        app.jobs.stop()
        server.server_close()
        if admin is not None:
            admin.shutdown()
            admin.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
