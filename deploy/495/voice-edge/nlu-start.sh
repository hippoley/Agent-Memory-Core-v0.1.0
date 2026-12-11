#!/bin/sh
# Do not let Spring create default Redis connections before Nacos is ready.
set -eu

attempts=${NLU_CONFIG_STARTUP_ATTEMPTS:-60}
case "$attempts" in
    ''|0|*[!0-9]*) echo 'Invalid NLU_CONFIG_STARTUP_ATTEMPTS' >&2; exit 1 ;;
esac
ready_url="http://${NACOS_HOST:-127.0.0.1}:${NACOS_PORT:-8848}/nacos/v1/console/health/readiness"
attempt=0
until wget -q -T 3 -O /dev/null "$ready_url"; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge "$attempts" ]; then
        echo 'NLU startup blocked: Nacos is not ready; container will retry.' >&2
        exit 1
    fi
    echo "NLU waiting for Nacos readiness ($attempt/$attempts)." >&2
    sleep 2
done

echo 'NLU startup: Nacos is ready.' >&2
# Keep the image's existing JVM options and entrypoint arguments.
exec java ${JAVA_OPTS:-} \
    "-Dspring.profiles.active=${SPRING_PROFILES_ACTIVE:-sit}" \
    "-DNACOS_HOST=${NACOS_HOST:-127.0.0.1}" \
    "-DINSTANCE_IP=${INSTANCE_IP:-127.0.0.1}" \
    "-Dserver.port=${SERVER_PORT:-19984}" \
    "-Dgrpc.server.port=${GRPC_SERVER_PORT:-9105}" \
    -jar app.jar
