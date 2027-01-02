# Un carnet vide, arrete au premier bloc du jour E : fusion4.py y ajoute la semaine d'avant, lue dans l'archive.   python vide.py E
import sys; from pathlib import Path; sys.dont_write_bytecode = True; sys.path.insert(0, str(Path(__file__).resolve().parents[2])); import carnet as k
d = Path(f"essai/vide_{sys.argv[1]}"); d.mkdir(parents=True, exist_ok=True); c = k.Carnet(d / "carnet.db"); c.noter("bloc", int(sys.argv[1]) * 432000); c.b.commit(); c.b.close()
