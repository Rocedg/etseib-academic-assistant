"""Comprueba si las fuentes oficiales del corpus han cambiado y, si quieres, aplica la versión nueva.
Se ejecuta a mano y termina: no deja nada corriendo.

    python actualizar_corpus.py               # comprueba las URL oficiales y enseña el informe de cambios
    python actualizar_corpus.py --demo        # simula que la UPC ha publicado un calendario nuevo
    python actualizar_corpus.py --demo --si   # ... y lo aplica sin preguntar
    python actualizar_corpus.py --deshacer    # vuelve a la versión anterior (para repetir la demo)

Si el servidor está en marcha, recarga el corpus solo (sin reiniciar) al aplicar o deshacer.
Desde la web: vista técnica > Documentos > «Buscar actualizaciones»."""
import argparse
import json
import os
import urllib.request

from assistant import updater as U


def print_report(p):
    print(f"\n📄 {p['title']}  [{p['origin']}]")
    for c in p["changes"]:
        print(f"   § {c['section']} ({c['kind']})")
        for l in c["lines"]:
            if l["dates"]:
                print("     📅 " + ", ".join(l["dates"]))
            print(f"       - {l['before'].lstrip('- ')}" if l["before"] else "", end="\n" if l["before"] else "")
            print(f"       + {l['after'].lstrip('- ')}" if l["after"] else "", end="\n" if l["after"] else "")


def reload_server():
    """Pide al servidor local que recargue el corpus (sin token: solo acepta llamadas desde 127.0.0.1)."""
    port = os.getenv("SERVER_PORT", "8080")
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/admin/reload", b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            print("Servidor recargado:", json.loads(r.read()).get("fragments"), "fragmentos")
    except Exception as e:
        print(f"(El servidor no está en marcha o no ha respondido: {type(e).__name__}. Se usará al arrancarlo.)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", action="store_true", help="simula un cambio publicado por la universidad")
    ap.add_argument("--si", action="store_true", help="aplica los cambios sin preguntar")
    ap.add_argument("--deshacer", action="store_true", help="vuelve a la versión anterior de lo actualizado")
    a = ap.parse_args()

    if a.deshacer:
        docs = U.revertible()
        if not docs:
            return print("No hay ninguna actualización que deshacer.")
        for d in docs:
            U.revert(d)
            print("Restaurada la versión anterior de", d)
        return reload_server()

    print("Comprobando las fuentes oficiales…" + (" (modo demo)" if a.demo else ""))
    U.check(demo=a.demo)
    props = U.pending()
    if not props:
        return print("\nTodo al día: no hay cambios que aplicar.")
    for p in props:
        print_report(p)
    if not a.si and input(f"\n¿Aplicar {len(props)} actualización(es)? [s/N] ").strip().lower() not in ("s", "si", "sí", "y"):
        return print("No se ha aplicado nada (quedan pendientes; también se pueden aplicar desde la web).")
    for p in props:
        h = U.apply(p["doc"])
        print(f"Aplicada {p['doc']}: versión {h['from']} → {h['to']}")
    reload_server()


if __name__ == "__main__":
    main()
