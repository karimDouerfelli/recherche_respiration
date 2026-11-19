"""
========================================================================================
CARTOGRAPHIE PULMONAIRE TEMPS REEL - 5 BALISES NORDIC nRF52811
========================================================================================
Les 5 balises occupent 5 colonnes fixes de la cartographie, de gauche a droite :

      HJ180        HJ2        HJ3        HJ4        HJ5
    (gauche)                (centre)              (droite)

Tout est en DIRECT : il n'y a plus d'enregistrement zone par zone. Chaque colonne
est coloree en continu par l'aire d'inspiration mesuree sur la balise correspondante,
recalculee toutes les 0.5 s sur une fenetre glissante de 20 s.

Chaine de traitement, identique a poumons-5pos.py :
    reechantillonnage 20 Hz -> filtre median 5 -> passe-bande 0.15-0.80 Hz
    -> aire sous la courbe pendant l'inspiration (creux -> pic), mediane des cycles

Commandes : [Espace] pause  [S] capture PNG  [R] remise a zero de l'echelle
            [Fermeture de la fenetre] sauvegarde automatique des CSV
Usage :
    python cartographie_5_balises.py              -> les 5 voies
    python cartographie_5_balises.py HJ3 HJ4      -> uniquement HJ3 et HJ4
    python cartographie_5_balises.py --simu       -> demonstration sans Bluetooth
========================================================================================
"""

import asyncio
from collections import deque
import os
import struct
import sys
import threading
import time

import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import numpy as np
import pandas as pd
from matplotlib.path import Path
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.widgets import Button
from scipy.integrate import trapezoid
from scipy.signal import butter, filtfilt, find_peaks, medfilt

try:
    from bleak import BleakClient, BleakScanner
    BLEAK_DISPONIBLE = True
except ImportError:
    BLEAK_DISPONIBLE = False

# ======================================================================================
# 1. CONFIGURATION
# ======================================================================================
UUID_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"

# L'ORDRE DE CETTE LISTE EST L'ORDRE DES COLONNES, DE GAUCHE A DROITE.
BALISES = [
    {"cle": "HJ180", "nom_ble": "HJ180_Respiration", "adresse": "DF:A8:C6:67:83:DF",
     "couleur": "#3987e5", "style": "-",                          "zone": "Lateral gauche", "zone_court": "Lat. G"},
    {"cle": "HJ2",   "nom_ble": "HJ2_Respiration",   "adresse": "F9:5A:51:2D:0D:C8",
     "couleur": "#d95926", "style": "--",                         "zone": "Para-median gauche", "zone_court": "Para G"},
    {"cle": "HJ3",   "nom_ble": "HJ3_Respiration",   "adresse": None,
     "couleur": "#199e70", "style": "-.",                         "zone": "Median / sternum", "zone_court": "Median"},
    {"cle": "HJ4",   "nom_ble": "HJ4_Respiration",   "adresse": "E4:21:61:62:8E:BA",
     "couleur": "#c98500", "style": ":",                          "zone": "Para-median droit", "zone_court": "Para D"},
    {"cle": "HJ5",   "nom_ble": "HJ5_Respiration",   "adresse": None,
     "couleur": "#d55181", "style": (0, (9, 2, 1, 2, 1, 2)),      "zone": "Lateral droit", "zone_court": "Lat. D"},
]

FS_REEL = 40.0                # Hz, cadence nominale des balises
FS_CIBLE = 20.0               # Hz, reechantillonnage commun (comme poumons-5pos.py)
BANDE_RESP = (0.15, 0.80)     # Hz, bande respiratoire (9 a 48 resp/min)
AGREGATION = "mediane"        # "mediane" ou "moyenne"

FENETRE_AFFICHAGE = 15.0      # s, largeur des courbes a l'ecran
FENETRE_ANALYSE = 20.0        # s, fenetre glissante pour l'aire d'inspiration
PERIODE_ANALYSE = 0.5         # s, cadence de recalcul des aires
TAILLE_BUFFER = int(FS_REEL * 40.0)

ATTENTE_MAX_SECONDES = 45.0
MIN_BALISES = 1
MODE_STRICT = False
DELAI_ENTRE_CONNEXIONS = 1.2

DECROISSANCE_MAX = 0.999      # oubli lent du maximum servant a normaliser les couleurs

REP_BASE = os.path.dirname(os.path.abspath(__file__))

C_GRILLE = "#252836"
C_TEXTE_DOUX = "#a8b2c1"

# ======================================================================================
# 2. ETAT PARTAGE
# ======================================================================================
cles_actives = []
temps_buf, rssi_buf, historiques, infos = {}, {}, {}, {}

verrou = threading.Lock()
is_running = True
is_paused = False
mode_simu = False
t_debut = time.time()
message_scan = "Recherche des balises..."


def _init_voie(cle):
    temps_buf[cle] = deque(maxlen=TAILLE_BUFFER)
    rssi_buf[cle] = deque(maxlen=TAILLE_BUFFER)
    historiques[cle] = []
    infos[cle] = {"nom": cle, "adresse": "-", "etat": "En attente", "total": 0,
                  "debit": 0.0, "aire": 0.0, "rpm": None}


# ======================================================================================
# 3. TRAITEMENT DU SIGNAL (formules identiques a poumons-5pos.py)
# ======================================================================================
def reechantillonner(t, x, fs=FS_CIBLE):
    """Interpole le signal sur une grille temporelle reguliere a fs Hz."""
    t_uniq, idx = np.unique(t, return_index=True)
    x_uniq = np.asarray(x)[idx]
    if len(t_uniq) < 2 or t_uniq[-1] <= t_uniq[0]:
        return np.asarray(t), np.asarray(x)
    t_reg = np.arange(0, t_uniq[-1] - t_uniq[0], 1.0 / fs)
    return t_reg, np.interp(t_reg, t_uniq - t_uniq[0], x_uniq)


def filtre_passe_bande(data, lowcut=BANDE_RESP[0], highcut=BANDE_RESP[1],
                       fs=FS_CIBLE, order=3):
    nyq = 0.5 * fs
    b, a = butter(order, [lowcut / nyq, highcut / nyq], btype="band")
    return filtfilt(b, a, data)


def calculer_aire_inspiration(t, signal, fs=FS_CIBLE):
    """
    Integre l'aire sous la courbe uniquement pendant l'inspiration (creux -> pic).
    Retourne (aire, indices des creux, indices des pics).
    """
    if len(signal) < int(fs * 3.5):
        return 0.0, [], []

    creux, _ = find_peaks(-signal, distance=int(fs * 1.5))
    aires, pics_indices = [], []

    for i in range(len(creux) - 1):
        a, b = creux[i], creux[i + 1]
        seg_t, seg_s = t[a:b + 1], signal[a:b + 1]
        ipic = int(np.argmax(seg_s))
        pics_indices.append(a + ipic)

        seg_t_inspi, seg_s_inspi = seg_t[:ipic + 1], seg_s[:ipic + 1]
        if len(seg_t_inspi) >= 2:
            aires.append(trapezoid(seg_s_inspi - seg_s_inspi[0], seg_t_inspi))

    if not aires:
        return 0.0, creux, pics_indices

    aire = float(np.median(aires) if AGREGATION == "mediane" else np.mean(aires))
    return max(0.0, aire), creux, pics_indices


def analyser_voie(t_arr, y_arr):
    """Chaine complete sur une fenetre glissante. Retourne (t, signal, aire, rpm)."""
    if len(t_arr) < int(FS_REEL * 4.0):
        return None, None, 0.0, None

    t_fin = t_arr[-1]
    masque = t_arr >= (t_fin - FENETRE_ANALYSE)
    t_f, y_f = t_arr[masque], y_arr[masque]

    t_reg, r_reg = reechantillonner(t_f, y_f, FS_CIBLE)
    if len(r_reg) < 25:
        return None, None, 0.0, None

    r_propre = medfilt(r_reg, kernel_size=5)
    try:
        sig = filtre_passe_bande(r_propre, fs=FS_CIBLE)
    except Exception:
        return None, None, 0.0, None

    aire, creux, pics = calculer_aire_inspiration(t_reg, sig, FS_CIBLE)

    rpm = None
    if len(creux) >= 2:
        duree = t_reg[creux[-1]] - t_reg[creux[0]]
        if duree > 0:
            rpm = ((len(creux) - 1) / duree) * 60.0

    return t_f[0] + t_reg, sig, aire, rpm


# ======================================================================================
# 4. GEOMETRIE DES POUMONS
# ======================================================================================
Y_BASE, Y_APEX = 1.30, 9.30


def _largeur_poumon(y):
    """Largeur du poumon a la hauteur y : apex etroit, base large."""
    return 3.15 * np.clip(1.0 - ((y - 3.2) / 7.4) ** 2, 1e-6, None) ** 0.95


def _bord_interne(y):
    """Bord mediastinal, legerement incline vers l'exterieur en montant.

    L'ecart entre les deux poumons reste etroit : la colonne centrale doit
    disposer d'assez de surface pour etre lisible.
    """
    t = np.clip((y - Y_BASE) / (Y_APEX - Y_BASE), 0.0, 1.0)
    return 0.10 + 0.40 * t ** 1.25


def _lobe(cote, n=240):
    """Contour d'un poumon. cote = -1 (gauche a l'ecran) ou +1 (droit).

    Les deux poumons sont symetriques : sans savoir de quel cote le patient est
    filme, dessiner l'encoche cardiaque imposerait une orientation arbitraire.
    """
    # Bord interne, de la base vers l'apex
    y_int = np.linspace(Y_BASE, Y_APEX, n)
    x_int = _bord_interne(y_int)

    # Apex arrondi
    w_apex = _largeur_poumon(Y_APEX)
    cx = x_int[-1] + w_apex / 2.0
    ang = np.linspace(np.pi, 0.0, 48)
    x_apex = cx + (w_apex / 2.0) * np.cos(ang)
    y_apex = Y_APEX + (w_apex / 2.0) * 0.8 * np.sin(ang)

    # Bord externe, de l'apex vers la base
    y_ext = np.linspace(Y_APEX, 0.62, n)
    x_ext = _bord_interne(y_ext) + _largeur_poumon(y_ext)

    # Diaphragme : remonte du recessus costo-diaphragmatique vers le mediastin
    u = np.linspace(0.0, 1.0, 64)
    x_dia = x_ext[-1] + u * (x_int[0] - x_ext[-1])
    y_dia = (y_ext[-1] + (y_int[0] - y_ext[-1]) * u ** 1.7
             + 0.26 * np.sin(np.pi * u))

    xs = np.concatenate([x_int, x_apex, x_ext, x_dia])
    ys = np.concatenate([y_int, y_apex, y_ext, y_dia])
    return np.column_stack([cote * xs, ys])


def chemin_poumons():
    """Chemin compose des deux poumons, utilise pour decouper les colonnes."""
    verts, codes = [], []
    for cote in (-1, 1):
        lobe = _lobe(cote)
        verts.extend(lobe.tolist())
        verts.append(lobe[0].tolist())
        codes.extend([Path.MOVETO] + [Path.LINETO] * (len(lobe) - 1) + [Path.CLOSEPOLY])
    return Path(np.array(verts), codes)


def colormap_inspiration():
    """Rampe sequentielle sombre -> clair : plus l'aire est grande, plus c'est lumineux.

    Une rampe divergente (type coolwarm) ferait croire a deux poles opposes autour
    d'un milieu neutre, alors que l'aire d'inspiration est une simple magnitude.
    """
    return mcolors.LinearSegmentedColormap.from_list(
        "inspiration", ["#161a24", "#1b4a6e", "#1d7fa8", "#35b3b0", "#9ee493"])


# ======================================================================================
# 5. ACQUISITION BLUETOOTH
# ======================================================================================
def _identifier(nom, adresse, cibles, deja_pris):
    nom_l = (nom or "").lower()
    adresse_u = (adresse or "").upper()
    for b in cibles:
        if b["cle"] not in deja_pris and b["adresse"] \
                and adresse_u == b["adresse"].upper():
            return b["cle"]
    for b in cibles:
        if b["cle"] not in deja_pris and nom_l == b["nom_ble"].lower():
            return b["cle"]
    for b in cibles:
        if b["cle"] not in deja_pris and b["cle"].lower() in nom_l:
            return b["cle"]
    return None


def _ajouter(cle, rssi):
    t_abs = time.time()
    t_rel = t_abs - t_debut
    with verrou:
        temps_buf[cle].append(t_rel)
        rssi_buf[cle].append(rssi)
        historiques[cle].append((t_abs, t_rel, rssi))
        infos[cle]["total"] += 1


def worker_bluetooth(cibles):
    global message_scan

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def client_module(cle, dev, index):
        invalides = [0]

        def notification_cb(sender, data):
            if len(data) != 4:
                invalides[0] += 1
                return
            val = struct.unpack("<i", data)[0]
            # Garde-fou : un RSSI plausible est compris entre -120 et 0 dBm
            if val < -120 or val >= 0:
                with verrou:
                    if not rssi_buf[cle]:
                        return
                    val = rssi_buf[cle][-1]
            _ajouter(cle, val)

        await asyncio.sleep(index * DELAI_ENTRE_CONNEXIONS)

        while is_running:
            try:
                with verrou:
                    infos[cle]["etat"] = "Connexion..."
                print(f"[BLE] Connexion a {cle} [{dev.address}]...")
                async with BleakClient(dev, timeout=15.0) as client:
                    with verrou:
                        infos[cle]["etat"] = "Connectee"
                    print(f"[OK] {cle} connectee.")
                    await client.start_notify(UUID_CHAR, notification_cb)
                    while is_running and client.is_connected:
                        await asyncio.sleep(0.08)
                    try:
                        await client.stop_notify(UUID_CHAR)
                    except Exception:
                        pass
                if not is_running:
                    with verrou:
                        infos[cle]["etat"] = "Terminee"
                    if invalides[0]:
                        print(f"[NOTE] {cle} : {invalides[0]} paquet(s) ignore(s).")
                    return
                with verrou:
                    infos[cle]["etat"] = "Perdue"
            except Exception as e:
                if not is_running:
                    return
                with verrou:
                    infos[cle]["etat"] = "Deconnectee"
                print(f"[ATTENTION] {cle} : {e}. Nouvelle tentative dans 2 s...")
                await asyncio.sleep(2.0)

    async def scan_et_connexion():
        global message_scan

        trouvees = {}
        t0 = time.time()
        while is_running:
            try:
                vus = await BleakScanner.discover(timeout=3.5, return_adv=True)
            except Exception as e:
                print(f"[SCAN] Erreur temporaire : {e}")
                await asyncio.sleep(1.0)
                continue

            for dev, adv in sorted(vus.values(), key=lambda t: -t[1].rssi):
                nom = adv.local_name or dev.name or ""
                cle = _identifier(nom, dev.address, cibles, trouvees)
                if cle and cle not in trouvees:
                    trouvees[cle] = (dev, nom or f"{cle}_Respiration")
                    print(f"  --> [TROUVEE] {cle} : {nom} [{dev.address}] {adv.rssi} dBm")

            manquantes = [b["cle"] for b in cibles if b["cle"] not in trouvees]
            with verrou:
                message_scan = (f"Scan : {len(trouvees)}/{len(cibles)} balises. "
                                f"Absentes : {', '.join(manquantes) or 'aucune'}")
            if not manquantes:
                break
            ecoule = time.time() - t0
            if not MODE_STRICT and ecoule >= ATTENTE_MAX_SECONDES:
                if len(trouvees) >= MIN_BALISES:
                    print(f"[INFO] Demarrage avec {len(trouvees)} balise(s). "
                          f"Absentes : {', '.join(manquantes)}")
                    break
                print("[ERREUR] Aucune balise detectee.")
                return
            print(f"[SCAN] En attente ({ecoule:.0f}s) : {', '.join(manquantes)}")
            await asyncio.sleep(1.5)

        if not is_running or not trouvees:
            return

        ordre = [b["cle"] for b in cibles if b["cle"] in trouvees]
        with verrou:
            for c in ordre:
                dev, nom = trouvees[c]
                infos[c]["nom"] = nom
                infos[c]["adresse"] = dev.address
            cles_actives.extend(ordre)
            message_scan = f"Connexion a {len(ordre)} balise(s)..."

        await asyncio.gather(*[
            client_module(c, trouvees[c][0], i) for i, c in enumerate(ordre)
        ])

    try:
        loop.run_until_complete(scan_et_connexion())
    finally:
        loop.close()


def worker_simulation(cibles):
    """Demonstration sans Bluetooth : 5 respirations d'amplitudes differentes."""
    global message_scan
    ordre = [b["cle"] for b in cibles]
    with verrou:
        cles_actives.extend(ordre)
        for c in ordre:
            infos[c]["etat"] = "Simulation"
            infos[c]["adresse"] = "simulation"
        message_scan = "MODE SIMULATION (aucune mesure reelle)"

    rng = np.random.default_rng(12)
    # Amplitudes volontairement differentes pour voir la carte se colorer
    amplitude = {c: a for c, a in zip(ordre, [2.9, 2.2, 1.1, 1.8, 2.6])}
    niveau = {c: n for c, n in zip(ordre, [-58, -62, -66, -70, -64])}
    rpm = {c: r for c, r in zip(ordre, [14.0, 14.0, 15.0, 13.5, 14.0])}

    k = 0
    while is_running:
        t_rel = k / FS_REEL
        for i, c in enumerate(ordre):
            f = rpm[c] / 60.0
            val = (niveau[c]
                   + amplitude[c] * np.sin(2 * np.pi * f * t_rel + i * 0.6)
                   + 0.25 * np.sin(2 * np.pi * 1.2 * t_rel)
                   + rng.normal(0, 0.4))
            _ajouter(c, int(round(val)))
        k += 1
        time.sleep(1.0 / FS_REEL)


# ======================================================================================
# 6. INTERFACE
# ======================================================================================
def lancer(cibles):
    global is_running, is_paused

    for b in cibles:
        _init_voie(b["cle"])

    cible_worker = worker_simulation if (mode_simu or not BLEAK_DISPONIBLE) \
        else worker_bluetooth
    threading.Thread(target=cible_worker, args=(cibles,), daemon=True).start()

    plt.style.use("dark_background")
    plt.ion()
    fig = plt.figure(figsize=(16, 9))
    fig.canvas.manager.set_window_title(
        "Cartographie Pulmonaire Temps Reel - 5 Balises nRF52811")
    gs = fig.add_gridspec(3, 2, width_ratios=[1.0, 1.08],
                          left=0.055, right=0.995, top=0.935, bottom=0.115,
                          wspace=0.12, hspace=0.42)

    # ---------------- Panneau 1 : RSSI brut -------------------------------------
    ax_rssi = fig.add_subplot(gs[0, 0])
    ax_rssi.set_title("1. Signaux radio bruts en direct (RSSI)",
                      fontsize=11, fontweight="bold", pad=6)
    ax_rssi.set_ylabel("RSSI (dBm)", fontsize=9)
    ax_rssi.grid(True, color=C_GRILLE, linestyle="--", alpha=0.7)

    # ---------------- Panneau 2 : ondes respiratoires ---------------------------
    ax_resp = fig.add_subplot(gs[1, 0], sharex=ax_rssi)
    ax_resp.set_title(f"2. Ondes respiratoires filtrees "
                      f"({BANDE_RESP[0]} - {BANDE_RESP[1]} Hz)",
                      fontsize=11, fontweight="bold", pad=6)
    ax_resp.set_ylabel("Amplitude (dB)", fontsize=9)
    ax_resp.set_xlabel("Temps ecoule (secondes)", fontsize=9)
    ax_resp.grid(True, color=C_GRILLE, linestyle="--", alpha=0.7)

    GABARIT = "HJ180  -100 dBm  00.0 resp/min"
    police = {"family": "monospace", "size": 8.5}
    lignes_rssi, lignes_resp = {}, {}
    for b in cibles:
        c = b["cle"]
        (lignes_rssi[c],) = ax_rssi.plot([], [], color=b["couleur"], ls=b["style"],
                                         lw=1.6, label=GABARIT)
        (lignes_resp[c],) = ax_resp.plot([], [], color=b["couleur"], ls=b["style"],
                                         lw=2.0, label=GABARIT)
    leg1 = ax_rssi.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police, labelspacing=0.25, borderpad=0.4)
    leg2 = ax_resp.legend(loc="upper left", framealpha=0.75, ncol=2,
                          prop=police, labelspacing=0.25, borderpad=0.4)

    # ---------------- Panneau 3 : aires d'inspiration ---------------------------
    ax_bar = fig.add_subplot(gs[2, 0])
    ax_bar.set_title("3. Aire d'inspiration par voie (unites brutes)",
                     fontsize=11, fontweight="bold", pad=6)
    ax_bar.set_ylabel("Aire (dB.s)", fontsize=9)
    ax_bar.grid(True, axis="y", color=C_GRILLE, linestyle="--", alpha=0.7)
    positions = np.arange(len(cibles))
    barres = ax_bar.bar(positions, [0] * len(cibles),
                        color=[b["couleur"] for b in cibles], width=0.62)
    ax_bar.set_xticks(positions)
    ax_bar.set_xticklabels([b["cle"] for b in cibles], fontsize=9)
    ax_bar.set_ylim(0, 1.0)
    etiquettes_barres = [
        ax_bar.text(i, 0, "--", ha="center", va="bottom", fontsize=8.5,
                    color=C_TEXTE_DOUX, fontfamily="monospace")
        for i in positions
    ]

    # ---------------- Panneau 4 : cartographie ----------------------------------
    ax_map = fig.add_subplot(gs[:, 1])
    ax_map.set_title("4. Cartographie pulmonaire en direct "
                     "(aire d'inspiration normalisee)",
                     fontsize=12, fontweight="bold", pad=10)
    ax_map.set_xlim(-4.1, 4.1)
    ax_map.set_ylim(-3.6, 11.6)
    ax_map.set_aspect("equal")
    ax_map.axis("off")

    cmap = colormap_inspiration()
    norm = mcolors.Normalize(vmin=0.0, vmax=1.0)
    poumons = chemin_poumons()

    # Fond des poumons (zones sans mesure)
    fond = PathPatch(poumons, facecolor="#14161d", edgecolor="none", zorder=1)
    ax_map.add_patch(fond)

    # Colonnes verticales, une par balise, decoupees a la forme des poumons
    x_gauche, x_droite = -3.35, 3.35
    largeur_col = (x_droite - x_gauche) / len(cibles)
    colonnes, txt_nom, txt_val, txt_rpm, bordures = {}, {}, {}, {}, {}

    for i, b in enumerate(cibles):
        c = b["cle"]
        x0 = x_gauche + i * largeur_col
        cx = x0 + largeur_col / 2.0

        rect = Rectangle((x0, 0.0), largeur_col, 10.0, facecolor="#1e1e1e",
                         edgecolor="none", zorder=2)
        ax_map.add_patch(rect)
        rect.set_clip_path(poumons, ax_map.transData)
        colonnes[c] = rect

        # Separateur de colonne
        if i > 0:
            ax_map.plot([x0, x0], [0.2, 9.8], color="#0b0c10", lw=1.6, zorder=3)

        # Cadre de selection / etat, lui aussi decoupe
        bord = Rectangle((x0, 0.0), largeur_col, 10.0, facecolor="none",
                         edgecolor="#333a46", lw=1.6, zorder=5)
        ax_map.add_patch(bord)
        bord.set_clip_path(poumons, ax_map.transData)
        bordures[c] = bord

        # Nom de la balise au-dessus de sa colonne
        txt_nom[c] = ax_map.text(cx, 10.72, c, ha="center", va="bottom",
                                 fontsize=10, color=b["couleur"],
                                 fontweight="bold", zorder=6)
        ax_map.text(cx, 10.35, b["zone_court"], ha="center", va="bottom",
                    fontsize=7.5, color=C_TEXTE_DOUX, zorder=6)

        # Bandeau de lecture sous les poumons : la colonne centrale n'a pas assez
        # de surface pulmonaire pour accueillir un chiffre lisible.
        ax_map.add_patch(Rectangle((x0 + 0.07, -2.95), largeur_col - 0.14, 1.95,
                                   facecolor="#10131a", edgecolor=b["couleur"],
                                   lw=1.3, zorder=4))
        txt_val[c] = ax_map.text(cx, -1.72, "--", ha="center", va="center",
                                 fontsize=15, fontweight="bold", color="#6b7280",
                                 fontfamily="monospace", zorder=6)
        txt_rpm[c] = ax_map.text(cx, -2.55, "", ha="center", va="center",
                                 fontsize=8, color=C_TEXTE_DOUX,
                                 fontfamily="monospace", zorder=6)

    # Contour des poumons par-dessus
    contour = PathPatch(poumons, facecolor="none", edgecolor="#8e9bb0",
                        lw=2.0, zorder=7)
    ax_map.add_patch(contour)
    ax_map.text(0, -0.35, "Position des capteurs sur le thorax, "
                          "de gauche a droite",
                ha="center", va="center", fontsize=8, color=C_TEXTE_DOUX)

    sm = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    sm.set_array([])
    cbar = fig.colorbar(sm, ax=ax_map, orientation="horizontal",
                        fraction=0.038, pad=0.015, aspect=45)
    cbar.set_label("Aire d'inspiration normalisee (0 = la plus faible des voies, "
                   "1 = la plus forte)", color="white", fontsize=8.5)
    cbar.ax.xaxis.set_tick_params(color="white", labelsize=8)

    texte_statut = fig.text(0.5, 0.967, "Initialisation...", color="#ffd166",
                            fontsize=10.5, ha="center", fontweight="bold",
                            fontfamily="monospace")
    texte_bas = fig.text(0.012, 0.018, "", fontsize=8.5, fontfamily="monospace",
                         color=C_TEXTE_DOUX)

    # ---------------- Boutons ---------------------------------------------------
    etat = {"max_ref": 0.0, "fige": False}

    ax_b1 = fig.add_axes([0.30, 0.035, 0.12, 0.045])
    btn_pause = Button(ax_b1, "Pause", color="#2a3140", hovercolor="#3c4658")
    ax_b2 = fig.add_axes([0.44, 0.035, 0.14, 0.045])
    btn_capture = Button(ax_b2, "Capture PNG", color="#2a3140", hovercolor="#3c4658")
    ax_b3 = fig.add_axes([0.60, 0.035, 0.16, 0.045])
    btn_reset = Button(ax_b3, "Remise a zero echelle", color="#4a2a2a",
                       hovercolor="#6b3a3a")

    def basculer_pause(event=None):
        global is_paused
        is_paused = not is_paused
        btn_pause.label.set_text("Reprendre" if is_paused else "Pause")
        print(f"[CLAVIER] {'PAUSE' if is_paused else 'LECTURE EN DIRECT'}")

    def capturer(event=None):
        horo = time.strftime("%Y%m%d_%H%M%S")
        nom = os.path.join(REP_BASE, f"cartographie_{horo}.png")
        fig.savefig(nom, dpi=150, facecolor=fig.get_facecolor())
        print(f"[CAPTURE] '{nom}'")

    def remise_a_zero(event=None):
        etat["max_ref"] = 0.0
        print("[ECHELLE] Maximum de normalisation remis a zero.")

    btn_pause.on_clicked(basculer_pause)
    btn_capture.on_clicked(capturer)
    btn_reset.on_clicked(remise_a_zero)

    def on_key(event):
        if event.key == " ":
            basculer_pause()
        elif event.key in ("s", "S"):
            capturer()
        elif event.key in ("r", "R"):
            remise_a_zero()

    def on_close(event):
        global is_running
        print("\n[FERMETURE] Enregistrement des donnees...")
        is_running = False

    fig.canvas.mpl_connect("key_press_event", on_key)
    fig.canvas.mpl_connect("close_event", on_close)

    plt.show(block=False)
    fig.canvas.flush_events()

    print("\n" + "=" * 72)
    print("CARTOGRAPHIE PULMONAIRE TEMPS REEL DEMARREE")
    print(f"  Colonnes de gauche a droite : "
          f"{'  ->  '.join(b['cle'] for b in cibles)}")
    print("  [Espace] pause | [S] capture PNG | [R] remise a zero de l'echelle")
    print("  Fermer la fenetre sauvegarde automatiquement les CSV.")
    print("=" * 72 + "\n")

    # ---------------- Boucle d'affichage ----------------------------------------
    caches = {}
    compteurs_prec = {}
    t_dernier_gui = 0.0
    t_dernier_analyse = 0.0
    t_dernier_debit = time.time()

    try:
        while plt.fignum_exists(fig.number) and is_running:
            maintenant = time.time()
            if maintenant - t_dernier_gui < 0.05:
                time.sleep(0.005)
                continue
            t_dernier_gui = maintenant

            if is_paused:
                fig.canvas.flush_events()
                continue

            with verrou:
                actives = list(cles_actives)
                vue = {c: (np.array(temps_buf[c]), np.array(rssi_buf[c], dtype=float))
                       for c in actives}
                infos_vue = {c: dict(infos[c]) for c in actives}
                msg = message_scan

            if not actives:
                texte_statut.set_text(msg)
                fig.canvas.draw_idle()
                fig.canvas.flush_events()
                continue

            if maintenant - t_dernier_debit >= 1.0:
                dt = maintenant - t_dernier_debit
                with verrou:
                    for c in actives:
                        infos[c]["debit"] = \
                            (infos_vue[c]["total"] - compteurs_prec.get(c, 0)) / dt
                        compteurs_prec[c] = infos_vue[c]["total"]
                t_dernier_debit = maintenant

            # --- Analyse respiratoire, a cadence reduite ---
            if maintenant - t_dernier_analyse >= PERIODE_ANALYSE:
                t_dernier_analyse = maintenant
                for c in actives:
                    t_arr, y_arr = vue[c]
                    t_sig, sig, aire, rpm = analyser_voie(t_arr, y_arr)
                    if sig is not None:
                        caches[c] = (t_sig, sig)
                    with verrou:
                        infos[c]["aire"] = aire
                        infos[c]["rpm"] = rpm
                    infos_vue[c]["aire"] = aire
                    infos_vue[c]["rpm"] = rpm

            # --- Courbes brutes ---
            t_max_global, y_tous = 0.0, []
            for c in actives:
                t_arr, y_arr = vue[c]
                if len(t_arr) > 1:
                    t_fin = t_arr[-1]
                    m = t_arr >= (t_fin - FENETRE_AFFICHAGE)
                    lignes_rssi[c].set_data(t_arr[m], y_arr[m])
                    t_max_global = max(t_max_global, t_fin)
                    y_tous.extend(y_arr[m])

            for c in actives:
                if c in caches:
                    lignes_resp[c].set_data(*caches[c])

            t_min_vue = max(0.0, t_max_global - FENETRE_AFFICHAGE)
            ax_rssi.set_xlim(t_min_vue,
                             max(t_min_vue + FENETRE_AFFICHAGE, t_max_global + 0.2))
            if y_tous:
                lo, hi = min(y_tous), max(y_tous)
                marge = max(hi - lo, 4.0)
                ax_rssi.set_ylim(lo - 0.15 * marge, hi + 0.55 * marge)
            if caches:
                amp = max(float(np.abs(s).max()) for _, s in caches.values())
                amp = max(amp, 1.0)
                ax_resp.set_ylim(-1.3 * amp, 2.5 * amp)

            # --- Aires et normalisation ---
            aires = {c: infos_vue[c].get("aire", 0.0) for c in actives}
            maxi_instant = max(aires.values()) if aires else 0.0
            etat["max_ref"] = max(maxi_instant, etat["max_ref"] * DECROISSANCE_MAX)
            ref = etat["max_ref"] if etat["max_ref"] > 1e-9 else 1.0

            for i, b in enumerate(cibles):
                c = b["cle"]
                presente = c in actives
                aire = aires.get(c, 0.0)
                val_norm = float(np.clip(aire / ref, 0.0, 1.0)) if presente else 0.0

                barres[i].set_height(aire if presente else 0.0)
                rpm = infos_vue.get(c, {}).get("rpm")
                etiquettes_barres[i].set_position((i, aire if presente else 0.0))
                etiquettes_barres[i].set_text(
                    f"{aire:.2f}" if presente and aire > 0 else "--")

                if presente and aire > 0:
                    colonnes[c].set_facecolor(cmap(norm(val_norm)))
                    txt_val[c].set_text(f"{val_norm:.2f}")
                    txt_val[c].set_color("#ffffff")
                    txt_rpm[c].set_text(f"{rpm:.1f}/min" if rpm else "aire seule")
                    bordures[c].set_edgecolor("#55607a")
                else:
                    colonnes[c].set_facecolor("#1a1d26")
                    txt_val[c].set_text("--")
                    txt_val[c].set_color("#6b7280")
                    txt_rpm[c].set_text("absente" if not presente else "mesure...")
                    bordures[c].set_edgecolor("#333a46")

                # Legendes vivantes
                if presente:
                    t_arr, y_arr = vue[c]
                    dbm = f"{y_arr[-1]:>5.0f} dBm" if len(y_arr) else "  --- dBm"
                    r_txt = f"{rpm:4.1f} resp/min" if rpm else "  --  resp/min"
                    leg1.get_texts()[i].set_text(
                        f"{c:<6}{dbm}  {infos_vue[c]['debit']:4.1f} Hz")
                    leg2.get_texts()[i].set_text(f"{c:<6}{r_txt}")
                else:
                    leg1.get_texts()[i].set_text(f"{c:<6}  absente")
                    leg2.get_texts()[i].set_text(f"{c:<6}  absente")

            if maxi_instant > 0:
                ax_bar.set_ylim(0, max(etat["max_ref"], maxi_instant) * 1.35)

            # --- Bandeaux de statut ---
            total = sum(infos_vue[c]["total"] for c in actives)
            debit_cumule = sum(infos_vue[c]["debit"] for c in actives)
            la_plus_forte = max(aires, key=aires.get) if aires else "-"
            texte_statut.set_text(
                f"{len(actives)}/{len(cibles)} voies connectees   |   "
                f"amplitude maximale : {la_plus_forte}   |   "
                f"echelle de reference : {etat['max_ref']:.2f}"
            )
            texte_statut.set_color("#ffd166" if len(actives) == len(cibles)
                                   else "#e08c5a")
            texte_bas.set_text(
                f"{total} echantillons | debit cumule {debit_cumule:5.1f} Hz "
                f"(cible {FS_REEL * len(actives):.0f}) | "
                f"fenetre d'analyse {FENETRE_ANALYSE:.0f} s | "
                + " ".join(f"{c}:{infos_vue[c]['etat'][:11]}" for c in actives)
            )

            fig.canvas.draw_idle()
            fig.canvas.flush_events()

    except KeyboardInterrupt:
        print("\n[STOP] Arret demande par l'utilisateur.")
    finally:
        is_running = False
        sauvegarder()


# ======================================================================================
# 7. SAUVEGARDE
# ======================================================================================
def sauvegarder():
    avec = [c for c in cles_actives if historiques.get(c)]
    if not avec:
        print("[NOTE] Aucun echantillon enregistre.")
        return

    print("\n" + "=" * 72)
    print("SAUVEGARDE DE LA SESSION")
    print("=" * 72)

    for c in avec:
        df = pd.DataFrame(historiques[c], columns=["Timestamp", "Temps_s", "RSSI"])
        chemin = os.path.join(REP_BASE, f"carto_{c.lower()}_brute.csv")
        df.to_csv(chemin, index=False)
        print(f"  -> Brut {c:<6} : '{os.path.basename(chemin)}' "
              f"({len(df)} echantillons)")

    # Aires finales par zone
    lignes = []
    for b in BALISES:
        c = b["cle"]
        if c in avec:
            lignes.append({"Zone": b["zone"], "Balise": c,
                           "Aire_inspiration": round(infos[c]["aire"], 4),
                           "Resp_par_min": (round(infos[c]["rpm"], 2)
                                            if infos[c]["rpm"] else None),
                           "Echantillons": infos[c]["total"]})
    if lignes:
        df_aires = pd.DataFrame(lignes)
        chemin = os.path.join(REP_BASE, "carto_aires_finales.csv")
        df_aires.to_csv(chemin, index=False)
        print(f"  -> Aires finales : 'carto_aires_finales.csv'")
        print()
        print(df_aires.to_string(index=False))

    # Fichier synchronise
    if len(avec) >= 2:
        t_min = max(historiques[c][0][0] for c in avec)
        t_max = min(historiques[c][-1][0] for c in avec)
        if t_max > t_min:
            grille = np.arange(t_min, t_max, 1.0 / FS_CIBLE)
            cols = {"Timestamp": grille,
                    "Temps_s": np.round(grille - grille[0], 4)}
            for c in avec:
                t = [x[0] for x in historiques[c]]
                r = [x[2] for x in historiques[c]]
                cols[f"RSSI_{c}"] = np.round(np.interp(grille, t, r), 2)
            df = pd.DataFrame(cols)
            chemin = os.path.join(REP_BASE, "carto_multi_synchronisee.csv")
            df.to_csv(chemin, index=False)
            print(f"\n  -> Synchronise : 'carto_multi_synchronisee.csv' "
                  f"({len(df)} points a {FS_CIBLE:.0f} Hz)")
        else:
            print("\n  [ATTENTION] Pas de fenetre temporelle commune a toutes les voies.")
    print("=" * 72)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:]]
    if "--simu" in args:
        mode_simu = True
        args.remove("--simu")
    demandees = [a.upper() for a in args]
    cibles = ([b for b in BALISES if b["cle"].upper() in demandees]
              if demandees else BALISES)
    if not cibles:
        print(f"[ERREUR] Aucune balise connue parmi {demandees}.")
        print(f"         Configurees : {', '.join(b['cle'] for b in BALISES)}")
        sys.exit(1)
    if not BLEAK_DISPONIBLE and not mode_simu:
        print("[NOTE] bleak n'est pas installe : passage en mode simulation.")
    try:
        lancer(cibles)
    except KeyboardInterrupt:
        print("\nProgramme arrete.")
