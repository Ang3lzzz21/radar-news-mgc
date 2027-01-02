#!/bin/bash
# Une seule fois : construit les deux programmes rapides et installe ce qu'il faut pour Python.   bash prepare.sh
cd "$(dirname "$0")" && mkdir -p dec || exit 1
[ -e env ] || { python3 -m venv env && env/bin/pip install -q numpy scipy zstandard; } || exit 1
(cd moisson && cargo build --release -q) && cp moisson/target/release/moisson lit_epoque && cp moisson/target/release/juge juge && echo pret
