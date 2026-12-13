"""Übersetzung der Backend-Meldungen (Deutsch -> Englisch).

Deutsch bleibt die Ausgangssprache im Code. Die Sprache einer Anfrage kommt aus dem Header
"X-Lang" (setzt das Dashboard), bei den öffentlichen Link-Seiten (/s/...) aus "Accept-Language".
LangMiddleware legt sie pro Anfrage in einer ContextVar ab; t() übersetzt dann bei Bedarf.
"""
import re
from contextvars import ContextVar

LANG: ContextVar[str] = ContextVar("lang", default="en")

EN = {
    'Ungültiger VM-Name': 'Invalid VM name',
    'Die VM muss dafür ausgeschaltet sein': 'The VM must be shut off for this',
    'virsh fehlgeschlagen': 'virsh failed',
    'ISO-Datei nicht gefunden': 'ISO file not found',
    'Keine Netzwerkkarte mit Standardroute gefunden': 'No network adapter with a default route found',
    'Ungültiges Netzwerk': 'Invalid network',
    'Das libvirt-Netzwerk „default“ (NAT) fehlt': 'The libvirt network “default” (NAT) is missing',
    'Ungültige Angaben': 'Invalid input',
    'virt-install fehlt; bitte install.sh erneut ausführen': 'virt-install is missing; please run install.sh again',
    'Ungültiger Systemtyp': 'Invalid OS type',
    'Ungültige Firmware': 'Invalid firmware',
    'UEFI-Firmware (OVMF) ist nicht installiert': 'UEFI firmware (OVMF) is not installed',
    'TPM-Emulator (swtpm) ist nicht installiert': 'TPM emulator (swtpm) is not installed',
    'Ungültiges Laufwerk': 'Invalid drive',
    'Laufwerk nicht gefunden': 'Drive not found',
    'Festplattendatei nicht gefunden': 'Disk file not found',
    'Festplatten können nur vergrößert werden': 'Disks can only be enlarged',
    'Keine ISO-Datei gewählt': 'No ISO file selected',
    'Ein CD-Laufwerk kann nur bei ausgeschalteter VM hinzugefügt werden': 'A CD drive can only be added while the VM is shut off',
    'CD-Laufwerk mit ISO-Datei hinzugefügt': 'CD drive with ISO file added',
    'CD ausgeworfen': 'CD ejected',
    'ISO-Datei eingelegt': 'ISO file inserted',
    'Ungültige Option': 'Invalid option',
    'VM konnte nicht gelöscht werden': 'VM could not be deleted',
    'virt-clone fehlt; bitte install.sh erneut ausführen': 'virt-clone is missing; please run install.sh again',
    'Ungültiger Snapshot-Name (Buchstaben, Ziffern, _ . -)': 'Invalid snapshot name (letters, digits, _ . -)',
    'Ungültige Snapshot-Aktion': 'Invalid snapshot action',
    'Ungültiger Dateiname (muss auf .iso enden, keine Sonderzeichen)': 'Invalid file name (must end in .iso, no special characters)',
    'Bitte eine http(s)-Adresse angeben': 'Please enter an http(s) address',
    'Download nicht gefunden': 'Download not found',
    'Download wird abgebrochen': 'Download is being cancelled',
    'Abgebrochen': 'Cancelled',
    'Datei existiert inzwischen bereits': 'File already exists by now',
    "Benutzername oder Passwort falsch": "Wrong username or password",
    "Sitzung zu lange aktiv, bitte neu anmelden": "Session active for too long, please sign in again",
    "Aktuelles Passwort ist falsch": "Current password is wrong",
    "Das neue Passwort muss sich vom alten unterscheiden": "The new password must differ from the old one",
    "Benutzer nicht gefunden": "User not found",
    "Benutzername existiert bereits": "Username already exists",
    "Der letzte Admin kann nicht herabgestuft werden": "The last admin cannot be demoted",
    "Du kannst dich nicht selbst loeschen": "You cannot delete yourself",
    "Der letzte Admin kann nicht geloescht werden": "The last admin cannot be deleted",
    "Nicht angemeldet": "Not signed in",
    "Sitzung ungueltig oder abgelaufen": "Session invalid or expired",
    "Benutzer existiert nicht mehr": "User no longer exists",
    "Sitzung ungültig (Passwort geändert)": "Session invalid (password changed)",
    "Keine Berechtigung": "Not permitted",
    "Zu viele Anmeldeversuche, bitte eine Minute warten": "Too many sign-in attempts, please wait a minute",
    "Ungültiger Service-Name": "Invalid service name",
    "Geschützter Systemdienst": "Protected system service",
    "Dieser Dienst darf nicht gestoppt oder deaktiviert werden (Aussperr-Schutz)": "This service must not be stopped or disabled (lock-out protection)",
    "Service nicht gefunden": "Service not found",
    "Für diesen Service läuft bereits eine Aktion": "An action is already running for this service",
    "Paketname fehlt": "Package name missing",
    "Es läuft bereits eine Wartungsaktion": "A maintenance action is already running",
    "Paketlisten aktualisiert.": "Package lists refreshed.",
    "Es gab nichts zu aktualisieren.": "There was nothing to upgrade.",
    "APT wird gerade von einem anderen Prozess verwendet (z. B. automatische Updates). Bitte später erneut versuchen.":
        "APT is in use by another process (e.g. automatic updates). Please try again later.",
    "Die Systemaktion hat zu lange gedauert": "The system action took too long",
    "Der Freigabe-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.":
        "The share helper is not set up. Run “sudo ./install.sh” in the project folder.",
    "Aktion fehlgeschlagen": "Action failed",
    "Ungültiger Ordnerpfad": "Invalid folder path",
    "Ungültiger Aufruf": "Invalid call",
    "Keine Berechtigung: Der Dienst läuft als Benutzer „dashboard“ und darf hier nicht zugreifen. "
    "Für die Speicherorte setzt „sudo ./install.sh“ die Rechte; für andere Ordner z. B. „sudo setfacl -R -m u:dashboard:rwX <Ordner>“.":
        "Not permitted: the service runs as user “dashboard” and may not access this. "
        "“sudo ./install.sh” sets the permissions for the locations; for other folders use e.g. “sudo setfacl -R -m u:dashboard:rwX <folder>”.",
    "Ungültiger Name (keine Schrägstriche, keine Steuerzeichen, kein Leerzeichen am Rand)":
        "Invalid name (no slashes, no control characters, no leading or trailing spaces)",
    "Ungültiger Pfad": "Invalid path",
    "Kein Zugriff auf diesen Pfad": "No access to this path",
    "Nicht mehr vorhanden": "No longer exists",
    "Nicht genug Speicherplatz": "Not enough disk space",
    "Name zu lang": "Name too long",
    "Bitte eine .iso-Datei wählen": "Please choose an .iso file",
    "Höchstens 30 Orte": "At most 30 locations",
    "Zu viele Laufwerksnamen": "Too many drive names",
    "Das ist keine Datei": "This is not a file",
    "Download-Links für Ordner gehen nur in den Speicherorten. Diesen Ordner stattdessen als Netzwerkfreigabe teilen.": "Download links for folders only work in the storage locations. Share this folder as a network share instead.",
    "Das ist kein Ordner": "This is not a folder",
    "Datei nicht gefunden": "File not found",
    "Ordnerstruktur zu tief": "Folder structure too deep",
    "Zielordner existiert nicht": "Target folder does not exist",
    "Nicht genug Speicherplatz auf dem Laufwerk": "Not enough space on the drive",
    "Keine Auswahl": "Nothing selected",
    "Nur Einträge aus demselben Ordner": "Only entries from the same folder",
    "Eintrag existiert nicht mehr": "Entry no longer exists",
    "Es laufen schon mehrere Kopiervorgänge, bitte warten": "Several copy operations are already running, please wait",
    "Vorgang nicht mehr vorhanden": "Operation no longer exists",
    "Link existiert nicht mehr": "Link no longer exists",
    "Ungültiger Aufruf": "Invalid call",
    "Ungültige Aktion": "Invalid action",
    "Keine VNC-Konsole": "No VNC console",
    "Ungültiger VM-Name": "Invalid VM name",
    "Ungültige VM-Aktion": "Invalid VM action",
    "Die VM läuft nicht": "The VM is not running",
    "Die VM hat keine lokale VNC-Konsole": "The VM has no local VNC console",
    "VS-Code-Tunnel ist nicht konfiguriert; installiere das Projekt erneut": "VS Code tunnel is not configured; reinstall the project",
    "Ungültige VS-Code-Tunnel-Konfiguration": "Invalid VS Code tunnel configuration",
    "VS-Code-Tunnel-Dienst konnte nicht gestoppt werden": "The VS Code tunnel service could not be stopped",
    "VS-Code-Tunnel-Dienst konnte nicht gestartet werden": "The VS Code tunnel service could not be started",
    "Der Tunnel-Prozess lässt sich nicht beenden": "The tunnel process cannot be stopped",
    "Ungültige Tunnel-Aktion": "Invalid tunnel action",
    "VS-Code-Tunnel ist bereits verbunden": "VS Code tunnel is already connected",
    "VS-Code-Tunnel gestoppt": "VS Code tunnel stopped",
    "VS-Code-Tunnel wird neu gestartet": "VS Code tunnel is restarting",
    "VS-Code-Tunnel wird gestartet": "VS Code tunnel is starting",
    "Eine APT-Aktion läuft bereits": "An APT operation is already running",
    "Update-Liste konnte nicht gelesen werden": "The update list could not be read",
    "Keine Updates verfügbar": "No updates available",
    "Ungültiger Suchmodus": "Invalid search mode",
    "Ungültiger Suchbegriff": "Invalid search term",
    "Bitte einen Suchbegriff eingeben": "Please enter a search term",
    "Paketsuche fehlgeschlagen": "Package search failed",
    "Ungültiger Paketname": "Invalid package name",
    "Paket nicht gefunden": "Package not found",
    "Aktion erfolgreich": "Action successful",
    "Ungültige APT-Aktion": "Invalid APT action",
    "Samba ist nicht installiert (sudo apt install samba, danach sudo ./install.sh)": "Samba is not installed (sudo apt install samba, then sudo ./install.sh)",
    "Konfiguration ungültig: Speicherorte müssen absolute Pfade sein": "Invalid configuration: locations must be absolute paths",
    "Konfiguration ungültig: Besitzer": "Invalid configuration: owner",
    "Konfiguration ungültig: erlaubte Netze": "Invalid configuration: allowed networks",
    "Der Ordner existiert nicht": "The folder does not exist",
    "Systemverzeichnisse wie /proc, /sys, /dev und /run können nicht freigegeben werden": "System folders such as /proc, /sys, /dev and /run cannot be shared",
    "Dieser Ordner gehört zum Dashboard selbst und kann nicht freigegeben werden": "This folder belongs to the dashboard itself and cannot be shared",
    "Ungültige Freigabe": "Invalid share",
    "Ungültiger Freigabename (Buchstaben, Ziffern, _ . -, max. 32 Zeichen)": "Invalid share name (letters, digits, _ . -, max. 32 characters)",
    "Ungültige Zugriffsart": "Invalid access type",
    "Ungültiger Kommentar": "Invalid comment",
    "Freigaben ohne Passwort sind nur lesbar. Zum Schreiben „Nur mit Anmeldung“ wählen.": "Shares without a password are read-only. To allow writing, choose “Sign-in only”.",
    "Bitte mindestens einen Freigabe-Benutzer wählen": "Please choose at least one share user",
    "Ungültiger Benutzername": "Invalid username",
    "Dieser Ordner enthält Systemdateien oder deinen Home-Ordner: nur mit Anmeldung und nur lesen möglich.": "This folder contains system files or your home folder: only sign-in and read-only access are possible.",
    "Keine aktive ufw-Firewall gefunden, es ist nichts zu öffnen": "No active ufw firewall found, nothing to open",
    "Ungültige Eingabe": "Invalid input",
    "Zu viele Freigaben": "Too many shares",
    "Ungültiger Freigabename": "Invalid share name",
    "Freigabe nicht gefunden": "Share not found",
    "Dieses Konto existiert auf dem Server nicht": "This account does not exist on the server",
    "Für dieses Konto sind keine Freigabe-Zugänge erlaubt": "Share access is not allowed for this account",
    "Das Passwort muss 10 bis 128 Zeichen lang sein": "The password must be 10 to 128 characters long",
    "Freigabe-Benutzer nicht gefunden": "Share user not found",
    "Samba nicht installiert, Freigaben bleiben nicht verfügbar": "Samba not installed, shares remain unavailable",
    "Externe Laufwerke": "External drives",
    "Ungültiger Laufwerksname": "Invalid drive name",
    "Laufwerk nicht gefunden (abgezogen?)": "Drive not found (unplugged?)",
    "Laufwerk ist bereits eingebunden": "Drive is already mounted",
    "Laufwerk eingebunden": "Drive mounted",
    "Das Laufwerk wird bereits vom System verwendet": "The drive is already in use by the system",
    "Kein freier Ordnername unter /media/usb": "No free folder name under /media/usb",
    "Nur lesend eingebunden: Windows hat das Laufwerk nicht sauber getrennt. Unter Windows „Herunterfahren“ (nicht Ruhezustand) wählen und es dort sicher entfernen.":
        "Mounted read-only: Windows did not disconnect the drive cleanly. In Windows choose “Shut down” (not hibernate) and remove it safely there.",
    "Das Laufwerk wird vom System verwendet und kann hier nicht ausgeworfen werden": "The drive is used by the system and cannot be ejected here",
    "Das Laufwerk wird gerade noch benutzt (offene Datei, laufende Übertragung oder Terminal in diesem Ordner)":
        "The drive is still in use (open file, running transfer or a terminal in this folder)",
    "Ausgehängt; eine andere Partition dieses Laufwerks ist noch eingebunden": "Unmounted; another partition of this drive is still mounted",
    "Laufwerk kann jetzt abgezogen werden": "The drive can be unplugged now",
    "Der Firewall-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.": "The firewall helper is not set up. Run “sudo ./install.sh” in the project folder.",
    "Diese Änderung kann dich aussperren": "This change can lock you out",
    "Ohne Firewall sind alle lauschenden Dienste aus dem Netzwerk erreichbar": "Without the firewall, every listening service is reachable from the network",
    "Ausgehend sperren unterbricht Updates, DNS und alles, was der Server selbst abruft, solange es keine passenden Regeln gibt": "Blocking outgoing traffic breaks updates, DNS and everything the server fetches itself, unless there are matching rules",
    "Eingehend erlauben öffnet alle lauschenden Dienste für das Netzwerk": "Allowing incoming traffic opens every listening service to the network",
    "Die Regelliste hat sich inzwischen geändert. Bitte neu laden.": "The rule list has changed in the meantime. Please reload.",
    "Ungültige Regelnummer": "Invalid rule number",
    "Ungültige Aktion": "Invalid action",
    "Ungültiges Protokoll": "Invalid protocol",
    "Ungültiger Port (z. B. 8080, 80,443 oder 6000:6010)": "Invalid port (e.g. 8080, 80,443 or 6000:6010)",
    "Ports müssen zwischen 1 und 65535 liegen (Bereiche aufsteigend)": "Ports must be between 1 and 65535 (ranges ascending)",
    "Für Portlisten und -bereiche bitte TCP oder UDP wählen": "For port lists and ranges please choose TCP or UDP",
    "Ungültige Quelle (IP-Adresse oder Netz, z. B. 192.168.1.0/24)": "Invalid source (IP address or network, e.g. 192.168.1.0/24)",
    "Kommentar: höchstens 60 Zeichen, ohne Anführungszeichen und Steuerzeichen": "Comment: at most 60 characters, without quotes or control characters",
    "Ungültige Standardregel": "Invalid default policy",
    "Ungültige Protokollstufe": "Invalid logging level",
    "Regel angelegt": "Rule added",
    "Zugriff geändert": "Access changed",
    "Ungültige Auswahl": "Invalid choice",
    "Regel gelöscht": "Rule deleted",
    "Firewall eingeschaltet": "Firewall enabled",
    "Firewall ausgeschaltet": "Firewall disabled",
    "Standardregel gesetzt": "Default policy set",
    "Protokollierung geändert": "Logging changed",
    "Die Datei ist zu groß für den Editor (höchstens 2 MB)": "The file is too large for the editor (max. 2 MB)",
    "Keine Textdatei (oder nicht UTF-8): kann nicht bearbeitet werden": "Not a text file (or not UTF-8): cannot be edited",
    "Die Datei wurde inzwischen geändert": "The file has been changed in the meantime",
    "Kein freier Name gefunden": "No free name found",
    "Nur ZIP- und TAR-Archive können entpackt werden": "Only ZIP and TAR archives can be extracted",
    "Einige Einträge wurden übersprungen (unsichere Pfade, Verweise oder doppelt)": "Some entries were skipped (unsafe paths, links or duplicates)",
    "Archiv ist beschädigt, verschlüsselt oder wird nicht unterstützt": "The archive is damaged, encrypted or not supported",
    "Das Laufwerk ließ sich nicht wieder verbinden. Bitte abziehen und neu einstecken.": "Could not reconnect the drive. Please unplug it and plug it back in.",
    "Das Laufwerk meldet sich nicht. Bitte abziehen und neu einstecken.": "The drive does not respond. Please unplug it and plug it back in.",
    "Aus der Liste entfernt": "Removed from list",
    "Ein Kopier- oder Verschiebevorgang benutzt dieses Laufwerk noch. Bitte warten oder ihn abbrechen.":
        "A copy or move operation is still using this drive. Please wait or cancel it.",
    "Der Laufwerks-Helfer ist nicht eingerichtet. Im Projektordner „sudo ./install.sh“ ausführen.":
        "The drive helper is not set up. Run “sudo ./install.sh” in the project folder.",
    "Muss als root laufen (per sudo)": "Must run as root (via sudo)",
    "Geteilte Datei": "Shared file",
    "Link nicht verfügbar": "Link not available",
    "Funktion nicht installiert": "Feature not installed",
    "Dieser Link ist ungültig oder abgelaufen.": "This link is invalid or has expired.",
    "Passwort erforderlich": "Password required",
    "Dieser Link ist geschützt.": "This link is protected.",
    "Passwort": "Password",
    "Öffnen": "Open",
    "Das Passwort ist falsch.": "The password is wrong.",
    "Ordner mit {n} Einträgen. Der Download enthält alle Dateien und Unterordner als ZIP.":
        "Folder with {n} entries. The download contains all files and subfolders as ZIP.",
    "Als ZIP herunterladen": "Download as ZIP",
    "Herunterladen": "Download",
}

# Meldungen mit eingesetzten Werten: (Muster, englische Vorlage mit \1, \2 …)
PATTERNS = [(re.compile(p, re.S), e) for p, e in [
    ('^VM „(.*)“ gelöscht$', 'VM “\\1” deleted'),
    ('^VM „(.*)“ gelöscht, (\\d+) Festplatte\\(n\\) entfernt$', 'VM “\\1” deleted, \\2 disk(s) removed'),
    ('^VM „(.*)“ gelöscht, (\\d+) Festplatte\\(n\\) entfernt; behalten \\(außerhalb von (\\S+) oder noch benutzt\\): (.*)$', 'VM “\\1” deleted, \\2 disk(s) removed; kept (outside \\3 or still in use): \\4'),
    ('^VM „(.*)“ gelöscht; behalten \\(außerhalb von (\\S+) oder noch benutzt\\): (.*)$', 'VM “\\1” deleted; kept (outside \\2 or still in use): \\3'),
    ('^CPU-Kerne: erlaubt sind (\\d+) bis (\\d+)$', 'CPU cores: allowed are \\1 to \\2'),
    ('^Arbeitsspeicher \\(MB\\): erlaubt sind (\\d+) bis (\\d+)$', 'Memory (MB): allowed are \\1 to \\2'),
    ('^Festplatte \\(GB\\): erlaubt sind (\\d+) bis (\\d+)$', 'Disk (GB): allowed are \\1 to \\2'),
    ('^Ungültiger Wert für CPU-Kerne$', 'Invalid value for CPU cores'),
    ('^Ungültiger Wert für Arbeitsspeicher \\(MB\\)$', 'Invalid value for memory (MB)'),
    ('^Ungültiger Wert für Festplatte \\(GB\\)$', 'Invalid value for disk (GB)'),
    ('^Eine VM „(.*)“ gibt es bereits$', 'A VM “\\1” already exists'),
    ('^Ungültiger Wert für (.*)$', 'Invalid value for \\1'),
    ('^Die Datei (.*) existiert bereits$', 'The file \\1 already exists'),
    ('^VM „(.*)“ angelegt und gestartet\\. Die Installation läuft in der Konsole\\.$', 'VM “\\1” created and started. The installation runs in the console.'),
    ('^„(.*)“: (\\d+) CPU-Kerne, (\\d+) MB Arbeitsspeicher$', '“\\1”: \\2 CPU cores, \\3 MB memory'),
    ('^Festplatte (\\S+) auf (\\d+) GB vergrößert\\. Die Partition in der VM muss noch erweitert werden\\.$', 'Disk \\1 enlarged to \\2 GB. The partition inside the VM still has to be extended.'),
    ('^„(.*)“ als „(.*)“ geklont$', '“\\1” cloned as “\\2”'),
    ('^Snapshot „(.*)“ erstellt$', 'Snapshot “\\1” created'),
    ('^Auf Snapshot „(.*)“ zurückgesetzt$', 'Reverted to snapshot “\\1”'),
    ('^Snapshot „(.*)“ gelöscht$', 'Snapshot “\\1” deleted'),
    ('^Nur ISO-Dateien in (.*) können hier gelöscht werden$', 'Only ISO files in \\1 can be deleted here'),
    ('^Die ISO-Datei ist noch eingelegt in: (.*)$', 'The ISO file is still inserted in: \\1'),
    ('^„(.*)“ gelöscht$', '“\\1” deleted'),
    ('^„(.*)“ hochgeladen$', '“\\1” uploaded'),
    ('^Download von „(.*)“ gestartet$', 'Download of “\\1” started'),
    ('^„(.*)“ liegt bereits im ISO-Ordner$', '“\\1” is already in the ISO folder'),
    ('^„(.*)“ wird in den ISO-Ordner kopiert$', 'Copying “\\1” to the ISO folder'),
    ('^ISO-Ordner (.*) fehlt oder ist nicht beschreibbar; bitte install\\.sh erneut ausführen$', 'ISO folder \\1 is missing or not writable; please run install.sh again'),
    ('^Speichern fehlgeschlagen: (.*)$', 'Saving failed: \\1'),
    (r"^(.*) \(Port (\d+)\) wäre danach nicht mehr erreichbar$", r"\1 (port \2) would no longer be reachable afterwards"),
    (r"^ufw meldet einen Fehler: (.*)$", r"ufw reports an error: \1"),
    (r"^„(.*)“ existiert nicht mehr$", r"“\1” no longer exists"),
    (r"^„(.*)“ ist geschützt und kann nicht geändert werden$", r"“\1” is protected and cannot be changed"),
    (r"^„(.*)“ ist als Netzwerkfreigabe „(.*)“ eingerichtet \(oder enthält eine\)\. Bitte zuerst die Freigabe entfernen\.$",
     r"“\1” is set up as network share “\2” (or contains one). Please remove the share first."),
    (r"^„(.*)“: Ungültiger Name$", r"“\1”: invalid name"),
    (r"^„(.*)“: (.*) ist kein vorhandener Ordner$", r"“\1”: \2 is not an existing folder"),
    (r"^„(.*)“ existiert bereits als Datei$", r"“\1” already exists as a file"),
    (r"^„(.*)“ existiert bereits$", r"“\1” already exists"),
    (r"^„(.*)“ ist ein Ordner oder Verweis und kann nicht überschrieben werden$", r"“\1” is a folder or link and cannot be overwritten"),
    (r"^„(.*)“ kann nicht in sich selbst eingefügt werden$", r"“\1” cannot be pasted into itself"),
    (r"^Existiert im Zielordner bereits: (.*)$", r"Already exists in the target folder: \1"),
    (r"^Konfiguration (.*) ist ungültig \(sudo \./install\.sh ausführen\)$", r"Configuration \1 is invalid (run sudo ./install.sh)"),
    (r"^Dateisystemfehler: (.*)$", r"File system error: \1"),
    (r"^Unerwarteter Fehler: (.*)$", r"Unexpected error: \1"),
    (r"^Systemhelfer nicht verfügbar: (.*)$", r"System helper not available: \1"),
    (r"^Systemhelfer beendet mit Exit-Code (\d+)$", r"System helper exited with code \1"),
    (r"^Paketlisten aktualisiert\. (\d+) Quelle\(n\) nicht erreichbar\.$", r"Package lists refreshed. \1 source(s) not reachable."),
    (r"^(\d+) Paket\(e\) aktualisiert\.$", r"\1 package(s) upgraded."),
    (r"^„(.*)“ installiert\.$", r"“\1” installed."),
    (r"^„(.*)“ entfernt\.$", r"“\1” removed."),
    (r"^Abbruch mit Exit-Code (-?\d+)$", r"Aborted with exit code \1"),
    (r"^Dateisystem „(.*)“ wird nicht unterstützt$", r"File system “\1” is not supported"),
    (r"^Einbinden fehlgeschlagen: (.*)$", r"Mounting failed: \1"),
    (r"^Aushängen fehlgeschlagen: (.*)$", r"Unmounting failed: \1"),
    (r"^Auf dem Laufwerk ist die Netzwerkfreigabe „(.*)“ eingerichtet\. Bitte zuerst die Freigabe beenden\.$",
     r"The network share “\1” is set up on this drive. Please stop the share first."),
    (r"^Programm nicht gefunden: (.*)$", r"Program not found: \1"),
    (r"^Zeitüberschreitung bei: (.*)$", r"Timeout while running: \1"),
    (r"^Befehl fehlgeschlagen \(Exit-Code (-?\d+)\)$", r"Command failed (exit code \1)"),
    (r"^VM-Name kann nicht sicher verwaltet werden: (.*)$", r"VM name cannot be managed safely: \1"),
    (r"^APT-Sperrdatei kann nicht geöffnet werden: (.*)$", r"APT lock file cannot be opened: \1"),
    (r"^APT-Sperre kann nicht gesetzt werden: (.*)$", r"APT lock cannot be set: \1"),
    (r"^APT-Aktion fehlgeschlagen \(Exit-Code (-?\d+)\)$", r"APT operation failed (exit code \1)"),
    (r"^Besitzer (.*) existiert nicht$", r"Owner \1 does not exist"),
    (r"^„(.*)“ ist kein Freigabe-Benutzer \(zuerst unter Freigaben anlegen\)$", r"“\1” is not a share user (create it under Shares first)"),
    (r"^Samba lehnt die Konfiguration ab: (.*)$", r"Samba rejects the configuration: \1"),
    (r"^Samba-Dienst konnte nicht gestartet werden: (.*)$", r"The Samba service could not be started: \1"),
    (r"^ufw konnte die Regel nicht anlegen: (.*)$", r"ufw could not create the rule: \1"),
    (r"^Port 445 geöffnet für (.*)$", r"Port 445 opened for \1"),
    (r"^Dieser Ordner ist bereits als „(.*)“ freigegeben$", r"This folder is already shared as “\1”"),
    (r"^Der Ordner überschneidet sich mit der Freigabe „(.*)“$", r"The folder overlaps with the share “\1”"),
    (r"^Freigabe „(.*)“ gespeichert$", r"Share “\1” saved"),
    (r"^Freigabe „(.*)“ entfernt$", r"Share “\1” removed"),
    (r"^Passwort konnte nicht gesetzt werden: (.*)$", r"Password could not be set: \1"),
    (r"^Freigabe-Passwort für (.*) gesetzt$", r"Share password set for \1"),
    (r"^Der Benutzer wird noch von diesen Freigaben verwendet: (.*)$", r"The user is still used by these shares: \1"),
    (r"^Benutzer konnte nicht entfernt werden: (.*)$", r"User could not be removed: \1"),
    (r"^Freigabe-Benutzer (.*) entfernt$", r"Share user \1 removed"),
    (r"^Samba eingerichtet, (\d+) Freigabe\(n\) aktiv$", r"Samba set up, \1 share(s) active"),
    (r"^Autostart-Status: unbekannt \(dieser Dienst unterstützt evtl\. keinen Autostart\)$", r"Autostart status: unknown (this service may not support autostart)"),
    (r"^Autostart-Status: (.*) \(dieser Dienst unterstützt evtl\. keinen Autostart\)$", r"Autostart status: \1 (this service may not support autostart)"),
    (r"^Zustand nach 10 s: (.*)$", r"State after 10 s: \1"),
    (r"^Systemhelfer beendet mit Exit-Code (-?\d+)$", r"System helper exited with code \1"),
    (r"^Freigabe „(.*)“ übersprungen: (.*)$", r"Share “\1” skipped: \2"),
]]


def pick(x_lang: str | None, accept: str | None, public: bool) -> str:
    if x_lang in ("de", "en"):
        return x_lang
    if public:
        first = (accept or "").split(",")[0].strip().lower()
        return "de" if first.startswith("de") else "en"
    return "en"


def t(text, lang: str | None = None, **vars):
    if not isinstance(text, str):
        return text
    if (lang or LANG.get()) == "en":
        if text in EN:
            text = EN[text]
        else:
            for rx, en in PATTERNS:
                m = rx.match(text)
                if m:
                    text = m.expand(en)
                    break
    return text.format(**vars) if vars else text


MSG_KEYS = ("message", "error", "summary")


def translate_msgs(data):
    if LANG.get() != "en":
        return data
    if isinstance(data, dict):
        return {k: t(v) if k in MSG_KEYS and isinstance(v, str) else translate_msgs(v) for k, v in data.items()}
    if isinstance(data, list):
        return [translate_msgs(x) for x in data]
    return data


class LangMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        h = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        token = LANG.set(pick(h.get("x-lang"), h.get("accept-language"), scope.get("path", "").startswith("/s/")))
        try:
            await self.app(scope, receive, send)
        finally:
            LANG.reset(token)
