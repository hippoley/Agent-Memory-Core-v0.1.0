# 495 NLU startup ordering

NLU can start before Nacos after a host reboot. On 2026-12-10 its startup
configuration requests failed, leaving a default Redis connection without a
password. Redis remained healthy, while NLU returned HTTP 503 from
`/actuator/health` with repeated `NOAUTH` errors. Restarting NLU after Nacos was
ready restored HTTP 200 without changing Redis credentials.

Install `nlu-start.sh` at `/opt/voice/edge/nlu-start.sh`. The production
`/opt/voice/edge/compose.yml` NLU service uses:

```yaml
entrypoint: ["/bin/sh", "/usr/local/projects/aihma-voice-nlu/nlu-start.sh"]
volumes:
  - /opt/voice/edge/nlu-start.sh:/usr/local/projects/aihma-voice-nlu/nlu-start.sh:ro
```

Retain its existing image, environment, volume and logging settings. Recreate
only `aihma-voice-nlu`, using the existing `.env` and `voice-edge` compose
project. Nacos and Redis belong to a separate compose project:

```sh
cd /opt/voice/edge
docker compose --project-name voice-edge --env-file .env up -d --no-deps aihma-voice-nlu
```

The script waits for Nacos readiness before running the image's original Java
entrypoint. It exits if readiness keeps failing; `restart: unless-stopped`
retries the container. The default is 60 attempts, each with a three-second
request timeout and two-second retry interval. Configure
`NLU_CONFIG_STARTUP_ATTEMPTS` to change the limit. No credentials are stored in
the script.

Readiness prevents the observed startup race; it does not validate all Nacos
credentials/configurations or repair a later Redis outage. `/actuator/health`
must still return HTTP 200 after startup. The expected boot log includes
`NLU startup: Nacos is ready.` and no subsequent `NOAUTH` errors.
