#!/usr/bin/env bash
# Build the Atrium image from this checkout (ADR-005 ① ⑤ · RUNBOOK §6.20). Never pushes anywhere.
#
#   build-image.sh [--platform host|amd64|arm64|both] [--save DIR] [--allow-dirty] [--dry-run]
#
# Tag: atrium:<version>-<short commit> — the version from pyproject.toml, the commit from git HEAD,
# which also goes into the image for the console's build line. The build context is `git archive`
# of the build inputs, so only files git tracks reach the wheel and the image — never an untracked
# or ignored file lying under atrium/. --platform picks linux/amd64, linux/arm64 or both (default:
# the Docker host's own). --save DIR also writes one `docker save` tarball per architecture
# (atrium-<version>-<short commit>-<arch>.tar) for a host that cannot reach a registry:
# `docker load -i <tar>` there gives the same tag. `both` needs --save: one local tag holds one
# architecture, so each build is saved before the next replaces it. Uncommitted changes to tracked
# build inputs are refused; --allow-dirty builds them (tracked files only, via `git stash create`)
# as <tag>-dirty with no commit in the image. --dry-run prints the commands instead of running them.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DOCKERFILE="ops/deploy/Dockerfile"
IMAGE="atrium"
INPUTS=(atrium pyproject.toml uv.lock .dockerignore .gitignore "$DOCKERFILE")
PLATFORM="host" SAVE_DIR="" ALLOW_DIRTY=0 DRY_RUN=0

usage() { sed -n '4p' "$0" >&2; exit 2; }
while [ $# -gt 0 ]; do
  case "$1" in
    --platform) [ $# -ge 2 ] || usage; PLATFORM="$2"; shift 2 ;;
    --save) [ $# -ge 2 ] || usage; SAVE_DIR="$2"; shift 2 ;;
    --allow-dirty) ALLOW_DIRTY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) usage ;;
  esac
done

run() {
  if [ "$DRY_RUN" = 1 ]; then echo "+ $*"; else "$@"; fi
}

host_arch() {
  case "$(docker version --format '{{.Server.Arch}}' 2>/dev/null || uname -m)" in
    amd64 | x86_64) echo amd64 ;;
    arm64 | aarch64) echo arm64 ;;
    *) echo "build-image: cannot tell the Docker host's architecture — pass --platform" >&2; exit 2 ;;
  esac
}

case "$PLATFORM" in
  host) ARCHES=("$(host_arch)") ;;
  amd64 | arm64) ARCHES=("$PLATFORM") ;;
  both) ARCHES=(amd64 arm64) ;;
  *) usage ;;
esac
# The classic builder (Docker without the buildx plugin) builds only the Docker host's architecture.
if [ "$DRY_RUN" != 1 ] && { [ "${#ARCHES[@]}" -gt 1 ] || [ "${ARCHES[0]}" != "$(host_arch)" ]; } \
  && ! docker buildx version >/dev/null 2>&1; then
  echo "build-image: another architecture needs BuildKit (the docker buildx plugin)" >&2
  exit 2
fi
if [ "${#ARCHES[@]}" -gt 1 ] && [ -z "$SAVE_DIR" ]; then
  echo "build-image: --platform both needs --save DIR (one local tag holds one architecture)" >&2
  exit 2
fi

# --save is relative to where the script was run, not the repository root.
case "$SAVE_DIR" in
  "" | /*) ;;
  *) SAVE_DIR="$PWD/$SAVE_DIR" ;;
esac

cd "$REPO"
VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' pyproject.toml | head -n 1)"
[ -n "$VERSION" ] || { echo "build-image: no version in pyproject.toml" >&2; exit 1; }
COMMIT="$(git rev-parse --verify HEAD)"
TAG="$VERSION-${COMMIT:0:7}"
TREE="$COMMIT"
# Only tracked files are built, so only changes to them make the tree dirty.
if [ -n "$(git status --porcelain --untracked-files=no -- "${INPUTS[@]}")" ]; then
  if [ "$ALLOW_DIRTY" != 1 ]; then
    echo "build-image: uncommitted changes in the build inputs — commit them or pass --allow-dirty" >&2
    exit 1
  fi
  TREE="$(git stash create)"  # the working tree's tracked files as a commit, without touching it
  TAG="$TAG-dirty" COMMIT=""  # the code is not that commit: the build line shows the version alone
fi
[ -z "$SAVE_DIR" ] || run mkdir -p "$SAVE_DIR"

# One image from `git archive` of the inputs — the tar is the whole build context.
build_one() {
  local arch="$1"
  local build=(docker build --platform "linux/$arch" -f "$DOCKERFILE"
    --build-arg "ATRIUM_COMMIT=$COMMIT"
    --label "org.opencontainers.image.version=$VERSION"
    --label "org.opencontainers.image.revision=$COMMIT"
    -t "$IMAGE:$TAG" -)
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ git archive --format=tar $TREE -- ${INPUTS[*]} | ${build[*]}"
  else
    git archive --format=tar "$TREE" -- "${INPUTS[@]}" | "${build[@]}"
  fi
}

for arch in "${ARCHES[@]}"; do
  echo "building $IMAGE:$TAG for linux/$arch"
  build_one "$arch"
  if [ -n "$SAVE_DIR" ]; then
    run docker save -o "$SAVE_DIR/$IMAGE-$TAG-$arch.tar" "$IMAGE:$TAG"
    echo "saved $SAVE_DIR/$IMAGE-$TAG-$arch.tar"
  fi
done
echo "built $IMAGE:$TAG"
