# LabEnv

[English](../README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | [Deutsch](README.de.md) | Français

**Un gouverneur léger, universel, moderne et unifié pour les environnements virtuels Python et les micro-applications**, propulsé par [`uv`](https://docs.astral.sh/uv/) comme moteur haute vitesse de gestion des dépendances et des environnements. Conçu pour les laboratoires de recherche (Windows prioritaire, compatibilité complète Linux et macOS).

---

## Principes de conception fondamentaux

1. **Gouvernance centralisée et auto-isolation physique**
   - Tous les environnements virtuels gérés résident sous `<DATA_ROOT>/envs/`, évitant de dupliquer des dossiers `.venv` dans chaque outil.
   - Des garde-fous structurels interdisent à LabEnv de gérer ou de partager les `site-packages` de son propre runtime (`sys.prefix`, `sys.base_prefix`) et bloquent `include-system-site-packages = true`.
2. **Lancement depuis n'importe où sans pollution système (Env Broker)**
   - Exécutez des micro-applications autorisées depuis n'importe quel répertoire de travail (même sans `.venv` dans le dossier cible) et liez des scripts Python autonomes existants sans aucune modification de code.
   - Ne modifie jamais le `PATH` ni `PYTHONHOME` globaux du système hôte. Les sous-processus nettoient explicitement `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_*` et `PYTHONUSERBASE`, et n'ajoutent le chemin cible que dans l'environnement isolé du processus enfant.
3. **Liaison logique de micro-applications (`app_id` kebab-case immuable)**
   - SQLite (mode WAL) utilise un `app_id` kebab-case immuable (ex. : `xas-plotter`) comme clé primaire plutôt qu'un chemin de fichier ou un hachage. Renommage, mise à niveau ou déplacement de dossier sont pris en charge de manière transparente via `relocate`, avec blocage des doublons au niveau base de données.
4. **Gouvernance des paquets à trois niveaux et blocage strict des conflits**
   - Inventorie **(1) le Python global hôte (lecture seule)**, **(2) les environnements virtuels centralisés (`claimed` / `transitive` / `orphan`)** et **(3) les exigences des micro-applications et extensions montées**.
   - Avant toute installation ou transfert de dépendances, l'union des déclarations PEP 508 de tous les propriétaires (App / Extension / Manual) est soumise à une résolution `uv` dry-run. Les conflits bloquent immédiatement en indiquant les propriétaires ; les montées ou descentes de version existantes requièrent un accord explicite.
5. **Mises à jour GitHub contrôlées à trois niveaux (demander d'abord, exécuter ensuite)**
   - Couvre le **Gestionnaire**, les **Extensions** et les **Micro-Applications**, avec `ETag` (`304 Not Modified`), cache de délai, authentification `LABENV_GITHUB_TOKEN` pour dépôts privés et dégradation hors-ligne gracieuse (suppression des en-têtes d'authentification lors de redirections multi-hôtes, zéro fuite de jeton dans les journaux ou la base).
   - Impose le flux complet : `Vérifier version -> Résumé & consentement -> Téléchargement en bac à sable & checksums.txt (GNU sha256sum) SHA-256 -> Protection Zip/Tar-Slip -> Dry-run des dépendances -> Approbation finale -> Bascule A/B par pointeur pur (zéro symlink / jonction NTFS) -> Healthcheck Tier 3 & retour arrière automatique`.

---

## Internationalisation (i18n)

LabEnv intègre une localisation complète dans la CLI et l'interface graphique sans aucune dépendance externe supplémentaire, avec l'anglais comme langue de secours :

- **Langues prises en charge (7 + détection automatique du système)** :
  `en` (English), `zh-TW` (繁體中文), `zh-CN` (简体中文), `ja` (日本語), `ko` (한국어), `de` (Deutsch), `fr` (Français)
- **Changement instantané dans l'interface graphique** : Changez de langue à tout moment depuis la barre latérale (préférence enregistrée dans `settings.json`) ; toutes les vues, tables, barres de statut et boîtes de dialogue se retraduisent immédiatement.
- **CLI et variable d'environnement** : Utilisez `--lang <code>` (ex. : `labenv --lang fr list` ou `labenv-gui --lang ja`) par commande ou `LABENV_LANG` globalement. Les clés de sortie `--json` restent stables en anglais dans toutes les langues.

---

## Installation et démarrage rapide

### Installation en un clic (`install.cmd` / `install.sh`)

Sans MSI, sans Python préinstallé, sans droits administrateur. Le script d'amorçage inventorie la machine, vous laisse choisir le dossier d'installation (sélecteur de dossier natif sous Windows), télécharge au besoin un `uv` autonome et un Python 3.12 géré, construit un emplacement A/B isolé, vérifie le wheel de la version via `checksums.txt` (SHA-256), crée en option des raccourcis sans fenêtre de console et génère un désinstalleur.

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

Définissez `LABENV_INSTALL_VERSION` pour figer une version. Utilisez `/Y` (Windows) ou `--yes` (POSIX) pour une installation sans interaction, et `/WHEEL fichier` ou `--wheel fichier` avec `/OFFLINE` ou `--offline` pour installer hors ligne depuis un wheel local.

### Prérequis

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/) (dans `PATH` ou placé sous `<DATA_ROOT>/bin/`)

### 1. Installation minimale cœur et CLI (zéro dépendance Qt)

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. Interface graphique optionnelle (`PySide6-Essentials`)

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. Utilisation CLI de base (démarrage zéro Qt)

```bash
# Créer un environnement virtuel centralisé isolé
labenv env create science-py312 --python 3.12

# Lier un script Python autonome (Tier 1) sans modification et synchroniser les dépendances
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# Lancer depuis n'importe quel répertoire (aucun .venv requis)
labenv run xas-plotter -- --input sample.dat

# Inventorier les paquets et tester la synchronisation en dry-run
labenv env packages science-py312
labenv sync science-py312 --dry-run

# Vérifier les mises à jour GitHub (lecture seule avant accord) et effectuer un retour arrière sûr
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# Changer la langue d'affichage à la volée
labenv --lang fr list
```

### 4. Lancer l'interface graphique unifiée

```bash
labenv-gui
# Ou chargement différé via la CLI
labenv ui
```

> **Réseaux universitaires et dépôts privés** : Définissez la variable d'environnement `LABENV_GITHUB_TOKEN` (GitHub Personal Access Token) pour porter le quota API GitHub de 60 à 5 000 requêtes/heure et accéder aux dépôts privés. LabEnv n'écrit jamais les jetons dans la base de données ni dans les journaux.

---

## Aperçu de l'architecture

```text
labenv/
├── pyproject.toml                   # Dépendances en couches (cœur zéro Qt ; PySide6-Essentials dans [gui])
├── INTEGRATION_STANDARD.md          # Spécification d'étalonnage à 3 niveaux (Minimum / Recommended / Optimal)
├── docs/                            # Pages de présentation localisées (zh-TW, zh-CN, ja, ko, de, fr)
├── installers/                      # scripts d'installation (`install.cmd`, `install.sh`)
├── src/labenv/
│   ├── cli.py                       # CLI Env Broker rapide zéro Qt (`labenv`)
│   ├── core/                        # Cœur Python pur (import PySide6 strictement interdit)
│   │   ├── paths.py                 # Chemins longs Windows (\\?\) et garde d'auto-isolation physique
│   │   ├── config.py                # settings.json avec écriture atomique tolérante aux verrous Windows
│   │   ├── i18n.py                  # Moteur i18n zéro Qt (détection Windows LCID + POSIX, secours anglais)
│   │   ├── locales/                 # Catalogues JSON embarqués (en, zh-TW, zh-CN, ja, ko, de, fr)
│   │   ├── locks.py                 # Verrous OS et ActiveProcessTracker par slot
│   │   ├── registry.py              # Registre SQLite WAL, anti-doublon et slots A/B par pointeur pur
│   │   ├── manifest.py              # Découverte Tier 1-3 des apps et extensions (incl. PEP 723)
│   │   ├── process_runner.py        # Nettoyage env, Windows Job Object / POSIX pgid pour l'arbre de processus
│   │   ├── uv_engine.py             # Wrapper uv et analyseur de diff JSON --dry-run
│   │   ├── resolver.py              # Inventaire 3 niveaux, blocage conjoint de conflits et dérive
│   │   ├── updater.py               # Mise à jour GitHub contrôlée, SHA-256, Zip-Slip et purge différée
│   │   ├── broker.py                # Façade Env Broker haut niveau
│   │   ├── scanner.py / doctor.py   # analyse des environnements existants / diagnostic (`labenv doctor`)
│   │   └── launcher.py / self_update.py / self_update_helper.py  # lanceur en bibliothèque standard seule et assistant d'auto-mise à jour indépendant
│   └── ui/                          # Couche de présentation MVVM PySide6-Essentials
│       ├── app.py                   # Point d'entrée `labenv-gui` et mise à l'échelle High-DPI PassThrough
│       ├── i18n.py                  # Qt LanguageManager pour la retraduction instantanée
│       ├── theme/                   # Jetons Light/Dark/System, QSS (fallback CJK) et icônes SVG
│       ├── viewmodels/              # Exécuteur asynchrone QThreadPool et ViewModels
│       ├── widgets/                 # TerminalDrawer limité en lignes avec tampon 75ms
│       └── views/                   # Fenêtre principale (garde closeEvent), 3 vues et dialogues d'accord
└── tests/                           # Tests unitaires, intégration uv hors-ligne, i18n et GUI offscreen
```

---

## Développer des micro-applications attachées (standard à trois niveaux)

Pour intégrer des scripts existants ou de nouveaux outils avec transfert de dépendances et mises à jour contrôlées, consultez la spécification complète et la liste de contrôle :

- **[INTEGRATION_STANDARD.fr.md](INTEGRATION_STANDARD.fr.md)** (couvre le seuil Tier 1 sans modification, le Tier 2 standardisé `labenv.manifest.json` et l'isolation `LABENV_APP_DATA_DIR`, ainsi que les bonnes pratiques Tier 3 `--labenv-healthcheck` et `checksums.txt`)

---

## Exécution des tests

```bash
# Installer les dépendances de développement et de test GUI
uv pip install -e ".[gui,dev]"

# Lancer la suite complète (définir QT_QPA_PLATFORM=offscreen sur Linux sans écran)
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## Licence

Ce projet est distribué sous licence **GNU General Public License v3.0 (GPL-3.0)**. Voir [LICENSE](../LICENSE) pour plus de détails.
