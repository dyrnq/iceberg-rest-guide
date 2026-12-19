#!/usr/bin/env bash
#
# Entrypoint of the Gravitino Iceberg REST server container.
#
# The image ships `iceberg-aws` (but not the AWS SDK) and no JDBC driver, so two
# jars have to be present in `libs` before the server starts:
#
#   * iceberg-aws-bundle-<iceberg version>.jar -> org.apache.iceberg.aws.s3.S3FileIO + AWS SDK
#   * postgresql-<version>.jar                 -> org.postgresql.Driver
#
# The Iceberg version is derived from the iceberg-aws jar that ships in the image.
# Downloads are idempotent (wget --continue), so a container restart does not
# re-download anything that is already there.
#
# The configuration file is mounted from the repository and holds ${...} placeholders
# for the credentials, they are replaced with the values of the environment here.

set -u

gravitino_home="/root/gravitino-iceberg-rest-server"
libs_dir="${gravitino_home}/libs"
conf_src="${gravitino_home}/conf"
conf_dir="/tmp/gravitino-conf"

# Fallback used when the Iceberg version cannot be detected from the image.
default_iceberg_version="${ICEBERG_VERSION:-1.9.2}"
postgresql_version="${POSTGRESQL_VERSION:-42.7.4}"

# Mirrors, tried in order; the first one that works wins.
maven_mirrors=(
  "https://maven.aliyun.com/repository/public"
  "https://repo.maven.apache.org/maven2"
)

download() {
  # download <group/path> <artifact> <version>
  local path="$1" artifact="$2" version="$3"
  local target="${artifact}-${version}.jar"
  local mirror

  for mirror in "${maven_mirrors[@]}"; do
    echo "==> fetching ${mirror}/${path}/${artifact}/${version}/${target}"
    if wget --continue --tries=3 --timeout=30 "${mirror}/${path}/${artifact}/${version}/${target}"; then
      echo "==> ${target} is ready"
      return 0
    fi
    echo "==> mirror ${mirror} failed, trying the next one" >&2
    rm -f "${target}"
  done

  echo "ERROR: failed to download ${target} from all mirrors" >&2
  return 1
}

if [ -d "${libs_dir}" ]; then
  pushd "${libs_dir}" || exit 1

  iceberg_ver="$(find . -maxdepth 1 -type f -name 'iceberg-aws*.jar' 2>/dev/null |
    head -n 1 | sed 's|.*/||' | grep -oP '\d+(\.\d+)+' || true)"
  if [ -z "${iceberg_ver}" ]; then
    echo "==> could not detect the Iceberg version in ${libs_dir}, falling back to ${default_iceberg_version}"
    iceberg_ver="${default_iceberg_version}"
  fi
  echo "iceberg_ver=${iceberg_ver}"

  download "org/apache/iceberg" "iceberg-aws-bundle" "${iceberg_ver}" || exit 1
  download "org/postgresql" "postgresql" "${postgresql_version}" || exit 1

  popd || exit 1
fi

# Escape the characters that are special in a sed replacement.
escape_sed() {
  printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'
}

# The configuration file is mounted from the repository, it must not be modified
# there, so it is copied and the placeholders are replaced in the copy.
conf_args=()
if [ -d "${conf_src}" ]; then
  mkdir -p "${conf_dir}"
  cp -f "${conf_src}"/* "${conf_dir}/" 2> /dev/null || true

  conf_file="${conf_dir}/gravitino-iceberg-rest-server.conf"
  if [ -f "${conf_file}" ]; then
    for name in S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB; do
      value="${!name:-}"
      if [ -z "${value}" ]; then
        if grep -q "\${${name}}" "${conf_file}"; then
          echo "ERROR: ${name} is not set, the Iceberg REST server cannot be configured" >&2
          exit 1
        fi
        continue
      fi
      sed -i -e "s|\${${name}}|$(escape_sed "${value}")|g" "${conf_file}"
    done
    echo "==> the credentials of the configuration file are set"
  fi
  conf_args=(--config "${conf_dir}")
fi

exec ${gravitino_home}/bin/gravitino-iceberg-rest-server.sh ${conf_args[@]+"${conf_args[@]}"} run
