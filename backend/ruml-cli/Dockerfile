# OPTIONAL, EXPERIMENTAL (Issue #145): the ODOS backend plus the RUML CLI. Not used by the default build, CI or compose.yaml.
#
# The CLI wraps the third-party crate ruml-parser 0.3.0, whose copyright notice is unresolved: build the image locally and
# do not push or distribute it (Documentation/ruml-validation.md §10).
#
#   docker build -t odos-backend:ruml-base ./backend
#   docker build -f backend/ruml-cli/Dockerfile --build-arg BACKEND_IMAGE=odos-backend:ruml-base -t odos-backend-ruml:local-only ./backend
#   docker run --rm --network none -e ODOS_RUML_ENGINE_TESTS=required -v "$PWD/backend/tests:/app/backend/tests:ro" \
#       -v "$PWD/dev-fixtures:/app/dev-fixtures:ro" odos-backend-ruml:local-only python -m pytest tests/validation tests/rule_json_v3 -q
#
# Or the whole stack: docker build as above, then `docker compose -f compose.yaml -f compose.ruml.yml up --build`.

ARG BACKEND_IMAGE=odos-backend:ruml-base
# Pinned by the digest of the multi-architecture index: the same reference builds linux/arm64 and linux/amd64.
ARG RUST_TOOLCHAIN=rust:1.90-slim-bookworm@sha256:64232e656c058f4468e8d024e990acff04f0fd5a5c0a88a574dc37773d7325c9

FROM ${RUST_TOOLCHAIN} AS ruml-cli-build
ARG RUST_TOOLCHAIN
ENV CARGO_TARGET_DIR=/target
WORKDIR /work
COPY ruml-cli/Cargo.toml ruml-cli/Cargo.lock ./
COPY ruml-cli/src ./src
COPY ruml-cli/build-provenance.sh /usr/local/bin/build-provenance
# Every crate is checked against its Cargo.lock checksum; after the fetch the build runs without network.
RUN cargo fetch --locked
RUN cargo build --release --locked --offline && build-provenance /target/release/ruml-cli /out

FROM ${BACKEND_IMAGE} AS backend-ruml
COPY --from=ruml-cli-build /out/ /opt/odos-ruml/
# The engine adapter refuses to run when the provenance file is missing or does not match the binary.
ENV ODOS_RUML_CLI=/opt/odos-ruml/ruml-cli ODOS_RUML_REQUIRE_PROVENANCE=1
LABEL org.opencontainers.image.title="ODOS backend with the experimental RUML engine" \
      org.odos.distribution="not permitted: ruml-parser 0.3.0 copyright notice unresolved"
