#!/usr/bin/env bash
#
# End-to-end test driver.
#
#   1. creates the docker network and starts the whole stack
#   2. waits until the Iceberg REST server serves the `foo` catalog
#   3. runs the REST level checks (e2e/rest_e2e.py)
#   4. runs the conformance checks (e2e/conformance_e2e.py): every endpoint the
#      server advertises in GET /v1/config, the error codes included
#   5. runs the concurrent write checks (e2e/concurrency_e2e.py): the writers
#      that work on the same table at the same time
#   6. runs the Flink multi catalog test (e2e/flink/flink_e2e.sql), a port of
#      flink-coding/src/main/scala/sample/IcebergRestCatalogMultiSupport.scala
#   7. runs the Iceberg feature checks (e2e/iceberg_e2e.py): partitions, schema
#      evolution, snapshots, time travel and views
#   8. runs the Trino test (e2e/trino/trino_e2e.sql), a federated engine that
#      queries both catalogs of the stack with one query
#   9. runs the Spark test (e2e/spark/spark_e2e.py), a port of
#      spark-scala-example/src/main/scala/sample/IcebergRestMultiSupportSimple.scala
#  10. runs the property checks (e2e/properties_e2e.py): the version of a
#      table, its file format and its compression codec
#  11. runs the DuckDB test (e2e/duckdb/duckdb_e2e.sql), the lightest of the
#      clients: a single binary, no cluster
#  12. verifies that every catalog wrote its data into its own object store
#  13. tears the stack down again
#
# Every suite runs even when a previous one failed, the exit code tells whether
# all of them succeeded.
#
# Env:
#   REST_URI             default http://localhost:29001/iceberg
#   FOO_S3_ENDPOINT      default http://localhost:9000   (host port of foo-silo)
#   BAR_S3_ENDPOINT      default http://localhost:9200   (host port of bar-silo)
#   S3_ACCESS_KEY_ID     the service account key of the compose stack, taken from .env
#   S3_SECRET_ACCESS_KEY the service account secret of the compose stack, taken from .env
#   KEEP_STACK=1         keep the stack running after the test
#   SKIP_SPARK=1         skip the Spark test
#   SKIP_FLINK=1         skip the Flink test
#   SKIP_ICEBERG=1       skip the Iceberg feature test
#   SKIP_PROPERTIES=1    skip the property test
#   SKIP_TRINO=1         skip the Trino test
#   SKIP_DUCKDB=1        skip the DuckDB test
#
# The versions of the images and of the jars are in versions.env, the
# environment wins over the file.

set -uo pipefail

# The checks of the results read the output with a herestring and not with a
# pipe into grep: grep -q exits at the first match, the writer of the pipe dies
# with SIGPIPE and the pipeline fails under pipefail when the output is bigger
# than the buffer of the pipe.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

# the credentials of the stack, they are in .env (see .env.example)
if [ -f "${ROOT_DIR}/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  . "${ROOT_DIR}/.env"
  set +a
fi

# The versions of the stack and of its clients, they are in versions.env. The
# environment wins over the file, so one image can be replaced for one run:
#
#   FLINK_IMAGE=apache/flink:2.4.0 ./e2e/run.sh
if [ ! -f "${ROOT_DIR}/versions.env" ]; then
  echo "versions.env is missing, the versions of the stack are unknown." >&2
  exit 1
fi
set -a
# shellcheck disable=SC1091
. "${ROOT_DIR}/versions.env"
set +a

REST_URI="${REST_URI:-http://localhost:29001/iceberg}"
FOO_S3_ENDPOINT="${FOO_S3_ENDPOINT:-http://localhost:9000}"
BAR_S3_ENDPOINT="${BAR_S3_ENDPOINT:-http://localhost:9200}"
KEEP_STACK="${KEEP_STACK:-0}"
SKIP_SPARK="${SKIP_SPARK:-0}"
SKIP_FLINK="${SKIP_FLINK:-0}"
SKIP_ICEBERG="${SKIP_ICEBERG:-0}"
SKIP_PROPERTIES="${SKIP_PROPERTIES:-0}"
SKIP_TRINO="${SKIP_TRINO:-0}"
SKIP_DUCKDB="${SKIP_DUCKDB:-0}"

# the addresses the clients use inside the compose network
CONTAINER_REST_URI="${CONTAINER_REST_URI:-http://gravitino-iceberg-rest:9001/iceberg}"
CONTAINER_FOO_S3_ENDPOINT="${CONTAINER_FOO_S3_ENDPOINT:-http://foo-silo:9000}"
CONTAINER_BAR_S3_ENDPOINT="${CONTAINER_BAR_S3_ENDPOINT:-http://bar-silo:9000}"

# The DuckDB client reads the endpoint of the object store without a scheme, it
# builds the URL of the request out of it.
CONTAINER_FOO_S3_HOST="${CONTAINER_FOO_S3_HOST:-foo-silo:9000}"
CONTAINER_BAR_S3_HOST="${CONTAINER_BAR_S3_HOST:-bar-silo:9000}"

# Maven Central rate limits the runners of the CI with a 429, so there is a
# second mirror and every download is retried.
maven_mirrors=(
  "https://repo.maven.apache.org/maven2"
  "https://maven.aliyun.com/repository/public"
)

LOG_DIR="${LOG_DIR:-${ROOT_DIR}/e2e/logs}"

export REST_URI FOO_S3_ENDPOINT BAR_S3_ENDPOINT S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY

if [ -z "${S3_ACCESS_KEY_ID:-}" ] || [ -z "${S3_SECRET_ACCESS_KEY:-}" ]; then
  echo "S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY are not set." >&2
  echo "Copy .env.example to .env before running the test." >&2
  exit 1
fi

if [ -z "${MINIO_ROOT_USER:-}" ] || [ -z "${MINIO_ROOT_PASSWORD:-}" ]; then
  echo "MINIO_ROOT_USER / MINIO_ROOT_PASSWORD are not set." >&2
  echo "Copy .env.example to .env before running the test." >&2
  exit 1
fi

if docker compose version > /dev/null 2>&1; then
  COMPOSE=(docker compose -f "${ROOT_DIR}/docker-compose.yml")
elif command -v docker-compose > /dev/null 2>&1; then
  COMPOSE=(docker-compose -f "${ROOT_DIR}/docker-compose.yml")
else
  echo "docker compose is required to run the end-to-end test" >&2
  exit 1
fi

cleanup() {
  local code=$?
  # Collect the container logs before the stack is removed, they are the only
  # diagnostic information when something goes wrong.
  mkdir -p "${LOG_DIR}"
  "${COMPOSE[@]}" logs --no-color --timestamps > "${LOG_DIR}/compose.log" 2>&1 || true
  "${COMPOSE[@]}" ps -a > "${LOG_DIR}/compose-ps.log" 2>&1 || true

  # The Trino cluster is not part of the compose stack, it is removed here.
  docker rm -f e2e-trino > /dev/null 2>&1 || true

  if [ "${KEEP_STACK}" != "1" ]; then
    echo "==> tearing the stack down"
    # The volumes hold the data of the stack, they are kept. Use
    # `docker compose down --volumes` when you want a fresh start, for example
    # after you changed a password in .env.
    "${COMPOSE[@]}" down --remove-orphans > /dev/null 2>&1 || true
  else
    echo "==> keeping the stack up (KEEP_STACK=1)"
  fi
  exit "${code}"
}
trap cleanup EXIT

failures=()

run_step() {
  local name="$1"
  shift
  echo
  echo "================================================================"
  echo "==> ${name}"
  echo "================================================================"
  if "$@"; then
    echo "--- [PASS] ${name}"
  else
    echo "--- [FAIL] ${name}"
    failures+=("${name}")
  fi
}

pull_image() {
  # pull_image <image>
  # The clients of the test run in containers, so their images are pulled
  # before the suites start. A pull that fails halfway leaves the run without
  # the image, and the registry hiccups are common, so the pull is retried like
  # the download of the jars.
  local image="$1"
  local attempt
  mkdir -p "${LOG_DIR}"
  local log
  log="${LOG_DIR}/pull-$(echo "${image}" | tr '/:' '__').log"
  echo "    pulling ${image}"
  for attempt in 1 2 3; do
    if docker pull "${image}" > "${log}" 2>&1; then
      echo "    ${image} is there"
      return 0
    fi
    if [ "${attempt}" = "3" ]; then
      echo "the image ${image} could not be pulled" >&2
      tail -n 20 "${log}" >&2 || true
      return 1
    fi
    echo "    the pull of ${image} failed, retrying (${attempt}/3)"
    sleep 10
  done
}

download_jar() {
  # download_jar <group/path> <artifact> <version> <target file>
  local path="$1" artifact="$2" version="$3" target="$4"
  if [ -s "${target}" ]; then
    return 0
  fi
  mkdir -p "$(dirname "${target}")"

  # The download goes into a temporary file that is renamed when it is
  # complete. A jar that was cut in half by an interrupted run would be taken
  # for a complete one otherwise, and the cache of the CI would keep it.
  local file="${artifact}-${version}.jar"
  local tmp="${target}.part.$$"
  local mirror attempt
  for mirror in "${maven_mirrors[@]}"; do
    for attempt in 1 2 3; do
      echo "    downloading ${file} from ${mirror} (attempt ${attempt})"
      # Maven Central answers with 429 when it rate limits the runner
      if curl -fsSL --retry 2 --retry-delay 5 --retry-all-errors \
        -o "${tmp}" "${mirror}/${path}/${artifact}/${version}/${file}"; then
        mv "${tmp}" "${target}"
        return 0
      fi
      rm -f "${tmp}"
      sleep $((attempt * 10))
    done
  done

  echo "ERROR: ${file} could not be downloaded" >&2
  return 1
}

fetch_jars() {
  # fetch_jars <jar dir>
  # The jars of the clients are ~200 MB, they are downloaded in parallel and
  # while the stack starts, so that they are there when the Flink and the
  # Spark suite run.
  local jar_dir="$1"
  local -a pids=()
  local rc=0

  if [ "${SKIP_FLINK}" != "1" ]; then
    download_jar "org/apache/iceberg" "iceberg-flink-runtime-${ICEBERG_FLINK_VERSION}" \
      "${ICEBERG_VERSION}" \
      "${jar_dir}/iceberg-flink-runtime-${ICEBERG_FLINK_VERSION}-${ICEBERG_VERSION}.jar" &
    pids+=("$!")
    download_jar "org/apache/hadoop" "hadoop-client-api" \
      "${HADOOP_VERSION}" "${jar_dir}/hadoop-client-api-${HADOOP_VERSION}.jar" &
    pids+=("$!")
    download_jar "org/apache/hadoop" "hadoop-client-runtime" \
      "${HADOOP_VERSION}" "${jar_dir}/hadoop-client-runtime-${HADOOP_VERSION}.jar" &
    pids+=("$!")
  fi

  if [ "${SKIP_SPARK}" != "1" ]; then
    download_jar "org/apache/iceberg" "iceberg-spark-runtime-${ICEBERG_SPARK_SCALA}" \
      "${ICEBERG_VERSION}" \
      "${jar_dir}/iceberg-spark-runtime-${ICEBERG_SPARK_SCALA}-${ICEBERG_VERSION}.jar" &
    pids+=("$!")
  fi

  if [ "${#pids[@]}" -gt 0 ]; then
    # the AWS SDK is in the bundle, the Flink and the Spark runtime need it
    download_jar "org/apache/iceberg" "iceberg-aws-bundle" \
      "${ICEBERG_VERSION}" "${jar_dir}/iceberg-aws-bundle-${ICEBERG_VERSION}.jar" &
    pids+=("$!")
  fi

  for pid in "${pids[@]}"; do
    wait "${pid}" || rc=1
  done
  return "${rc}"
}

# --------------------------------------------------------------------------------------
# test suites
# --------------------------------------------------------------------------------------

fetch_duckdb_extensions() {
  # fetch_duckdb_extensions <dir>
  # The image of the DuckDB client holds the binary of the CLI only, the
  # Iceberg extension of DuckDB (and the Avro extension it needs) is
  # downloaded. The extensions are fetched while the stack starts, so that the
  # suite does not wait for them.
  local dir="$1"
  mkdir -p "${dir}" || return 1

  # The client runs as the user of the run, so that the cache of the run stays
  # readable and writable without root.
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "${dir}:/tmp/.duckdb" --entrypoint /duckdb "${DUCKDB_IMAGE}" \
    -c "INSTALL avro; INSTALL iceberg; INSTALL httpfs;" > /dev/null 2>&1
}

duckdb_run() {
  # duckdb_run <jar dir> <sql file> [extra sed expression]
  # Runs a SQL script in the DuckDB client and prints its output.
  #
  # The client is the official image: it holds the binary of the CLI and no
  # shell, so the entrypoint of the binary is set and the script is the init
  # file of the CLI. The prelude with the extensions and with the two catalogs
  # is prepended to the script.
  local jar_dir="$1" sql_file="$2" extra="${3:-}"

  local ext_dir="${jar_dir}/duckdb-extensions"
  local render_dir="${jar_dir}/duckdb"
  mkdir -p "${render_dir}" || return 1

  local sed_args=(
    -e "s|\${REST_URI}|${CONTAINER_REST_URI}|g"
    -e "s|\${FOO_S3_HOST}|${CONTAINER_FOO_S3_HOST}|g"
    -e "s|\${BAR_S3_HOST}|${CONTAINER_BAR_S3_HOST}|g"
    -e "s|\${S3_ACCESS_KEY_ID}|${S3_ACCESS_KEY_ID}|g"
    -e "s|\${S3_SECRET_ACCESS_KEY}|${S3_SECRET_ACCESS_KEY}|g"
  )
  if [ -n "${extra}" ]; then
    sed_args+=(-e "${extra}")
  fi

  local rendered="${render_dir}/$(basename "${sql_file}")"
  {
    cat "${ROOT_DIR}/e2e/duckdb/duckdb_prelude.sql"
    cat "${sql_file}"
  } | sed "${sed_args[@]}" > "${rendered}" || return 1

  local output rc
  output="$(docker run --rm --network iceberg_net \
    --user "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -v "${ext_dir}:/tmp/.duckdb" \
    -v "${rendered}:/tmp/e2e.sql:ro" \
    --entrypoint /duckdb "${DUCKDB_IMAGE}" \
    -init /tmp/e2e.sql -c "SELECT 'E2E_DUCKDB_DONE';" 2>&1)"
  rc=$?
  echo "${output}"

  # the output of the client is the detail behind a failed statement
  mkdir -p "${LOG_DIR}"
  echo "${output}" >> "${LOG_DIR}/duckdb-client.log" 2>&1 || true
  return "${rc}"
}

duckdb_test() {
  # duckdb_test <jar dir>
  # The suite has two runs: the first one writes the data into the two
  # catalogs and reports the id of the snapshot of a table, the second one
  # reads the table at that snapshot (the time travel).
  local jar_dir="$1"
  local sql_dir="${ROOT_DIR}/e2e/duckdb"

  local output rc
  output="$(duckdb_run "${jar_dir}" "${sql_dir}/duckdb_e2e.sql")"
  rc=$?
  echo "${output}"
  if [ "${rc}" != "0" ]; then
    echo "the DuckDB client failed" >&2
    return 1
  fi

  local expected
  for expected in "E2E_DUCKDB_CATALOGS=2" "E2E_DUCKDB_JOIN_ROWS=1" "foo-1" "bar-1" \
                  "E2E_DUCKDB_PARTITION_ROWS=2" "book_2" \
                  "E2E_DUCKDB_SNAPSHOTS=2" "E2E_DUCKDB_LEAKED_TABLES=0"; do
    if ! grep -q "${expected}" <<< "${output}"; then
      echo "the DuckDB result does not contain '${expected}'" >&2
      return 1
    fi
  done

  # the id of the snapshot the table had before the update
  local snapshot_id
  snapshot_id="$(sed -n 's/^E2E_DUCKDB_SNAPSHOT=//p' <<< "${output}")"
  if [ -z "${snapshot_id}" ]; then
    echo "the DuckDB run did not report the snapshot of the table" >&2
    return 1
  fi

  # the second run reads the table at that snapshot
  output="$(duckdb_run "${jar_dir}" "${sql_dir}/duckdb_timetravel.sql" \
            "s|\${SNAPSHOT_ID}|${snapshot_id}|g")"
  rc=$?
  echo "${output}"
  if [ "${rc}" != "0" ]; then
    echo "the DuckDB client failed" >&2
    return 1
  fi

  for expected in "E2E_DUCKDB_TIMETRAVEL_ROWS=3" "book_1" "E2E_DUCKDB_CURRENT_ROWS=1"; do
    if ! grep -q "${expected}" <<< "${output}"; then
      echo "the DuckDB result does not contain '${expected}'" >&2
      return 1
    fi
  done

  # The table of the version 4: the property suite upgraded it with the commit
  # endpoint, the create path of the server would have refused it. The
  # extension of DuckDB stops at the version 3, the run has to fail.
  if [ "${SKIP_PROPERTIES}" != "1" ]; then
    output="$(duckdb_run "${jar_dir}" "${sql_dir}/duckdb_v4.sql")"
    rc=$?
    echo "${output}"
    if [ "${rc}" = "0" ]; then
      echo "the DuckDB client read the table of the version 4" >&2
      return 1
    fi
    if ! grep -q "format-version 4 is not supported" <<< "${output}"; then
      echo "the DuckDB client did not refuse the table of the version 4" >&2
      return 1
    fi
    echo "  ok   - the DuckDB client refuses the table of the version 4"
  fi

  # The table in avro: the Spark client wrote it, the extension of DuckDB reads
  # parquet and nothing else. The run has to fail.
  if [ "${SKIP_SPARK}" != "1" ]; then
    output="$(duckdb_run "${jar_dir}" "${sql_dir}/duckdb_avro.sql")"
    rc=$?
    echo "${output}"
    if [ "${rc}" = "0" ]; then
      echo "the DuckDB client read the table in avro" >&2
      return 1
    fi
    if ! grep -q "only supports 'parquet'" <<< "${output}"; then
      echo "the DuckDB client did not refuse the table in avro" >&2
      return 1
    fi
    echo "  ok   - the DuckDB client refuses the table in avro"
  fi

  # The codec of the file the Spark client wrote: the footer of the parquet
  # file names the compression of its column chunks.
  if [ "${SKIP_SPARK}" != "1" ]; then
    output="$(duckdb_run "${jar_dir}" "${sql_dir}/duckdb_codec.sql")"
    rc=$?
    echo "${output}"
    if [ "${rc}" != "0" ]; then
      echo "the DuckDB client failed" >&2
      return 1
    fi
    if ! grep -q "E2E_DUCKDB_CODEC=GZIP" <<< "${output}"; then
      echo "the DuckDB client did not read the gzip codec of the file" >&2
      return 1
    fi
  fi
}

spark_test() {
  local jar_dir="$1"
  local jar="${jar_dir}/iceberg-spark-runtime-${ICEBERG_SPARK_SCALA}-${ICEBERG_VERSION}.jar"
  local aws_jar="${jar_dir}/iceberg-aws-bundle-${ICEBERG_VERSION}.jar"
  download_jar "org/apache/iceberg" "iceberg-spark-runtime-${ICEBERG_SPARK_SCALA}" \
    "${ICEBERG_VERSION}" "${jar}" || return 1
  # the Spark runtime has no AWS SDK, the bundle brings it
  download_jar "org/apache/iceberg" "iceberg-aws-bundle" \
    "${ICEBERG_VERSION}" "${aws_jar}" || return 1

  mkdir -p "${LOG_DIR}"
  if command -v spark-submit > /dev/null 2>&1; then
    spark-submit \
      --master "local[2]" \
      --conf spark.sql.extensions=org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions \
      --jars "${jar},${aws_jar}" \
      e2e/spark/spark_e2e.py 2>&1 | tee "${LOG_DIR}/spark.log"
    return "${PIPESTATUS[0]}"
  fi

  # No local Spark: the job runs in the Spark image instead. It is on the compose
  # network, so it reaches the server and the object stores by their service names.
  echo "    spark-submit not found, running the job in the ${SPARK_IMAGE} image"
  docker run --rm --network iceberg_net \
    -v "${jar}:/opt/spark/jars/iceberg-spark-runtime.jar:ro" \
    -v "${aws_jar}:/opt/spark/jars/iceberg-aws-bundle.jar:ro" \
    -v "${ROOT_DIR}/e2e/spark/spark_e2e.py:/opt/spark/work-dir/spark_e2e.py:ro" \
    -e REST_URI="${CONTAINER_REST_URI}" \
    -e FOO_S3_ENDPOINT="http://foo-silo:9000" \
    -e BAR_S3_ENDPOINT="http://bar-silo:9000" \
    -e S3_ACCESS_KEY_ID="${S3_ACCESS_KEY_ID}" \
    -e S3_SECRET_ACCESS_KEY="${S3_SECRET_ACCESS_KEY}" \
    "${SPARK_IMAGE}" \
    /opt/spark/bin/spark-submit \
    --master "local[2]" \
    --conf spark.sql.extensions=org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions \
    --jars /opt/spark/jars/iceberg-spark-runtime.jar,/opt/spark/jars/iceberg-aws-bundle.jar \
    /opt/spark/work-dir/spark_e2e.py 2>&1 | tee "${LOG_DIR}/spark.log"
  return "${PIPESTATUS[0]}"
}

# flink_sql <jar_dir> <sql file> <expected output>...
# Runs a Flink SQL script against a standalone session cluster (jobmanager +
# taskmanager). The jobs run to completion in the cluster and commit their data,
# an embedded mini cluster would be torn down before that. The script holds
# ${...} placeholders for the credentials, they are replaced in a copy.
flink_sql() {
  local jar_dir="$1" sql_file="$2"
  shift 2

  # the versioned names the jars are cached under and the cluster mounts
  local flink_rt="${jar_dir}/iceberg-flink-runtime-${ICEBERG_FLINK_VERSION}-${ICEBERG_VERSION}.jar"
  local aws_bundle="${jar_dir}/iceberg-aws-bundle-${ICEBERG_VERSION}.jar"
  local hadoop_api="${jar_dir}/hadoop-client-api-${HADOOP_VERSION}.jar"
  local hadoop_rt="${jar_dir}/hadoop-client-runtime-${HADOOP_VERSION}.jar"

  download_jar "org/apache/iceberg" "iceberg-flink-runtime-${ICEBERG_FLINK_VERSION}" \
    "${ICEBERG_VERSION}" "${flink_rt}" || return 1
  download_jar "org/apache/iceberg" "iceberg-aws-bundle" \
    "${ICEBERG_VERSION}" "${aws_bundle}" || return 1
  download_jar "org/apache/hadoop" "hadoop-client-api" \
    "${HADOOP_VERSION}" "${hadoop_api}" || return 1
  download_jar "org/apache/hadoop" "hadoop-client-runtime" \
    "${HADOOP_VERSION}" "${hadoop_rt}" || return 1

  local rendered="${jar_dir}/$(basename "${sql_file}")"
  sed -e "s|\${S3_ACCESS_KEY_ID}|${S3_ACCESS_KEY_ID}|g" \
      -e "s|\${S3_SECRET_ACCESS_KEY}|${S3_SECRET_ACCESS_KEY}|g" \
      "${sql_file}" > "${rendered}" || return 1

  local compose=(docker compose -f "${ROOT_DIR}/e2e/flink/docker-compose.yml")

  echo "    starting the Flink standalone cluster"
  "${compose[@]}" up -d > /dev/null || return 1

  local ready=0
  for _ in $(seq 1 60); do
    if docker run --rm --network iceberg_net --entrypoint /bin/bash "${FLINK_IMAGE}" -c \
      "curl -sf http://jobmanager:8081/overview" > /dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 2
  done
  if [ "${ready}" != "1" ]; then
    echo "the Flink jobmanager did not become ready" >&2
    "${compose[@]}" logs --no-color --tail 80 jobmanager >&2 || true
    "${compose[@]}" down > /dev/null 2>&1 || true
    return 1
  fi

  local output rc
  output="$(docker run --rm --network iceberg_net \
    -v "${rendered}:/tmp/e2e.sql:ro" \
    -v "${flink_rt}:/opt/flink/lib/iceberg-flink-runtime.jar:ro" \
    -v "${aws_bundle}:/opt/flink/lib/iceberg-aws-bundle.jar:ro" \
    -v "${hadoop_api}:/opt/flink/lib/hadoop-client-api.jar:ro" \
    -v "${hadoop_rt}:/opt/flink/lib/hadoop-client-runtime.jar:ro" \
    -e "FLINK_PROPERTIES=rest.address: jobmanager
rest.port: 8081
sql-client.execution.result-mode: tableau
table.dml-sync: true" \
    "${FLINK_IMAGE}" /opt/flink/bin/sql-client.sh -f /tmp/e2e.sql 2>&1)"
  rc=$?
  echo "${output}"

  # the logs of the SQL client and of the jobmanager and taskmanager go into the
  # artifact of the workflow, they are the detail behind a failed statement
  mkdir -p "${LOG_DIR}"
  echo "${output}" > "${LOG_DIR}/flink-sql-client.log" 2>&1 || true
  "${compose[@]}" logs --no-color --timestamps > "${LOG_DIR}/flink-cluster.log" 2>&1 || true

  "${compose[@]}" down > /dev/null 2>&1 || true

  if [ "${rc}" != "0" ]; then
    echo "the Flink SQL client failed" >&2
    return 1
  fi

  local expected
  for expected in "$@"; do
    if ! grep -q "${expected}" <<< "${output}"; then
      echo "the Flink result does not contain '${expected}'" >&2
      return 1
    fi
  done
}

flink_multi_catalog_test() {
  local jar_dir="$1"
  flink_sql "${jar_dir}" "${ROOT_DIR}/e2e/flink/flink_e2e.sql" \
    "E2E_JOIN_ROWS=1" "bar_data_10" || return 1

  # the tables the Flink job wrote must be visible through the REST API
  curl -sf "${REST_URI}/v1/foo/namespaces/foo/tables/foo_table" > /dev/null || {
    echo "the table written by Flink is not visible in the foo catalog" >&2
    return 1
  }
  curl -sf "${REST_URI}/v1/bar/namespaces/bar/tables/bar_table" > /dev/null || {
    echo "the table written by Flink is not visible in the bar catalog" >&2
    return 1
  }
}

# trino_test <jar_dir> <sql file> <expected output>...
# Runs a SQL script against a single node Trino cluster of the official image.
# The cluster is on the compose network, so it reaches the server and the
# object stores by their service names. No host port is published, so it does
# not collide with the other stacks of the machine.
#
# The properties of the two catalogs hold the placeholders of the endpoints and
# of the credentials, they are replaced in a copy.
trino_test() {
  local jar_dir="$1" sql_file="$2"
  shift 2

  local catalog_dir="${jar_dir}/trino-catalog"
  mkdir -p "${catalog_dir}" || return 1

  local catalog
  for catalog in foo bar; do
    sed -e "s|\${REST_URI}|${CONTAINER_REST_URI}|g" \
        -e "s|\${FOO_S3_ENDPOINT}|${CONTAINER_FOO_S3_ENDPOINT}|g" \
        -e "s|\${BAR_S3_ENDPOINT}|${CONTAINER_BAR_S3_ENDPOINT}|g" \
        -e "s|\${S3_ACCESS_KEY_ID}|${S3_ACCESS_KEY_ID}|g" \
        -e "s|\${S3_SECRET_ACCESS_KEY}|${S3_SECRET_ACCESS_KEY}|g" \
        "${ROOT_DIR}/e2e/trino/catalog/${catalog}.properties" \
        > "${catalog_dir}/${catalog}.properties" || return 1
  done

  echo "    starting the Trino cluster"
  docker rm -f e2e-trino > /dev/null 2>&1 || true
  docker run -d --name e2e-trino --network iceberg_net \
    -v "${catalog_dir}:/etc/trino/catalog:ro" \
    -v "${sql_file}:/tmp/e2e.sql:ro" \
    "${TRINO_IMAGE}" > /dev/null || return 1

  # The image does not have to be installed, the CLI of the cluster is used to
  # wait for it. The catalogs are loaded with it, so the query below fails
  # until they are there.
  local ready=0 catalogs
  for _ in $(seq 1 60); do
    catalogs="$(docker exec e2e-trino /usr/bin/trino \
      --server http://localhost:8080 --execute "SHOW CATALOGS" 2>/dev/null)"
    if grep -q '"foo"' <<< "${catalogs}" && grep -q '"bar"' <<< "${catalogs}"; then
      ready=1
      break
    fi
    sleep 2
  done
  if [ "${ready}" != "1" ]; then
    echo "the Trino cluster did not become ready" >&2
    docker logs --no-color --tail 80 e2e-trino >&2 || true
    docker rm -f e2e-trino > /dev/null 2>&1 || true
    return 1
  fi
  echo "    the catalogs of the cluster: ${catalogs}"

  local output rc
  # ALIGNED prints the rows as a table, the CLI prints them as CSV in the batch
  # mode. It is the counterpart of the tableau mode of the Flink SQL client.
  output="$(docker exec e2e-trino /usr/bin/trino \
    --server http://localhost:8080 --output-format ALIGNED --file /tmp/e2e.sql 2>&1)"
  rc=$?
  echo "${output}"

  # the logs of the cluster are the detail behind a failed statement
  mkdir -p "${LOG_DIR}"
  echo "${output}" > "${LOG_DIR}/trino-client.log" 2>&1 || true
  docker logs --no-color --timestamps > "${LOG_DIR}/trino-cluster.log" 2>&1 || true

  docker rm -f e2e-trino > /dev/null 2>&1 || true

  if [ "${rc}" != "0" ]; then
    echo "the Trino client failed" >&2
    return 1
  fi

  local expected
  for expected in "$@"; do
    if ! grep -q "${expected}" <<< "${output}"; then
      echo "the Trino result does not contain '${expected}'" >&2
      return 1
    fi
  done
}

object_store_test() {
  mc_ls() {
    # mc_ls <alias> <host>
    docker run --rm --network iceberg_net \
      -e "MC_HOST_$1=http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@$2:9000" \
      "${MC_IMAGE}" ls --recursive "$1/warehouse" 2>/dev/null || true
  }

  local foo_objects bar_objects
  foo_objects="$(mc_ls foo foo-silo)"
  bar_objects="$(mc_ls bar bar-silo)"

  # The REST test writes e2e_table_foo into the foo catalog and e2e_table_bar into
  # the bar one, the data of a catalog must not show up in the other object store.
  if ! grep -q "e2e_table_foo" <<< "${foo_objects}"; then
    echo "the data of the foo catalog is missing in foo-silo" >&2
    return 1
  fi
  if ! grep -q "e2e_table_bar" <<< "${bar_objects}"; then
    echo "the data of the bar catalog is missing in bar-silo" >&2
    return 1
  fi
  if grep -q "e2e_table_bar" <<< "${foo_objects}"; then
    echo "the data of the bar catalog leaked into foo-silo" >&2
    return 1
  fi
  if grep -q "e2e_table_foo" <<< "${bar_objects}"; then
    echo "the data of the foo catalog leaked into bar-silo" >&2
    return 1
  fi

  # The DuckDB suite writes into the namespace ddb_foo of the foo catalog and
  # into ddb_bar of the bar one, the namespaces must not cross the silos.
  if [ "${SKIP_DUCKDB}" != "1" ]; then
    if ! grep -q "ddb_foo" <<< "${foo_objects}"; then
      echo "the data of the DuckDB suite is missing in foo-silo" >&2
      return 1
    fi
    if ! grep -q "ddb_bar" <<< "${bar_objects}"; then
      echo "the data of the DuckDB suite is missing in bar-silo" >&2
      return 1
    fi
    if grep -q "ddb_bar" <<< "${foo_objects}"; then
      echo "the data of the bar catalog leaked into foo-silo" >&2
      return 1
    fi
    if grep -q "ddb_foo" <<< "${bar_objects}"; then
      echo "the data of the foo catalog leaked into bar-silo" >&2
      return 1
    fi
  fi

  # The Spark suite writes a table in avro and a table with the gzip codec: the
  # format and the codec of a table are the properties of it, the client
  # decides them and the object store holds what the client wrote.
  if [ "${SKIP_SPARK}" != "1" ]; then
    if ! grep -q "spark_avro_table/data/.*\.avro" <<< "${foo_objects}"; then
      echo "the avro file of the Spark suite is missing in foo-silo" >&2
      return 1
    fi
    if ! grep -q "spark_gzip_table/data/.*\.parquet" <<< "${foo_objects}"; then
      echo "the parquet file of the Spark suite is missing in foo-silo" >&2
      return 1
    fi
    if grep -q "spark_props" <<< "${bar_objects}"; then
      echo "the data of the foo catalog leaked into bar-silo" >&2
      return 1
    fi
  fi

  echo "  ok   - every catalog wrote into its own object store"
}

# --------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------

echo "==> creating the iceberg_net network"
docker network inspect iceberg_net > /dev/null 2>&1 ||
  docker network create --subnet 172.222.0.0/16 --gateway 172.222.0.1 iceberg_net

# the jars are cached, a run does not download them again
jar_dir="${JAR_CACHE:-${ROOT_DIR}/e2e/.cache}"
mkdir -p "${jar_dir}"

# The jars of the clients are needed by the Flink and the Spark suite only, they
# are fetched in the background while the images are pulled and the stack
# starts. The download of a jar that is missing is retried by the suite that
# needs it. A background job must not run the cleanup of the stack when it ends.
echo "==> fetching the jars of the clients"
( trap - EXIT; fetch_jars "${jar_dir}" ) &
jar_pid=$!

echo "==> pulling the images"
for attempt in 1 2 3; do
  if "${COMPOSE[@]}" pull --quiet; then
    break
  fi
  if [ "${attempt}" = "3" ]; then
    echo "the images could not be pulled" >&2
    exit 1
  fi
  echo "    the pull failed, retrying (${attempt}/3)"
  sleep 10
done

# The clients run in containers, their images are not part of the compose stack.
# They are pulled here, with a retry, so that a hiccup of the registry does not
# fail a suite in the middle of the run. The images are big, they are pulled in
# parallel.
echo "==> pulling the images of the clients"
pull_pids=()
if [ "${SKIP_FLINK}" != "1" ]; then
  ( trap - EXIT; pull_image "${FLINK_IMAGE}" ) &
  pull_pids+=("$!")
fi
if [ "${SKIP_TRINO}" != "1" ] && [ "${SKIP_FLINK}" != "1" ]; then
  ( trap - EXIT; pull_image "${TRINO_IMAGE}" ) &
  pull_pids+=("$!")
fi
if [ "${SKIP_DUCKDB}" != "1" ]; then
  ( trap - EXIT; pull_image "${DUCKDB_IMAGE}" ) &
  pull_pids+=("$!")
fi
# the Spark image is only used when there is no local spark-submit
if [ "${SKIP_SPARK}" != "1" ] && ! command -v spark-submit > /dev/null 2>&1; then
  ( trap - EXIT; pull_image "${SPARK_IMAGE}" ) &
  pull_pids+=("$!")
fi

pull_failed=0
for pid in "${pull_pids[@]}"; do
  wait "${pid}" || pull_failed=1
done
if [ "${pull_failed}" != "0" ]; then
  echo "the images of the clients could not be pulled" >&2
  exit 1
fi

# The image of the DuckDB client holds the binary of the CLI only, its
# extensions are downloaded into the cache of the run. They are fetched while
# the stack starts, so that the suite does not wait for them.
ext_pid=""
if [ "${SKIP_DUCKDB}" != "1" ]; then
  echo "==> fetching the extensions of the DuckDB client"
  ( trap - EXIT; fetch_duckdb_extensions "${jar_dir}/duckdb-extensions" ) &
  ext_pid=$!
fi

echo "==> starting the stack"
if ! "${COMPOSE[@]}" up -d --remove-orphans; then
  echo "the stack did not start" >&2
  exit 1
fi

echo "==> waiting for the Iceberg REST server"
ready=0
for _ in $(seq 1 120); do
  if curl -sf "${REST_URI}/v1/config?warehouse=foo" > /dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
if [ "${ready}" != "1" ]; then
  echo "the Iceberg REST server did not become ready" >&2
  "${COMPOSE[@]}" logs --no-color --tail 200 gravitino-iceberg-rest >&2 || true
  exit 1
fi

# the jars have been fetched while the stack started, they are waited for here
if ! wait "${jar_pid}"; then
  echo "    a jar could not be fetched, the suites download it again"
fi

# the extensions of the DuckDB client have been fetched as well
if [ -n "${ext_pid}" ] && ! wait "${ext_pid}"; then
  echo "    the extensions of the DuckDB client could not be fetched, the suite fetches them again"
fi

# Remove what an interrupted run left behind, so that every run starts with the
# same state and the results of the suites are comparable.
echo "==> cleaning up the tables of a previous run"
python3 e2e/cleanup.py || true

run_step "REST end-to-end checks" python3 e2e/rest_e2e.py

# The conformance suite walks the REST surface the server advertises in
# GET /v1/config. It needs no data, so it runs right after the REST checks.
run_step "REST conformance checks" python3 e2e/conformance_e2e.py

# The concurrency suite covers the writers that work on the same table at the
# same time. It needs no data either, it runs right after the conformance
# checks.
run_step "concurrent write checks" python3 e2e/concurrency_e2e.py

# The Flink test runs first: the Spark sample joins the tables that the Flink job
# created, so the Spark test can run the join of the sample over them.
if [ "${SKIP_FLINK}" = "1" ]; then
  echo "==> skipping the Flink end-to-end test (SKIP_FLINK=1)"
else
  run_step "Flink multi catalog end-to-end test" flink_multi_catalog_test "${jar_dir}"
fi

# The Iceberg feature test runs after the Flink test: the snapshots and the time
# travel need a table that carries data, only a table that was written to has
# snapshots.
if [ "${SKIP_ICEBERG}" = "1" ]; then
  echo "==> skipping the Iceberg end-to-end test (SKIP_ICEBERG=1)"
else
  run_step "Iceberg feature end-to-end test" python3 e2e/iceberg_e2e.py
fi

# The Trino test runs after the Flink test: it joins the tables the Flink job
# wrote. Without the Flink test the tables are not there, so the Trino test is
# skipped with it.
if [ "${SKIP_TRINO}" = "1" ]; then
  echo "==> skipping the Trino end-to-end test (SKIP_TRINO=1)"
elif [ "${SKIP_FLINK}" = "1" ]; then
  echo "==> skipping the Trino end-to-end test (the Flink test was skipped)"
else
  run_step "Trino multi catalog end-to-end test" trino_test "${jar_dir}" \
    "${ROOT_DIR}/e2e/trino/trino_e2e.sql" \
    "E2E_TRINO_JOIN_ROWS=1" "bar_data_10" "data1" \
    "E2E_TRINO_LEAKED_TABLES=0" \
    "E2E_TRINO_PARTITION_ROWS=2" "book_2" \
    "E2E_TRINO_WRITE_ROWS=3" "music_3"
fi

# The Spark test runs after the Trino test: the Trino test joins the tables the
# Flink job wrote, the Spark test drops them at the end of its run. It writes a
# table of the version 3, a table in avro and a table with the gzip codec, the
# property suite and the DuckDB suite read them.
if [ "${SKIP_SPARK}" = "1" ]; then
  echo "==> skipping the Spark end-to-end test (SKIP_SPARK=1)"
else
  run_step "Spark end-to-end test" spark_test "${jar_dir}"
fi

# The property suite checks the version of a table, its file format and its
# compression codec: the server checks the version on the create path and does
# not check it on the commit path, it stores the format and the codec as they
# are. It runs after the Spark suite, it checks the tables the Spark client
# wrote, and it leaves a table of the version 4 behind for the DuckDB suite.
if [ "${SKIP_PROPERTIES}" = "1" ]; then
  echo "==> skipping the property end-to-end test (SKIP_PROPERTIES=1)"
else
  run_step "table property end-to-end test" python3 e2e/properties_e2e.py
fi

# The DuckDB test writes its own data into the two catalogs and joins them, it
# does not need the tables of the other suites for that. It is the lightest of
# the clients: a single binary, no cluster. It reads the tables of the other
# suites as well: the table of the version 4 and the table in avro it refuses,
# the file with the gzip codec it reads.
if [ "${SKIP_DUCKDB}" = "1" ]; then
  echo "==> skipping the DuckDB end-to-end test (SKIP_DUCKDB=1)"
else
  run_step "DuckDB multi catalog end-to-end test" duckdb_test "${jar_dir}"
fi

run_step "object store isolation" object_store_test

echo
echo "================================================================"
if [ "${#failures[@]}" -gt 0 ]; then
  echo "FAILED: ${#failures[@]} test suite(s) failed:"
  for failure in "${failures[@]}"; do
    echo "  - ${failure}"
  done
  exit 1
fi
echo "PASSED: all end-to-end tests succeeded"
