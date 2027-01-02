# Compresse les fichiers de virements d'epoques dont on n'a plus besoin tout de suite (verifie avant d'effacer), ou les rouvre.   python serre_v.py serrer|ouvrir EPOQUES
import sys, os, zstandard, hashlib, time
def E_(s): return [e for b in s.split(",") for a, *z in [b.split("-")] for e in range(int(a), int(z[0] if z else a) + 1)]
def h(f):
    m = hashlib.blake2b()
    while x := f.read(1 << 22): m.update(x)
    return m.digest()
for e in E_(sys.argv[2]):
    n, z, t = f"dec/e{e}_v.bin", f"dec/e{e}_v.bin.zst", time.time()
    if sys.argv[1] == "serrer" and os.path.exists(n):
        with open(n, "rb") as a, open(z + ".tmp", "wb") as b: zstandard.ZstdCompressor(level=3, threads=2).copy_stream(a, b)
        with open(n, "rb") as a, open(z + ".tmp", "rb") as b: ok = h(a) == h(zstandard.ZstdDecompressor().stream_reader(b))
        if ok: os.replace(z + ".tmp", z); a, b = os.path.getsize(n), os.path.getsize(z); os.remove(n); print(e, f"{a / 1e6:.0f} -> {b / 1e6:.0f} Mo, {time.time() - t:.0f} s", flush=True)
        else: os.remove(z + ".tmp"); print(e, "ERREUR", flush=True)
    if sys.argv[1] == "ouvrir" and os.path.exists(z):
        with open(z, "rb") as a, open(n + ".tmp", "wb") as b: zstandard.ZstdDecompressor().copy_stream(a, b)
        os.replace(n + ".tmp", n); os.remove(z); print(e, "rouvert", f"{time.time() - t:.0f} s", flush=True)
