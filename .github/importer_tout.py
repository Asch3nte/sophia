"""Importe tous les modules du paquet `sophia` ; echoue si un import leve.

Echoue aussi a vide : aucun module rendu, ou `sophia.resumeur_claude_code` absent
(la garde ne doit pas passer au vert sans rien avoir importe).

Ce qui porte la garde, c'est l'`import_module` explicite de chaque nom :
`walk_packages` n'importe que les paquets (pour lire leur `__path__`) et rend les
modules feuilles sans les importer (lu dans la doc de `pkgutil`, et mesure par le
relecteur : l'erreur d'un sous-paquet leve a l'`import_module` du script).
"""

import importlib
import pkgutil
import sys

import sophia

CIBLE = "sophia.resumeur_claude_code"

noms = []
for m in pkgutil.walk_packages(sophia.__path__, "sophia."):
    importlib.import_module(m.name)
    noms.append(m.name)
    print("ok", m.name)

if not noms:
    sys.exit("echec : aucun module de `sophia` rendu par walk_packages")
if CIBLE not in noms:
    sys.exit(f"echec : {CIBLE} absent des modules importes")
