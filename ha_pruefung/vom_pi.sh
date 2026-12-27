#!/usr/bin/env bash
# Startet die Home-Assistant-Prüfung vom Paperless-Pi aus: überträgt ha_pruefung.py per SSH auf das
# Home-Assistant-Gerät und führt es dort aus. Auf dem Pi selbst wird nichts geprüft und nichts geändert.
#
#   bash ~/ha-pruefung/vom_pi.sh           prüfen
#   bash ~/ha-pruefung/vom_pi.sh --neu     vorher nach dem Benutzernamen fragen
#
# Den Zugang (Benutzer, Port, Schlüsseldatei) nimmt es in dieser Reihenfolge: gemerkt vom letzten Mal, ~/.ssh/config,
# letzter SSH-Befehl zu dieser Adresse im Befehlsverlauf, sonst Nachfrage. Passwörter fragt nur ssh selbst ab, sie
# werden nicht gelesen oder gespeichert.
set -u

IP="${HA_IP:-192.168.178.104}"
ORDNER="$(cd "$(dirname "$0")" && pwd)"
SKRIPT="$ORDNER/ha_pruefung.py"
MERKER="$ORDNER/zugang"
IP_MUSTER="${IP//./\\.}"
NAME='[A-Za-z_][A-Za-z0-9._-]*'

benutzer='' port='' datei='' ziel='' woher=''

aus_merker() {
    [ -r "$MERKER" ] || return 1
    { read -r ziel; read -r port; read -r datei; } <"$MERKER"
    woher='wie beim letzten Mal'
    [ -n "$ziel" ]
}

aus_ssh_config() {
    [ -r "$HOME/.ssh/config" ] || return 1
    local name
    while read -r name; do
        if [ "$(ssh -G "$name" 2>/dev/null </dev/null | awk '$1=="hostname"{print $2; exit}')" = "$IP" ]; then
            ziel="$name" woher='aus ~/.ssh/config'
            return 0
        fi
    done < <(awk 'tolower($1)=="host"{for(i=2;i<=NF;i++) if($i !~ /[*?!]/ && $i !~ /^-/) print $i}' "$HOME/.ssh/config")
    return 1
}

aus_verlauf() {
    # 22222 ist der Zugang zum Betriebssystem darunter, dort gibt es weder Python noch die Freigabe
    local zeilen zeile
    zeilen="$(cat "$HOME/.bash_history" "$HOME/.zsh_history" 2>/dev/null | tr -d '\000' | grep -aE "$NAME@$IP_MUSTER([^0-9]|\$)" | grep -avE -- '-[pP] *22222')"
    zeile="$(tail -n 1 <<<"$zeilen")"
    benutzer="$(grep -aoE "$NAME@$IP_MUSTER" <<<"$zeile" | tail -n 1)"
    benutzer="${benutzer%@*}"
    [ -n "$benutzer" ] || return 1
    port="$(grep -aoE -- '(^| )-[pP] *[0-9]+' <<<"$zeile" | head -n 1 | tr -dc '0-9')"
    # Ein „-i“ kann auch zu einem Befehl auf der Gegenseite gehören: es zählt nur, was hier eine lesbare Datei ist
    local wert
    while read -r wert; do
        # shellcheck disable=SC2088,SC2016 # im Verlauf steht ~ oder $HOME unaufgelöst
        case "$wert" in "~/"*) wert="$HOME/${wert#\~/}" ;; '$HOME/'*) wert="$HOME/${wert#\$HOME/}" ;; esac
        if [ -f "$wert" ] && [ -r "$wert" ]; then
            datei="$wert"
            break
        fi
    done < <(grep -aoE -- '(^| )-i *[^ ]+' <<<"$zeile" | sed -E "s/^ ?-i *//; s/[\"']//g")
    ziel="$benutzer@$IP" woher='aus dem Befehlsverlauf'
}

aus_nachfrage() {
    port='' datei=''
    printf 'Benutzername für %s (leer lassen = hassio): ' "$IP" >/dev/tty 2>/dev/null || return 1
    read -r benutzer </dev/tty || return 1
    benutzer="${benutzer:-hassio}"
    if ! grep -qE "^$NAME\$" <<<"$benutzer"; then
        echo 'Das ist kein gültiger Benutzername.'
        return 1
    fi
    ziel="$benutzer@$IP" woher='eingegeben'
}

pruefe() {
    local optionen=(-o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=15)
    [ -n "$port" ] && optionen+=(-p "$port")
    [ -n "$datei" ] && optionen+=(-i "$datei")
    echo "Verbinde mit $ziel${port:+, Port $port} ($woher) …"
    # Ohne Anmeldung als root landet ein SSH-Befehl in der App bei einem Benutzer ohne Rechte auf /share, daher sudo
    # shellcheck disable=SC2016 # $(id -u) und "$c" gehören auf die Gegenseite
    ssh "${optionen[@]}" "$ziel" '
        c="umask 077; mkdir -p /share/ha-pruefung && cat > /share/ha-pruefung/ha_pruefung.neu && mv /share/ha-pruefung/ha_pruefung.neu /share/ha-pruefung/ha_pruefung.py && python3 -I /share/ha-pruefung/ha_pruefung.py"
        if [ "$(id -u)" = 0 ]; then sh -c "$c"; else sudo -n sh -c "$c"; fi' <"$SKRIPT"
}

if [ ! -s "$SKRIPT" ]; then
    echo "Es fehlt $SKRIPT – bitte die Startzeile von Claude noch einmal einfügen."
    exit 1
fi
if [ "${1:-}" = --neu ]; then
    aus_nachfrage || exit 1
else
    aus_merker || aus_ssh_config || aus_verlauf || aus_nachfrage || { echo 'Kein Zugang gefunden.'; exit 1; }
fi

pruefe
ergebnis=$?
if [ "$ergebnis" = 255 ]; then
    echo
    echo "Keine Verbindung zu $ziel. Ist der Home Assistant an und die SSH-App gestartet?"
    echo 'Mit einem anderen Benutzernamen versuchen:  bash ~/ha-pruefung/vom_pi.sh --neu'
elif [ "$ergebnis" = 0 ]; then
    (umask 077 && printf '%s\n%s\n%s\n' "$ziel" "$port" "$datei" >"$MERKER")
fi
exit "$ergebnis"
