# Compresse les fichiers de trades d'epoques dont on n'a plus besoin tout de suite (verifie avant d'effacer), ou les rouvre.   python serre.py serrer|ouvrir|convertir EPOQUES
# Rangement par colonnes (30 % de moins que l'ancien .zst, toujours lu) : dec/eE_r.col.zst = empreinte du fichier, nombre de lignes, puis chaque colonne. `convertir` : ancien format -> nouveau.
import sys, os, zstandard, hashlib, time, numpy as np
T = np.dtype([("mint", "<u8"), ("user", "<u8"), ("slot", "<u4"), ("tx", "<u2"), ("fl", "<u2"), ("prix", "<f4"), ("liq", "<f4"), ("base", "<f4"), ("quote", "<f4")]); ENTIERES = "mint", "user"
def E_(s): return [e for b in s.split(",") for a, *z in [b.split("-")] for e in range(int(a), int(z[0] if z else a) + 1)]
def empreinte(a): return hashlib.blake2b(memoryview(a).cast("B"), digest_size=32).digest()
def ecrire(a, f):
    c = zstandard.ZstdCompressor(level=5, threads=2)
    with open(f, "wb") as b:
        b.write(empreinte(a) + len(a).to_bytes(8, "little"))
        for n in T.names:
            x = np.ascontiguousarray(a[n]); z = c.compress(x.tobytes() if n in ENTIERES else x.view("u1").reshape(-1, x.itemsize).T.tobytes()); b.write(len(z).to_bytes(8, "little") + z)
def lire(f):
    with open(f, "rb") as b:
        h, n = b.read(32), int.from_bytes(b.read(8), "little"); a = np.empty(n, T); d = zstandard.ZstdDecompressor()
        for c in T.names:
            x = np.frombuffer(d.decompress(b.read(int.from_bytes(b.read(8), "little"))), "u1"); k = T[c].itemsize
            a[c] = x.view(T[c]) if c in ENTIERES else np.ascontiguousarray(x.reshape(k, -1).T).reshape(-1).view(T[c])
    return a, empreinte(a) == h
if __name__ == "__main__":
    for e in E_(sys.argv[2]):
        n, z, v, t = f"dec/e{e}_r.bin", f"dec/e{e}_r.col.zst", f"dec/e{e}_r.bin.zst", time.time()
        if sys.argv[1] in ("serrer", "convertir") and os.path.exists(n if sys.argv[1] == "serrer" else v):
            if sys.argv[1] == "serrer": a = np.fromfile(n, T); juste = a.nbytes == os.path.getsize(n); vieux = n
            else:
                with open(v, "rb") as f: o = zstandard.ZstdDecompressor().stream_reader(f).read()
                a = np.frombuffer(o, T) if len(o) % T.itemsize == 0 else np.empty(0, T); juste = a.nbytes == len(o) > 0; vieux = v
            if juste: ecrire(a, z + ".tmp"); b, ok = lire(z + ".tmp"); juste = ok and empreinte(b) == empreinte(a)
            if juste: os.replace(z + ".tmp", z); x = os.path.getsize(vieux); os.remove(vieux); print(e, f"{x / 1e6:.0f} -> {os.path.getsize(z) / 1e6:.0f} Mo, {time.time() - t:.0f} s", flush=True)
            else: os.path.exists(z + ".tmp") and os.remove(z + ".tmp"); print(e, "ERREUR", flush=True)
            a = b = o = None
        if sys.argv[1] == "ouvrir" and os.path.exists(z):
            a, ok = lire(z)
            if ok: a.tofile(n + ".tmp"); os.replace(n + ".tmp", n); os.remove(z); print(e, "rouvert", f"{time.time() - t:.0f} s", flush=True)
            else: print(e, "ERREUR empreinte", flush=True)
            a = None
        elif sys.argv[1] == "ouvrir" and os.path.exists(v):
            with open(v, "rb") as a, open(n + ".tmp", "wb") as b: zstandard.ZstdDecompressor().copy_stream(a, b)
            os.replace(n + ".tmp", n); os.remove(v); print(e, "rouvert", f"{time.time() - t:.0f} s", flush=True)
