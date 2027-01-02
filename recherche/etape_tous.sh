#!/bin/bash
# Comme etape.sh, mais juge TOUS les wallets, meme ceux qui n'ont fait qu'un trade (sinon les wallets jetables des perdants disparaissent et tout parait trop beau). On garde la limite de 400 trades par jour.
cd "$(dirname "$0")"; N=$1; shift; echo "$@" > dec/${N}_eps.txt; touch dec/${N}_v6; ./juge compter dec/$N "$@" && env/bin/python - dec/${N}_wallets.bin <<'PY' && TRAITS=1 ./juge positions dec/$N "$@" && ./juge naissances dec/$N "$@"
import sys, numpy as np
f = sys.argv[1]; w = np.fromfile(f, np.dtype([("u", "<u8"), ("n", "<u4"), ("m", "<u4"), ("j", "<u4")])); print(len(w), "wallets, dont", int((w["n"] < 4).sum()), "avec moins de 4 trades"); w["n"] = np.maximum(w["n"], 4); w.tofile(f)
PY
