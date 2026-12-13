# imocam

Visionneuse privée pour caméra **IMOU / Dahua** (testée sur une IPC-S41F), sous Windows.
Elle affiche le direct et copie les clips de mouvement de la carte SD vers le PC,
**sans le cloud IMOU** : rien ne sort de chez toi.

## Fonctions

- **Application avec sa propre fenêtre** (moteur WebView2 de Windows 11) et une icône
  près de l'horloge : ouvrir, notifications, redémarrer, quitter. Fermer la fenêtre
  laisse imocam tourner en arrière-plan.
- **Direct HD ou Léger**, partagé : plusieurs écrans regardent le même flux sans
  surcharger la caméra, et le retour sur la fenêtre est instantané.
- **Copie automatique des clips** de la carte SD vers le PC, avec une limite d'espace
  disque (les plus anciens sont supprimés au-delà).
- **Enregistrements** : clips par jour, lecture, téléchargement, suppression.
- **Contrôle de la caméra** : orientation (PTZ), capture HD, projecteur, état du suivi de mouvement.
- **Réglages caméra** : détection humain / véhicule, voyant LED, live rapide,
  vidéo compatible H.264 (lisible partout).
- **Notification Windows** à chaque détection (option).
- **Accès depuis les autres appareils** du réseau local, désactivé par défaut,
  protégé par mot de passe.

## Installation

Prérequis : Windows 10/11, Python 3.12, [ffmpeg](https://ffmpeg.org/) et l'application
IMOU pour PC (pour récupérer la DLL du SDK Dahua, qui n'est pas incluse ici).

1. `python -m venv .venv` puis `.venv\Scripts\python -m pip install -r requirements.txt`
2. `copy config.example.toml config.toml`, puis renseigner l'IP, le mot de passe
   (code de sécurité sur l'étiquette), le numéro de série et l'adresse MAC de la caméra,
   ainsi que le chemin de ffmpeg. `config.toml` n'est jamais versionné.
3. `.\scripts\setup_sdk.ps1` : copie `dhnetsdk.dll` depuis l'installation IMOU.
4. `.venv\Scripts\python -m imocam --show` : imocam s'ouvre dans sa fenêtre.
   Sans WebView2, il s'ouvre dans le navigateur (http://127.0.0.1:8765).

Options :

- `.\scripts\install_autostart.ps1` : démarrage à l'ouverture de session (icône seule).
- `.\scripts\install_shortcuts.ps1` : raccourcis « imocam » sur le bureau et dans le menu Démarrer.

## Accès depuis les autres appareils

Désactivé par défaut : seul ce PC voit la caméra. Pour l'activer :

1. Dans `config.toml`, mettre l'IP fixe du PC dans `lan_ip` et un `web_password`
   d'au moins 10 caractères.
2. Ouvrir le port une fois, dans un PowerShell administrateur :
   `.\scripts\allow_lan.ps1 -LanIp <ip du PC>` (`deny_lan.ps1` pour le refermer).
3. Activer « Accès depuis les autres appareils » dans Paramètres. Les autres appareils
   ouvrent `http://<ip du PC>:8765` et donnent le mot de passe.

## Sécurité

- Le serveur n'écoute que sur ce PC (`127.0.0.1`), plus l'IP locale seulement quand
  l'accès réseau est activé. Il n'est jamais exposé à Internet.
- Les requêtes venant d'autres sites, et le DNS rebinding, sont refusés.
  Les connexions sur le réseau local demandent un mot de passe, avec un blocage
  après plusieurs échecs.
- Les mots de passe restent dans `config.toml` et sont masqués dans les journaux.
- imocam ne se connecte qu'à la caméra dont l'adresse MAC correspond.

## Développement

`.venv\Scripts\python -m pip install -r requirements-dev.txt` puis
`.venv\Scripts\python -m pytest -q`. Les documents de conception et les plans
sont dans `docs/superpowers/`.

## Avertissement

Projet personnel, non affilié à IMOU ni à Dahua. Le SDK Dahua appartient à son éditeur
et n'est pas distribué ici.
