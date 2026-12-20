#!/usr/bin/env bash
#
# Starts and stops the stack of the POC.
#
#   ./launch.sh                    start the stack in the background
#   ./launch.sh --foreground       start the stack and follow its logs
#   ./launch.sh --remove           stop the stack, the volumes (the data) are kept
#   ./launch.sh --remove-volumes   stop the stack and delete the volumes (the data)
#   ./launch.sh ps                 any other command goes to docker compose
#
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" > /dev/null 2>&1 && pwd -P)"

usage() {
  cat << 'EOF'
usage: ./launch.sh [option] [compose command...]

  (no option)             start the stack in the background
  -d, --detached          start the stack in the background (the default)
  -f, --foreground        start the stack and follow its logs
  -r, --remove            stop the stack, the volumes (the data) are kept
  -rv, --remove-volumes   stop the stack and delete the volumes (the data)
  -h, --help              this message

  Every other argument is a command of docker compose, for example:
    ./launch.sh ps
    ./launch.sh logs gravitino-iceberg-rest
EOF
}

foreground=0
remove=0
remove_volumes=0
compose_args=()

while [ $# -gt 0 ]; do
  case "$1" in
    -d | --detached)
      foreground=0
      ;;
    -f | --foreground)
      foreground=1
      ;;
    -r | --remove)
      remove=1
      ;;
    -rv | --remove-volumes | --rr)
      remove_volumes=1
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    --)
      shift
      compose_args+=("$@")
      break
      ;;
    -*)
      echo "unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      # The first argument that is not an option starts the command of docker
      # compose, everything after it belongs to that command.
      compose_args+=("$@")
      break
      ;;
  esac
  shift
done

# Prefer the compose v2 plugin: the compose file uses the long depends_on syntax
# (service_healthy / service_completed_successfully), which needs v2 (or v1.29+).
if docker compose version > /dev/null 2>&1; then
  docker_compose_cmd=(docker compose)
elif command -v docker-compose > /dev/null 2>&1; then
  docker_compose_cmd=(docker-compose)
else
  echo "docker compose is not installed, see https://docs.docker.com/compose/install/" >&2
  exit 1
fi

# The credentials of the stack, they are in .env (see .env.example). Compose
# reads that file on its own, it is loaded here as well, so that the values are
# in the environment of the compose commands.
if [ -f "${SCRIPT_DIR}/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "${SCRIPT_DIR}/.env"
  set +a
fi

# The versions of the stack, they are in versions.env. The environment wins
# over the file, so one image can be replaced for one run:
#
#   GRAVITINO_IMAGE=apache/gravitino-iceberg-rest:2.0.1 ./launch.sh
if [ -f "${SCRIPT_DIR}/versions.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "${SCRIPT_DIR}/versions.env"
  set +a
fi

compose=( "${docker_compose_cmd[@]}" -f "${SCRIPT_DIR}/docker-compose.yml" )

cd "${SCRIPT_DIR}" || exit 1

if [ "${remove_volumes}" = "1" ]; then
  echo "stopping the stack and deleting its volumes (the data)"
  exec "${compose[@]}" down --volumes
fi

if [ "${remove}" = "1" ]; then
  echo "stopping the stack, the volumes (the data) are kept"
  exec "${compose[@]}" down
fi

# A command of docker compose, for example ps or logs.
if [ "${#compose_args[@]}" -gt 0 ]; then
  exec "${compose[@]}" "${compose_args[@]}"
fi

# The network of the stack is external, it has to exist before the containers
# are started.
docker network inspect iceberg_net > /dev/null 2>&1 ||
  docker network create --subnet 172.222.0.0/16 --gateway 172.222.0.1 --driver bridge iceberg_net

if [ "${foreground}" = "1" ]; then
  exec "${compose[@]}" up
else
  exec "${compose[@]}" up -d
fi
