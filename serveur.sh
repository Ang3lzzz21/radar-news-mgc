#!/bin/bash
# Installe le copieur (argent fictif) sur un petit serveur Ubuntu 24.04 et le garde en marche.
#
# Sans terminal : collez dans la case « Startup scripts », à la création du serveur, le texte
# donné dans le README. Dans un terminal : sudo bash serveur.sh
#
# Une fois installé, ce même fichier sert de commande : sudo copieur [bilan | test | …]
set -euo pipefail

DEPOT=https://github.com/Ang3lzzz21/radar-news-mgc.git
BRANCHES="main claude/busy-ritchie-uysi6p"  # la première qui contient le copieur
BASE=/opt/copieur
CODE=$BASE/code
VENV=$BASE/venv
REGLAGES=$CODE/copieur.env
export STATE_DIRECTORY=/var/lib/copieur  # argent fictif, positions et traders choisis
declare -A CLES=()
ETAPE=

dire() { ETAPE=$*; printf '\n▶ %s\n' "$*"; }

# Tout ce qui vient d'Internet tourne avec un utilisateur sans aucun droit sur le serveur.
en_copieur() { (cd "$BASE" && exec runuser -u copieur -- env HOME="$BASE" "$@"); }
bot() { en_copieur "$VENV/bin/python" -u "$CODE/copieur.py" "$@"; }

nettoyer() {  # enlève espaces et guillemets ajoutés par un copier-coller
    local v=$1
    v=${v//$'\u00a0'/ }
    v=${v//[$' \t\r"\'']/}
    v=${v//[“”«»‘’]/}
    printf '%s' "$v"
}

lire_cles() {
    local ligne nom valeur
    if [ -t 0 ]; then
        echo "Collez chaque valeur, puis Entrée. Laissez vide pour garder celle déjà enregistrée."
        for nom in TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID SOLANATRACKER_API_KEY; do
            read -rp "$nom = " valeur
            CLES[$nom]=$(nettoyer "$valeur")
        done
        return
    fi
    while IFS= read -r ligne || [ -n "$ligne" ]; do
        nom=$(nettoyer "${ligne%%=*}")
        if [[ $ligne == *=* && $nom =~ ^[A-Z_]+$ ]]; then
            CLES[$nom]=$(nettoyer "${ligne#*=}")
        fi
    done
}

ecrire_reglages() {  # le modèle, ou le fichier existant, complété avec les valeurs reçues
    local source=$CODE/copieur.env.exemple ligne nom
    [ ! -f "$REGLAGES" ] || source=$REGLAGES
    install -m 640 -o root -g copieur /dev/null "$REGLAGES.tmp"
    while IFS= read -r ligne || [ -n "$ligne" ]; do
        nom=${ligne%%=*}
        if [[ $nom =~ ^[A-Z_]+$ && -n ${CLES[$nom]:-} ]]; then ligne="$nom=${CLES[$nom]}"; fi
        printf '%s\n' "$ligne"
    done < "$source" > "$REGLAGES.tmp"
    mv "$REGLAGES.tmp" "$REGLAGES"
}

# Appelée par « trap ». Le seul moyen de le savoir quand on n'a pas de terminal.
# shellcheck disable=SC2317
prevenir_echec() {
    echo "❌ L'installation s'est arrêtée (ligne $1)." >&2
    [ -n "${CLES[TELEGRAM_BOT_TOKEN]:-}" ] || return 0
    curl -s -o /dev/null -m 20 -K - <<REQUETE || true
url = "https://api.telegram.org/bot${CLES[TELEGRAM_BOT_TOKEN]}/sendMessage"
data-urlencode = "chat_id=${CLES[TELEGRAM_CHAT_ID]:-}"
data-urlencode = "text=❌ L'installation du copieur s'est arrêtée à l'étape « $ETAPE ». Supprimez ce serveur, puis recommencez avec Ubuntu 24.04."
REQUETE
}

installer_paquets() {
    local essai
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
    for essai in $(seq 20); do  # au premier démarrage, le serveur se met parfois à jour tout seul
        if apt-get update -qq &&
            apt-get install -y -qq -o DPkg::Lock::Timeout=300 git curl ca-certificates python3-venv >/dev/null; then
            return
        fi
        echo "Paquets indisponibles, nouvel essai dans 15 s ($essai/20)"
        sleep 15
    done
    return 1
}

prendre_code() {
    local branche
    [ -d "$CODE/.git" ] || en_copieur git init -q "$CODE"
    for branche in $BRANCHES; do
        en_copieur git -C "$CODE" fetch -q --depth 1 "$DEPOT" "$branche" || continue
        en_copieur git -C "$CODE" cat-file -e FETCH_HEAD:serveur.sh 2>/dev/null || continue
        en_copieur git -C "$CODE" reset -q --hard FETCH_HEAD
        return
    done
    return 1
}

prendre_bibliotheques() {
    en_copieur "$VENV/bin/pip" install -q --disable-pip-version-check --no-cache-dir \
        --only-binary :all: -r "$CODE/requirements-copieur.txt"
}

creer_services() {
    cat > /etc/systemd/system/copieur.service <<SERVICE
[Unit]
Description=Copieur de meme coins (argent fictif)
Wants=network-online.target
After=network-online.target time-sync.target

[Service]
User=copieur
WorkingDirectory=$CODE
ExecStart=$VENV/bin/python -u $CODE/copieur.py
Environment=PYTHONDONTWRITEBYTECODE=1
StateDirectory=copieur
StateDirectoryMode=0700
Restart=always
RestartSec=10
RestartSteps=8
RestartMaxDelaySec=1h
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
SERVICE
    cat > /etc/systemd/system/copieur-maj.service <<SERVICE
[Unit]
Description=Mise à jour du copieur
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/copieur maj
SERVICE
    cat > /etc/systemd/system/copieur-maj.timer <<SERVICE
[Unit]
Description=Mise à jour du copieur, une fois par jour

[Timer]
OnCalendar=daily
RandomizedDelaySec=6h
Persistent=yes

[Install]
WantedBy=timers.target
SERVICE
    systemctl daemon-reload
}

installer() {
    [ "$(id -u)" = 0 ] || { echo "Relancez avec sudo : sudo bash serveur.sh"; exit 1; }
    command -v apt-get >/dev/null || { echo "Il faut un serveur Ubuntu 24.04."; exit 1; }
    lire_cles
    trap 'prevenir_echec $LINENO' ERR
    set -E

    dire "Installation des outils"
    installer_paquets
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
        echo "Python est trop ancien : choisissez Ubuntu 24.04."
        false
    }
    id copieur >/dev/null 2>&1 || useradd --system --home-dir "$BASE" --shell /usr/sbin/nologin copieur
    install -d -o copieur -g copieur "$BASE" "$CODE"
    install -d -o copieur -g copieur -m 700 "$STATE_DIRECTORY"

    dire "Téléchargement du copieur"
    prendre_code
    [ -x "$VENV/bin/pip" ] || en_copieur python3 -m venv "$VENV"
    prendre_bibliotheques
    ecrire_reglages
    install -m 755 "$CODE/serveur.sh" /usr/local/bin/copieur

    dire "Vérification (vous devez recevoir un message sur Telegram)"
    trap - ERR
    bot test || echo "⚠️ Une vérification a échoué. Pour corriger une clé : sudo copieur cles"

    dire "Mise en marche"
    creer_services
    systemctl enable -q copieur.service copieur-maj.timer
    systemctl restart copieur.service copieur-maj.timer
    echo "✅ Le copieur tourne, même si vous fermez cette fenêtre. Pour voir ses commandes : sudo copieur"
}

empreinte() { cat "$CODE"/{copieur.py,radar.py,requirements-copieur.txt} | sha256sum; }

mettre_a_jour() {
    local avant
    avant=$(empreinte)
    prendre_code || { echo "GitHub ne répond pas, rien n'a changé."; exit 1; }
    [ "$(empreinte)" != "$avant" ] || { echo "Déjà à jour."; return; }
    prendre_bibliotheques
    systemctl try-restart copieur.service
    echo "✅ Copieur mis à jour."
}

commande() {
    [ "$(id -u)" = 0 ] || exec sudo "$0" "$@"
    case "${1:-}" in
        bilan | test) bot "$1" ;;
        traders) bot "$@" ;;
        etat) systemctl status copieur --no-pager --lines 5 || true ;;
        journal) journalctl -u copieur --no-pager --lines 60 --output cat ;;
        cles)
            lire_cles
            ecrire_reglages
            systemctl restart copieur
            bot test
            ;;
        reglages) "${EDITOR:-nano}" "$REGLAGES" && systemctl restart copieur ;;
        maj) mettre_a_jour ;;
        arret) systemctl disable --now copieur ;;
        demarre) systemctl enable --now copieur ;;
        *)
            cat <<'AIDE'
Commandes (à taper après « sudo copieur ») :
  bilan      gains et pertes, en argent fictif
  etat       est-ce qu'il tourne ?
  journal    ce qu'il a fait en dernier
  test       vérifie chaque service et vous écrit sur Telegram
  traders    vérifie les traders (quelques minutes, plusieurs centaines de requêtes)
  cles       change les clés
  reglages   ouvre tous les réglages
  maj        prend la dernière version (fait tout seul chaque jour)
  arret      arrête le copieur
  demarre    le relance
AIDE
            ;;
    esac
}

if [ "$(basename "$0")" = copieur ]; then commande "$@"; else installer; fi
exit
