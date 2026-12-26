# LabEnv

[English](../README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [한국어](README.ko.md) | Deutsch | [Français](README.fr.md)

**Ein leichtgewichtiger, universeller, moderner und einheitlicher Verwalter für virtuelle Python-Umgebungen und Micro-Apps**, angetrieben von [`uv`](https://docs.astral.sh/uv/) als Hochgeschwindigkeits-Engine für Umgebungen und Abhängigkeiten. Entwickelt für Forschungslabore (Windows zuerst, volle Unterstützung für Linux und macOS).

---

## Zentrale Designprinzipien

1. **Zentrale Umgebungsverwaltung & physische Selbstisolation**
   - Alle verwalteten virtuellen Umgebungen liegen zentral unter `<DATA_ROOT>/envs/` – redundante `.venv`-Ordner in jedem Tool-Verzeichnis entfallen.
   - Strukturelle Schutzmechanismen verhindern, dass LabEnv seine eigene Laufzeitumgebung (`sys.prefix`, `sys.base_prefix` oder überlappende `site-packages`) verwaltet, und blockieren `include-system-site-packages = true`.
2. **Überall starten ohne Systemverschmutzung (Env Broker)**
   - Führen Sie autorisierte Micro-Apps aus jedem Arbeitsverzeichnis aus (auch wenn dort keine `.venv` existiert), und binden Sie klassische Einzeldatei-Skripte ganz ohne Codeänderungen an.
   - Globale `PATH`- oder `PYTHONHOME`-Variablen des Hosts werden niemals verändert. Kindprozesse bereinigen explizit `PYTHONHOME`, `PYTHONPATH`, `VIRTUAL_ENV`, `CONDA_*` sowie `PYTHONUSERBASE` und setzen den Pfad der Zielumgebung nur innerhalb der isolierten Prozessumgebung voran.
3. **Logische Micro-App-Bindung (unveränderliche kebab-case `app_id`)**
   - SQLite (WAL-Modus) nutzt eine unveränderliche kebab-case `app_id` (z. B. `xas-plotter`) als Primärschlüssel statt eines Dateipfads oder Hashwerts. Umbenennungen, Upgrades oder Verschiebungen werden nahtlos über `relocate` übernommen; doppelte Bindungen werden auf Datenbankebene verhindert.
4. **Drei-Stufen-Paketverwaltung & strikte Konfliktblockierung**
   - Inventarisiert **(1) globales Host-Python (schreibgeschützt)**, **(2) zentrale virtuelle Umgebungen (`claimed` / `transitive` / `orphan`)** und **(3) Anforderungen eingebundener Micro-Apps und Erweiterungen**.
   - Vor jeder Installation oder Abhängigkeitsübertragung wird die Vereinigung aller PEP-508-Anforderungen (App / Extension / Manual) per `uv` dry-run geprüft. Konflikte blockieren sofort unter Angabe der Eigentümer; Upgrades oder Downgrades bestehender Pakete erfordern ausdrückliche Zustimmung.
5. **Kontrollierte GitHub-Updates auf drei Ebenen (erst fragen, dann ausführen)**
   - Deckt **Manager**, **Erweiterungen** und **Micro-Apps** ab – mit `ETag` (`304 Not Modified`), Cooldown-Cache, `LABENV_GITHUB_TOKEN` für private Repositories und sauberem Offline-Fallback (Entfernen von Auth-Headern bei Cross-Host-Redirects, keine Token-Lecks in Logs oder Datenbank).
   - Erzwingt die gesamte Kette: `Version prüfen -> Changelog & Zustimmung -> Sandbox-Download & checksums.txt (GNU sha256sum) SHA-256-Prüfung -> Zip/Tar-Slip-Schutz -> Abhängigkeits-Dry-Run -> Finale Freigabe -> Reiner Zeiger-A/B-Slot-Wechsel (ohne Symlinks / NTFS-Junctions) -> Tier-3-Healthcheck & automatisches Rollback`.

---

## Internationalisierung (i18n)

LabEnv bietet vollständige integrierte Lokalisierung für CLI und Desktop-GUI ohne zusätzliche Laufzeitabhängigkeiten und mit Englisch als Fallback:

- **Unterstützte Sprachen (7 + automatische Systemerkennung)**:
  `en` (English), `zh-TW` (繁體中文), `zh-CN` (简体中文), `ja` (日本語), `ko` (한국어), `de` (Deutsch), `fr` (Français)
- **Live-Umschaltung in der GUI**: Jederzeit über die Sprachauswahl in der Seitenleiste wechselbar (in `settings.json` gespeichert); sämtliche Ansichten, Tabellen, Navigationspunkte, Statusleisten und Dialoge werden sofort neu übersetzt.
- **CLI & Umgebungsvariable**: Sprachüberschreibung pro Aufruf mit `--lang <code>` (z. B. `labenv --lang de list` oder `labenv-gui --lang ja`) oder global über `LABENV_LANG`. Maschinenlesbare `--json`-Schlüssel bleiben sprachübergreifend stabil auf Englisch.

---

## Installation & Schnellstart

### Ein-Klick-Installation (`install.cmd` / `install.sh`)

Kein MSI, kein vorinstalliertes Python, keine Administratorrechte. Das Bootstrap-Skript inventarisiert den Rechner, lässt Sie den Installationsordner wählen (unter Windows mit nativem Ordnerdialog), lädt bei Bedarf ein eigenständiges `uv` und ein verwaltetes Python 3.12, baut einen isolierten A/B-Slot, prüft das Release-Wheel per `checksums.txt` (SHA-256), legt optional Verknüpfungen ohne Konsolenfenster an und erzeugt ein Deinstallationsprogramm.

```bat
:: Windows (double-click or run in cmd)
installers\install.cmd
```

```bash
# Linux / macOS
bash installers/install.sh
```

[`install.cmd`](../installers/install.cmd) / [`install.sh`](../installers/install.sh)

Mit `LABENV_INSTALL_VERSION` lässt sich eine Version festlegen. Für unbeaufsichtigte Installationen `/Y` (Windows) bzw. `--yes` (POSIX) verwenden; mit `/WHEEL Datei` bzw. `--wheel Datei` sowie `/OFFLINE` bzw. `--offline` wird offline aus einem lokalen Wheel installiert.

### Voraussetzungen

- Python `3.12+`
- [`uv`](https://docs.astral.sh/uv/) (im `PATH` oder unter `<DATA_ROOT>/bin/`)

### 1. Minimale Core- und CLI-Installation (ohne Qt)

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e .        # Linux / macOS
# Windows: uv pip install --python .venv\Scripts\python.exe -e .
```

### 2. Optionale Desktop-GUI (`PySide6-Essentials`)

```bash
uv pip install --python .venv/bin/python -e ".[gui]"
# Windows: uv pip install --python .venv\Scripts\python.exe -e ".[gui]"
```

### 3. Grundlegender CLI-Workflow (ohne Qt-Import)

```bash
# Isolierte zentrale virtuelle Umgebung erstellen
labenv env create science-py312 --python 3.12

# Vorhandenes Python-Einzelskript (Tier 1) unverändert binden und Abhängigkeiten synchronisieren
labenv bind ./scripts/xas_legacy.py --env science-py312 --app-id xas-plotter --dep "numpy>=1.26,<2.3" --sync

# Aus beliebigem Verzeichnis starten (kein .venv im Zielordner nötig)
labenv run xas-plotter -- --input sample.dat

# Pakete auflisten und Dry-Run-Synchronisierung durchführen
labenv env packages science-py312
labenv sync science-py312 --dry-run

# GitHub-Updates prüfen (nur lesend bis zur Freigabe) und sicher zurückrollen
labenv update check app xas-plotter
labenv update rollback app xas-plotter

# Anzeigesprache direkt überschreiben
labenv --lang de list
```

### 4. Einheitliche Desktop-GUI starten

```bash
labenv-gui
# Oder verzögert über die CLI laden
labenv ui
```

> **Campus-Netzwerke & private Repositories**: Setzen Sie `LABENV_GITHUB_TOKEN` (GitHub Personal Access Token), um das GitHub-API-Limit von 60 auf 5.000 Anfragen/Stunde zu erhöhen und auf private Repositories zuzugreifen. Token werden niemals in Datenbanken oder Logs geschrieben.

---

## Architekturübersicht

```text
labenv/
├── pyproject.toml                   # Geschichtete Abhängigkeiten (Core ohne Qt; PySide6-Essentials in [gui])
├── INTEGRATION_STANDARD.md          # Dreistufige Kalibrierspezifikation (Minimum / Recommended / Optimal)
├── docs/                            # Lokalisierte Einführungsseiten (zh-TW, zh-CN, ja, ko, de, fr)
├── installers/                      # Installationsskripte (`install.cmd`, `install.sh`)
├── src/labenv/
│   ├── cli.py                       # Schneller CLI Env Broker ohne Qt (`labenv`)
│   ├── core/                        # Reine Python-Kernschicht (importiert strikt kein PySide6)
│   │   ├── paths.py                 # Windows-Langpfade (\\?\) & physischer Selbstisolationsschutz
│   │   ├── config.py                # settings.json mit atomarem Schreiben & Windows-Lock-Retries
│   │   ├── i18n.py                  # Qt-freie i18n-Engine (Windows LCID + POSIX, englisches Fallback)
│   │   ├── locales/                 # Gebündelte JSON-Kataloge (en, zh-TW, zh-CN, ja, ko, de, fr)
│   │   ├── locks.py                 # OS-Advisory-Locks & slotweiser ActiveProcessTracker
│   │   ├── registry.py              # SQLite-WAL-Registry, Duplikatschutz & Zeiger-A/B-Slots
│   │   ├── manifest.py              # Tier-1-3-Erkennung für Apps & Erweiterungen (inkl. PEP 723)
│   │   ├── process_runner.py        # Env-Bereinigung, Windows Job Object / POSIX pgid Prozessbaum-Cleanup
│   │   ├── uv_engine.py             # uv-Wrapper & --dry-run-JSON-Diff-Parser
│   │   ├── resolver.py              # 3-Stufen-Inventar, gemeinsamer Konfliktblock & Drift-Schutz
│   │   ├── updater.py               # Kontrollierter GitHub-Updater, SHA-256, Zip-Slip & verzögertes Pruning
│   │   ├── broker.py                # High-Level Env-Broker-Fassade
│   │   ├── scanner.py / doctor.py   # Vorhandene Umgebungen scannen / Diagnose (`labenv doctor`)
│   │   └── launcher.py / self_update.py / self_update_helper.py  # Launcher nur mit Standardbibliothek und eigenständiger Selbstupdate-Helfer
│   └── ui/                          # PySide6-Essentials MVVM-Präsentationsschicht
│       ├── app.py                   # `labenv-gui`-Einstiegspunkt & Qt 6 PassThrough High-DPI
│       ├── i18n.py                  # Qt LanguageManager für sofortige Live-Neuübersetzung
│       ├── theme/                   # Light/Dark/System-Tokens, QSS (CJK-Fallback) & SVG-Icons
│       ├── viewmodels/              # Asynchroner QThreadPool-Task-Runner & ViewModels
│       ├── widgets/                 # 75ms-gedrosseltes TerminalDrawer mit Zeilenlimit
│       └── views/                   # MainWindow (closeEvent-Schutz), 3 Ansichten & Zustimmungsdialoge
└── tests/                           # Unit-, Offline-Wheel-uv-Integrations-, i18n- & Offscreen-GUI-Tests
```

---

## Entwicklung angebundener Micro-Apps (Drei-Stufen-Kalibrierstandard)

Um bestehende Laborskripte oder neue Werkzeuge mit Abhängigkeitsübertragung und kontrollierten Updates an LabEnv anzubinden, beachten Sie die vollständige Spezifikation und Checkliste:

- **[INTEGRATION_STANDARD.de.md](INTEGRATION_STANDARD.de.md)** (umfasst Tier 1 ohne Codeänderung, Tier 2 mit `labenv.manifest.json` und `LABENV_APP_DATA_DIR`-Isolation sowie Tier 3 mit `--labenv-healthcheck` und `checksums.txt`)

---

## Tests ausführen

```bash
# Entwicklungs- und GUI-Testabhängigkeiten installieren
uv pip install -e ".[gui,dev]"

# Gesamte Test-Suite ausführen (auf Headless-Linux QT_QPA_PLATFORM=offscreen setzen)
QT_QPA_PLATFORM=offscreen pytest -vv
```

---

## Lizenz

Dieses Projekt steht unter der **GNU General Public License v3.0 (GPL-3.0)**. Details finden Sie in [LICENSE](../LICENSE).
