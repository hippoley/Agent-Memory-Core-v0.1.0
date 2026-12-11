"""Bounded host-side recovery; never builds images or removes volumes."""
import json
import logging
import subprocess
import time

ROOT = "/home/qite-495/work/amc495/extended"
SERVICES = ("memory-db", "memory-temporal", "memory-model-gate", "memory-api",
            "memory-worker", "memory-temporal-dispatcher",
            "memory-temporal-worker")
COMPOSE = ["docker", "compose", "--env-file", ".env.local", "-p", "amc495_extended"]
for name in ("compose.yaml", "compose.app.yaml", "compose.495.yaml",
             "compose.worker.yaml", "compose.temporal.yaml"):
    COMPOSE += ["-f", name]
failures = {}
last_repair = {}


def run(args, timeout=15):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                          timeout=timeout, check=True).stdout


def check(service):
    name = "amc495_extended-" + service + "-1"
    try:
        info = json.loads(run(["docker", "inspect", name]))[0]
    except subprocess.CalledProcessError:
        # Only treat absent containers as missing when Docker itself responds.
        run(["docker", "info", "--format", "{{.ServerVersion}}"])
        return "missing"
    state = info["State"]
    if not state["Running"]:
        return "stopped"
    health = state.get("Health", {}).get("Status")
    if health == "starting":
        return "starting"
    if health == "unhealthy":
        return "unhealthy"
    if service == "memory-temporal":
        run(["docker", "exec", name, "temporal", "operator", "cluster", "health",
             "--address", "127.0.0.1:7233"], timeout=10)
    if service == "memory-api":
        code = ("import os,urllib.request; "
                "r=urllib.request.Request('http://127.0.0.1:8765/v1/ready',"
                "headers={'Authorization':'Bearer '+os.environ['MEMORY_API_KEY']}); "
                "urllib.request.urlopen(r,timeout=5).read()")
        run(["docker", "exec", name, "python", "-c", code], timeout=10)
    if service == "memory-model-gate":
        code = (
            "import urllib.error,urllib.request; "
            "u='http://127.0.0.1:8766/readyz'; "
            "\ntry: print(urllib.request.urlopen(u,timeout=5).status)"
            "\nexcept urllib.error.HTTPError as e: print(e.code)")
        readiness = run(
            ["docker", "exec", name, "python", "-c", code], timeout=10).strip()
        if readiness == "503":
            # A durable in-flight marker requires an operator to first prove
            # the backend is no longer computing. Restarting cannot reconcile
            # that ambiguity and must never delete the marker automatically.
            return "operator-required"
        if readiness != "200":
            raise RuntimeError("Unexpected model gate readiness status")
    return "ready"


def cycle():
    for service in SERVICES:
        try:
            state = check(service)
        except (subprocess.SubprocessError, ValueError, KeyError):
            state = "probe-failed"
        if state == "ready":
            failures[service] = 0
            continue
        failures[service] = failures.get(service, 0) + 1
        if state == "operator-required":
            if failures[service] == 1 or failures[service] % 30 == 0:
                logging.error(
                    "component=%s state=%s action=reconcile_backend_before_marker_clear",
                    service, state)
            break
        logging.warning("component=%s state=%s failures=%s", service, state, failures[service])
        if state != "starting" and failures[service] >= 3:
            now = time.monotonic()
            if now - last_repair.get(service, -600) >= 300:
                last_repair[service] = now
                try:
                    if state == "missing":
                        run(COMPOSE + ["up", "-d", "--no-build", "--pull", "never",
                                       "--no-deps", service], timeout=60)
                    else:
                        stop_seconds = 60 if service == "memory-worker" else 20
                        run(["docker", "restart", "--time", str(stop_seconds),
                             "amc495_extended-" + service + "-1"],
                            timeout=stop_seconds + 20)
                    logging.warning("component=%s recovery_requested", service)
                except subprocess.SubprocessError:
                    logging.exception("component=%s recovery_failed", service)
        # Dependency not ready: leave downstream components alone this cycle.
        break


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.info("AMC extended guardian started")
    while True:
        cycle()
        time.sleep(20)
